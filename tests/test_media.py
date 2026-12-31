import io
import os
import tempfile
import threading
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from PIL import Image

from app.backend.media import ImageService, ImageStore, QrService, thumb_name
from app.backend.media.image_service import MAX_CONCURRENT_DECODES

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 20
GIF_BYTES = b"GIF89a" + b"\x00" * 20
WEBP_BYTES = b"RIFF\x04\x00\x00\x00WEBP" + b"\x00" * 8


def make_png(width=120, height=80, mode="RGB", color=(180, 90, 40)):
    buf = io.BytesIO()
    Image.new(mode, (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "uploads"
        self.dir.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_magic_bytes_formats_and_rejections(self):
        for data, ext in [(PNG_BYTES, ".png"), (JPG_BYTES, ".jpg"), (GIF_BYTES, ".gif"), (WEBP_BYTES, ".webp")]:
            with self.subTest(ext=ext):
                self.assertEqual(ImageService.validate_bytes(data), ext)
        for bad in (b"", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", b"MZ\x90\x00exe", b"plain text"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ImageService.validate_bytes(bad)
        with self.assertRaises(ValueError):
            ImageService.validate_bytes(PNG_BYTES + b"0" * (ImageService.MAX_IMAGE_BYTES + 1))

    def test_save_and_remove_image_safe_names_and_limits(self):
        store = ImageStore(self.dir)
        fname = store.save(make_png())
        self.assertRegex(fname, r"^[0-9a-f]{32}\.jpg$")
        self.assertEqual(store.url(fname), f"/uploads/{fname}")
        self.assertEqual(store.url(fname, thumb=True), f"/uploads/{thumb_name(fname)}")
        with Image.open(self.dir / fname) as saved:
            self.assertEqual(saved.format, "JPEG")
            self.assertEqual(saved.size, (ImageService.CARD_SIZE, ImageService.CARD_SIZE))
        with Image.open(self.dir / thumb_name(fname)) as saved:
            self.assertEqual(saved.size, (ImageService.THUMB_SIZE, ImageService.THUMB_SIZE))
        self.assertIsNone(store.save(None))
        before = set(os.listdir(self.dir))
        with self.assertRaises(ValueError):
            store.save(b"not image")
        with self.assertRaises(ValueError):
            store.save(PNG_BYTES)
        self.assertEqual(set(os.listdir(self.dir)), before)
        with self.assertRaises(ValueError):
            store.save(make_png() + b"0" * ImageService.MAX_IMAGE_BYTES)
        self.assertEqual(set(os.listdir(self.dir)), before)

        outside = Path(self.tmp.name) / "keep.txt"
        outside.write_text("safe")
        for bad_name in (None, "../keep.txt", "..", str(outside), ""):
            store.remove(bad_name)
        self.assertTrue(outside.exists())
        store.remove(fname)
        self.assertFalse((self.dir / fname).exists())
        self.assertFalse((self.dir / thumb_name(fname)).exists())

    def test_save_crops_and_resizes_real_image_to_square_jpeg(self):
        src = Image.new("RGB", (1200, 1800), (180, 90, 40))
        buf = io.BytesIO()
        src.save(buf, format="PNG")
        store = ImageStore(self.dir)
        fname = store.save(buf.getvalue())
        self.assertRegex(fname, r"^[0-9a-f]{32}\.jpg$")
        with Image.open(self.dir / fname) as saved:
            self.assertEqual(saved.size, (ImageService.CARD_SIZE, ImageService.CARD_SIZE))

    def test_render_rejects_pixel_bomb_strips_exif_and_flattens_transparency(self):
        with mock.patch.object(ImageService, "MAX_IMAGE_PIXELS", 100):
            with self.assertRaises(ValueError):
                ImageService.render_square_jpeg(make_png(20, 20), 160)

        exif = Image.Exif()
        exif[0x0112] = 6
        buf = io.BytesIO()
        Image.new("RGB", (80, 40), (20, 200, 40)).save(buf, format="JPEG", exif=exif)
        rendered = ImageService.render_square_jpeg(buf.getvalue(), 160)
        with Image.open(io.BytesIO(rendered)) as out:
            self.assertEqual(out.size, (160, 160))
            self.assertEqual(dict(out.getexif()), {})

        rgba = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        for x in range(32, 64):
            for y in range(64):
                rgba.putpixel((x, y), (220, 20, 20, 255))
        buf = io.BytesIO()
        rgba.save(buf, format="PNG")
        rendered = ImageService.render_square_jpeg(buf.getvalue(), 160)
        with Image.open(io.BytesIO(rendered)) as out:
            self.assertEqual(out.mode, "RGB")
            left = out.getpixel((20, 80))
            right = out.getpixel((140, 80))
            self.assertGreater(min(left), 235)
            self.assertGreater(right[0], 190)
            self.assertLess(right[1], 80)

    def test_render_variants_decodes_once_for_all_sizes(self):
        from app.backend.media import image_service as image_module

        with mock.patch.object(image_module.Image, "open", wraps=Image.open) as open_spy:
            card, thumb = ImageService.render_square_jpeg_variants(make_png(), [
                (ImageService.CARD_SIZE, ImageService.CARD_QUALITY),
                (ImageService.THUMB_SIZE, ImageService.THUMB_QUALITY),
            ])
        self.assertEqual(open_spy.call_count, 1)
        with Image.open(io.BytesIO(card)) as out:
            self.assertEqual(out.size, (ImageService.CARD_SIZE, ImageService.CARD_SIZE))
        with Image.open(io.BytesIO(thumb)) as out:
            self.assertEqual(out.size, (ImageService.THUMB_SIZE, ImageService.THUMB_SIZE))

    def test_image_decode_queue_allows_two_and_waits_for_third(self):
        data = make_png(320, 240)
        active = 0
        peak = 0
        entered = 0
        errors = []
        two_active = threading.Event()
        release = threading.Event()
        guard = threading.Lock()
        original = ImageService._to_rgb

        def slow_to_rgb(image):
            nonlocal active, peak, entered
            with guard:
                active += 1
                entered += 1
                peak = max(peak, active)
                if active == MAX_CONCURRENT_DECODES:
                    two_active.set()
            try:
                release.wait(timeout=3)
                return original(image)
            finally:
                with guard:
                    active -= 1

        started_third = threading.Event()

        def worker(third=False):
            if third:
                started_third.set()
            try:
                ImageService.render_square_jpeg(data, 160)
            except BaseException as exc:
                errors.append(exc)

        with mock.patch.object(ImageService, "_to_rgb", staticmethod(slow_to_rgb)):
            workers = [threading.Thread(target=worker) for _ in range(2)]
            workers[0].start()
            workers[1].start()
            self.assertTrue(two_active.wait(timeout=3), "two decodes should run concurrently")
            workers.append(threading.Thread(target=worker, kwargs={"third": True}))
            workers[2].start()
            self.assertTrue(started_third.wait(timeout=3))
            time.sleep(0.1)
            self.assertEqual(peak, 2)
            self.assertEqual(active, 2)
            self.assertEqual(entered, 2)
            release.set()
            for thread in workers:
                thread.join(timeout=3)
                self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(peak, 2)
        self.assertEqual(entered, 3)

    def test_qr_svg_well_formed_xml(self):
        svg = QrService.svg("http://192.168.1.10:8000/t/some-token")
        self.assertIsInstance(svg, str)
        self.assertIn("<svg", svg)
        root = ET.fromstring(svg)
        self.assertTrue(root.tag.endswith("svg"))

    def test_image_remove_failure_is_logged(self):
        class FailingStorage:
            name = "local"

            def delete(self, filename):
                raise OSError("disk full")

        store = ImageStore(self.dir)
        store.storage = FailingStorage()
        filename = "a" * 32 + ".jpg"
        with self.assertLogs("restaurant.media", level="WARNING") as logs:
            store.remove(filename)
        output = "\n".join(logs.output)
        self.assertIn("image_delete_failed adapter=local", output)
        self.assertIn("disk full", output)

    def test_local_list_files_failure_is_logged_and_returns_empty(self):
        from app.backend.media.local_disk_storage import LocalDiskStorage

        storage = LocalDiskStorage(self.dir)
        with mock.patch.object(Path, "iterdir", side_effect=OSError("permission denied")):
            with self.assertLogs("restaurant.media", level="WARNING") as logs:
                self.assertEqual(storage.list_files(), [])
        output = "\n".join(logs.output)
        self.assertIn("local_list_failed", output)
        self.assertIn("permission denied", output)


if __name__ == "__main__":
    unittest.main()
