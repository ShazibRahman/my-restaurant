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

    def test_workers_resolution_env_file_precedence_and_memory_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            base_env = {
                key: value for key, value in os.environ.items()
                if key not in ("FORWARDED_ALLOW_IPS", "UVICORN_WORKERS", "RATE_LIMIT_BACKEND", "JOB_LOCK_BACKEND")
            }

            def run(script, env=None):
                return subprocess.run(
                    ["bash", "-c", script],
                    capture_output=True, text=True, env=env or base_env, timeout=10,
                )

            env_file.write_text("UVICORN_WORKERS=2\nRATE_LIMIT_BACKEND=redis\n", encoding="utf-8")
            result = run(
                f'source "{ROOT / "scripts/service.sh"}"; resolve_workers "{env_file}"'
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "2")

            env = {**base_env, "UVICORN_WORKERS": "1", "RATE_LIMIT_BACKEND": "memory"}
            result = run(
                f'source "{ROOT / "scripts/service.sh"}"; resolve_workers "{env_file}"', env
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "1")

            env_file.write_text("UVICORN_WORKERS=2\nRATE_LIMIT_BACKEND=memory\nJOB_LOCK_BACKEND=redis\n", encoding="utf-8")
            result = run(
                f'source "{ROOT / "scripts/service.sh"}"; resolve_workers "{env_file}"',
                {**base_env, "RATE_LIMIT_BACKEND": "memory"},
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("RATE_LIMIT_BACKEND=redis", result.stderr)

            for bad in ("0", "abc", "-1", "2 0"):
                env_file.write_text(f'UVICORN_WORKERS="{bad}"\nRATE_LIMIT_BACKEND=redis\n', encoding="utf-8")
                result = run(
                    f'source "{ROOT / "scripts/service.sh"}"; resolve_workers "{env_file}"'
                )
                self.assertNotEqual(result.returncode, 0, bad)
                self.assertIn("Invalid UVICORN_WORKERS", result.stderr)

    def test_status_stop_do_not_validate_worker_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp_root = Path(tmp)
            scripts = temp_root / "scripts"
            scripts.mkdir()
            script = scripts / "service.sh"
            script.write_text((ROOT / "scripts/service.sh").read_text(encoding="utf-8"), encoding="utf-8")
            env = {
                **os.environ,
                "UVICORN_WORKERS": "0",
                "RATE_LIMIT_BACKEND": "memory",
            }
            status_result = subprocess.run(
                ["bash", str(script), "status"], capture_output=True, text=True, env=env, timeout=10
            )
            self.assertNotIn("Invalid UVICORN_WORKERS", status_result.stderr)
            self.assertIn("stopped", status_result.stdout)
            stop_result = subprocess.run(
                ["bash", str(script), "stop"], capture_output=True, text=True, env=env, timeout=10
            )
            self.assertEqual(stop_result.returncode, 0, stop_result.stderr)
            self.assertNotIn("Invalid UVICORN_WORKERS", stop_result.stderr)
            start_result = subprocess.run(
                ["bash", str(script), "start"], capture_output=True, text=True, env=env, timeout=10
            )
            self.assertNotEqual(start_result.returncode, 0)
            self.assertIn("Invalid UVICORN_WORKERS", start_result.stderr)


if __name__ == "__main__":
    unittest.main()
