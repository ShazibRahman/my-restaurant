# My Restaurant — Class Diagrams

_Rendered with Mermaid (GitHub/GitLab/VS Code Markdown preview). Generated from the current code layout: `app/backend` (domain/data) vs `app/web` (HTTP/UI)._

## 1. Application architecture (routing → services → repositories → session → models)

```mermaid
classDiagram
    direction LR

    class Database {
        - engine: Engine
        - session_factory: sessionmaker~Session~
        + init_schema() None
        + new_session() Session
        + dispose() None
    }

    class Session {
        + begin()
        + add(obj)
        + delete(obj)
        + flush()
        + close()
    }

    namespace Repositories {
        class MenuRepository {
            - session: Session
            + list_categories()
            + list_items_by_ids(ids)
            + get_category(id)
            + get_item(id)
            + add_category(cat)
            + add_item(item)
            + delete_category(cat)
            + delete_item(item)
        }
        class TableRepository {
            - session: Session
            + add_table(table)
            + get_table(id)
            + get_by_token(token)
            + get_by_name(name)
            + token_exists(token)
            + list_tables()
        }
        class OrderRepository {
            - session: Session
            + add_order(order)
            + get_order(id)
            + list_for_table_generation(tid, gen, limit)
            + list_for_table_generations(pairs)
            + list_active()
            + list_recent_finished(limit)
            + sum_bill(tid, gen)
            + list_open(tid, gen)
        }
        class SettingsRepository {
            + get(key)
            + set(key, value)
        }
        class NotificationReadRepository {
            + get_read_through(user_id)
            + set_read_through(user_id, order_id)
            + seed_missing(read_through)
        }
        class AdminUserRepository {
            + get_by_id(id)
            + get_by_username(name)
            + count()
            + add_user(user)
        }
        class AnalyticsRepository {
            + list_served_between(start, end)
        }
    }

    namespace Services {
        class MenuService {
            + get_menu(include_hidden) MenuCategoryOutList
            + save_category(data, id) int
            + delete_category(id) strList
            + save_item(data, id, image, clear) tuple
            + delete_item(id) str
        }
        class TableService {
            + create_table(data) int
            + list_tables() TableOutList
            + get_by_token(token) TableOut?
            + get_current(tid, gen) TableOut?
            + reset_orderer(tid, expected_generation?) None
            + close_table(tid, expected_generation?) None
            + rotate_qr(tid, expected_generation?) str
        }
        class OrderService {
            + place_order(tid, gen, sid, items, request_id?) int
            + get_customer_orders(tid, gen, sid) CustomerOrdersPageOut
            + customer_update_items(...) None
            + customer_delete_order_item(...) None
            + admin_update_items(id, items) None
            + admin_delete_order_item(id, itemId) None
            + get_receipt(...) ReceiptOut
            + get_table_receipt(...) TableReceiptOut
            + set_status(id, status) None
            + get_admin_order(id) OrderOut
        }
        class SettingsService {
            + get_settings() SettingsOut
            + save_settings(data) SettingsOut
        }
        class AdminAuthService {
            + has_admins() bool
            + bootstrap_admin(name, pw, reset) AdminUserOut
            + start_session(name, pw) AdminUserOut
            + get_active_session(uid, sv) AdminUserOut
            + change_password(uid, cur, new) AdminUserOut
            + bump_session_version(uid) int
        }
        class AnalyticsService {
            + get_analytics(date, month, settings) AnalyticsOut
        }
        class AdminBoardService {
            + page(user_id) AdminBoardView
            + live(user_id) AdminLiveOut
        }
        class NotificationService {
            + ensure_initialized() None
            + feed(user_id) AdminNotificationsOut
            + mark_all_read(user_id) int
        }
        class AdminPathPolicy {
            + normalize(value) str
            + resolve(explicit, env_path) str
        }
    }

    namespace SecurityAndMedia {
        class CookieService {
            + make_cookie(fields, secret, purpose, maxAge)$ str
            + read_cookie(value, secret, purpose)$ dict
        }
        class PasswordHasher {
            + hash(plain) str
            + verify(hashed, plain) bool
            + needs_rehash(hashed) bool
            + validate_policy(plain)$ None
        }
        class LoginThrottle {
            + locked_for(key) int
            + record_failure(key) None
            + record_success(key) None
        }
        class RequestLimiter {
            + check(key, is_write) int
        }
        class ImageService {
            + validate_bytes(data)$ str
            + render_square_jpeg_variants(data, specs)$ bytesList
            + render_square_jpeg(data, size, quality)$ bytes
        }
        class ImageStore {
            - upload_dir: Path
            - s3: S3ImageService
            - storage: StorageAdapter
            + save(data) str
            + remove(filename) None
            + url(filename, thumb) str
            + origins() strList
            + expected_names(referenced)$ set
            + cleanup_orphans(referenced, grace_seconds?, as_of?) list_str
        }
        class StorageAdapter {
            <<Protocol>>
            + put(filename, data) None
            + delete(filename) None
            + list_files() list
            + url(filename, thumb) str
            + origins() strList
        }
        class LocalDiskStorage {
            + put(filename, data) None
            + delete(filename) None
            + list_files() list
            + url(filename, thumb) str
            + origins() strList
        }
        class S3ImageService {
            + put(filename, data) None
            + delete(filename) None
            + list_files() list
            + url(filename, thumb) str
            + origins() strList
        }
        class QrService {
            + svg(url)$ str
        }
        class ReceiptPdfService {
            + order_pdf(receipt, settings)$ bytes
            + table_pdf(receipt, settings)$ bytes
        }
    }

    namespace SchemasDTOs {
        class CategoryIn
        class ItemIn
        class CartOrderIn
        class ItemsUpdateIn
        class TableIn
        class StatusIn
        class SettingsIn
        class PasswordChangeIn
        class MenuCategoryOut
        class MenuItemOut
        class OrderOut
        class OrderLineOut
        class AdminLiveOut
        class AdminLiveOrderOut
        class AdminNotificationOut
        class AdminNotificationsOut
        class CustomerOrderOut
        class CustomerOrdersPageOut
        class ReceiptOut
        class TableReceiptOut
        class AnalyticsOut
        class BestSellerOut
        class ChartBarOut
        class AnalyticsDayOut
        class TableOut
        class SettingsOut
        class AdminUserOut
        class OutModel
    }

    class AppError {
        <<exception>>
    }
    class CustomerAuthError
    class AdminAuthError
    AppError <|-- NotFoundError
    AppError <|-- ForbiddenError
    AppError <|-- ConflictError
    AppError <|-- DomainValidationError

    class CustomerRoutes {
        <<router module>>
        scan_table menu place_order my_orders download_receipts update_order_items
    }
    class AdminRoutes {
        <<router module>>
        auth orders menu tables settings analytics
    }

    Database o--> Session : sessionmaker creates

    MenuService o--> MenuRepository
    MenuService o--> ImageStore : saves/removes photos
    TableService o--> TableRepository
    TableService o--> OrderRepository
    OrderService o--> OrderRepository
    OrderService o--> TableRepository
    OrderService o--> MenuRepository
    SettingsService o--> SettingsRepository
    AdminAuthService o--> AdminUserRepository
    AdminAuthService o--> PasswordHasher
    AnalyticsService o--> AnalyticsRepository
    AdminBoardService o--> OrderRepository
    AdminBoardService o--> TableService
    AdminBoardService o--> NotificationService
    NotificationService o--> OrderRepository
    NotificationService o--> SettingsRepository
    NotificationService o--> NotificationReadRepository
    AdminPathPolicy o--> SettingsRepository

    ImageStore o--> StorageAdapter
    ImageStore o--> ImageService
    StorageAdapter <|.. LocalDiskStorage
    StorageAdapter <|.. S3ImageService

    CustomerRoutes --> OrderService
    CustomerRoutes --> TableService
    CustomerRoutes --> MenuService
    CustomerRoutes --> CookieService
    CustomerRoutes --> ReceiptPdfService

    AdminRoutes --> AdminAuthService
    AdminRoutes --> MenuService
    AdminRoutes --> OrderService
    AdminRoutes --> TableService
    AdminRoutes --> SettingsService
    AdminRoutes --> AnalyticsService
    AdminRoutes --> AdminBoardService
    AdminRoutes --> NotificationService
    AdminRoutes --> CookieService
    AdminRoutes --> ImageStore
    AdminRoutes --> QrService
    AdminRoutes --> ReceiptPdfService

    AdminRoutes ..> LoginThrottle : via request.app.state
    AdminRoutes ..> RequestLimiter : via middleware
```

