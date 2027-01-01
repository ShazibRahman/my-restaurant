import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.backend.database import immediate_begin
from app.backend.models import AdminUser, NotificationRead, Role
from app.backend.repositories import (
    AdminUserRepository,
    NotificationReadRepository,
    OrderRepository,
    RolePermissionRepository,
    RoleRepository,
)
from app.backend.schemas import ItemIn, TableIn
from app.backend.security import PasswordHasher
from app.backend.services import MenuService, TableService
from app.main import create_app

SECRET = b"0123456789abcdef0123456789abcdef"
STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "web" / "static"
STATIC_CSS_FILES = ("tokens.css", "style.css", "admin.css", "customer.css", "responsive.css")


def read_static_css() -> str:
    return "\n".join((STATIC_DIR / name).read_text() for name in STATIC_CSS_FILES)


def reset_redis_client():
    from app.backend.config.redis_client import RedisClient

    RedisClient.reset()


def test_client(app, *, base_url: str = "http://testserver", **kwargs) -> TestClient:
    origin = base_url.rstrip("/")
    return TestClient(app, base_url=base_url, headers={"Origin": origin}, **kwargs)


def make_app(tmpdir: str, **overrides):
    params = dict(
        db_path=Path(tmpdir) / "test.db",
        upload_dir=Path(tmpdir) / "uploads",
        secret_key=SECRET,
        admin_password="s3cretpass", admin_username="admin", admin_path="/admin",
        public_base_url="http://testserver",
        s3_image_service=None,
        email_sender=None,
    )
    params.update(overrides)
    return create_app(**params), Path(tmpdir)


def seed_menu_and_table(app, table_name: str = "Table 1") -> dict:
    with app.state.database.new_session() as session:
        menus = MenuService(session)
        tables = TableService(session)
        cats = {c.name: c.id for c in menus.get_menu(include_hidden=True)}
        t_id = tables.create_table(TableIn(name=table_name))
        biryani = menus.save_item(ItemIn(category_id=cats["Main Dish"], name="Biryani", description="Slow-cooked dum biryani with saffron rice", price="250.00", is_veg=False, is_available=True))
        paneer = menus.save_item(ItemIn(category_id=cats["Main Dish"], name="Paneer Tikka", description="Charred cottage cheese, mint chutney", price="220.00", is_veg=True, is_available=True))
        coke = menus.save_item(ItemIn(category_id=cats["Beverage"], name="Coke", description="Chilled cola, 300 ml", price="40.00", is_veg=True, is_available=True))
        water = menus.save_item(ItemIn(category_id=cats["Beverage"], name="Mineral Water", description="500 ml bottle", price="20.00", is_veg=True, is_available=True))
        juice = menus.save_item(ItemIn(category_id=cats["Beverage"], name="Fresh Lime Soda", description="Coming soon", price="60.00", is_veg=True, is_available=False))
        table = next(t for t in tables.list_tables() if t.id == t_id)
        return {
            "table_id": t_id, "qr_token": table.qr_token, "table_name": table_name,
            "biryani": biryani, "paneer": paneer, "coke": coke, "water": water, "juice": juice,
            "main_id": cats["Main Dish"], "side_id": cats["Side"], "beverage_id": cats["Beverage"],
        }


def scan_table(client, token: str) -> None:
    r = client.get(f"/t/{token}", follow_redirects=False)
    assert r.status_code == 303, r.status_code


def login_admin(client, username: str = "admin", password: str = "s3cretpass") -> None:
    r = client.post("/admin/login", data={"username": username, "password": password}, follow_redirects=False)
    assert r.status_code == 303, r.status_code


def seed_staff(app, email: str, permissions, *, name: str | None = None,
               is_active: bool = True, password: str = "s3cretpass",
               role_name: str | None = None, is_super_admin: bool = False) -> dict:
    now = int(time.time())
    with app.state.database.new_session() as session:
        with immediate_begin(session):
            role_repo = RoleRepository(session)
            role = role_repo.get_by_name(role_name or f"role-{email}")
            if role is None:
                role = Role(
                    name=role_name or f"role-{email}",
                    description="",
                    created_at=now,
                    updated_at=now,
                )
                role_repo.add(role)
                RolePermissionRepository(session).replace_for_role(role.id, permissions)
            else:
                RolePermissionRepository(session).replace_for_role(role.id, permissions)
            hasher = PasswordHasher()
            user = AdminUser(
                name=name if name is not None else email.split("@")[0],
                username=email.lower(),
                password_hash=hasher.hash(password) if password else "",
                is_active=is_active,
                is_super_admin=is_super_admin,
                role_id=None if is_super_admin else role.id,
                password_initialized_at=now if password else None,
                deleted_at=None,
                session_version=1,
                created_at=now,
            )
            AdminUserRepository(session).add_user(user)
            NotificationReadRepository(session).set_read_through(
                user.id, OrderRepository(session).max_id()
            )
            return {"user_id": user.id, "role_id": role.id}
