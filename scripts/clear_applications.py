"""Deletes ALL applications, candidates and their uploaded files. Roles, rounds and forms are kept.
Only for clearing test data before launch."""
from sqlalchemy import delete, func, select

from database.connection import SessionLocal
from models import Application, Candidate, DuplicateFlag, Notification, StoredFile
from services import storage


def clear_all(db) -> dict:
    files = list(db.scalars(select(StoredFile).where(StoredFile.application_id.is_not(None))))
    for stored in files:
        try:
            storage.get_store().delete(stored.path)
        except storage.StorageError as exc:
            print(f"  Couldn't delete {stored.path} from storage: {exc}")

    counts = {
        "applications": db.scalar(select(func.count(Application.id))),
        "candidates": db.scalar(select(func.count(Candidate.id))),
        "files": len(files),
    }
    db.execute(delete(StoredFile).where(StoredFile.application_id.is_not(None)))
    db.execute(delete(Notification).where(Notification.link.like("/applications/%")))
    db.execute(delete(DuplicateFlag))
    # Answers, stage history, reviews and queued emails go with their application (ON DELETE CASCADE)
    db.execute(delete(Application))
    db.execute(delete(Candidate))
    return counts


def main() -> None:
    print("This deletes EVERY application, candidate and uploaded CV. Roles, rounds and forms are kept.")
    if input("Type DELETE to continue: ").strip() != "DELETE":
        print("Cancelled. Nothing was deleted.")
        return
    with SessionLocal() as db:
        counts = clear_all(db)
        db.commit()
    print(f"Done. Removed {counts['applications']} applications, {counts['candidates']} candidates "
          f"and {counts['files']} files.")


if __name__ == "__main__":
    main()