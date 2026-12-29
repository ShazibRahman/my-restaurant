from pydantic import BaseModel, field_validator


class SettingsIn(BaseModel):
    currency_code: str = "INR"
    currency_symbol: str = "₹"
    public_base_url: str = ""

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

    @field_validator("public_base_url", mode="before")
    @classmethod
    def _base_url(cls, v) -> str:
        url = str(v).strip().rstrip("/") if v is not None else ""
        if url and not (url.startswith("http://") or url.startswith("https://")) or len(url) > 200:
            raise ValueError("Server address must start with http:// or https://.")
        if url and any(c.isspace() for c in url):
            raise ValueError("Server address cannot contain spaces.")
        return url
