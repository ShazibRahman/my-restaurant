from .out_model import OutModel


class RoleOut(OutModel):
    id: int
    name: str
    description: str
    permissions: list[str]
    assigned_users: int
