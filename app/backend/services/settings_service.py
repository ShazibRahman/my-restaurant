from sqlalchemy.orm import Session

from ..exceptions import DomainValidationError
from ..repositories import SettingsRepository
from ..schemas import SettingsIn, SettingsOut


class SettingsService:
    DEFAULTS = {"currency_code": "INR", "currency_symbol": "₹", "public_base_url": ""}

    def __init__(self, session: Session):
        self.session = session
        self.repo = SettingsRepository(session)

    def get_settings(self) -> SettingsOut:
        with self.session.begin():
            code = self.repo.get("currency_code")
            symbol = self.repo.get("currency_symbol")
            base = self.repo.get("public_base_url")
            return SettingsOut(
                currency_code=code.value if code is not None else self.DEFAULTS["currency_code"],
                currency_symbol=symbol.value if symbol is not None else self.DEFAULTS["currency_symbol"],
                public_base_url=base.value if base is not None else self.DEFAULTS["public_base_url"],
            )

    def save_settings(self, data: SettingsIn) -> SettingsOut:
        if not isinstance(data, SettingsIn):
            raise DomainValidationError("Invalid currency settings.")
        with self.session.begin():
            self.repo.set("currency_code", data.currency_code)
            self.repo.set("currency_symbol", data.currency_symbol)
            self.repo.set("public_base_url", data.public_base_url)
            return SettingsOut(currency_code=data.currency_code, currency_symbol=data.currency_symbol,
                               public_base_url=data.public_base_url)
