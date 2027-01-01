import io
import os
import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path

from PIL import Image

from app.backend import models
from app.backend.database import Database, immediate_begin
from app.backend.exceptions import ConflictError, DomainValidationError, ForbiddenError, NotFoundError
from app.backend.media import ImageStore
from datetime import date, datetime, time as dtime, timedelta

from app.backend.repositories import (
    AdminUserRepository,
    NotificationReadRepository,
    SettingsRepository,
)
from app.backend.schemas import CategoryIn, ItemIn, SettingsIn, SettingsOut, TableIn
from app.backend.services import (
    AdminAuthService,
    AdminBoardService,
    AnalyticsService,
    MenuService,
    NotificationService,
    OrderService,
    SettingsService,
    TableService,
)


class ServiceTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        self.database = Database(self.db_path)
        self.database.init_schema()
        self.factory = self.database.session_factory
        self.session = self.factory()
        self.upload_dir = Path(self.tmp.name) / "uploads"
        self.images = ImageStore(self.upload_dir)
        self.menu_svc = MenuService(self.session, self.images)
        self.table_svc = TableService(self.session)
        self.order_svc = OrderService(self.session)

    def add_admin(self, username="admin@example.com"):
        now = int(time.time())
        user = models.AdminUser(
            username=username, password_hash="x", is_active=True,
            created_at=now, session_version=1,
        )
        with immediate_begin(self.session):
            AdminUserRepository(self.session).add_user(user)
            user_id = user.id
        return user_id

    @staticmethod
    def png_bytes():
        buf = io.BytesIO()
        Image.new("RGB", (120, 80), (180, 90, 40)).save(buf, format="PNG")
        return buf.getvalue()

    def tearDown(self):
        self.session.close()
        self.database.dispose()
        self.tmp.cleanup()

    def make_item(self, name="Idli", price="50.00", category_id=None, **kw):
        cat_id = category_id or self.menu_svc.get_menu(include_hidden=True)[0].id
        image_data = kw.pop("image_data", None)
        defaults = dict(category_id=cat_id, name=name, description="desc", price=price,
                        is_veg=True, is_available=True)
        defaults.update(kw)
        return self.menu_svc.save_item(ItemIn(**defaults), image_data=image_data)


class AdminLiveTests(ServiceTestBase):
    def setUp(self):
        super().setUp()
        self.t_id = self.table_svc.create_table(TableIn(name="Table 1"))
        cats = {c.name: c.id for c in self.menu_svc.get_menu(include_hidden=True)}
        self.coke = self.make_item("Coke", "40.00", cats["Beverage"])
        self.admin_id = self.add_admin("live-admin@example.com")
        self.notifications = NotificationService(self.session)
        self.notifications.ensure_initialized()

    def snapshot(self):
        return AdminBoardService(self.session).live(self.admin_id)

    def test_admin_board_service_page_and_live_share_snapshot(self):
        service = AdminBoardService(self.session)
        page = service.page(self.admin_id)
        live = service.live(self.admin_id)
        self.assertEqual(page.live.model_dump(), live.model_dump())
        self.assertEqual(page.tables, TableService(self.session).list_tables())

    def test_revision_tracks_active_orders_and_table_state(self):
        first = self.snapshot()
        self.assertEqual(first.orders, [])
        self.assertEqual(self.snapshot().revision, first.revision)

        order_id = self.order_svc.place_order(self.t_id, 1, "a" * 32, {self.coke: 1})
        placed = self.snapshot()
        self.assertNotEqual(placed.revision, first.revision)
        self.assertEqual(
            [(o.id, o.table_name, o.total_cents, o.status) for o in placed.orders],
            [(order_id, "Table 1", 4000, "placed")],
        )
        self.assertEqual(self.snapshot().revision, placed.revision)

        self.order_svc.set_status(order_id, "preparing")
        preparing = self.snapshot()
        self.assertNotEqual(preparing.revision, placed.revision)
        self.assertEqual(preparing.orders[0].status, "preparing")

        self.table_svc.reset_orderer(self.t_id)
        self.assertNotEqual(self.snapshot().revision, preparing.revision)

        self.order_svc.set_status(order_id, "served")
        served = self.snapshot()
        self.assertEqual(served.orders, [])
        self.assertEqual(served.notifications[0].id, order_id)
        self.assertEqual(served.unread_count, 1)


class AdminBoardSeamTests(ServiceTestBase):
    def test_legacy_admin_board_shadow_interface_removed(self):
        from app.backend import schemas
        self.assertFalse(hasattr(OrderService, "get_admin_board"))
        self.assertFalse(hasattr(OrderService, "get_active_orders"))
        self.assertFalse(hasattr(NotificationService, "get_feed"))
        self.assertFalse(hasattr(schemas, "AdminBoardOut"))


class NotificationServiceTests(ServiceTestBase):
    def setUp(self):
        super().setUp()
        self.t_id = self.table_svc.create_table(TableIn(name="Table 1"))
        cats = {c.name: c.id for c in self.menu_svc.get_menu(include_hidden=True)}
        self.coke = self.make_item("Coke", "40.00", cats["Beverage"])
        self.admin_a = self.add_admin("a@example.com")
        self.admin_b = self.add_admin("b@example.com")
        self.notifications = NotificationService(self.session)

    def test_existing_orders_are_marked_read_once_and_new_orders_unread(self):
        first_id = self.order_svc.place_order(self.t_id, 1, "a" * 32, {self.coke: 1})
        self.notifications.ensure_initialized()
        feed = AdminBoardService(self.session).live(self.admin_a)
        self.assertEqual((feed.unread_count, len(feed.notifications)), (0, 1))
        self.assertEqual(feed.notifications[0].id, first_id)

        second_id = self.order_svc.place_order(self.t_id, 1, "a" * 32, {self.coke: 1})
        feed = AdminBoardService(self.session).live(self.admin_a)
        self.assertEqual((feed.unread_count, len(feed.notifications)), (1, 2))
        self.assertEqual(feed.notifications[0].id, second_id)

        self.assertEqual(self.notifications.mark_all_read(self.admin_a), second_id)
        self.assertEqual(AdminBoardService(self.session).live(self.admin_a).unread_count, 0)
        self.assertEqual(AdminBoardService(self.session).live(self.admin_b).unread_count, 1)
        self.notifications.ensure_initialized()
        self.assertEqual(AdminBoardService(self.session).live(self.admin_a).unread_count, 0)
        self.order_svc.place_order(self.t_id, 1, "a" * 32, {self.coke: 1})
        self.assertEqual(AdminBoardService(self.session).live(self.admin_a).unread_count, 1)

    def test_ensure_initialized_seeds_missing_rows_and_preserves_user_markers(self):
        self.order_svc.place_order(self.t_id, 1, "a" * 32, {self.coke: 1})
        self.notifications.ensure_initialized()
        with self.session.begin():
            self.assertEqual(
                NotificationReadRepository(self.session).get_read_through(self.admin_a), 1
            )
            self.assertEqual(
                NotificationReadRepository(self.session).get_read_through(self.admin_b), 1
            )
        self.order_svc.place_order(self.t_id, 1, "a" * 32, {self.coke: 1})
        self.assertEqual(self.notifications.mark_all_read(self.admin_a), 2)
        self.notifications.ensure_initialized()
        self.admin_c = self.add_admin("c@example.com")
        self.notifications.ensure_initialized()
        with self.session.begin():
            reads = NotificationReadRepository(self.session)
            self.assertEqual(reads.get_read_through(self.admin_a), 2)
            self.assertEqual(reads.get_read_through(self.admin_b), 1)
            self.assertEqual(reads.get_read_through(self.admin_c), 1)

    def test_per_user_mark_all_read_isolates_staff(self):
        self.notifications.ensure_initialized()
        order_id = self.order_svc.place_order(self.t_id, 1, "a" * 32, {self.coke: 1})
        self.assertEqual(AdminBoardService(self.session).live(self.admin_a).unread_count, 1)
        self.assertEqual(AdminBoardService(self.session).live(self.admin_b).unread_count, 1)
        self.assertEqual(self.notifications.mark_all_read(self.admin_a), order_id)
        self.assertEqual(AdminBoardService(self.session).live(self.admin_a).unread_count, 0)
        self.assertEqual(AdminBoardService(self.session).live(self.admin_b).unread_count, 1)
        self.assertEqual(self.notifications.mark_all_read(self.admin_b), order_id)
        self.assertEqual(AdminBoardService(self.session).live(self.admin_a).unread_count, 0)
        self.assertEqual(AdminBoardService(self.session).live(self.admin_b).unread_count, 0)

    def test_mark_all_read_with_missing_row_uses_legacy_baseline(self):
        raw_id = self.add_admin("raw@example.com")
        with immediate_begin(self.session):
            SettingsRepository(self.session).set(NotificationService.READ_THROUGH_KEY, "99")
        self.assertEqual(self.notifications.mark_all_read(raw_id), 99)
        with self.session.begin():
            self.assertEqual(
                NotificationReadRepository(self.session).get_read_through(raw_id), 99
            )

    def test_missing_row_feed_falls_back_to_legacy_baseline(self):
        self.order_svc.place_order(self.t_id, 1, "a" * 32, {self.coke: 1})
        self.notifications.ensure_initialized()
        raw_id = self.add_admin("raw2@example.com")
        self.order_svc.place_order(self.t_id, 1, "a" * 32, {self.coke: 1})
        self.assertEqual(AdminBoardService(self.session).live(raw_id).unread_count, 1)
        self.assertEqual(AdminBoardService(self.session).live(self.admin_a).unread_count, 1)

    def test_recent_notification_history_is_capped(self):
        for _ in range(NotificationService.PAGE_SIZE + 5):
            self.order_svc.place_order(self.t_id, 1, "a" * 32, {self.coke: 1})
        self.notifications.ensure_initialized()
        feed = AdminBoardService(self.session).live(self.admin_a)
        self.assertEqual(len(feed.notifications), NotificationService.PAGE_SIZE)
        self.assertEqual(feed.unread_count, 0)


