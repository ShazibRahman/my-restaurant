import io
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import tests.helpers as helpers
from app.backend.media import ImageStore, S3ImageService, thumb_name
from app.backend.jobs import JOBS
from app.backend.services import cleanup_orphan_images


def make_png():
    buf = io.BytesIO()
    Image.new('RGB', (120, 80), (180, 90, 40)).save(buf, format='PNG')
    return buf.getvalue()


class FakeS3ListClient:
    def __init__(self, keys):
        self.keys = list(keys)
        self.deleted = []
        self.page_size = 2
        self.list_kwargs = []

    def list_objects_v2(self, **kwargs):
        self.list_kwargs.append(dict(kwargs))
        keys = self.keys
        prefix = kwargs.get("Prefix")
        if prefix:
            keys = [key for key in keys if key.startswith(prefix)]
        token = int(kwargs.get("ContinuationToken", "0") or 0)
        chunk = keys[token:token + self.page_size]
        page = {
            "Contents": [{"Key": key} for key in chunk],
            "IsTruncated": token + self.page_size < len(keys),
        }
        if page["IsTruncated"]:
            page["NextContinuationToken"] = str(token + self.page_size)
        return page

    def delete_object(self, **kwargs):
        self.deleted.append(kwargs["Key"])


class ImageCleanupTests(unittest.TestCase):
    def test_local_store_cleanup_keeps_referenced_and_unrelated_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_dir = Path(tmp)
            store = ImageStore(store_dir)
            ref = "a" * 32 + ".jpg"
            orphan = "b" * 32 + ".jpg"
            for name in (ref, thumb_name(ref), orphan, thumb_name(orphan)):
                (store_dir / name).write_bytes(b"image")
            (store_dir / "keep.txt").write_text("unrelated")
            removed = store.cleanup_orphans({ref})
            self.assertEqual(removed, sorted([orphan, thumb_name(orphan)]))
            self.assertTrue((store_dir / ref).exists())
            self.assertTrue((store_dir / thumb_name(ref)).exists())
            self.assertFalse((store_dir / orphan).exists())
            self.assertFalse((store_dir / thumb_name(orphan)).exists())
            self.assertTrue((store_dir / "keep.txt").exists())

    def test_s3_cleanup_paginates_and_only_deletes_managed_orphans(self):
        ref = "a" * 32 + ".jpg"
        orphan_base = "b" * 32 + ".jpg"
        orphan_thumb = thumb_name(orphan_base)
        client = FakeS3ListClient([ref, thumb_name(ref), orphan_base, orphan_thumb, "unrelated.txt"])
        svc = S3ImageService(
            endpoint_url="https://s3.example.test", bucket="bucket",
            access_key="key", secret_key="secret", client=client,
        )
        with tempfile.TemporaryDirectory() as tmp:
            store = ImageStore(Path(tmp), s3=svc)
            removed = store.cleanup_orphans({ref})
        self.assertEqual(removed, sorted([orphan_base, orphan_thumb]))
        self.assertEqual(sorted(client.deleted), sorted([orphan_base, orphan_thumb]))

    def test_s3_cleanup_prefix_scopes_listing_and_deletes(self):
        ref = "a" * 32 + ".jpg"
        orphan = "b" * 32 + ".jpg"
        unrelated = "c" * 32 + ".jpg"
        client = FakeS3ListClient([
            f"local/{ref}", f"local/{orphan}", f"local/{thumb_name(orphan)}",
            f"prod/{unrelated}",
        ])
        svc = S3ImageService(
            endpoint_url="https://s3.example.test", bucket="bucket",
            access_key="key", secret_key="secret", prefix="/local", client=client,
        )
        with tempfile.TemporaryDirectory() as tmp:
            store = ImageStore(Path(tmp), s3=svc)
            removed = store.cleanup_orphans({ref})
        self.assertEqual(removed, sorted([orphan, thumb_name(orphan)]))
        self.assertEqual(client.list_kwargs[0].get("Prefix"), "local/")
        self.assertEqual(sorted(client.deleted), sorted([f"local/{orphan}", f"local/{thumb_name(orphan)}"]))

    def test_local_cleanup_still_runs_when_s3_cleanup_fails(self):
        class FailingS3:
            name = "s3"

            def list_files(self):
                raise RuntimeError("bucket not created")

            def put(self, filename, data):
                raise RuntimeError("bucket not created")

            def delete(self, filename):
                pass

            def url(self, filename, *, thumb=False):
                return filename

            def origins(self):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            store_dir = Path(tmp)
            store = ImageStore(store_dir, s3=FailingS3())
            orphan = "a" * 32 + ".jpg"
            (store_dir / orphan).write_bytes(b"image")
            removed = store.cleanup_orphans(set(), grace_seconds=0)
            self.assertEqual(removed, [orphan])
            self.assertFalse((store_dir / orphan).exists())

    def test_local_cleanup_respects_grace_period(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_dir = Path(tmp)
            store = ImageStore(store_dir)
            fresh = "e" * 32 + ".jpg"
            old = "f" * 32 + ".jpg"
            (store_dir / fresh).write_bytes(b"image")
            (store_dir / old).write_bytes(b"image")
            os.utime(store_dir / old, (time.time() - 7200, time.time() - 7200))
            removed = store.cleanup_orphans(set(), grace_seconds=3600)
            self.assertEqual(removed, [old])
            self.assertTrue((store_dir / fresh).exists())
            self.assertFalse((store_dir / old).exists())

    def test_cleanup_orphan_images_uses_database_references(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, root = helpers.make_app(tmp)
            try:
                ids = helpers.seed_menu_and_table(app)
                with app.state.database.new_session() as s:
                    from app.backend.schemas import ItemIn
                    from app.backend.services import MenuService
                    service = MenuService(s, app.state.image_store)
                    service.save_item(
                        ItemIn(category_id=ids["main_id"], name="Pic", price="1.00"),
                        image_data=make_png(),
                    )
                    item = next(i for c in service.get_menu(include_hidden=True) for i in c.items if i.name == "Pic")
                    key = item.image_file
                uploads = app.state.upload_dir
                old_orphan = uploads / ("d" * 32 + ".jpg")
                fresh_orphan = uploads / ("e" * 32 + ".jpg")
                for path in (uploads / key, uploads / thumb_name(key), old_orphan, fresh_orphan):
                    path.write_bytes(b"image")
                os.utime(old_orphan, (time.time() - 7200, time.time() - 7200))
                result = cleanup_orphan_images(app)
                self.assertEqual(result["referenced"], 1)
                self.assertEqual(result["removed"], 1)
                self.assertTrue((uploads / key).exists())
                self.assertTrue((uploads / thumb_name(key)).exists())
                self.assertFalse(old_orphan.exists())
                self.assertTrue(fresh_orphan.exists())
            finally:
                app.state.database.dispose()

    def test_cleanup_orphan_images_uses_startup_resolved_grace(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = helpers.make_app(tmp)
            try:
                app.state.image_cleanup_grace_seconds = 0
                uploads = app.state.upload_dir
                fresh_orphan = uploads / ("f" * 32 + ".jpg")
                fresh_orphan.write_bytes(b"image")
                with mock.patch.dict(os.environ, {"IMAGE_CLEANUP_GRACE_SECONDS": "999999"}):
                    result = cleanup_orphan_images(app)
                self.assertIn(fresh_orphan.name, result["removed_names"])
                self.assertFalse(fresh_orphan.exists())
            finally:
                app.state.database.dispose()

    def test_cleanup_unset_flag_is_disabled_without_cron(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = helpers.make_app(tmp)
            try:
                with mock.patch.dict("os.environ", {}, clear=True):
                    app.state.scheduler.start()
                    self.assertEqual(app.state.scheduler.threads, [])
                    app.state.scheduler.stop()
            finally:
                app.state.database.dispose()

    def test_local_cleanup_logs_list_failure_and_returns_no_removals(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_dir = Path(tmp)
            store = ImageStore(store_dir)
            (store_dir / ("a" * 32 + ".jpg")).write_bytes(b"image")
            with mock.patch.object(Path, "iterdir", side_effect=OSError("permission denied")):
                with self.assertLogs("restaurant.media", level="WARNING") as logs:
                    removed = store.cleanup_orphans(set())
            self.assertEqual(removed, [])
            output = "\n".join(logs.output)
            self.assertIn("local_list_failed", output)
            self.assertIn("permission denied", output)

    def test_cleanup_does_not_delete_file_added_after_job_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = helpers.make_app(tmp)
            try:
                app.state.image_cleanup_grace_seconds = 0
                uploads = app.state.upload_dir
                late_name = "e" * 32 + ".jpg"
                from app.backend.repositories import MenuRepository
                real_list = MenuRepository.list_image_files

                def list_and_upload(self):
                    result = real_list(self)
                    (uploads / late_name).write_bytes(b"new photo")
                    return result

                with mock.patch.object(MenuRepository, "list_image_files", list_and_upload):
                    cleanup_orphan_images(app)
                self.assertTrue((uploads / late_name).exists())
            finally:
                app.state.database.dispose()

    def test_image_cleanup_is_registered_scheduled_job(self):
        self.assertIn(cleanup_orphan_images, JOBS)
        spec = cleanup_orphan_images._scheduled_job
        self.assertEqual(spec["name"], "image_cleanup")
        self.assertIsNone(spec["cron"])
        self.assertEqual(spec["cron_env"], "IMAGE_CLEANUP_CRON")
        self.assertEqual(spec["enabled_env"], "IMAGE_CLEANUP_ENABLED")

    def test_scheduler_uses_restaurant_timezone(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"RESTAURANT_TIMEZONE": "America/New_York"}):
                app, _ = helpers.make_app(tmp)
            try:
                self.assertEqual(str(app.state.scheduler.tz), "America/New_York")
            finally:
                app.state.database.dispose()

    def test_scheduler_disabled_skips_image_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = helpers.make_app(tmp)
            try:
                with mock.patch.dict("os.environ", {"IMAGE_CLEANUP_ENABLED": "false"}, clear=False):
                    app.state.scheduler.start()
                    self.assertEqual(app.state.scheduler.threads, [])
                    app.state.scheduler.stop()
            finally:
                app.state.database.dispose()

    def test_scheduler_invalid_cron_disables_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = helpers.make_app(tmp)
            try:
                with mock.patch.dict("os.environ", {
                    "IMAGE_CLEANUP_ENABLED": "true", "IMAGE_CLEANUP_CRON": "bad cron",
                }, clear=False):
                    with self.assertLogs("restaurant.scheduler", level="ERROR"):
                        app.state.scheduler.start()
                        self.assertEqual(app.state.scheduler.threads, [])
                        app.state.scheduler.stop()
            finally:
                app.state.database.dispose()

    def test_scheduler_missing_cron_errors_at_startup(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = helpers.make_app(tmp)
            try:
                with mock.patch.dict("os.environ", {"IMAGE_CLEANUP_ENABLED": "true"}, clear=False):
                    for value in (None, "   "):
                        with self.subTest(value=value):
                            if value is None:
                                os.environ.pop("IMAGE_CLEANUP_CRON", None)
                            else:
                                os.environ["IMAGE_CLEANUP_CRON"] = value
                            with self.assertRaises(ValueError):
                                app.state.scheduler.start()
                            self.assertEqual(app.state.scheduler.threads, [])
                            app.state.scheduler.stop()
            finally:
                app.state.database.dispose()

    def test_scheduler_valid_cron_starts_and_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = helpers.make_app(tmp)
            try:
                with mock.patch.dict("os.environ", {
                    "IMAGE_CLEANUP_ENABLED": "true", "IMAGE_CLEANUP_CRON": "0 3 * * *",
                }, clear=False):
                    scheduler = app.state.scheduler
                    self.assertIs(scheduler.start(), scheduler)
                    threads = scheduler.threads
                    self.assertEqual(len(threads), 1)
                    self.assertTrue(threads[0].is_alive())
                    self.assertIs(scheduler.start(), scheduler)
                    self.assertEqual(scheduler.threads, threads)
                    scheduler.stop()
                    self.assertFalse(threads[0].is_alive())
                    self.assertEqual(scheduler.threads, [])
            finally:
                app.state.database.dispose()