## 2. Domain / ORM models and relationships (`app/backend/models/`)

```mermaid
classDiagram
    direction TB

    class Base {
        <<SQLAlchemy DeclarativeBase>>
    }

    class OrderStatus {
        <<StrEnum>>
        PLACED = "placed"
        PREPARING = "preparing"
        SERVED = "served"
        CANCELLED = "cancelled"
    }

    class DiningTable {
        + int id
        + str name
        + str qr_token
        + str? orderer_session_id
        + int generation
    }

    class Category {
        + int id
        + str name
        + int sort_order
        + bool is_active
        + list~MenuItem~ items
    }

    class MenuItem {
        + int id
        + int category_id
        + str name
        + str description
        + int price_cents
        + bool is_veg
        + str? image_file
        + bool is_available
        + Category category
    }

    class Order {
        + int id
        + int table_id
        + int generation
        + str session_id
        + str? request_id
        + str? request_fingerprint
        + str status
        + int total_cents
        + int version
        + int created_at
        + int updated_at
        + DiningTable table
        + list~OrderItem~ lines
    }

    class OrderItem {
        + int id
        + int order_id
        + int? item_id
        + str name
        + int unit_price_cents
        + int qty
        + Order order
    }

    class AdminUser {
        + int id
        + str username
        + str password_hash
        + bool is_active
        + int session_version
        + int created_at
        + int? last_login_at
    }

    class Setting {
        + str key
        + str value
    }

    class NotificationRead {
        + int admin_user_id
        + int read_through
    }

    Base <|-- DiningTable
    Base <|-- Category
    Base <|-- MenuItem
    Base <|-- Order
    Base <|-- OrderItem
    Base <|-- AdminUser
    Base <|-- Setting
    Base <|-- NotificationRead

    AdminUser "1" --> "0..1" NotificationRead : read marker (FK cascade)
    Category "1" --> "*" MenuItem : items / category
    MenuItem "*" --> "1" Category : category_id FK (CASCADE)
    DiningTable "1" --> "*" Order : table_id FK
    Order "*" --> "1" DiningTable : table
    Order "1" --> "*" OrderItem : lines (cascade all, delete-orphan)
    OrderItem "*" --> "1" Order : order_id FK
    OrderItem ..> MenuItem : item_id snapshot ref (NO FK) — keeps name/unit price after menu deletions
    Order ..> OrderStatus : status values
```

