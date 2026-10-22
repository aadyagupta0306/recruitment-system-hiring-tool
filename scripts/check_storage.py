"""Proves file storage works: uploads a tiny file, makes a link, deletes it."""
from services import storage


def main() -> None:
    store = storage.get_store()
    if isinstance(store, storage.MemoryStore):
        print("STORAGE_BACKEND isn't 'supabase'. Set it in .env first.")
        return
    path = storage.build_path("healthcheck", "hello.txt")
    store.put(path, b"BEING RMS storage check", "text/plain")
    print("Uploaded:", path)
    print("Temporary link (works for 60 seconds):", store.signed_url(path, expires_in=60))
    store.delete(path)
    print("Deleted. Storage works ✅")


if __name__ == "__main__":
    main()