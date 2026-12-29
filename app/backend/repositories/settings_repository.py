from sqlalchemy.orm import Session

from ..models import Setting


class SettingsRepository:
    def __init__(self, session: Session):
        self.session = session

    def get(self, key: str) -> Setting | None:
        return self.session.get(Setting, key)

    def set(self, key: str, value: str) -> None:
        row = self.session.get(Setting, key)
        if row is None:
            self.session.add(Setting(key=key, value=value))
        else:
            row.value = value
        self.session.flush()
