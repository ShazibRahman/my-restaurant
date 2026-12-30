"""Central action-permission catalog for staff RBAC."""

PERMISSION_MODULES = (
    {
        "id": "orders",
        "name": "Orders",
        "icon": "orders",
        "permissions": (
            {"id": "orders:view", "name": "View Orders"},
            {"id": "orders:edit", "name": "Edit Orders"},
        ),
    },
    {
        "id": "reports",
        "name": "Reports",
        "icon": "reports",
        "permissions": (
            {"id": "reports:view", "name": "View Reports"},
        ),
    },
    {
        "id": "menu",
        "name": "Menu",
        "icon": "menu",
        "permissions": (
            {"id": "menu:view", "name": "View Menu"},
            {"id": "menu:create", "name": "Create Menu"},
            {"id": "menu:edit", "name": "Edit Menu"},
            {"id": "menu:delete", "name": "Delete Menu"},
        ),
    },
    {
        "id": "tables",
        "name": "Tables",
        "icon": "tables",
        "permissions": (
            {"id": "tables:view", "name": "View Tables"},
            {"id": "tables:create", "name": "Create Tables"},
            {"id": "tables:edit", "name": "Edit Tables"},
        ),
    },
    {
        "id": "settings",
        "name": "Settings",
        "icon": "settings",
        "permissions": (
            {"id": "settings:view", "name": "View Settings"},
            {"id": "settings:edit", "name": "Edit Settings"},
        ),
    },
    {
        "id": "users",
        "name": "Users",
        "icon": "users",
        "permissions": (
            {"id": "users:view", "name": "View Users"},
            {"id": "users:create", "name": "Create Users"},
            {"id": "users:edit", "name": "Edit Users"},
            {"id": "users:enable", "name": "Enable Users"},
            {"id": "users:disable", "name": "Disable Users"},
            {"id": "users:delete", "name": "Delete Users"},
        ),
    },
)

PERMISSION_GROUPS: dict[str, tuple[str, ...]] = {
    module["name"]: tuple(p["id"] for p in module["permissions"])
    for module in PERMISSION_MODULES
}
ALL_PERMISSIONS = frozenset(
    p["id"] for module in PERMISSION_MODULES for p in module["permissions"]
)


def permission_catalog() -> list[dict]:
    return [
        {
            "id": module["id"],
            "name": module["name"],
            "icon": module["icon"],
            "permissions": [
                {"id": p["id"], "name": p["name"]}
                for p in module["permissions"]
            ],
        }
        for module in PERMISSION_MODULES
    ]


def is_valid_permission(value: str) -> bool:
    return isinstance(value, str) and value in ALL_PERMISSIONS


def with_view_permissions(permissions) -> list[str]:
    result = set(permissions)
    for permission in permissions:
        module = permission.split(":", 1)[0]
        view = f"{module}:view"
        if view in ALL_PERMISSIONS:
            result.add(view)
    return sorted(result)
