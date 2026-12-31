"""Small versioned SQLite migrations for existing installations."""

import logging

from sqlalchemy import inspect, text

CURRENT_SCHEMA_VERSION = 4
logger = logging.getLogger("restaurant.migrations")


def run_migrations(connection) -> None:
    version = int(connection.execute(text("PRAGMA user_version")).scalar() or 0)
    if version >= CURRENT_SCHEMA_VERSION:
        return
    inspector = inspect(connection)
    if inspector.has_table("admin_users"):
        columns = {column["name"] for column in inspector.get_columns("admin_users")}
        additions = {
            "name": "VARCHAR(100)",
            "is_super_admin": "BOOLEAN NOT NULL DEFAULT 0",
            "role_id": "INTEGER REFERENCES roles(id) ON DELETE SET NULL",
            "password_initialized_at": "INTEGER",
            "deleted_at": "INTEGER",
        }
        for name, ddl in additions.items():
            if name not in columns:
                connection.execute(text(f"ALTER TABLE admin_users ADD COLUMN {name} {ddl}"))
        connection.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_admin_users_role_id ON admin_users (role_id)"
        ))
        connection.execute(
            text(
                "UPDATE admin_users SET password_initialized_at = created_at "
                "WHERE password_initialized_at IS NULL"
            )
        )
        has_super = connection.execute(
            text("SELECT 1 FROM admin_users WHERE is_super_admin = 1 LIMIT 1")
        ).first()
        if has_super is None:
            connection.execute(
                text(
                    "UPDATE admin_users SET is_super_admin = 1 "
                    "WHERE id = (SELECT id FROM admin_users ORDER BY id LIMIT 1)"
                )
            )
        connection.execute(
            text(
                "UPDATE admin_users SET is_active = 0 "
                "WHERE is_super_admin = 0 AND role_id IS NULL"
            )
        )
    if inspector.has_table("admin_password_resets"):
        columns = {column["name"] for column in inspector.get_columns("admin_password_resets")}
        if "purpose" not in columns:
            connection.execute(
                text(
                    "ALTER TABLE admin_password_resets ADD COLUMN purpose "
                    "VARCHAR(16) NOT NULL DEFAULT 'reset'"
                )
            )
    if version < 2 and inspector.has_table("orders"):
        connection.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_orders_status_updated ON orders (status, updated_at)"
        ))
    if version < 3 and inspector.has_table("orders"):
        columns = {column["name"] for column in inspector.get_columns("orders")}
        if "request_fingerprint" not in columns:
            connection.execute(text(
                "ALTER TABLE orders ADD COLUMN request_fingerprint VARCHAR(64)"
            ))
    if version < 4:
        connection.execute(text(
            "CREATE TABLE IF NOT EXISTS notification_reads ("
            "admin_user_id INTEGER PRIMARY KEY REFERENCES admin_users(id) ON DELETE CASCADE, "
            "read_through INTEGER NOT NULL DEFAULT 0)"
        ))
    connection.execute(text(f"PRAGMA user_version = {CURRENT_SCHEMA_VERSION}"))
    logger.info("schema_migration from=%s to=%s", version, CURRENT_SCHEMA_VERSION)
