"""Safe append-only audit recording inside the caller's transaction."""

import json
import time

from ..models import AuditLog
from ..repositories import AuditLogRepository
from ..schemas import AdminUserOut

_SENSITIVE_PARTS = ("password", "hash", "token", "secret")


def _safe_details(value):
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if any(part in str(key).lower() for part in _SENSITIVE_PARTS):
                continue
            cleaned[str(key)] = _safe_details(item)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [_safe_details(item) for item in value]
    return value


class AuditService:
    def __init__(self, session, *, clock=time.time):
        self.session = session
        self.repository = AuditLogRepository(session)
        self._clock = clock

    def record(self, actor: AdminUserOut | None, action: str, target_type: str,
               target_id: int | None, details: dict | None = None, *,
               client_ip: str | None = None, user_agent: str | None = None) -> None:
        safe = _safe_details(details or {})
        entry = AuditLog(
            actor_user_id=actor.id if actor is not None else None,
            action=action,
            target_type=target_type,
            target_id=target_id,
            details=json.dumps(safe, sort_keys=True),
            client_ip=(client_ip or None) and str(client_ip)[:64],
            user_agent=(user_agent or None) and str(user_agent)[:200],
            created_at=int(self._clock()),
        )
        self.repository.add(entry)
