import fcntl
import io
import os
import tempfile
import time
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from PIL import Image

import tests.helpers as helpers
from app.backend.media import ImageStore, S3ImageService, thumb_name
from app.backend.services import cleanup_orphan_images
from app.backend.services.image_cleanup import (
    parse_cleanup_cron,
    seconds_until_next_run,
    start_image_cleanup_scheduler,
    stop_image_cleanup_scheduler,
)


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
    def test_cron_parsing_and_next_run_time(self):
        self.assertEqual(parse_cleanup_cron("0 3 * * *"), "0 3 * * *")
        self.assertEqual(parse_cleanup_cron(None), "0 3 * * *")
        self.assertEqual(parse_cleanup_cron(""), "0 3 * * *")
        self.assertEqual(parse_cleanup_cron("   "), "0 3 * * *")
        for bad in ("not-a-cron", "* * *", "61 3 * * *",
                    "0 3 * * * *", "0 0 3 * * *", "@daily"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_cleanup_cron(bad)
        now = datetime(2026, 12, 29, 2, 0, 0)
        self.assertEqual(seconds_until_next_run("0 3 * * *", now), 3600)
        now = datetime(2026, 12, 29, 4, 0, 0)
        self.assertEqual(seconds_until_next_run("0 3 * * *", now), 23 * 3600)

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

    def test_cleanup_skips_when_lock_is_held_by_another_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, _root = helpers.make_app(tmp)
            try:
                orphan = app.state.upload_dir / ("c" * 32 + ".jpg")
                orphan.write_bytes(b"image")
                lock_path = Path(app.state.database.db_path).with_name("image_cleanup.lock")
                with open(lock_path, "w") as lock_file:
                    fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    result = cleanup_orphan_images(app)
                self.assertTrue(result.get("skipped"))
                self.assertEqual(result["removed"], 0)
                self.assertTrue(orphan.exists())
            finally:
                app.state.database.dispose()

    def test_scheduler_disabled_returns_none(self):
        with mock.patch.dict("os.environ", {"IMAGE_CLEANUP_ENABLED": "false"}, clear=False):
            self.assertIsNone(start_image_cleanup_scheduler(object()))

    def test_scheduler_invalid_cron_disables_cleanup(self):
        app = types.SimpleNamespace(state=types.SimpleNamespace())
        with mock.patch.dict("os.environ", {
            "IMAGE_CLEANUP_ENABLED": "true", "IMAGE_CLEANUP_CRON": "bad cron",
        }, clear=False):
            self.assertIsNone(start_image_cleanup_scheduler(app))

    def test_scheduler_blank_cron_uses_default(self):
        app = types.SimpleNamespace(state=types.SimpleNamespace())
        with mock.patch.dict("os.environ", {
            "IMAGE_CLEANUP_ENABLED": "true", "IMAGE_CLEANUP_CRON": "   ",
        }, clear=False):
            thread = start_image_cleanup_scheduler(app)
            try:
                self.assertIsNotNone(thread)
            finally:
                stop_image_cleanup_scheduler(app)

    def test_scheduler_start_is_idempotent_and_stoppable(self):
        app = types.SimpleNamespace(state=types.SimpleNamespace())
        with mock.patch.dict("os.environ", {
            "IMAGE_CLEANUP_ENABLED": "true", "IMAGE_CLEANUP_CRON": "0 3 * * *",
        }, clear=False):
            thread = start_image_cleanup_scheduler(app)
            try:
                self.assertIsNotNone(thread)
                self.assertTrue(thread.is_alive())
                self.assertIs(start_image_cleanup_scheduler(app), thread)
            finally:
                stop_image_cleanup_scheduler(app)
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
            self.assertIsNone(app.state.image_cleanup_thread)