### Design notes
- **Layering:** Routes → Services → Repositories → SQLAlchemy `Session` → ORM models. Repositories only query/flush (never commit); Services use `with session.begin()` for deferred reads and `with immediate_begin(session)` for writes, and return Pydantic Out DTOs — ORM objects never reach templates. The repository layer is mandatory; services do not query sessions directly.
- **Snapshot decoupling:** `OrderItem` has no FK to `MenuItem`; `name` and `unit_price_cents` are frozen at order time so menu rename/reprice/delete never rewrites placed orders or receipts.
- **Auth/session:** `AdminUser.session_version` + `{uid, sv}` cookie keeps admin sessions revocable; login/password change re-check password hash inside write transactions. `DiningTable.generation` isolates sittings; `orderer_session_id` is the random cookie `sid` of the phone allowed to order; customer cookie `{sid, tid, gen, qr}` is checked against current `qr_token` so QR rotation revokes old cookies without bumping sitting generation.
- **Money:** all amounts are integer minor units (`*_cents`), displayed as major units with the configurable currency symbol.
- **Image storage:** `ImageStore` validates/re-encodes uploads via `ImageService` and writes card + thumbnail variants through a `StorageAdapter` (`LocalDiskStorage` or `S3ImageService`); orphan cleanup reconciles referenced `MenuItem.image_file` values against both configured storage and the local upload folder.
- **Admin path:** `AdminPathPolicy` validates and persists the random or env-configured admin URL prefix; invalid legacy persisted paths regenerate a random path and refresh `admin_path.txt`, while explicit/env invalid paths still raise; `NotificationService` tracks per-staff unread orders via `NotificationRead` rows (`feed(user_id)`, `mark_all_read(user_id)`), while legacy `notifications_read_through` remains the startup baseline/fallback and new staff rows seed to current `orders.max_id()`.
- **Configuration & scheduling:** `app/backend/config/` owns shared env helpers and feature-owned startup config seams (`paths`, `secret`, `public_url`, `s3`, `admin`, `bot_blocker`, `rate_limit` (`RateLimitConfig` policies + global ceilings passed to `create_app`/`app.state`), `rate_limit_backend` (`RATE_LIMIT_BACKEND`/`RATE_LIMIT_REDIS_PREFIX`), `image_cleanup`, `timezone` (`RESTAURANT_TIMEZONE` → `app.state.restaurant_timezone`, consumed by reports/UI/PDF and scheduler cron), `redis` (`REDIS_URL`), `account_tokens`); scheduler, lock, email, logging, and security modules own their feature env. `create_app` resolves values once and stores them on `app.state`; jobs read state. `Scheduler` (`app/backend/scheduler.py`) runs `@scheduled` jobs from `app/backend/jobs.py::JOBS` and owns job-lock acquire/release; cron `_current_now` uses the configured restaurant timezone. `JobLock` is an ABC with `FileJobLock` and `RedisJobLock` adapters selected by `JobLockConfig`/`app/backend/locks/factory.py`; `RedisJobLock` keeps a per-name FIFO of acquisition tokens so a stale release from a prior expired lease never drops a newer lease; the Redis client is a lazy reference-counted singleton in `app/backend/config/redis_client.py` shared by job lock and shared rate limiting.
- **Order lifecycle:** `app/backend/models/order_status.py` owns status values, open/finished sets, editable statuses, and transitions. `table_snapshot` is pure; `TableService` read methods share one internal deferred→immediate orchestration and `AdminBoardService` uses deferred snapshots unless `should_release_if_idle` requires `current_table_out` to mutate under `immediate_begin`; `list_tables` batches grouped order loading once. `AdminBoardService.page(user_id)/live(user_id)` is the only admin-board read interface; legacy test-only `OrderService`/`NotificationService` read methods and `AdminBoardOut` were removed. `CustomerOrderOut.editable_seconds_remaining` is computed server-side only for orderer `placed` orders; order edit add route accepts `add_item_id`/`add_qty` plus legacy `item_id`/`qty`, and save/delete/add redirect back to the edit page; `get_table_receipt` excludes cancelled orders and individual `get_receipt` rejects cancelled orders with 404; `AnalyticsService` computes `AnalyticsDayOut.date_label` for accessible calendar cells. `request_id` replay uses `orders.request_fingerprint` so same-cart retries survive line edits while different carts/sessions conflict. `migrations.py` schema version 2 adds `idx_orders_status_updated(status, updated_at)`, version 3 adds nullable `orders.request_fingerprint`, and version 4 adds `notification_reads(admin_user_id PK FK admin_users CASCADE, read_through)` for per-staff unread markers.
- **Web seams:** `app/web/rendering.py` owns template rendering and takes explicit settings (error pages need no database); `app/web/pdf.py` owns PDF responses; `app/web/form_action.py` owns the shared mutation pipeline with `run_action` (parse/log core, method/path + optional `detail` context, failure tracebacks) and `execute_action` (redirect wrapper); `app/web/log_paths.py` sanitizes logged request paths so the admin path becomes `<admin>`; `app/web/edge.py` owns HTTP edge policy, security headers, asset exemptions/cache headers, bot-block logging once per ban, and error-page mapping (including request-validation `422` responses) with admin recovery derived strictly from the request path prefix (exact admin path or child; exact admin-root error links admin/login to avoid a rootless loop) and no DB/session read; daily app logs keep `uvicorn.error` tracebacks while `uvicorn.access` is disabled via `app/logging_config.py` (log dir `0700`, files `0600`, startup log `0600` size-rotated); service wrapper uses exact executable/argv process verification and `umask 077`; cookie attrs set `Secure` on HTTPS requests or HTTPS `PUBLIC_BASE_URL`, logout clears with matching attrs; CSRF origin trust compares scheme+host+port against request/public base and rejects missing both Origin+Referer; `app/web/dependencies.py` keeps auth, request wiring, URL/form helpers, `rate_limit_response`, and trusted identity rate-limit checks (`get_admin_context`, `require_customer`), including `require_permission`/`require_super_admin`.
- **Rate limiting:** `app/backend/security/rate_limit_policy.py` owns frozen `RateLimitPolicy`; `RateLimitConfig` owns defaults/`RATE_LIMIT_*` env overrides; `RateLimiter` performs atomic multi-policy fixed windows through an injected fixed-window store: memory (`MemoryFixedWindowStore`/`TimedStore`, monotonic expiry, max-entry eviction) or Redis (`RedisFixedWindowStore`, Lua script using server `TIME`, all-or-none multi-policy increment, TTL + retention margin; Redis ignores `RATE_LIMIT_MAX_ENTRIES` and relies on TTL/`maxmemory`/`noeviction`). `RequestLimiter` uses the same store; middleware keeps a generous global per-IP ceiling and exempts `/static/` + `/uploads/`; customer session/table-sitting policies apply in `customer_routes.py`; staff/Super Admin user policies apply in `get_admin_context`; `LoginThrottle`, reset/account-email cooldowns and `BotBlocker` have memory or Redis stores selected by `RATE_LIMIT_BACKEND`. Redis keys are versioned under `RATE_LIMIT_REDIS_PREFIX` and HMAC-hashed with persisted `SECRET_KEY`; Redis errors fail closed with 503 and no local fallback. Standalone Redis only (multi-key Lua not Cluster-safe).
- **Staff RBAC:** one `AdminUser` table with protected `is_super_admin` flag and one optional `role_id`; `Role` + `RolePermission` store custom roles; `app/backend/security/permissions.py` owns permission IDs, display names, modules, icons, and `permission_catalog()`; `GET /admin/roles/permissions` exposes the catalog to the Super-Admin-only Roles page (`roles.js` renders the grouped accordion). `AuthorizationService` resolves live role permissions, owns the single role-assignability predicate used by both `ensure_can_assign_role` and `assignable_roles`, owns `can_manage_user` (boolean authority for UI flags; `ensure_can_manage_user` raises specific errors), and checks actor scope; `UserManagementService.list_users(actor)` exposes `StaffUserOut.is_self`/`can_manage` while other returns keep defaults; `RoleManagementService` and `UserManagementService` own Super-Admin/role and delegated staff lifecycle; `AuditService` writes `audit_logs` inside mutations; `AccountTokenService` owns single-use hashed activation/reset tokens (stored in `admin_password_resets` with `purpose`), derives account-email purpose from password state (`purpose_for_password_state`), and rolls back pending activation (`is_active=False`) plus token on failed activation delivery; `AdminAuthService.bootstrap_admin` persists a consumed password-hash marker for one-shot `ADMIN_RESET_PASSWORD=1` per `ADMIN_PASSWORD`; `UserManagementService` owns the account-email cooldown key (`email_cooldown_key`). Minimal versioned SQLite migrations live in `app/backend/database/migrations.py`.
- **UI system:** CSS split by fixed load order: `app/web/static/tokens.css` owns tokens/base/skip link, `style.css` owns shared flash/surfaces/buttons/forms/pills/confirm dialog + shared `.brand-mark`/`.line-controls`, `admin.css` owns admin shell/layouts/widgets, `customer.css` owns guest/login/landing/error + customer menu/orders, and `responsive.css` owns every `@media` rule (responsive/coarse/forced-colors/reduced-motion/print, loaded last); `base.html` loads tokens→style→customer→responsive, `admin_base.html` loads tokens→style→admin→responsive; `base.js` focuses customer/flash error summaries; `admin_shell.js` owns the collapsible grouped sidebar/mobile drawer (inert/focus trap), user edit dialogs, print/currency preview and admin error-summary focus; `admin_notifications.js` owns notifications (focus/labels/toasts), polling with focus preservation + stale banner and `?focus=` scrolling; `admin_order_edit.js` owns order-edit reason/field validation and confirm (loaded independently of the notification guard); `roles.js` owns the permission accordion and >=1-permission inline guard/loading status; `admin_menu.js` owns menu add/edit dialogs, dirty-close confirmation, per-field inline validation errors, photo previews, and in-place menu saves; `confirm.js` owns the shared confirmation dialog (contextual title/tone, focus return, fixed-overlay fallback and submitter preservation) and `confirmAction` Promise used by menu dialogs; customer menu/cart behavior stays in `menu.js` (disabled orders button, stepper/cart live semantics, reduced motion), `orders.js` (edit countdown/lock), and `forgot.js` (visual ticker vs polite live region); admin templates use `aria-current="page"`, capability flags/visible disabled reasons, accessible chart scroll/table and calendar full-date labels from backend state.

