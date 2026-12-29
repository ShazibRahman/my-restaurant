import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.main import load_env_file


class EnvFileTests(unittest.TestCase):
    def test_loads_values_without_overriding_existing_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                'RESTAURANT_TEST_A=from-file\n'
                'RESTAURANT_TEST_B=from-file\n'
                'RESTAURANT_TEST_QUOTED="hello world"\n'
            )
            with mock.patch.dict(os.environ, {"RESTAURANT_TEST_B": "from-env"}, clear=True):
                load_env_file(env_file)
                self.assertEqual(os.environ["RESTAURANT_TEST_A"], "from-file")
                self.assertEqual(os.environ["RESTAURANT_TEST_B"], "from-env")
                self.assertEqual(os.environ["RESTAURANT_TEST_QUOTED"], "hello world")

    def test_missing_env_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            load_env_file(Path(tmp) / "missing.env")


if __name__ == "__main__":
    unittest.main()