class AnalyticsServiceTests(ServiceTestBase):
    def setUp(self):
        super().setUp()
        self.t_id = self.table_svc.create_table(TableIn(name="Table 1"))
        cats = {c.name: c.id for c in self.menu_svc.get_menu(include_hidden=True)}
        self.biryani = self.make_item("Biryani", "250.00", cats["Main Dish"], is_veg=False)
        self.naan = self.make_item("Butter Naan", "50.00", cats["Side"])
        self.coke = self.make_item("Coke", "40.00", cats["Beverage"])

    def _served(self, items, at: datetime, sid="a" * 32):
        oid = self.order_svc.place_order(self.t_id, 1, sid, items)
        self.order_svc.set_status(oid, "served")
        with self.session.begin():
            self.order_svc.orders.get_order(oid).updated_at = int(at.timestamp())
            self.session.flush()
        return oid

    def test_day_earnings_calendar_charts_and_best_sellers(self):
        today = date.today()
        noon = datetime.combine(today, dtime(12, 0))
        evening = datetime.combine(today, dtime(19, 0))
        yesterday = datetime.combine(today - timedelta(days=1), dtime(15, 0))
        settings = SettingsOut(currency_code="INR", currency_symbol="₹")

        self._served({self.biryani: 2, self.coke: 1}, noon)        # 54000
        self._served({self.coke: 3}, evening)                     # 12000
        cancelled = self.order_svc.place_order(self.t_id, 1, "a" * 32, {self.naan: 1})
        self.order_svc.set_status(cancelled, "cancelled")
        with self.session.begin():
            self.order_svc.orders.get_order(cancelled).updated_at = int(noon.timestamp())
            self.session.flush()
        open_id = self.order_svc.place_order(self.t_id, 1, "a" * 32, {self.naan: 2})  # open 10000
        self.assertIsNotNone(open_id)
        self._served({self.naan: 2}, yesterday)                   # 10000 yesterday

        an = AnalyticsService(self.session).get_analytics(today.isoformat(), today.strftime("%Y-%m"), settings)
        self.assertEqual(an.selected_date, today.isoformat())
        self.assertEqual(an.day_earnings_cents, 66000)
        self.assertEqual(an.day_orders_count, 2)
        self.assertEqual(an.day_avg_cents, 33000)
        self.assertEqual(an.open_orders_count, 1)
        self.assertEqual(an.open_orders_cents, 10000)
        expected_month = 66000 + (10000 if yesterday.month == today.month else 0)
        self.assertEqual(an.month_earnings_cents, expected_month)

        self.assertEqual(an.best_seller_day.name, "Coke")
        self.assertEqual([b.name for b in an.best_sellers_day], ["Coke", "Biryani"])
        self.assertEqual([(b.qty, b.revenue_cents) for b in an.best_sellers_day], [(4, 16000), (2, 50000)])
        self.assertAlmostEqual(an.best_sellers_day[1].share_pct, round(50000 * 100 / 66000, 1))
        self.assertTrue(an.best_sellers_month)

        self.assertEqual(len(an.daily_bars), 14)
        self.assertIn("660.00", an.daily_bars[-1].value_label)
        self.assertEqual(an.daily_max_label, "₹660.00")
        self.assertEqual(len(an.hourly_bars), 24)
        self.assertIn("540.00", an.hourly_bars[12].value_label)
        self.assertIn("120.00", an.hourly_bars[19].value_label)
        self.assertTrue(an.hourly_bars[0].muted)
        self.assertTrue(an.hourly_bars[3].show_label)
        self.assertFalse(an.hourly_bars[4].show_label)
        self.assertEqual((an.chart_width, an.chart_height, an.plot_left), (580, 190, 46))
        self.assertEqual((an.axis_y, an.right_x, an.grid_ys[-1]), (160.0, 566, 14.0))
        self.assertEqual(an.daily_bars[-1].label_x, round(an.daily_bars[-1].x + an.daily_bars[-1].width / 2, 1))

        cells = [c for week in an.calendar_weeks for c in week if c is not None]
        self.assertTrue(all(len(week) == 7 for week in an.calendar_weeks))
        today_cell = next(c for c in cells if c.date_iso == today.isoformat())
        self.assertEqual(today_cell.earnings_cents, 66000)
        self.assertEqual(today_cell.orders_count, 2)
        self.assertEqual(today_cell.date_label, today.strftime("%A, %d %B %Y"))
        self.assertTrue(today_cell.is_selected)
        self.assertTrue(today_cell.is_today)
        self.assertEqual(an.month_label, today.strftime("%B %Y"))

        # previous-month navigation and invalid params fallback without crashing
        prev = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        an_prev = AnalyticsService(self.session).get_analytics(None, prev, settings)
        self.assertEqual(an_prev.month, prev)
        self.assertTrue(an_prev.selected_date.startswith(prev))
        bad = AnalyticsService(self.session).get_analytics("not-a-date", "bad", settings)
        self.assertEqual(bad.selected_date, today.isoformat())

    def test_best_sellers_group_by_item_id_and_keep_latest_name(self):
        today = date.today()
        noon = datetime.combine(today, dtime(12, 0))
        settings = SettingsOut(currency_code="INR", currency_symbol="₹")
        cats = {c.name: c.id for c in self.menu_svc.get_menu(include_hidden=True)}
        same_name = self.make_item("Coke", "40.00", cats["Beverage"])

        self._served({self.coke: 1}, noon)
        self.menu_svc.save_item(ItemIn(
            category_id=cats["Beverage"], name="Cola", description="desc", price="40.00",
            is_veg=True, is_available=True,
        ), item_id=self.coke)
        self._served({self.coke: 2}, noon)

        self._served({same_name: 1}, noon)
        self.menu_svc.save_item(ItemIn(
            category_id=cats["Beverage"], name="Coke", description="desc", price="50.00",
            is_veg=True, is_available=True,
        ), item_id=same_name)
        self._served({same_name: 1}, noon)

        an = AnalyticsService(self.session).get_analytics(today.isoformat(), today.strftime("%Y-%m"), settings)
        by_name = {b.name: b for b in an.best_sellers_day}
        self.assertEqual(by_name["Cola"].qty, 3)
        self.assertEqual(by_name["Coke"].qty, 2)
        self.assertEqual(len(an.best_sellers_day), 2)

    def test_extreme_dates_fall_back_to_today(self):
        today = date.today()
        settings = SettingsOut(currency_code="INR", currency_symbol="₹")
        for day, month in (("9999-12-25", None), ("0001-01-01", None), ("0001-01-20", None),
                           ("0001-01-20", "0001-01"), ("not-a-date", "9999-12")):
            with self.subTest(day=day, month=month):
                an = AnalyticsService(self.session).get_analytics(day, month, settings)
                self.assertEqual(an.selected_date, today.isoformat())
                self.assertEqual(an.month, today.strftime("%Y-%m"))