## 3. Scheduling, locking, and configuration

```mermaid
classDiagram
    direction LR

    class Scheduler {
        - app
        - job_lock: JobLock
        - jobs: list
        + start() Scheduler
        + stop() None
    }
    class JobLock {
        <<abstract>>
        + acquire(name) bool
        + release(name) None
    }
    class FileJobLock
    class RedisJobLock
    class RedisClient {
        + get(url, ...) Redis
        + acquire(url, ...) Redis
        + release() None
        + reference_count() int
        + reset() None
    }
    class RedisFixedWindowStore {
        + consume_many(rules) int
    }
    class RedisLoginThrottleStore {
        + locked_for(key) int
        + record_failure(key) None
        + record_success(key) None
    }
    class RedisResetCooldown {
        + try_start(key) int
        + remaining(key) int
        + clear(key) None
    }
    class RedisBotBlocker {
        + blocked_for(ip) int
        + record_404(ip, path) int
    }
    class JobLockConfig {
        + backend: str
        + lock_dir: Path
        + redis_prefix: str
        + ttl_seconds: float
        + from_env(default_lock_dir) JobLockConfig
    }
    class LockFactory {
        <<module>>
        + build_job_lock(config, redis_client) JobLock
        + build_job_lock_from_env(lock_dir, redis_client) JobLock
    }
    class ScheduledJobs {
        <<module>>
        JOBS
        + scheduled(...) decorator
    }

    Scheduler o--> JobLock
    FileJobLock --|> JobLock
    RedisJobLock --|> JobLock
    RedisJobLock ..> RedisClient : uses injected client
    RedisFixedWindowStore ..> RedisClient : uses injected client
    RedisLoginThrottleStore ..> RedisClient : uses injected client
    RedisResetCooldown ..> RedisClient : uses injected client
    RedisBotBlocker ..> RedisClient : uses injected client
    LockFactory --> FileJobLock
    LockFactory --> RedisJobLock
    JobLockConfig --> RedisJobLock : configures
    ScheduledJobs --> Scheduler : registered jobs
```
