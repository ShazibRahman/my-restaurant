from pydantic import BaseModel, field_validator


class SettingsIn(BaseModel):
    currency_code: str = "INR"
    currency_symbol: str = "₹"

    @field_validator("currency_code", mode="before")
    @classmethod
    def _code(cls, v) -> str:
        code = str(v).strip().upper() if v is not None else ""
        if not (2 <= len(code) <= 3 and code.isalpha()):
            raise ValueError("Currency code must be 2–3 letters, e.g. INR.")
        return code

    @field_validator("currency_symbol", mode="before")
    @classmethod
    def _symbol(cls, v) -> str:
        sym = str(v).strip() if v is not None else ""
        if not (1 <= len(sym) <= 4):
            raise ValueError("Currency symbol must be 1–4 characters, e.g. ₹.")
        return sym