class AdminAuthServiceTests(ServiceTestBase):
    def test_bootstrap_admin_hashes_password_and_is_idempotent(self):
        svc = AdminAuthService(self.session)
        created = svc.bootstrap_admin("Admin", "s3cretpass")
        self.assertEqual(created.username, "admin")
        self.assertEqual(created.session_version, 1)
        with self.factory() as s:
            from app.backend import models
            user = s.query(models.AdminUser).one()
            self.assertTrue(user.password_hash.startswith("$argon2id$"))
            self.assertNotIn("s3cretpass", user.password_hash)
            original_hash = user.password_hash
        # second bootstrap does nothing without reset
        self.assertIsNone(svc.bootstrap_admin("admin", "otherpass123"))
        with self.factory() as s:
            from app.backend import models
            self.assertEqual(s.query(models.AdminUser).one().password_hash, original_hash)
        # reset updates hash + bumps session_version
        reset = svc.bootstrap_admin("admin", "brandnewpass", reset=True)
        self.assertEqual(reset.session_version, 2)
        login = svc.start_session("admin", "brandnewpass")
        self.assertEqual(login.session_version, 3)
        self.assertIsNone(svc.start_session("admin", "s3cretpass"))

    def test_email_login_and_sync_legacy_admin(self):
        svc = AdminAuthService(self.session)
        created = svc.bootstrap_admin("Owner@Example.com", "s3cretpass")
        self.assertEqual(created.username, "owner@example.com")
        self.assertIsNotNone(svc.start_session("owner@example.com", "s3cretpass"))
        self.assertIsNone(svc.sync_admin_email("not-an-email"))
        self.assertEqual(svc.sync_admin_email("owner@example.com"), None)

    def test_reset_keeps_custom_username_without_explicit_username(self):
        svc = AdminAuthService(self.session)
        created = svc.bootstrap_admin("owner", "oldpass123")
        reset = svc.bootstrap_admin(None, "newpass123", reset=True)
        self.assertEqual((reset.id, reset.username), (created.id, "owner"))
        self.assertIsNone(svc.start_session("owner", "oldpass123"))
        self.assertIsNotNone(svc.start_session("owner", "newpass123"))
        with self.factory() as s:
            self.assertEqual(s.query(models.AdminUser).count(), 1)

    def test_sync_admin_email_renames_single_legacy_admin(self):
        svc = AdminAuthService(self.session)
        created = svc.bootstrap_admin("legacy", "s3cretpass")
        self.assertIsNone(svc.sync_admin_email("not-an-email"))
        synced = svc.sync_admin_email("Owner@Example.com")
        self.assertEqual((synced.id, synced.username, synced.session_version),
                         (created.id, "owner@example.com", created.session_version))
        self.assertIsNone(svc.start_session("legacy", "s3cretpass"))
        self.assertIsNotNone(svc.start_session("owner@example.com", "s3cretpass"))

    def test_reset_updates_username_when_explicit(self):
        svc = AdminAuthService(self.session)
        created = svc.bootstrap_admin("owner", "oldpass123")
        reset = svc.bootstrap_admin("manager", "newpass123", reset=True)
        self.assertEqual((reset.id, reset.username), (created.id, "manager"))
        self.assertIsNone(svc.start_session("owner", "newpass123"))
        self.assertIsNotNone(svc.start_session("manager", "newpass123"))
        with self.factory() as s:
            self.assertEqual(s.query(models.AdminUser).count(), 1)

    def test_password_change_between_verify_and_session_or_change_blocks_stale_password(self):
        from unittest import mock

        svc = AdminAuthService(self.session)
        user = svc.bootstrap_admin("admin", "s3cretpass")
        real_verify = svc._hasher.verify

        def verify_then_reset(_hasher, hashed, plain):
            verified = real_verify(hashed, plain)
            if verified:
                other = self.factory()
                try:
                    AdminAuthService(other).bootstrap_admin("admin", "newpassword1", reset=True)
                finally:
                    other.close()
            return verified

        with mock.patch.object(type(svc._hasher), "verify", autospec=True, side_effect=verify_then_reset):
            self.assertIsNone(svc.start_session("admin", "s3cretpass"))

        svc = AdminAuthService(self.session)
        svc.bootstrap_admin("admin", "s3cretpass", reset=True)
        real_hasher_verify = svc._hasher.verify

        changed_once = False

        def verify_then_change(_hasher, hashed, plain):
            nonlocal changed_once
            result = real_hasher_verify(hashed, plain)
            if result and not changed_once:
                changed_once = True
                other = self.factory()
                try:
                    AdminAuthService(other).change_password(user.id, "s3cretpass", "changedpass1")
                finally:
                    other.close()
            return result

        with mock.patch.object(type(svc._hasher), "verify", autospec=True, side_effect=verify_then_change):
            with self.assertRaises(DomainValidationError):
                svc.change_password(user.id, "s3cretpass", "anotherpass1")

    def test_start_session_rotates_version_and_invalidates_prior_login(self):
        svc = AdminAuthService(self.session)
        user = svc.bootstrap_admin("admin", "s3cretpass")
        first = svc.start_session("admin", "s3cretpass")
        self.assertEqual(first.session_version, user.session_version + 1)
        self.assertIsNotNone(svc.get_active_session(first.id, first.session_version))
        self.assertIsNone(svc.start_session("admin", "wrong"))
        self.assertIsNotNone(svc.get_active_session(first.id, first.session_version))
        second = svc.start_session("admin", "s3cretpass")
        self.assertEqual(second.session_version, first.session_version + 1)
        self.assertIsNone(svc.get_active_session(first.id, first.session_version))
        self.assertIsNotNone(svc.get_active_session(second.id, second.session_version))

    def test_start_session_change_password_and_session_versions(self):
        svc = AdminAuthService(self.session)
        user = svc.bootstrap_admin("admin", "s3cretpass")
        authed = svc.start_session(" ADMIN ", "s3cretpass")
        self.assertIsNotNone(authed)
        self.assertEqual(authed.id, user.id)
        self.assertEqual(authed.session_version, user.session_version + 1)
        self.assertIsNotNone(authed.last_login_at)
        self.assertIsNone(svc.start_session("admin", "wrong"))
        self.assertIsNone(svc.start_session("nobody", "s3cretpass"))
        self.assertIsNone(svc.start_session("", "s3cretpass"))
        self.assertIsNone(svc.get_active_session(user.id, 999))
        self.assertIsNone(svc.get_active_session(10**30, 1))
        self.assertIsNone(svc.get_active_session(user.id, user.session_version))
        self.assertEqual(svc.get_active_session(user.id, authed.session_version).id, user.id)

        with self.assertRaises(DomainValidationError) as ctx:
            svc.change_password(user.id, "wrong-current", "newpassword1")
        self.assertIn("Current password is incorrect", str(ctx.exception))
        with self.assertRaises(DomainValidationError):
            svc.change_password(user.id, "s3cretpass", "short")
        with self.assertRaises(NotFoundError):
            svc.change_password(99999, "s3cretpass", "newpassword1")
        changed = svc.change_password(user.id, "s3cretpass", "newpassword1")
        self.assertEqual(changed.session_version, authed.session_version + 1)
        self.assertIsNone(svc.start_session("admin", "s3cretpass"))
        self.assertIsNotNone(svc.get_active_session(user.id, changed.session_version))
        self.assertIsNone(svc.get_active_session(user.id, authed.session_version))
        new_login = svc.start_session("admin", "newpassword1")
        self.assertIsNotNone(new_login)
        self.assertEqual(new_login.session_version, changed.session_version + 1)
        self.assertIsNone(svc.get_active_session(user.id, changed.session_version))
        self.assertEqual(svc.get_active_session(user.id, new_login.session_version).id, user.id)

        bumped = svc.bump_session_version(user.id)
        self.assertEqual(bumped, new_login.session_version + 1)
        self.assertIsNone(svc.get_active_session(user.id, new_login.session_version))
        self.assertIsNotNone(svc.get_active_session(user.id, bumped))
        with self.assertRaises(NotFoundError):
            svc.bump_session_version(99999)
        self.assertTrue(svc.has_admins())
        for bad in ("", "bad username", "x" * 65):
            with self.assertRaises(DomainValidationError):
                AdminAuthService(self.session).bootstrap_admin(bad, "s3cretpass", reset=True)


class AnalyticsTimezoneTests(ServiceTestBase):
    def test_analytics_day_and_hour_use_restaurant_timezone(self):
        from zoneinfo import ZoneInfo

        t_id = self.table_svc.create_table(TableIn(name="Timezone Table"))
        item_id = self.make_item("Tz Dish", "100.00")
        oid = self.order_svc.place_order(t_id, 1, "a" * 32, {item_id: 1})
        self.order_svc.set_status(oid, "served")
        # 19:00 UTC == 00:30 next day in Asia/Kolkata
        utc_ts = int(datetime(2026, 12, 20, 19, 0, tzinfo=ZoneInfo("UTC")).timestamp())
        with self.session.begin():
            self.order_svc.orders.get_order(oid).updated_at = utc_ts
            self.session.flush()

        settings = SettingsOut(currency_code="INR", currency_symbol="₹")
        ist = AnalyticsService(self.session, timezone=ZoneInfo("Asia/Kolkata")).get_analytics(
            "2026-12-21", "2026-12", settings,
        )
        self.assertEqual(ist.day_orders_count, 1)
        self.assertEqual(ist.hourly_bars[0].value_label.split(" · ")[1], "₹100.00")

        utc = AnalyticsService(self.session, timezone=ZoneInfo("UTC")).get_analytics(
            "2026-12-20", "2026-12", settings,
        )
        self.assertEqual(utc.day_orders_count, 1)
        self.assertEqual(utc.hourly_bars[19].value_label.split(" · ")[1], "₹100.00")


class SettingsServiceTests(ServiceTestBase):
    def test_defaults_inr_and_admin_update_persists(self):
        svc = SettingsService(self.session)
        s = svc.get_settings()
        self.assertEqual((s.currency_code, s.currency_symbol), ("INR", "₹"))
        svc.save_settings(SettingsIn(currency_code="usd", currency_symbol="$"))
        saved = svc.get_settings()
        self.assertEqual((saved.currency_code, saved.currency_symbol), ("USD", "$"))
        fresh = self.factory()
        try:
            self.assertEqual(SettingsService(fresh).get_settings().currency_symbol, "$")
        finally:
            fresh.close()
        with self.assertRaises(DomainValidationError):
            svc.save_settings("not-a-settings-dto")


