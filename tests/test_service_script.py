import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ServiceScriptTests(unittest.TestCase):
    def test_proxy_ips_read_env_file_without_overriding_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text('FORWARDED_ALLOW_IPS="127.0.0.2"\n', encoding="utf-8")
            base_env = {k: v for k, v in os.environ.items() if k != "FORWARDED_ALLOW_IPS"}

            from_file = subprocess.run(
                ["bash", "-c", f'source "{ROOT / "scripts/service.sh"}"; resolve_proxy_ips "{env_file}"'],
                capture_output=True, text=True, env=base_env, timeout=10, check=True,
            ).stdout.strip()
            self.assertEqual(from_file, "127.0.0.2")

            override_env = {**base_env, "FORWARDED_ALLOW_IPS": "127.0.0.3"}
            from_env = subprocess.run(
                ["bash", "-c", f'source "{ROOT / "scripts/service.sh"}"; resolve_proxy_ips "{env_file}"'],
                capture_output=True, text=True, env=override_env, timeout=10, check=True,
            ).stdout.strip()
            self.assertEqual(from_env, "127.0.0.3")

            default_ips = subprocess.run(
                ["bash", "-c", f'source "{ROOT / "scripts/service.sh"}"; resolve_proxy_ips "{Path(tmp) / "missing.env"}"'],
                capture_output=True, text=True, env=base_env, timeout=10, check=True,
            ).stdout.strip()
            self.assertEqual(default_ips, "127.0.0.1")

            parent_var = subprocess.run(
                ["bash", "-c", (
                    f'source "{ROOT / "scripts/service.sh"}"; '
                    f'resolve_proxy_ips "{env_file}" >/dev/null; '
                    'printf "%s" "${FORWARDED_ALLOW_IPS:-UNSET}"'
                )],
                capture_output=True, text=True, env=base_env, timeout=10, check=True,
            ).stdout.strip()
            self.assertEqual(parent_var, "127.0.0.2")


if __name__ == "__main__":
    unittest.main()
