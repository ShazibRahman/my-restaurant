"""Decoded customer session payload."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CustomerSessionData:
    sid: str
    table_id: int
    generation: int
    qr_token: str
