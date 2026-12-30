from abc import ABC, abstractmethod


class JobLock(ABC):
    @abstractmethod
    def acquire(self, name: str) -> bool:
        """Return True when this caller owns the named lock."""
        raise NotImplementedError

    @abstractmethod
    def release(self, name: str) -> None:
        """Release the named lock if this caller owns it."""
        raise NotImplementedError
