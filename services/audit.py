from models import AuditLog


def record(db, *, actor, action, entity_type, entity_id=None, before=None, after=None, note=None):
    """Add an audit-log entry. The caller's commit saves it."""
    entry = AuditLog(
        actor_id=actor.id if actor is not None else None,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before=before,
        after=after,
        note=note,
    )
    db.add(entry)
    return entry