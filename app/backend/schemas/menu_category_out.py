from .menu_item_out import MenuItemOut
from .out_model import OutModel


class MenuCategoryOut(OutModel):
    id: int
    name: str
    sort_order: int
    is_active: bool
    items: list[MenuItemOut]
