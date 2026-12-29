from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Category, MenuItem


class MenuRepository:
    def __init__(self, session: Session):
        self.session = session

    def list_categories(self) -> list[Category]:
        stmt = select(Category).order_by(Category.sort_order, Category.id)
        return list(self.session.scalars(stmt).all())

    def list_image_files(self) -> list[str]:
        stmt = select(MenuItem.image_file).where(MenuItem.image_file.is_not(None))
        return [value for value in self.session.scalars(stmt).all() if isinstance(value, str) and value]

    def list_items_by_ids(self, ids: list[int]) -> dict[int, MenuItem]:
        clean = [i for i in ids if type(i) is int and 1 <= i <= 2_147_483_647]
        if not clean:
            return {}
        stmt = select(MenuItem).where(MenuItem.id.in_(clean))
        return {r.id: r for r in self.session.scalars(stmt).all()}

    def get_category(self, category_id: int) -> Category | None:
        return self.session.get(Category, category_id)

    def get_item(self, item_id: int) -> MenuItem | None:
        return self.session.get(MenuItem, item_id)

    def add_category(self, category: Category) -> None:
        self.session.add(category)
        self.session.flush()

    def add_item(self, item: MenuItem) -> None:
        self.session.add(item)
        self.session.flush()

    def delete_category(self, category: Category) -> None:
        self.session.delete(category)
        self.session.flush()

    def delete_item(self, item: MenuItem) -> None:
        self.session.delete(item)
        self.session.flush()
