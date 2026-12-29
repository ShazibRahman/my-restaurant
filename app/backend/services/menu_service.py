from sqlalchemy.orm import Session

from ..database import immediate_begin
from ..exceptions import DomainValidationError, NotFoundError
from ..media import ImageStore
from ..models import Category, MenuItem
from ..repositories import MenuRepository
from ..schemas import CategoryIn, ItemIn, MenuCategoryOut, MenuItemOut
from ..schemas._validators import require_id


def _menu_item_out(item: MenuItem) -> MenuItemOut:
    return MenuItemOut(
        id=item.id, category_id=item.category_id, name=item.name, description=item.description,
        price_cents=item.price_cents, is_veg=bool(item.is_veg), image_file=item.image_file,
        is_available=bool(item.is_available),
    )


class MenuService:
    def __init__(self, session: Session, images: ImageStore | None = None):
        self.session = session
        self.menus = MenuRepository(session)
        self.images = images

    def get_menu(self, include_hidden: bool = False) -> list[MenuCategoryOut]:
        with self.session.begin():
            result = []
            for cat in self.menus.list_categories():
                if not include_hidden and not cat.is_active:
                    continue
                items = [_menu_item_out(i) for i in cat.items if include_hidden or i.is_available]
                if not include_hidden and not items:
                    continue
                result.append(MenuCategoryOut(
                    id=cat.id, name=cat.name, sort_order=cat.sort_order,
                    is_active=bool(cat.is_active), items=items,
                ))
            return result

    def save_category(self, data: CategoryIn, category_id: int | None = None) -> int:
        if not isinstance(data, CategoryIn):
            raise DomainValidationError("Invalid category data.")
        with immediate_begin(self.session):
            if category_id is None:
                cat = Category(name=data.name, sort_order=data.sort_order, is_active=data.is_active)
                self.menus.add_category(cat)
                return cat.id
            require_id(category_id, NotFoundError)
            cat = self.menus.get_category(category_id)
            if cat is None:
                raise NotFoundError("Category not found.")
            cat.name = data.name
            cat.sort_order = data.sort_order
            cat.is_active = data.is_active
            self.session.flush()
            return cat.id

    def _remove_image(self, filename: str | None) -> None:
        if not filename:
            return
        if self.images is None:
            raise RuntimeError("Image storage is not configured.")
        self.images.remove(filename)

    def delete_category(self, category_id: int) -> None:
        require_id(category_id, NotFoundError)
        with immediate_begin(self.session):
            cat = self.menus.get_category(category_id)
            if cat is None:
                raise NotFoundError("Category not found.")
            images = [item.image_file for item in cat.items if item.image_file]
            if images and self.images is None:
                raise RuntimeError("Image storage is not configured.")
            self.menus.delete_category(cat)
        for filename in images:
            self._remove_image(filename)

    def save_item(self, data: ItemIn, item_id: int | None = None,
                  image_data: bytes | None = None, clear_image: bool = False) -> int:
        if not isinstance(data, ItemIn):
            raise DomainValidationError("Invalid item data.")
        new_image = None
        if image_data is not None:
            if self.images is None:
                raise RuntimeError("Image storage is not configured.")
            new_image = self.images.save(image_data)
        old_image: str | None = None
        effective_image: str | None = None
        try:
            with immediate_begin(self.session):
                if self.menus.get_category(data.category_id) is None:
                    raise DomainValidationError("Category does not exist.")
                if item_id is None:
                    item = MenuItem(
                        category_id=data.category_id, name=data.name, description=data.description,
                        price_cents=data.price_cents, is_veg=data.is_veg,
                        is_available=data.is_available, image_file=new_image,
                    )
                    self.menus.add_item(item)
                    saved_id = item.id
                    effective_image = new_image
                else:
                    require_id(item_id, NotFoundError)
                    item = self.menus.get_item(item_id)
                    if item is None:
                        raise NotFoundError("Menu item not found.")
                    old_image = item.image_file
                    effective_image = (
                        new_image if new_image is not None
                        else (None if clear_image else old_image)
                    )
                    if old_image is not None and old_image != effective_image and self.images is None:
                        raise RuntimeError("Image storage is not configured.")
                    item.category_id = data.category_id
                    item.name = data.name
                    item.description = data.description
                    item.price_cents = data.price_cents
                    item.is_veg = data.is_veg
                    item.is_available = data.is_available
                    item.image_file = effective_image
                    self.session.flush()
                    saved_id = item_id
        except BaseException:
            self._remove_image(new_image)
            raise
        if old_image is not None and old_image != effective_image:
            self._remove_image(old_image)
        return saved_id

    def delete_item(self, item_id: int) -> None:
        require_id(item_id, NotFoundError)
        with immediate_begin(self.session):
            item = self.menus.get_item(item_id)
            if item is None:
                raise NotFoundError("Menu item not found.")
            image = item.image_file
            if image and self.images is None:
                raise RuntimeError("Image storage is not configured.")
            self.menus.delete_item(item)
        self._remove_image(image)