class MenuServiceTests(ServiceTestBase):
    def test_seed_l1_categories_and_dto_shape(self):
        db = Database(self.db_path + ".seed")
        try:
            db.init_schema()
            with db.new_session() as s:
                cats = MenuService(s).get_menu(include_hidden=True)
                self.assertEqual([c.name for c in cats], ["Main Dish", "Side", "Beverage"])
                self.assertTrue(all(c.is_active for c in cats))
                self.assertTrue(all("is_beverage" not in c.model_dump() for c in cats))
            self.assertNotIn("is_beverage", models.Category.__table__.columns)
            self.assertNotIn("is_beverage", models.OrderItem.__table__.columns)
        finally:
            db.dispose()

    def test_concurrent_fresh_init_seeds_once(self):
        path = self.db_path + ".race"
        barrier = threading.Barrier(2)
        errors = []
        def initialize():
            try:
                db = Database(path)
                try:
                    barrier.wait(timeout=5)
                    db.init_schema()
                finally:
                    db.dispose()
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=initialize) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        check = Database(path)
        try:
            with check.new_session() as s:
                self.assertEqual(len(MenuService(s).get_menu(include_hidden=True)), 3)
        finally:
            check.dispose()

    def test_seed_empty_categories_stay_empty_after_reopen(self):
        db = Database(self.db_path + ".empty")
        try:
            db.init_schema()
            with db.new_session() as s:
                menus = MenuService(s)
                for cat in menus.get_menu(include_hidden=True):
                    menus.delete_category(cat.id)
                self.assertEqual(menus.get_menu(include_hidden=True), [])
        finally:
            db.dispose()
        reopened = Database(self.db_path + ".empty")
        try:
            reopened.init_schema()
            with reopened.new_session() as s:
                self.assertEqual(MenuService(s).get_menu(include_hidden=True), [])
        finally:
            reopened.dispose()

    def test_category_and_item_crud_and_visibility(self):
        cats = self.menu_svc.get_menu(include_hidden=True)
        main_id, side_id = cats[0].id, cats[1].id
        vis_id = self.make_item("Idli", "60.00", category_id=main_id)
        self.make_item("Fish Fry", "180.00", category_id=main_id, is_veg=False, is_available=False)
        self.assertEqual([i.name for c in self.menu_svc.get_menu() for i in c.items], ["Idli"])
        self.assertEqual(self.menu_svc.get_menu()[0].name, "Main Dish")

        new_id = self.menu_svc.save_item(
            ItemIn(category_id=main_id, name=" Idli ", price="65.00", is_veg=True, is_available=True),
            item_id=vis_id, image_data=self.png_bytes())
        self.assertEqual(new_id, vis_id)
        item = next(i for c in self.menu_svc.get_menu(include_hidden=True) for i in c.items if i.id == vis_id)
        first_image = item.image_file
        self.assertRegex(first_image or "", r"^[0-9a-f]{32}\.jpg$")
        self.menu_svc.save_item(
            ItemIn(category_id=main_id, name="Idli", price="65.00", is_veg=True, is_available=True),
            item_id=vis_id, clear_image=True)
        item = next(i for c in self.menu_svc.get_menu(include_hidden=True) for i in c.items if i.id == vis_id)
        self.assertIsNone(item.image_file)
        self.assertFalse((self.upload_dir / first_image).exists())
        self.assertFalse((self.upload_dir / (first_image[:-4] + "-thumb.jpg")).exists())

        self.assertIsNone(self.menu_svc.delete_category(side_id))
        with self.assertRaises(NotFoundError):
            self.menu_svc.delete_category(side_id)
        with self.assertRaises(NotFoundError):
            self.menu_svc.save_item(ItemIn(category_id=main_id, name="X", price="1"), item_id=99999)
        with self.assertRaises(DomainValidationError):
            self.menu_svc.save_item(ItemIn(category_id=99999, name="X", price="1"))
        with self.assertRaises(ValueError):
            self.menu_svc.save_item(ItemIn(category_id=main_id, name="X", price="1"), image_data=b"not image")

    def test_admin_adds_l1_category_and_moves_item_between_categories(self):
        dessert_id = self.menu_svc.save_category(CategoryIn(name="Dessert", sort_order=3))
        self.assertIn("Dessert", [c.name for c in self.menu_svc.get_menu(include_hidden=True)])
        cats = {c.name: c.id for c in self.menu_svc.get_menu(include_hidden=True)}
        side_item = self.make_item("Papad", "30.00", cats["Side"])
        self.menu_svc.save_item(
            ItemIn(category_id=cats["Beverage"], name="Papad", price="30.00", is_veg=True, is_available=True),
            item_id=side_item)
        after = {c.name: [i.id for i in c.items] for c in self.menu_svc.get_menu(include_hidden=True)}
        self.assertIn(side_item, after["Beverage"])
        self.assertNotIn(side_item, after["Side"])
        self.menu_svc.save_item(
            ItemIn(category_id=dessert_id, name="Papad", price="30.00", is_veg=True, is_available=True),
            item_id=side_item)
        after2 = {c.name: [i.id for i in c.items] for c in self.menu_svc.get_menu(include_hidden=True)}
        self.assertIn(side_item, after2["Dessert"])
        self.assertNotIn(side_item, after2["Beverage"])

    def test_table_and_board_reads_do_not_open_immediate_transactions_unless_releasing(self):
        from unittest import mock

        from app.backend.services import AdminBoardService
        from app.backend.services import table_service as table_module
        from app.backend.services import admin_board as board_module
        from app.backend.services import notification_service as notification_module
        from app.backend.database import immediate_begin as real_immediate

        self.table_svc.create_table(TableIn(name="Read Lock Table"))
        self.table_svc.list_tables()[0]
        calls = []

        def record_immediate(session):
            calls.append(session)
            return real_immediate(session)

        with mock.patch.object(table_module, "immediate_begin", side_effect=record_immediate), \
                mock.patch.object(board_module, "immediate_begin", side_effect=record_immediate, create=True), \
                mock.patch.object(notification_module, "immediate_begin", side_effect=record_immediate, create=True):
            tables = self.table_svc.list_tables()
            t = tables[0]
            self.table_svc.get_by_token(t.qr_token)
            self.table_svc.get_current(t.id, t.generation)
            board = AdminBoardService(self.session)
            board.page(1)
            board.live(1)
        self.assertEqual(calls, [])

    def test_tables_tokens_orderer_and_sittings(self):
        t1 = self.table_svc.create_table(TableIn(name="Table 1"))
        t2 = self.table_svc.create_table(TableIn(name="Table 2"))
        with self.assertRaises(DomainValidationError):
            self.table_svc.create_table(TableIn(name="Table 1"))
        tables = self.table_svc.list_tables()
        self.assertEqual(len(tables), 2)
        self.assertNotEqual(tables[0].qr_token, tables[1].qr_token)
        tok1 = tables[0].qr_token
        self.assertEqual(self.table_svc.get_by_token(tok1).generation, 1)
        self.assertFalse(tables[0].orderer_locked)

        self.order_svc.place_order(t1, 1, "owner-sid", {self.make_item(): 1})
        self.assertTrue(self.table_svc.get_current(t1, 1).orderer_locked)
        self.table_svc.reset_orderer(t1)
        self.assertFalse(self.table_svc.get_current(t1, 1).orderer_locked)
        self.assertEqual(self.table_svc.get_current(t1, 1).generation, 1)

        with self.assertRaises(ConflictError):
            self.table_svc.close_table(t1)
        self.table_svc.close_table(t2)
        self.assertIsNone(self.table_svc.get_current(t2, 1))
        cur2 = self.table_svc.get_by_token(tables[1].qr_token)
        self.assertEqual(cur2.generation, 2)
        self.assertIsNone(cur2.orderer_session_id)

        new_tok = self.table_svc.rotate_qr(t1)
        self.assertIsNone(self.table_svc.get_by_token(tok1))
        self.assertEqual(self.table_svc.get_by_token(new_tok).id, t1)
        self.assertIsNone(self.table_svc.get_by_token("bad-token"))
        self.assertIsNone(self.table_svc.get_by_token(None))
        self.assertIsNone(self.table_svc.get_current(t1, 10**30))
        self.assertIsNone(self.table_svc.get_current(True, 1))

    def test_delete_category_cascades_items_and_removes_images(self):
        side_id = self.menu_svc.get_menu(include_hidden=True)[1].id
        item_id = self.make_item("With Pic", category_id=side_id, image_data=self.png_bytes())
        self.make_item("No Pic", category_id=side_id)
        item = next(i for c in self.menu_svc.get_menu(include_hidden=True) for i in c.items if i.id == item_id)
        img = item.image_file
        self.assertIsNone(self.menu_svc.delete_category(side_id))
        self.assertFalse((self.upload_dir / img).exists())
        self.assertFalse((self.upload_dir / (img[:-4] + "-thumb.jpg")).exists())
        with self.assertRaises(NotFoundError):
            self.menu_svc.delete_item(10**30)


