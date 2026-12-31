import tempfile
import unittest
from pathlib import Path

from app.backend.locks import FileJobLock, JobLock


class JobLockContractTests(unittest.TestCase):
    def test_job_lock_is_abstract_and_adapters_inherit_it(self):
        with self.assertRaises(TypeError):
            JobLock()
        self.assertTrue(issubclass(FileJobLock, JobLock))


class FileJobLockTests(unittest.TestCase):
    def test_second_instance_cannot_acquire_and_release_allows_next(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            first = FileJobLock(path)
            second = FileJobLock(path)
            self.assertTrue(first.acquire("image_cleanup"))
            self.assertFalse(second.acquire("image_cleanup"))
            self.assertTrue((path / "image_cleanup.lock").exists())
            first.release("image_cleanup")
            self.assertTrue(second.acquire("image_cleanup"))
            second.release("image_cleanup")

    def test_different_names_are_independent_and_double_release_is_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = FileJobLock(Path(tmp) / "missing" / "locks")
            self.assertTrue(lock.acquire("one"))
            self.assertTrue(lock.acquire("two"))
            lock.release("one")
            lock.release("one")
            self.assertTrue(lock.acquire("one"))
            lock.release("two")
            lock.release("one")


if __name__ == "__main__":
    unittest.main()
