"""Decoded admin session payload."""

from dataclasses import dataclass


@dataclass(frozen=True)
class AdminSessionData:
    uid: object
    session_version: object
