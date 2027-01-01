import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image

import tests.helpers as helpers
from app.backend.media import ImageService, ImageStore, S3ImageService, is_valid_image_name, thumb_name
from app.backend.schemas import CategoryIn
from app.backend.services import MenuService
from app.backend.config.s3 import build_s3_image_service


def make_png(width=320, height=180, color=(200, 80, 40, 255)):
    buf = io.BytesIO()
    Image.new("RGBA", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


class FakeS3Client:
    def __init__(self, fail_contains=None, fail_delete=False):
        self.puts = []
        self.deletes = []
        self.fail_contains = fail_contains
        self.fail_delete = fail_delete

    def put_object(self, **kwargs):
        self.puts.append(kwargs)
        if self.fail_contains and self.fail_contains in kwargs["Key"]:
            raise RuntimeError("storage down")

    def delete_object(self, **kwargs):
        self.deletes.append(kwargs["Key"])
        if self.fail_delete:
            raise RuntimeError("delete failed")


class S3ImageServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.client = FakeS3Client()
        self.svc = S3ImageService(
            endpoint_url="https://s3.example.test",
            bucket="menu-images",
            access_key="test-access-key",
            secret_key="test-secret-key",
            client=self.client,
        )
        self.store = ImageStore(Path(self.tmp.name) / "uploads", s3=self.svc)

    def test_upload_stores_resized_card_and_thumb_with_random_names(self):
        data = make_png(600, 400)
        filename = self.store.save(data)
        self.assertRegex(filename, r"^[0-9a-f]{32}\.jpg$")
        thumb = thumb_name(filename)
        self.assertEqual(thumb, filename[:-4] + "-thumb.jpg")
        self.assertEqual([p["Key"] for p in self.client.puts], [filename, thumb])
        for put, size in zip(self.client.puts, (480, 160)):
            self.assertEqual(put["Bucket"], "menu-images")
            self.assertEqual(put["ContentType"], "image/jpeg")
            self.assertEqual(put["CacheControl"], "public, max-age=31536000, immutable")
            with Image.open(io.BytesIO(put["Body"])) as image:
                self.assertEqual(image.format, "JPEG")
                self.assertEqual(image.size, (size, size))
                self.assertEqual(image.mode, "RGB")

        second = self.store.save(data)
        self.assertNotEqual(filename, second)
        self.assertEqual(self.store.url(filename), f"https://s3.example.test/menu-images/{filename}")
        self.assertEqual(self.store.url(filename, thumb=True),
                         f"https://s3.example.test/menu-images/{thumb}")
        self.assertEqual(self.svc.origins(), ["https://s3.example.test"])

    def test_upload_rejects_invalid_oversized_and_cleans_up_partial_failure(self):
        with self.assertRaises(ValueError):
            self.store.save(b"not an image")
        with self.assertRaises(ValueError):
            self.store.save(b"\x89PNG\r\n\x1a\n" + b"0" * ImageService.MAX_IMAGE_BYTES)
        self.assertEqual(self.client.puts, [])

        self.client.fail_contains = "-thumb"
        with self.assertRaises(RuntimeError):
            self.store.save(make_png())
        uploaded = self.client.puts[0]["Key"]
        self.assertIn(uploaded, self.client.deletes)
        self.assertIn(thumb_name(uploaded), self.client.deletes)

    def test_remove_deletes_both_variants_and_ignores_bad_names(self):
        filename = "a" * 32 + ".jpg"
        self.store.remove(filename)
        self.assertEqual(
            self.client.deletes,
            [filename, "a" * 32 + "-thumb.jpg"],
        )
        self.client.deletes.clear()
        for bad in (None, "", "../x.jpg", "g" * 32 + ".jpg"):
            self.store.remove(bad)
        self.assertEqual(self.client.deletes, [])
        for bad in (None, "", "../evil.jpg", "a" * 32 + ".svg", "g" * 32 + ".jpg"):
            self.assertFalse(is_valid_image_name(bad))
        self.assertTrue(is_valid_image_name(filename))

    def test_remove_is_best_effort_when_delete_raises(self):
        svc = S3ImageService(
            endpoint_url="https://s3.example.test", bucket="menu-images",
            access_key="test-access-key", secret_key="test-secret-key",
            client=FakeS3Client(fail_delete=True),
        )
        store = ImageStore(Path(self.tmp.name) / "uploads2", s3=svc)
        store.remove("a" * 32 + ".jpg")

    def test_prefix_scopes_keys_urls_and_deletes(self):
        client = FakeS3Client()
        svc = S3ImageService(
            endpoint_url="https://s3.example.test", bucket="menu-images",
            access_key="test-access-key", secret_key="test-secret-key",
            prefix="/local/", client=client,
        )
        store = ImageStore(Path(self.tmp.name) / "uploads", s3=svc)
        filename = store.save(make_png())
        self.assertEqual([p["Key"] for p in client.puts],
                         [f"local/{filename}", f"local/{thumb_name(filename)}"])
        self.assertEqual(store.url(filename),
                         f"https://s3.example.test/menu-images/local/{filename}")
        store.remove(filename)
        self.assertEqual(client.deletes, [f"local/{filename}", f"local/{thumb_name(filename)}"])


class S3ConfigTests(unittest.TestCase):
    BASE_ENV = {
        "S3_BASE_URL": "https://s3.example.test",
        "S3_BUCKET": "menu-bucket",
        "S3_ACCESS_KEY": "access",
        "S3_SECRET_KEY": "secret",
    }

    def test_env_wiring_and_incomplete_config(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(build_s3_image_service())

        with mock.patch.dict(os.environ, self.BASE_ENV, clear=True):
            svc = build_s3_image_service()
            self.assertIsInstance(svc, S3ImageService)
            self.assertEqual(svc.public_base_url, "https://s3.example.test/menu-bucket")
            self.assertEqual(svc.bucket, "menu-bucket")

        with mock.patch.dict(os.environ, {**self.BASE_ENV, "S3_PUBLIC_BASE_URL": "https://cdn.example.test/menu"}, clear=True):
            svc = build_s3_image_service()
            self.assertEqual(svc.public_base_url, "https://cdn.example.test/menu")

        with mock.patch.dict(os.environ, {**self.BASE_ENV, "S3_PREFIX": "/local/"}, clear=True):
            svc = build_s3_image_service()
            self.assertEqual(svc.prefix, "local")
            self.assertEqual(svc.url("a" * 32 + ".jpg"),
                             f"https://s3.example.test/menu-bucket/local/{'a' * 32}.jpg")

        for missing in self.BASE_ENV:
            env = {k: v for k, v in self.BASE_ENV.items() if k != missing}
            with mock.patch.dict(os.environ, env, clear=True), self.subTest(missing=missing):
                with self.assertRaises(RuntimeError):
                    build_s3_image_service()


class FakeS3ImageService:
    name = "s3"
    endpoint_url = "https://s3.example.test"
    public_base_url = "https://cdn.example.test/menu-bucket"

    def __init__(self):
        self.puts = []
        self.deleted = []
        self.files = []
        self.fail_upload = None
        self.fail_remove = False

    def put(self, filename, data):
        if self.fail_upload:
            raise self.fail_upload
        self.puts.append((filename, data))

    def delete(self, filename):
        self.deleted.append(filename)
        if self.fail_remove:
            raise RuntimeError("delete failed")

    def list_files(self):
        return list(self.files)

    def url(self, filename, *, thumb=False):
        name = thumb_name(filename) if thumb else filename
        return f"{self.public_base_url}/{name}"

    def origins(self):
        return ["https://s3.example.test", "https://cdn.example.test"]


class S3UploadRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = FakeS3ImageService()
        self.app, self.root = helpers.make_app(self.tmp.name, s3_image_service=self.fake)
        self.ids = helpers.seed_menu_and_table(self.app)
        self._clients = []

    def tearDown(self):
        for c in self._clients:
            c.close()
        self.app.state.database.dispose()
        self.tmp.cleanup()

    def client(self):
        c = helpers.test_client(self.app)
        self._clients.append(c)
        return c

    def admin(self):
        c = self.client()
        helpers.login_admin(c)
        return c

    def test_s3_upload_resizes_stores_and_renders_variants(self):
        admin = self.admin()
        html = admin.get("/admin/menu").text
        self.assertIn('enctype="multipart/form-data"', html)
        self.assertIn('name="image"', html)
        self.assertNotIn("menu_upload.js", html)
        self.assertNotIn("/uploads/presign", html)

        png = make_png()
        r = admin.post("/admin/items", data={
            "category_id": str(self.ids["main_id"]), "name": "S3 Dish", "price": "12.50",
            "is_available": "on",
        }, files={"image": ("photo.png", png, "image/png")}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(len(self.fake.puts), 2)
        key, card_data = self.fake.puts[0]
        self.assertEqual(self.fake.puts[1][0], thumb_name(key))
        self.assertRegex(key, r"^[0-9a-f]{32}\.jpg$")
        self.assertTrue(card_data.startswith(b"\xff\xd8\xff"))
        with self.app.state.database.new_session() as s:
            item = next(i for c in MenuService(s).get_menu(include_hidden=True) for i in c.items if i.name == "S3 Dish")
            self.assertEqual(item.image_file, key)

        admin_html = admin.get("/admin/menu").text
        thumb = thumb_name(key)
        self.assertIn(f'src="{self.fake.public_base_url}/{thumb}"', admin_html)
        self.assertIn("img-src 'self' data: https://s3.example.test https://cdn.example.test",
                      admin.get("/admin/menu").headers.get("content-security-policy", ""))
        self.assertNotIn("connect-src 'self' https://s3.example.test",
                         admin.get("/admin/menu").headers.get("content-security-policy", ""))

        customer = self.client()
        helpers.scan_table(customer, self.ids["qr_token"])
        menu_html = customer.get("/menu").text
        self.assertIn(f'src="{self.fake.public_base_url}/{key}"', menu_html)

    def test_invalid_and_oversized_images_are_rejected(self):
        admin = self.admin()
        r = admin.post("/admin/items", data={
            "category_id": str(self.ids["main_id"]), "name": "Bad", "price": "1.00",
        }, files={"image": ("evil.png", b"#!not an image", "image/png")}, follow_redirects=False)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.fake.puts, [])
        r = admin.post("/admin/items", data={
            "category_id": str(self.ids["main_id"]), "name": "Bad 2", "price": "1.00",
        }, files={"image": ("big.png", make_png() + b"0" * ImageService.MAX_IMAGE_BYTES, "image/png")},
            follow_redirects=False)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.fake.puts, [])
        with self.app.state.database.new_session() as s:
            names = {i.name for c in MenuService(s).get_menu(include_hidden=True) for i in c.items}
        self.assertNotIn("Bad", names)
        self.assertNotIn("Bad 2", names)

    def test_updating_removing_and_deleting_cleans_up_s3_variants(self):
        admin = self.admin()
        r = admin.post("/admin/items", data={
            "category_id": str(self.ids["main_id"]), "name": "Managed", "price": "5.00",
        }, files={"image": ("one.png", make_png(), "image/png")}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        first = self.fake.puts[0][0]
        with self.app.state.database.new_session() as s:
            item_id = next(i.id for c in MenuService(s).get_menu(include_hidden=True) for i in c.items if i.name == "Managed")

        r = admin.post(f"/admin/items/{item_id}/update", data={
            "category_id": str(self.ids["main_id"]), "name": "Managed", "price": "5.00",
        }, files={"image": ("two.png", make_png(), "image/png")}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        second = self.fake.puts[2][0]
        self.assertNotEqual(first, second)
        self.assertEqual(self.fake.deleted, [first, thumb_name(first)])

        r = admin.post(f"/admin/items/{item_id}/update", data={
            "category_id": str(self.ids["main_id"]), "name": "Managed", "price": "5.00",
            "remove_image": "on",
        }, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.fake.deleted, [
            first, thumb_name(first), second, thumb_name(second),
        ])
        with self.app.state.database.new_session() as s:
            item = next(i for c in MenuService(s).get_menu(include_hidden=True) for i in c.items if i.id == item_id)
            self.assertIsNone(item.image_file)

        admin.post(f"/admin/items/{item_id}/update", data={
            "category_id": str(self.ids["main_id"]), "name": "Managed", "price": "5.00",
        }, files={"image": ("three.png", make_png(), "image/png")}, follow_redirects=False)
        third = self.fake.puts[4][0]
        admin.post(f"/admin/items/{item_id}/delete", follow_redirects=False)
        self.assertIn(third, self.fake.deleted)
        self.assertIn(thumb_name(third), self.fake.deleted)

    def test_upload_failure_and_db_failure_cleanup(self):
        admin = self.admin()
        self.fake.fail_upload = RuntimeError("storage down")
        with self.assertLogs("restaurant.menu", level="INFO") as logs:
            r = admin.post("/admin/items", data={
                "category_id": str(self.ids["main_id"]), "name": "Failed Upload", "price": "1.00",
            }, files={"image": ("x.png", make_png(), "image/png")}, follow_redirects=False)
        self.assertEqual(r.status_code, 502)
        self.assertIn("menu_item_create_failed", "\n".join(logs.output))
        self.assertEqual(self.fake.puts, [])
        with self.app.state.database.new_session() as s:
            names = {i.name for c in MenuService(s).get_menu(include_hidden=True) for i in c.items}
            self.assertNotIn("Failed Upload", names)

        self.fake.fail_upload = None
        r = admin.post("/admin/items", data={
            "category_id": "999999", "name": "Bad Category", "price": "1.00",
        }, files={"image": ("x.png", make_png(), "image/png")}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("err=", r.headers["location"])
        uploaded_key = self.fake.puts[0][0]
        self.assertIn(uploaded_key, self.fake.deleted)
        self.assertIn(thumb_name(uploaded_key), self.fake.deleted)
        with self.app.state.database.new_session() as s:
            names = {i.name for c in MenuService(s).get_menu(include_hidden=True) for i in c.items}
            self.assertNotIn("Bad Category", names)

    def test_category_delete_and_best_effort_remove_cleanup(self):
        admin = self.admin()
        with self.app.state.database.new_session() as s:
            menus = MenuService(s, self.app.state.image_store)
            cid = menus.save_category(CategoryIn(name="Temporary", sort_order=99))
            menus.save_item(
                __import__("app.backend.schemas", fromlist=["ItemIn"]).ItemIn(
                    category_id=cid, name="Temp Photo", price="1.00"
                ),
                image_data=make_png(),
            )
            key = next(i.image_file for c in menus.get_menu(include_hidden=True) if c.id == cid for i in c.items)
        self.fake.fail_remove = True
        r = admin.post(f"/admin/categories/{cid}/delete", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn(key, self.fake.deleted)
        self.assertIn(thumb_name(key), self.fake.deleted)

    def test_local_fallback_rejects_corrupt_image(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        app, _root = helpers.make_app(other.name)
        try:
            c = helpers.test_client(app)
            c.post("/admin/login", data={"username": "admin", "password": "s3cretpass"}, follow_redirects=False)
            r = c.post("/admin/items", data={
                "category_id": str(self.ids["main_id"]), "name": "Corrupt", "price": "1.00",
            }, files={"image": ("bad.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 32, "image/png")},
                follow_redirects=False)
            self.assertEqual(r.status_code, 400)
            c.close()
        finally:
            app.state.database.dispose()
