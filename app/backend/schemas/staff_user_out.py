from .out_model import OutModel


class StaffUserOut(OutModel):
    id: int
    name: str | None
    username: str
    role_id: int | None
    role_name: str | None
    is_super_admin: bool
    is_active: bool
    deleted_at: int | None
    password_initialized_at: int | None
    last_login_at: int | None
    created_at: int
    status: str
    is_self: bool = False
    can_manage: bool = False