class OrderServiceTests(ServiceTestBase):
    def setUp(self):
        super().setUp()
        self.t_id = self.table_svc.create_table(TableIn(name="Table 1"))
        cats = {c.name: c.id for c in self.menu_svc.get_menu(include_hidden=True)}
        self.main_id, self.side_id, self.bev_id = cats["Main Dish"], cats["Side"], cats["Beverage"]
        self.biryani = self.make_item("Biryani", "250.00", self.main_id, is_veg=False)
        self.naan = self.make_item("Naan", "50.00", self.side_id)
        self.coke = self.make_item("Coke", "40.00", self.bev_id)
        self.water = self.make_item("Water", "20.00", self.bev_id)
        self.juice = self.make_item("Juice", "15.00", self.bev_id, is_available=False)

    def _place(self, items, sid="a" * 32, t_id=None, gen=1):
        return self.order_svc.place_order(t_id or self.t_id, gen, sid, items)

    def _order(self, oid):
        return self.order_svc.get_admin_order(oid)

    def _age_order(self, oid, seconds_old: int):
        with self.session.begin():
            order = self.order_svc.orders.get_order(oid)
            order.created_at = int(time.time()) - seconds_old
            self.session.flush()

    def test_place_order_request_id_replay_and_conflict(self):
        sid = "a" * 32
        rid = "c" * 32
        oid = self.order_svc.place_order(self.t_id, 1, sid, {self.coke: 1}, request_id=rid)
        before_page = self.order_svc.get_customer_orders(self.t_id, 1, sid)
        with self.assertLogs("restaurant.orders", level="INFO") as logs:
            replay_id = self.order_svc.place_order(self.t_id, 1, sid, {self.coke: 1}, request_id=rid)
        self.assertEqual(replay_id, oid)
        output = "\n".join(logs.output)
        self.assertIn("order_place_duplicate", output)
        self.assertIn(f"order_id={oid}", output)
        self.assertIn("request_id_present=True", output)
        self.assertIn("cust_sid=aaaaaaaa", output)
        after_page = self.order_svc.get_customer_orders(self.t_id, 1, sid)
        self.assertEqual(len(after_page.orders), 1)
        self.assertEqual(after_page.bill_total_cents, before_page.bill_total_cents)
        before_order = self._order(oid).model_dump()

        with self.assertRaises(ConflictError) as ctx:
            self.order_svc.place_order(self.t_id, 1, sid, {self.biryani: 1}, request_id=rid)
        self.assertIn("already submitted", str(ctx.exception))
        self.assertEqual(self._order(oid).model_dump(), before_order)

        with self.assertRaises(ConflictError) as ctx:
            self.order_svc.place_order(self.t_id, 1, "b" * 32, {self.coke: 1}, request_id=rid)
        self.assertIn("already submitted", str(ctx.exception))

        t2 = self.table_svc.create_table(TableIn(name="Table 2"))
        with self.assertRaises(ConflictError):
            self.order_svc.place_order(t2, 1, sid, {self.coke: 1}, request_id=rid)
        self.assertEqual(self.order_svc.get_customer_orders(t2, 1, sid).orders, [])
        self.assertIsNone(self.table_svc.get_current(t2, 1).orderer_session_id)
        self.assertEqual(self._order(oid).model_dump(), before_order)
        self.assertEqual(self.table_svc.get_current(self.t_id, 1).orderer_session_id, sid)

    def test_place_order_request_id_replay_after_edit_does_not_duplicate(self):
        sid, rid = "a" * 32, "c" * 32
        oid = self.order_svc.place_order(
            self.t_id, 1, sid, {self.coke: 1}, request_id=rid,
        )
        self.order_svc.admin_update_items(oid, {self.coke: 2}, reason="Extra coke")
        replay = self.order_svc.place_order(
            self.t_id, 1, sid, {self.coke: 1}, request_id=rid,
        )
        self.assertEqual(replay, oid)
        self.assertEqual(len(self.order_svc.get_customer_orders(self.t_id, 1, sid).orders), 1)
        self.assertEqual(self._order(oid).lines[0].qty, 2)
        # A genuinely different cart with the same request_id still conflicts.
        with self.assertRaises(ConflictError):
            self.order_svc.place_order(
                self.t_id, 1, sid, {self.biryani: 1}, request_id=rid,
            )

    def test_place_order_invalid_request_id(self):
        for bad in ("short", "a" * 65, "bad request id!!", 1234567890123456):
            with self.subTest(bad=bad), self.assertRaises(DomainValidationError):
                self.order_svc.place_order(self.t_id, 1, "a" * 32, {self.coke: 1}, request_id=bad)
        self.assertEqual(self.order_svc.get_customer_orders(self.t_id, 1, "a" * 32).orders, [])

    def test_place_order_snapshots_and_claims_orderer(self):
        oid = self.order_svc.place_order(self.t_id, 1, "s" * 32, {self.biryani: 2, self.coke: 3})
        self.assertIsInstance(oid, int)
        page = self.order_svc.get_customer_orders(self.t_id, 1, "s" * 32)
        self.assertEqual(len(page.orders), 1)
        self.assertEqual(page.bill_total_cents, 62000)
        o = page.orders[0]
        self.assertEqual(o.total_cents, 62000)
        self.assertEqual(o.status, "placed")
        self.assertTrue(o.is_owner)
        self.assertTrue(o.can_edit_order)
        self.assertNotIn("session_id", o.model_dump())
        by_id = {i.item_id: i for i in o.lines}
        self.assertEqual(by_id[self.biryani].line_total_cents, 50000)
        self.assertEqual(by_id[self.biryani].unit_price_cents, 25000)
        listed = self.table_svc.list_tables()[0]
        self.assertEqual(listed.active_total_cents, 62000)
        self.assertEqual(listed.open_order_count, 1)
        self.assertTrue(listed.orderer_locked)

    def test_free_order_table_keeps_billable_flag_for_receipt(self):
        free_id = self.make_item("Freebie", "0.00", self.side_id)
        oid = self._place({free_id: 1})
        table = self.table_svc.list_tables()[0]
        self.assertEqual(table.active_total_cents, 0)
        self.assertTrue(table.has_billable_orders)
        self.order_svc.set_status(oid, "cancelled")
        self.assertFalse(self.table_svc.list_tables()[0].has_billable_orders)

    def test_admin_order_change_reason_is_stored_and_shown_to_customer(self):
        oid = self._place({self.biryani: 1, self.coke: 1})
        with self.assertRaises(DomainValidationError):
            self.order_svc.admin_update_items(oid, {self.biryani: 2}, reason="   ")
        with self.assertRaises(DomainValidationError):
            self.order_svc.admin_update_items(oid, {self.biryani: 2}, reason="x" * 241)
        self.assertEqual(self._order(oid).lines[0].qty, 1)
        self.order_svc.admin_update_items(oid, {self.biryani: 2}, reason="Table asked for extra")
        page = self.order_svc.get_customer_orders(self.t_id, 1, "a" * 32)
        self.assertEqual(page.orders[0].staff_note, "Table asked for extra")
        self.order_svc.admin_delete_order_item(oid, self.coke, reason="Coke unavailable")
        page = self.order_svc.get_customer_orders(self.t_id, 1, "a" * 32)
        self.assertEqual(page.orders[0].staff_note, "Coke unavailable")
        self.assertNotIn("Coke", {line.name for line in page.orders[0].lines})

    def test_optimistic_locking_rejects_stale_order_writes(self):
        oid = self._place({self.biryani: 1, self.coke: 2})
        self.assertEqual(self._order(oid).version, 1)
        self.assertEqual(self.order_svc.get_customer_orders(self.t_id, 1, "a" * 32).orders[0].version, 1)
        self.order_svc.customer_update_items(
            oid, self.t_id, 1, "a" * 32, {self.coke: 3}, expected_version=1
        )
        before = self._order(oid).model_dump()
        self.assertEqual(before["version"], 2)
        stale_calls = (
            lambda: self.order_svc.customer_update_items(
                oid, self.t_id, 1, "a" * 32, {self.coke: 4}, expected_version=1
            ),
            lambda: self.order_svc.customer_delete_order_item(
                oid, self.t_id, 1, "a" * 32, self.coke, expected_version=1
            ),
            lambda: self.order_svc.admin_update_items(oid, {self.coke: 4}, expected_version=1),
            lambda: self.order_svc.admin_delete_order_item(oid, self.coke, expected_version=1),
            lambda: self.order_svc.set_status(oid, "preparing", expected_version=1),
        )
        for call in stale_calls:
            with self.assertRaises(ConflictError) as ctx:
                call()
            self.assertIn("changed in another window", str(ctx.exception))
            self.assertEqual(self._order(oid).model_dump(), before)

        self.order_svc.admin_delete_order_item(oid, self.coke, expected_version=2)
        self.assertEqual(self._order(oid).version, 3)
        self.order_svc.set_status(oid, "preparing", expected_version=3)
        after = self._order(oid)
        self.assertEqual((after.status, after.version), ("preparing", 4))

    def test_place_order_validation_and_ownership(self):
        bad_items = [{}, {self.biryani: 0}, {self.biryani: 21}, {self.biryani: True},
                     {self.biryani: 2.5}, {10**30: 1}, {-5: 1}, {99999: 1}, {self.juice: 1}, "not-a-dict"]
        for items in bad_items:
            with self.subTest(items=items), self.assertRaises(DomainValidationError):
                self._place(items)
        self.assertEqual(self.order_svc.get_customer_orders(self.t_id, 1, "a" * 32).orders, [])
        self._place({self.biryani: 1})
        with self.assertRaises(ForbiddenError) as ctx:
            self._place({self.coke: 1}, sid="b" * 32)
        self.assertIn("only view", str(ctx.exception))
        self._place({self.coke: 1}, sid="a" * 32)

        self.menu_svc.save_category(CategoryIn(name="Beverage", sort_order=2, is_active=False),
                                    category_id=self.bev_id)
        with self.assertRaises(DomainValidationError):
            self._place({self.water: 1}, sid="a" * 32)

    def test_customer_edit_window_one_minute_change_and_delete(self):
        oid = self._place({self.biryani: 1, self.coke: 2})
        first_view = self.order_svc.get_customer_orders(self.t_id, 1, "a" * 32).orders[0]
        self.assertTrue(first_view.can_edit_order)
        self.assertTrue(0 < first_view.editable_seconds_remaining <= 60)
        self.order_svc.customer_update_items(oid, self.t_id, 1, "a" * 32, {self.biryani: 2, self.coke: 1})
        o = self._order(oid)
        by_id = {i.item_id: i for i in o.lines}
        self.assertEqual(by_id[self.biryani].qty, 2)
        self.assertEqual(by_id[self.coke].qty, 1)
        self.assertEqual(o.total_cents, 2 * 25000 + 4000)
        self.assertEqual(self.order_svc.get_customer_orders(self.t_id, 1, "a" * 32).bill_total_cents, 54000)

        # qty 0 via update is rejected (UI uses Delete button)
        with self.assertRaises(DomainValidationError) as ctx0:
            self.order_svc.customer_update_items(oid, self.t_id, 1, "a" * 32, {self.coke: 0})
        self.assertIn("Delete button", str(ctx0.exception))

        # deleting an explicit line works; deleting last line rejected
        self.order_svc.customer_delete_order_item(oid, self.t_id, 1, "a" * 32, self.coke)
        self.assertEqual({i.item_id for i in self._order(oid).lines}, {self.biryani})
        with self.assertRaises(DomainValidationError) as ctx_last:
            self.order_svc.customer_delete_order_item(oid, self.t_id, 1, "a" * 32, self.biryani)
        self.assertIn("ask at the counter to cancel it instead", str(ctx_last.exception).lower())
        with self.assertRaises(NotFoundError):
            self.order_svc.customer_delete_order_item(oid, self.t_id, 1, "a" * 32, self.coke)

        # cannot add new items via customer edit
        before = self._order(oid).model_dump()
        with self.assertRaises(DomainValidationError) as ctx_new:
            self.order_svc.customer_update_items(oid, self.t_id, 1, "a" * 32, {self.naan: 1})
        self.assertIn("already on this order", str(ctx_new.exception))
        self.assertEqual(self._order(oid).model_dump(), before)

        # same-table non-owner gets view-only Forbidden
        with self.assertRaises(ForbiddenError) as ctxf:
            self.order_svc.customer_update_items(oid, self.t_id, 1, "z" * 32, {self.biryani: 3})
        self.assertIn("Only the phone that placed this order can change it", str(ctxf.exception))
        self.assertIn("counter", str(ctxf.exception))
        # wrong table / generation -> NotFound
        for t_id, gen in ((self.t_id + 999, 1), (self.t_id, 2), (10**30, 1)):
            with self.assertRaises(NotFoundError):
                self.order_svc.customer_update_items(oid, t_id, gen, "a" * 32, {self.biryani: 3})

    def test_customer_edit_window_locks_after_one_minute_counter_message(self):
        oid = self._place({self.biryani: 1, self.coke: 1})
        self._age_order(oid, 61)
        for call in (
            lambda: self.order_svc.customer_update_items(oid, self.t_id, 1, "a" * 32, {self.biryani: 2}),
            lambda: self.order_svc.customer_delete_order_item(oid, self.t_id, 1, "a" * 32, self.coke),
        ):
            with self.assertRaises(ConflictError) as ctx:
                call()
            self.assertIn("one minute after they're placed", str(ctx.exception))
            self.assertIn("counter", str(ctx.exception))
        page = self.order_svc.get_customer_orders(self.t_id, 1, "a" * 32)
        self.assertFalse(page.orders[0].can_edit_order)
        self.assertEqual(page.orders[0].total_cents, 29000)

    def test_customer_stale_version_wins_over_expired_edit_window(self):
        oid = self._place({self.biryani: 1})
        with self.session.begin():
            order = self.order_svc.orders.get_order(oid)
            order.version = 2
            order.created_at = int(time.time()) - 61
            self.session.flush()
        for call in (
            lambda: self.order_svc.customer_update_items(
                oid, self.t_id, 1, "a" * 32, {self.biryani: 2}, expected_version=1,
            ),
            lambda: self.order_svc.customer_delete_order_item(
                oid, self.t_id, 1, "a" * 32, self.biryani, expected_version=1,
            ),
        ):
            with self.assertRaises(ConflictError) as ctx:
                call()
            self.assertIn("changed in another window", str(ctx.exception))
            self.assertNotIn("one minute", str(ctx.exception))

        # 60 seconds old still editable
        oid2 = self._place({self.coke: 1}, sid="a" * 32)
        self._age_order(oid2, 60)
        self.assertTrue(self.order_svc.get_customer_orders(self.t_id, 1, "a" * 32).orders[0].can_edit_order)
        self.order_svc.customer_update_items(oid2, self.t_id, 1, "a" * 32, {self.coke: 2})

    def test_injected_clock_drives_edit_window_and_auto_open(self):
        now = [1_700_000_000]
        order_svc = OrderService(self.session, clock=lambda: now[0])
        table_svc = TableService(self.session, clock=lambda: now[0])
        oid = order_svc.place_order(self.t_id, 1, "a" * 32, {self.coke: 1})
        now[0] += 60
        self.assertTrue(order_svc.get_customer_orders(self.t_id, 1, "a" * 32).orders[0].can_edit_order)
        order_svc.customer_update_items(oid, self.t_id, 1, "a" * 32, {self.coke: 2})
        now[0] += 1
        with self.assertRaises(ConflictError) as ctx:
            order_svc.customer_update_items(oid, self.t_id, 1, "a" * 32, {self.coke: 3})
        self.assertIn("one minute after they\'re placed", str(ctx.exception))
        order_svc.set_status(oid, "served")
        now[0] += 3599
        self.assertEqual(table_svc.list_tables()[0].generation, 1)
        now[0] += 1
        opened = table_svc.list_tables()[0]
        self.assertEqual(opened.generation, 2)
        self.assertEqual((opened.active_total_cents, opened.open_order_count), (0, 0))

    def test_direct_lookups_auto_open_and_persist(self):
        now = [1_700_000_000]
        order_svc = OrderService(self.session, clock=lambda: now[0])
        table_svc = TableService(self.session, clock=lambda: now[0])

        oid1 = order_svc.place_order(self.t_id, 1, "a" * 32, {self.coke: 1})
        order_svc.set_status(oid1, "served")
        now[0] += 3600
        self.assertIsNone(table_svc.get_current(self.t_id, 1))

        t2 = table_svc.create_table(TableIn(name="Table 2"))
        oid2 = order_svc.place_order(t2, 1, "b" * 32, {self.coke: 1})
        order_svc.set_status(oid2, "served")
        token = table_svc.get_current(t2, 1).qr_token
        now[0] += 3600
        opened = table_svc.get_by_token(token)
        self.assertEqual(opened.generation, 2)
        self.assertIsNone(opened.orderer_session_id)

        fresh = self.factory()
        try:
            fresh_tables = TableService(fresh, clock=lambda: now[0])
            self.assertEqual(fresh_tables.get_current(self.t_id, 2).generation, 2)
            self.assertEqual(fresh_tables.get_current(t2, 2).generation, 2)
        finally:
            fresh.close()

    def test_customer_edit_locks_on_preparing_served_cancelled(self):
        oid = self._place({self.coke: 1})
        self.order_svc.set_status(oid, "preparing")
        for call in (
            lambda: self.order_svc.customer_update_items(oid, self.t_id, 1, "a" * 32, {self.coke: 2}),
            lambda: self.order_svc.customer_delete_order_item(oid, self.t_id, 1, "a" * 32, self.coke),
        ):
            with self.assertRaises(ConflictError) as ctx:
                call()
            self.assertIn("being prepared", str(ctx.exception))
            self.assertIn("counter", str(ctx.exception))
        self.assertFalse(self.order_svc.get_customer_orders(self.t_id, 1, "a" * 32).orders[0].can_edit_order)

        self.order_svc.set_status(oid, "served")
        with self.assertRaises(ConflictError) as ctx2:
            self.order_svc.customer_update_items(oid, self.t_id, 1, "a" * 32, {self.coke: 2})
        self.assertIn("counter", str(ctx2.exception))

        oid2 = self._place({self.coke: 1})
        self.order_svc.set_status(oid2, "cancelled")
        with self.assertRaises(ConflictError):
            self.order_svc.customer_update_items(oid2, self.t_id, 1, "a" * 32, {self.coke: 2})

    def test_price_snapshot_frozen_when_admin_changes_menu_price(self):
        oid = self._place({self.biryani: 1, self.coke: 2})
        self.menu_svc.save_item(
            ItemIn(category_id=self.main_id, name="Biryani Special", price="300.00", is_veg=False, is_available=True),
            item_id=self.biryani)
        self.menu_svc.save_item(
            ItemIn(category_id=self.bev_id, name="Coke", price="50.00", is_veg=True, is_available=True),
            item_id=self.coke)
        self.menu_svc.save_item(
            ItemIn(category_id=self.side_id, name="Naan", price="50.00", is_veg=True, is_available=False),
            item_id=self.naan)

        page = self.order_svc.get_customer_orders(self.t_id, 1, "a" * 32)
        by_id = {i.item_id: i for i in page.orders[0].lines}
        self.assertEqual(by_id[self.biryani].name, "Biryani")
        self.assertEqual(by_id[self.biryani].unit_price_cents, 25000)
        self.assertEqual(by_id[self.coke].unit_price_cents, 4000)
        self.assertEqual(page.orders[0].total_cents, 33000)

        # quantity change keeps snapshot price
        self.order_svc.customer_update_items(oid, self.t_id, 1, "a" * 32, {self.coke: 3})
        updated = self._order(oid)
        by_id = {i.item_id: i for i in updated.lines}
        self.assertEqual(by_id[self.biryani].unit_price_cents, 25000)
        self.assertEqual(by_id[self.coke].unit_price_cents, 4000)
        self.assertEqual(by_id[self.coke].qty, 3)
        self.assertEqual(updated.total_cents, 25000 + 3 * 4000)

        # admin adding a brand-new line later uses the current menu price (2000 cents for Water)
        self.order_svc.admin_update_items(oid, {self.water: 1})
        by_id = {i.item_id: i for i in self._order(oid).lines}
        self.assertEqual(by_id[self.water].unit_price_cents, 2000)

        # new order placed after price change gets new prices
        self._place({self.biryani: 1, self.coke: 1}, sid="a" * 32)
        newest = self.order_svc.get_customer_orders(self.t_id, 1, "a" * 32).orders[0]
        self.assertEqual(newest.total_cents, 30000 + 5000)

    def test_admin_update_items_partial_omission_zero_and_deleted_item(self):
        oid = self._place({self.biryani: 1, self.naan: 1, self.coke: 1})
        self.order_svc.admin_update_items(oid, {self.biryani: 3})
        o = self._order(oid)
        by_id = {i.item_id: i for i in o.lines}
        self.assertEqual(set(by_id), {self.biryani, self.naan, self.coke})
        self.assertEqual(by_id[self.biryani].qty, 3)
        self.assertEqual(o.total_cents, 3 * 25000 + 5000 + 4000)

        self.order_svc.admin_update_items(oid, {self.naan: 0, 88888: 0})
        o2 = self._order(oid)
        self.assertEqual({i.item_id for i in o2.lines}, {self.biryani, self.coke})

        before_noop = o2.model_dump()
        self.order_svc.admin_update_items(oid, {})
        after_noop = self._order(oid)
        self.assertEqual(after_noop.total_cents, before_noop["total_cents"])
        self.assertEqual({i.item_id for i in after_noop.lines}, {self.biryani, self.coke})

        self.menu_svc.delete_item(self.biryani)
        self.order_svc.admin_update_items(oid, {self.biryani: 2})
        by_id = {i.item_id: i for i in self._order(oid).lines}
        self.assertEqual(by_id[self.biryani].qty, 2)
        self.assertEqual(by_id[self.biryani].unit_price_cents, 25000)

        self.order_svc.admin_update_items(oid, {self.juice: 1})
        by_id = {i.item_id: i for i in self._order(oid).lines}
        self.assertEqual(by_id[self.juice].unit_price_cents, 1500)

        self.order_svc.set_status(oid, "served")
        with self.assertRaises(ConflictError):
            self.order_svc.admin_update_items(oid, {self.coke: 2})

        oid2 = self._place({self.coke: 1})
        before2 = self._order(oid2).model_dump()
        with self.assertRaises(DomainValidationError) as ctx_empty:
            self.order_svc.admin_update_items(oid2, {self.coke: 0})
        self.assertIn("ask at the counter to cancel it instead", str(ctx_empty.exception).lower())
        self.assertEqual(self._order(oid2).model_dump(), before2)

    def test_admin_delete_order_item_explicit(self):
        oid = self._place({self.biryani: 1, self.coke: 2})
        self.order_svc.admin_delete_order_item(oid, self.coke)
        order = self._order(oid)
        self.assertEqual({ln.item_id for ln in order.lines}, {self.biryani})
        self.assertEqual(order.total_cents, 25000)
        with self.assertRaises(NotFoundError):
            self.order_svc.admin_delete_order_item(oid, self.coke)
        with self.assertRaises(DomainValidationError) as ctx_last_admin:
            self.order_svc.admin_delete_order_item(oid, self.biryani)
        self.assertIn("ask at the counter to cancel it instead", str(ctx_last_admin.exception).lower())
        self.order_svc.set_status(oid, "served")
        with self.assertRaises(ConflictError):
            self.order_svc.admin_delete_order_item(oid, self.biryani)
        for bad in (0, 10**30, True, None):
            with self.assertRaises(NotFoundError):
                self.order_svc.admin_delete_order_item(bad, self.coke)

    def test_caps_ignore_zero_filled_forms_and_50_line_limit(self):
        bev_ids = [
            self.menu_svc.save_item(ItemIn(category_id=self.bev_id, name=f"Drink {i}",
                                           price_cents=1000 + i, is_veg=True, is_available=True))
            for i in range(80)
        ]
        oid = self._place({self.biryani: 1})
        partial = {iid: 0 for iid in bev_ids}
        partial[bev_ids[0]] = 2
        partial[bev_ids[1]] = 2
        self.order_svc.admin_update_items(oid, partial)
        self.assertEqual(len(self._order(oid).lines), 3)

        before = self._order(oid).model_dump()
        with self.assertRaises(DomainValidationError):
            self.order_svc.admin_update_items(oid, {iid: 1 for iid in bev_ids[2:53]})
        self.assertEqual(self._order(oid).model_dump(), before)

        t2 = self.table_svc.create_table(TableIn(name="Table 2"))
        fifty_ids = [self.biryani, self.naan, self.coke, self.water] + [
            self.make_item(f"Food {i}", "10.00", self.main_id) for i in range(46)
        ]
        extra_id = self.make_item("Extra Item", "10.00", self.main_id)
        oid50 = self.order_svc.place_order(t2, 1, "c" * 32, {iid: 1 for iid in fifty_ids})
        self.assertEqual(len(self._order(oid50).lines), 50)
        with self.assertRaises(DomainValidationError):
            self.order_svc.admin_update_items(oid50, {extra_id: 1})
        self.assertEqual(len(self._order(oid50).lines), 50)

    def _drive_status(self, oid, target):
        if target != "placed":
            self.order_svc.set_status(oid, target)

    def test_status_transition_matrix_and_board(self):
        allowed = {
            "placed": {"preparing", "served", "cancelled"},
            "preparing": {"served", "cancelled"},
            "served": set(),
            "cancelled": set(),
        }
        targets = ("placed", "preparing", "served", "cancelled")
        for current in targets:
            for target in targets:
                with self.subTest(current=current, target=target):
                    oid = self._place({self.coke: 1})
                    self._drive_status(oid, current)
                    if target in allowed[current]:
                        self.order_svc.set_status(oid, target)
                        self.assertEqual(self._order(oid).status, target)
                    else:
                        with self.assertRaises(ConflictError):
                            self.order_svc.set_status(oid, target)
                        self.assertEqual(self._order(oid).status, current)

        for bad in ("cooked", None):
            oid = self._place({self.coke: 1})
            with self.assertRaises(DomainValidationError):
                self.order_svc.set_status(oid, bad)

        finished_ids = []
        for _ in range(55):
            oid = self._place({self.coke: 1})
            self.order_svc.set_status(oid, "served")
            finished_ids.append(oid)
        active_id = self._place({self.coke: 1})
        board = AdminBoardService(self.session).page(1)
        active_ids = [o.id for o in board.active_orders]
        self.assertEqual(active_ids, sorted(active_ids))
        self.assertIn(active_id, active_ids)
        active_out = next(o for o in board.active_orders if o.id == active_id)
        self.assertEqual(active_out.next_statuses, ["preparing", "served", "cancelled"])
        self.assertTrue(active_out.can_edit)
        self.assertTrue(active_out.table_name)
        self.assertEqual(len(board.recent_finished), 50)
        self.assertEqual([o.id for o in board.recent_finished], sorted(finished_ids, reverse=True)[:50])
        self.assertTrue(all(not o.can_edit and o.next_statuses == [] for o in board.recent_finished))

    def test_bounds_and_types_never_overflow_and_session_recovers(self):
        oid = self._place({self.coke: 1})
        for bad_id in (0, -1, 10**30, True, "1", None):
            with self.subTest(bad_id=bad_id):
                with self.assertRaises(NotFoundError):
                    self.order_svc.get_admin_order(bad_id)
                with self.assertRaises(NotFoundError):
                    self.order_svc.set_status(bad_id, "preparing")
                with self.assertRaises(NotFoundError):
                    self.order_svc.customer_update_items(bad_id, self.t_id, 1, "a" * 32, {self.coke: 2})
                with self.assertRaises(NotFoundError):
                    self.order_svc.admin_delete_order_item(bad_id, self.coke)
                with self.assertRaises(NotFoundError):
                    self.order_svc.admin_update_items(bad_id, {self.coke: 2})
        with self.assertRaises(DomainValidationError):
            self.order_svc.customer_update_items(oid, self.t_id, 1, "a" * 32, "not-a-dict")
        new_id = self._place({self.water: 2})
        self.assertNotEqual(new_id, oid)

    def test_customer_order_view_and_bill_excludes_cancelled(self):
        oid1 = self._place({self.biryani: 1, self.coke: 1}, sid="a" * 32)
        self._place({self.water: 1}, sid="a" * 32)
        oid3 = self._place({self.coke: 2}, sid="a" * 32)
        self.order_svc.set_status(oid3, "cancelled")
        own = self.order_svc.get_customer_orders(self.t_id, 1, "a" * 32)
        self.assertEqual(own.bill_total_cents, 25000 + 4000 + 2000)
        self.assertTrue(all(o.is_owner for o in own.orders))
        cancelled_view = next(o for o in own.orders if o.id == oid3)
        self.assertIsNone(cancelled_view.editable_seconds_remaining)
        self.assertTrue(all("session_id" not in o.model_dump() for o in own.orders))

        friend = self.order_svc.get_customer_orders(self.t_id, 1, "f" * 32)
        self.assertTrue(all(not o.is_owner and not o.can_edit_order for o in friend.orders))
        self.assertTrue(all(o.editable_seconds_remaining is None for o in friend.orders))

    def test_customer_bill_counts_all_orders_beyond_view_limit(self):
        for _ in range(101):
            self._place({self.coke: 1})
        cancelled_id = self._place({self.coke: 1})
        self.order_svc.set_status(cancelled_id, "cancelled")
        page = self.order_svc.get_customer_orders(self.t_id, 1, "a" * 32)
        self.assertEqual(len(page.orders), 100)
        self.assertEqual(page.bill_total_cents, 101 * 4000)

    def test_receipt_and_merged_table_receipt(self):
        oid1 = self._place({self.biryani: 1, self.coke: 2})
        oid2 = self._place({self.naan: 2})
        r1 = self.order_svc.get_receipt(oid1)
        self.assertEqual((r1.order_id, r1.table_name, r1.total_cents), (oid1, "Table 1", 33000))
        self.assertEqual({ln.item_id: ln.qty for ln in r1.lines}, {self.biryani: 1, self.coke: 2})
        self.order_svc.get_receipt(oid1, table_id=self.t_id, generation=1)
        for kw in (dict(table_id=self.t_id + 999, generation=1), dict(table_id=self.t_id, generation=2)):
            with self.assertRaises(NotFoundError):
                self.order_svc.get_receipt(oid1, **kw)

        merged = self.order_svc.get_table_receipt(self.t_id, 1)
        self.assertEqual((merged.table_name, merged.generation), ("Table 1", 1))
        self.assertEqual([o.order_id for o in merged.orders], [oid1, oid2])
        self.assertEqual(merged.total_cents, 33000 + 2 * 5000)

        # cancelled orders excluded from merged table receipt and bill
        oid3 = self._place({self.coke: 1})
        self.order_svc.set_status(oid3, "cancelled")
        merged2 = self.order_svc.get_table_receipt(self.t_id, 1)
        self.assertEqual([o.order_id for o in merged2.orders], [oid1, oid2])
        self.assertEqual(merged2.total_cents, 43000)
        with self.assertRaises(NotFoundError):
            self.order_svc.get_receipt(oid3)
        with self.assertRaises(NotFoundError):
            self.order_svc.get_receipt(oid3, table_id=self.t_id, generation=1)

        # past sitting order still retrievable individually by admin after close
        self.order_svc.set_status(oid1, "served")
        self.order_svc.set_status(oid2, "served")
        self.table_svc.close_table(self.t_id)
        self.assertEqual(self.order_svc.get_receipt(oid1).total_cents, 33000)
        with self.assertRaises(NotFoundError):
            self.order_svc.get_receipt(oid1, table_id=self.t_id, generation=1)
        with self.assertRaises(NotFoundError):
            self.order_svc.get_table_receipt(self.t_id, 1)

    def test_thread_race_place_order_claim(self):
        results = queue.Queue()
        barrier = threading.Barrier(2)

        def worker(sid):
            sess = self.factory()
            try:
                svc = OrderService(sess)
                barrier.wait(timeout=10)
                try:
                    oid = svc.place_order(self.t_id, 1, sid, {self.coke: 1})
                    results.put(("ok", sid, oid))
                except Exception as exc:
                    results.put(("err", sid, exc))
            finally:
                sess.close()

        threads = [threading.Thread(target=worker, args=(sid,)) for sid in ("1" * 32, "2" * 32)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
            self.assertFalse(t.is_alive())

        outcomes = [results.get_nowait() for _ in range(2)]
        oks = [o for o in outcomes if o[0] == "ok"]
        errs = [o for o in outcomes if o[0] == "err"]
        self.assertEqual((len(oks), len(errs)), (1, 1), outcomes)
        self.assertIsInstance(errs[0][2], ForbiddenError)
        self.assertEqual(self.table_svc.get_current(self.t_id, 1).orderer_session_id, oks[0][1])
        self.assertEqual(self.table_svc.list_tables()[0].open_order_count, 1)

    def test_thread_race_place_order_same_request_id(self):
        results = queue.Queue()
        barrier = threading.Barrier(2)
        rid = "d" * 32
        sid = "a" * 32

        def worker():
            sess = self.factory()
            try:
                svc = OrderService(sess)
                barrier.wait(timeout=10)
                try:
                    oid = svc.place_order(self.t_id, 1, sid, {self.coke: 1}, request_id=rid)
                    results.put(("ok", oid))
                except Exception as exc:
                    results.put(("err", exc))
            finally:
                sess.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
            self.assertFalse(t.is_alive())

        outcomes = [results.get_nowait() for _ in range(2)]
        self.assertTrue(all(o[0] == "ok" for o in outcomes), outcomes)
        self.assertEqual(outcomes[0][1], outcomes[1][1])
        with self.factory() as check:
            orders = OrderService(check).get_customer_orders(self.t_id, 1, sid).orders
            self.assertEqual(len(orders), 1)
            self.assertEqual(orders[0].id, outcomes[0][1])

    def test_thread_race_status_vs_customer_edit(self):
        oid = self._place({self.coke: 2})
        results = queue.Queue()
        barrier = threading.Barrier(2)

        def run(fn, kind):
            sess = self.factory()
            try:
                svc = OrderService(sess)
                barrier.wait(timeout=10)
                try:
                    fn(svc)
                    results.put((kind, "ok", None))
                except Exception as exc:
                    results.put((kind, "err", exc))
            finally:
                sess.close()

        threads = [
            threading.Thread(target=run, args=(lambda svc: svc.set_status(oid, "served"), "status")),
            threading.Thread(target=run, args=(lambda svc: svc.customer_update_items(oid, self.t_id, 1, "a" * 32, {self.coke: 5}), "edit")),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
            self.assertFalse(t.is_alive())

        by_kind = {r[0]: r for r in (results.get_nowait(), results.get_nowait())}
        self.assertEqual(by_kind["status"][1], "ok", by_kind)
        if by_kind["edit"][1] == "err":
            self.assertIsInstance(by_kind["edit"][2], ConflictError)
        final = self._order(oid)
        self.assertEqual(final.status, "served")
        self.assertEqual(final.total_cents, sum(i.line_total_cents for i in final.lines))
        self.assertIn(final.total_cents, (8000, 20000))
        qtys = [i.qty for i in final.lines if i.item_id == self.coke]
        self.assertIn(qtys[0], (2, 5))

    def test_thread_race_eight_phones_only_one_orderer_wins(self):
        sids = [f"{i:02d}" * 16 for i in range(8)]
        results = queue.Queue()
        barrier = threading.Barrier(len(sids))

        def worker(sid):
            sess = self.factory()
            try:
                svc = OrderService(sess)
                barrier.wait(timeout=10)
                try:
                    oid = svc.place_order(self.t_id, 1, sid, {self.coke: 1})
                    results.put(("ok", sid, oid))
                except Exception as exc:
                    results.put(("err", sid, exc))
            finally:
                sess.close()

        threads = [threading.Thread(target=worker, args=(sid,)) for sid in sids]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
            self.assertFalse(t.is_alive())
        outcomes = [results.get_nowait() for _ in range(len(sids))]
        oks = [o for o in outcomes if o[0] == "ok"]
        errs = [o for o in outcomes if o[0] == "err"]
        self.assertEqual((len(oks), len(errs)), (1, len(sids) - 1), outcomes)
        self.assertTrue(all(isinstance(e[2], ForbiddenError) for e in errs), errs)
        winner = oks[0][1]
        self.assertEqual(self.table_svc.get_current(self.t_id, 1).orderer_session_id, winner)
        page = self.order_svc.get_customer_orders(self.t_id, 1, winner)
        self.assertEqual(len(page.orders), 1)
        self.assertEqual(page.bill_total_cents, 4000)

    def test_thread_race_close_table_vs_place_order(self):
        results = queue.Queue()
        barrier = threading.Barrier(2)

        def place_worker():
            sess = self.factory()
            try:
                svc = OrderService(sess)
                barrier.wait(timeout=10)
                try:
                    svc.place_order(self.t_id, 1, "a" * 32, {self.coke: 1})
                    results.put(("place", "ok", None))
                except Exception as exc:
                    results.put(("place", "err", exc))
            finally:
                sess.close()

        def close_worker():
            sess = self.factory()
            try:
                svc = TableService(sess)
                barrier.wait(timeout=10)
                try:
                    svc.close_table(self.t_id)
                    results.put(("close", "ok", None))
                except Exception as exc:
                    results.put(("close", "err", exc))
            finally:
                sess.close()

        threads = [threading.Thread(target=place_worker), threading.Thread(target=close_worker)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
            self.assertFalse(t.is_alive())
        by_kind = {r[0]: r for r in (results.get_nowait(), results.get_nowait())}
        place_ok = by_kind["place"][1] == "ok"
        close_ok = by_kind["close"][1] == "ok"
        # Exactly one wins; the loser gets a domain error, never sqlite OperationalError or both succeeding
        self.assertEqual(int(place_ok) + int(close_ok), 1, by_kind)
        if place_ok:
            self.assertIsInstance(by_kind["close"][2], ConflictError)
            self.assertIsNotNone(self.table_svc.get_current(self.t_id, 1))
        else:
            self.assertIsInstance(by_kind["place"][2], ForbiddenError)
            self.assertIsNotNone(self.table_svc.get_current(self.t_id, 2))
            self.assertEqual(self.order_svc.get_customer_orders(self.t_id, 1, "a" * 32).orders, [])

    def test_table_auto_opens_one_hour_after_all_orders_served(self):
        oid1 = self._place({self.biryani: 1})
        oid2 = self._place({self.coke: 1}, sid="a" * 32)
        self.order_svc.set_status(oid1, "served")
        self.order_svc.set_status(oid2, "served")
        now = int(time.time())
        with self.session.begin():
            self.order_svc.orders.get_order(oid1).updated_at = now - 3500
            self.order_svc.orders.get_order(oid2).updated_at = now - 3500
            self.session.flush()
        # after 59m59s still locked (sitting 1)
        still = self.table_svc.list_tables()[0]
        self.assertEqual(still.generation, 1)
        self.assertTrue(still.orderer_locked)
        # after 1 hour the table auto-opens as a fresh sitting
        with self.session.begin():
            self.order_svc.orders.get_order(oid1).updated_at = now - 3700
            self.order_svc.orders.get_order(oid2).updated_at = now - 3700
            self.session.flush()
        opened = self.table_svc.list_tables()[0]
        self.assertEqual(opened.generation, 2)
        self.assertFalse(opened.orderer_locked)
        self.assertEqual(opened.active_total_cents, 0)
        self.assertEqual(opened.open_order_count, 0)
        self.assertIsNone(self.table_svc.get_current(self.t_id, 1))
        self.assertEqual(self.table_svc.get_by_token(opened.qr_token).generation, 2)
        with self.assertRaises(NotFoundError):
            self.order_svc.get_table_receipt(self.t_id, 1)
        # past order snapshot/receipt still available to admin
        self.assertEqual(self.order_svc.get_receipt(oid1).total_cents, 25000)
        # same QR now starts a fresh order for the new sitting
        new_id = self._place({self.coke: 2}, sid="b" * 32, gen=2)
        self.assertNotEqual(new_id, oid1)
        self.assertEqual(self.table_svc.list_tables()[0].active_total_cents, 8000)

    def test_table_not_auto_opened_with_open_order_or_fresh_terminal_order(self):
        oid = self._place({self.coke: 1})
        self.order_svc.set_status(oid, "served")
        now = int(time.time())
        with self.session.begin():
            self.order_svc.orders.get_order(oid).updated_at = now - 7200
            self.session.flush()
        # an open placed order blocks auto release even if another order is old
        open_id = self._place({self.biryani: 1})
        table = self.table_svc.list_tables()[0]
        self.assertEqual(table.generation, 1)
        self.assertTrue(table.orderer_locked)
        # once the open order is served recently, timer restarts from latest terminal update
        self.order_svc.set_status(open_id, "served")
        table2 = self.table_svc.list_tables()[0]
        self.assertEqual(table2.generation, 1)
        # a cancelled-only old sitting also auto releases
        with self.session.begin():
            for oid_x in (oid, open_id):
                order = self.order_svc.orders.get_order(oid_x)
                order.status = "cancelled"
                order.updated_at = now - 4000
            self.session.flush()
        table3 = self.table_svc.list_tables()[0]
        self.assertEqual(table3.generation, 2)
        self.assertFalse(table3.orderer_locked)

    def test_table_generation_optimistic_locking_rejects_stale_actions(self):
        t_id = self.table_svc.create_table(TableIn(name="Lock Table"))
        table = next(t for t in self.table_svc.list_tables() if t.id == t_id)
        original_token = table.qr_token
        self.table_svc.reset_orderer(t_id, expected_generation=1)
        self.table_svc.close_table(t_id, expected_generation=1)
        table = next(t for t in self.table_svc.list_tables() if t.id == t_id)
        self.assertEqual((table.generation, table.qr_token), (2, original_token))
        stale_calls = (
            lambda: self.table_svc.reset_orderer(t_id, expected_generation=1),
            lambda: self.table_svc.close_table(t_id, expected_generation=1),
            lambda: self.table_svc.rotate_qr(t_id, expected_generation=1),
        )
        for call in stale_calls:
            with self.assertRaises(ConflictError) as ctx:
                call()
            self.assertIn("changed in another window", str(ctx.exception))
        table = next(t for t in self.table_svc.list_tables() if t.id == t_id)
        self.assertEqual((table.generation, table.qr_token), (2, original_token))
        self.assertNotEqual(self.table_svc.rotate_qr(t_id, expected_generation=2), original_token)
        self.table_svc.reset_orderer(t_id, expected_generation=2)

    def test_close_table_refuses_open_orders_and_isolates_sittings(self):
        oid = self._place({self.coke: 1})
        with self.assertRaises(ConflictError) as ctx:
            self.table_svc.close_table(self.t_id)
        self.assertIn(f"#{oid} (placed)", str(ctx.exception))
        self.assertIn("not been served", str(ctx.exception))
        self.order_svc.set_status(oid, "preparing")
        with self.assertRaises(ConflictError) as ctx2:
            self.table_svc.close_table(self.t_id)
        self.assertIn(f"#{oid} (preparing)", str(ctx2.exception))
        self.order_svc.set_status(oid, "served")
        # cancelled orders do not block closing
        cancelled = self._place({self.coke: 1})
        self.order_svc.set_status(cancelled, "cancelled")
        self.assertEqual(self.table_svc.list_tables()[0].active_total_cents, 4000)
        self.table_svc.close_table(self.t_id)
        t_now = self.table_svc.get_by_token(self.table_svc.list_tables()[0].qr_token)
        self.assertEqual(t_now.generation, 2)
        self.assertIsNone(t_now.orderer_session_id)
        self.assertIsNone(self.table_svc.get_current(self.t_id, 1))
        with self.assertRaises(ForbiddenError):
            self._place({self.coke: 1}, sid="b" * 32, gen=1)
        listed = self.table_svc.list_tables()[0]
        self.assertEqual(listed.active_total_cents, 0)
        self.assertEqual(listed.open_order_count, 0)
        self._place({self.coke: 3}, sid="b" * 32, gen=2)
        self.assertEqual(self.table_svc.list_tables()[0].active_total_cents, 12000)
        page = self.order_svc.get_customer_orders(self.t_id, 2, "b" * 32)
        self.assertEqual(len(page.orders), 1)
        self.assertEqual(page.orders[0].total_cents, 12000)
        self.assertEqual(self.order_svc.get_admin_order(oid).total_cents, 4000)


if __name__ == "__main__":
    unittest.main()
