from .out_model import OutModel


class SettingsOut(OutModel):
    currency_code: str
    currency_symbol: str
    public_base_url: str = ""
