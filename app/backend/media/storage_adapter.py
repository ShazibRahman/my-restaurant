"""Narrow storage adapter interface for image object operations."""

from typing import Protocol


class StorageAdapter(Protocol):
    name: str

    def put(self, filename: str, data: bytes) -> None: ...

    def delete(self, filename: str) -> None: ...

    def list_files(self) -> list[tuple[str, float | None]]: ...

    def url(self, filename: str, *, thumb: bool = False) -> str: ...

    def origins(self) -> list[str]: ...
