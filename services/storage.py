"""Private file storage for CVs and work samples, kept in a Supabase Storage bucket."""
import re
import uuid

import httpx

import config
from models import StoredFile

CONTENT_TYPES = {
    "pdf": "application/pdf",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
}

# The first bytes every genuine file of that type starts with
SIGNATURES = {
    "pdf": [b"%PDF"],
    "doc": [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"],
    "docx": [b"PK\x03\x04"],
    "jpg": [b"\xff\xd8\xff"], "jpeg": [b"\xff\xd8\xff"],
    "png": [b"\x89PNG\r\n\x1a\n"],
}


class StorageError(Exception):
    """File storage couldn't be reached or refused the request."""


# ---------- Small helpers ----------

def looks_like(extension: str, head: bytes) -> bool:
    """True if the file's first bytes match its extension."""
    return any(head.startswith(signature) for signature in SIGNATURES.get(extension, []))


def extension_of(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def safe_name(filename: str) -> str:
    """A storage-safe version of a filename, e.g. 'My CV (final).PDF' -> 'my-cv-final.pdf'."""
    stem, _, extension = filename.rpartition(".")
    if not stem:
        stem, extension = extension, ""
    slug = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")[:60] or "file"
    extension = re.sub(r"[^a-z0-9]", "", extension.lower())[:10]
    return f"{slug}.{extension}" if extension else slug


def build_path(folder: str, filename: str) -> str:
    """A unique path inside the bucket, so two files can never overwrite each other."""
    return f"{folder}/{uuid.uuid4().hex}/{safe_name(filename)}"


# ---------- Storage back-ends ----------

class SupabaseStore:
    """Talks to Supabase Storage's web API."""

    def __init__(self, url: str, key: str, bucket: str):
        if not url or not key:
            raise StorageError("SUPABASE_URL and SUPABASE_SECRET_KEY must be set in .env.")
        self.base = f"{url}/storage/v1"
        self.bucket = bucket
        self.headers = {"apikey": key}
        if not key.startswith("sb_"):  # older "service_role" keys also go in the Authorization header
            self.headers["Authorization"] = f"Bearer {key}"

    def _request(self, method: str, path: str, *, headers=None, **kwargs) -> httpx.Response:
        try:
            response = httpx.request(method, f"{self.base}{path}",
                                     headers={**self.headers, **(headers or {})}, timeout=30, **kwargs)
        except httpx.HTTPError as exc:
            raise StorageError(f"Could not reach file storage: {exc}") from exc
        if response.status_code >= 400:
            raise StorageError(f"File storage refused the request ({response.status_code}): {response.text[:200]}")
        return response

    def put(self, path: str, data: bytes, content_type: str) -> None:
        self._request("POST", f"/object/{self.bucket}/{path}", content=data,
                      headers={"Content-Type": content_type, "x-upsert": "false"})

    def signed_url(self, path: str, expires_in: int = 300) -> str:
        response = self._request("POST", f"/object/sign/{self.bucket}/{path}", json={"expiresIn": expires_in})
        return f"{self.base}{response.json()['signedURL']}"

    def delete(self, path: str) -> None:
        self._request("DELETE", f"/object/{self.bucket}", json={"prefixes": [path]})

    def get(self, path: str) -> bytes:
        return self._request("GET", f"/object/authenticated/{self.bucket}/{path}").content


class MemoryStore:
    """Keeps files in memory. Used by the tests so they never touch real storage."""

    def __init__(self):
        self.files: dict[str, tuple[bytes, str]] = {}

    def put(self, path: str, data: bytes, content_type: str) -> None:
        if path in self.files:
            raise StorageError("A file already exists at that path.")
        self.files[path] = (data, content_type)

    def signed_url(self, path: str, expires_in: int = 300) -> str:
        if path not in self.files:
            raise StorageError("File not found.")
        return f"memory://{path}?expires_in={expires_in}"

    def delete(self, path: str) -> None:
        self.files.pop(path, None)

    def get(self, path: str) -> bytes:
        if path not in self.files:
            raise StorageError("File not found.")
        return self.files[path][0]


_store = None


def get_store():
    """The storage the app should use, chosen by STORAGE_BACKEND in .env."""
    global _store
    if _store is None:
        if config.STORAGE_BACKEND == "supabase":
            _store = SupabaseStore(config.SUPABASE_URL, config.SUPABASE_SECRET_KEY, config.STORAGE_BUCKET)
        else:
            _store = MemoryStore()
    return _store


def set_store(store) -> None:
    """Swap the storage (tests use this)."""
    global _store
    _store = store


# ---------- Saving an upload ----------

def save_upload(db, upload, *, folder: str, uploaded_by=None) -> StoredFile:
    """Upload a file and record it in stored_files. The caller links it to an application."""
    upload.file.seek(0)
    data = upload.file.read()
    extension = extension_of(upload.filename)
    content_type = CONTENT_TYPES.get(extension, "application/octet-stream")
    path = build_path(folder, upload.filename)

    get_store().put(path, data, content_type)

    stored = StoredFile(
        bucket=config.STORAGE_BUCKET, path=path, original_filename=upload.filename[:255],
        content_type=content_type, size_bytes=len(data),
        uploaded_by_id=uploaded_by.id if uploaded_by else None,
    )
    db.add(stored)
    db.flush()
    return stored