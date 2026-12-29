from .out_model import OutModel


class MenuItemOut(OutModel):
    id: int
    category_id: int
    name: str
    description: str
    price_cents: int
    is_veg: bool
    image_file: str | None
    is_available: bool
