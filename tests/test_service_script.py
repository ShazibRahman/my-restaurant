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

    def test_start_runs_frozen_uv_sync_but_status_and_stop_do_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp_root = Path(tmp)
            scripts = temp_root / "scripts"
            scripts.mkdir()
            script = scripts / "service.sh"
            script.write_text((ROOT / "scripts/service.sh").read_text(encoding="utf-8"), encoding="utf-8")
            (temp_root / "pyproject.toml").write_text("[project]\nname = \"fake\"\n", encoding="utf-8")
            (temp_root / "uv.lock").write_text("", encoding="utf-8")
            fake_bin = temp_root / "bin"
            fake_bin.mkdir()
            log = temp_root / "uv.log"
            fake_uv = fake_bin / "uv"
            fake_uv.write_text(
                "#!/bin/sh\n"
                f"printf '%s\\n' \"$*\" >> \"{log}\"\n"
                "exit 0\n",
                encoding="utf-8",
            )
            fake_uv.chmod(0o755)
            env = {
                **os.environ,
                "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
                "UVICORN_WORKERS": "0",
                "RATE_LIMIT_BACKEND": "memory",
            }
            for action in ("status", "stop"):
                subprocess.run(
                    ["bash", str(script), action],
                    capture_output=True, text=True, env=env, timeout=10,
                )
            self.assertFalse(log.exists())
            start_result = subprocess.run(
                ["bash", str(script), "start"],
                capture_output=True, text=True, env=env, timeout=10,
            )
            self.assertNotEqual(start_result.returncode, 0)
            self.assertIn("Invalid UVICORN_WORKERS", start_result.stderr)
            self.assertIn("sync --frozen", log.read_text(encoding="utf-8"))

    def test_service_command_disables_uvicorn_server_header(self):
        self.assertIn("--no-server-header", (ROOT / "scripts/service.sh").read_text(encoding="utf-8"))

    def test_start_status_stop_with_fake_uvicorn(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp_root = Path(tmp)
            scripts = temp_root / "scripts"
            scripts.mkdir()
            script = scripts / "service.sh"
            script.write_text((ROOT / "scripts/service.sh").read_text(encoding="utf-8"), encoding="utf-8")
            uvicorn = temp_root / ".venv" / "bin" / "uvicorn"
            uvicorn.parent.mkdir(parents=True)
            uvicorn.write_text(
                "#!/bin/sh\n"
                "echo fake-uvicorn-started\n"
                "while true; do sleep 1; done\n",
                encoding="utf-8",
            )
            uvicorn.chmod(0o755)
            env = {
                **os.environ,
                "UVICORN_WORKERS": "1",
                "RATE_LIMIT_BACKEND": "memory",
            }
            env.pop("FORWARDED_ALLOW_IPS", None)
            try:
                started = subprocess.run(
                    ["bash", str(script), "start"],
                    cwd=temp_root, capture_output=True, text=True, env=env, timeout=15,
                )
                self.assertEqual(started.returncode, 0, started.stderr)
                self.assertIn("started", started.stdout)
                status = subprocess.run(
                    ["bash", str(script), "status"],
                    cwd=temp_root, capture_output=True, text=True, env=env, timeout=15,
                )
                self.assertEqual(status.returncode, 0, status.stderr)
                self.assertIn("running", status.stdout)
                log = temp_root / "data" / "logs" / "startup.log"
                self.assertIn("fake-uvicorn-started", log.read_text(encoding="utf-8"))
                self.assertEqual(os.stat(log).st_mode & 0o777, 0o600)
            finally:
                stopped = subprocess.run(
                    ["bash", str(script), "stop"],
                    cwd=temp_root, capture_output=True, text=True, env=env, timeout=15,
                )
            self.assertEqual(stopped.returncode, 0, stopped.stderr)
            self.assertIn("stopped", stopped.stdout)

    def test_watchdog_identity_rejects_decoy_and_rotates_startup_log(self):
        script = ROOT / "scripts/service.sh"
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "startup.log"
            log.write_text("x" * 20, encoding="utf-8")
            log.chmod(0o644)
            rotated = subprocess.run(
                ["bash", "-c", (
                    f'source "{script}"; rotate_startup_log "{log}" 10; '
                    f'printf "%s %s\\n" "$(stat -c %a "{log}")" "$(stat -c %s "{log}")"'
                )],
                capture_output=True, text=True, timeout=10, check=True,
            ).stdout.strip()
            self.assertEqual(rotated, "600 0")
            self.assertEqual((Path(tmp) / "startup.log.1").read_text(encoding="utf-8"), "x" * 20)
            self.assertEqual(os.stat(Path(tmp) / "startup.log.1").st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(log).st_mode & 0o777, 0o600)

        decoy = subprocess.Popen(
            [
                "bash", "-c", "while true; do sleep 5; done", "_",
                str(ROOT), str(ROOT / "data/logs/startup.log"),
                str(ROOT / ".venv/bin/uvicorn"), "main:app",
                "--host", "0.0.0.0", "--port", "8765",
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            result = subprocess.run(
                ["bash", "-c", (
                    f'source "{script}"; '
                    f'if is_watchdog_process {decoy.pid}; then echo WATCHDOG; else echo NO_WATCHDOG; fi; '
                    f'if is_our_process {decoy.pid}; then echo SERVICE; else echo NO_SERVICE; fi'
                )],
                capture_output=True, text=True, timeout=10, check=True,
            ).stdout.strip().splitlines()
            self.assertEqual(result, ["NO_WATCHDOG", "NO_SERVICE"])
        finally:
            decoy.terminate()
            decoy.wait(timeout=5)

    def test_first_run_recomputes_proxy_ips_after_fake_uv_sync_creates_venv(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp_root = Path(tmp)
            scripts = temp_root / "scripts"
            scripts.mkdir()
            script = scripts / "service.sh"
            script.write_text((ROOT / "scripts/service.sh").read_text(encoding="utf-8"), encoding="utf-8")
            (temp_root / "pyproject.toml").write_text("[project]\nname = \"fake\"\n", encoding="utf-8")
            (temp_root / "uv.lock").write_text("", encoding="utf-8")
            (temp_root / ".env").write_text(
                "FORWARDED_ALLOW_IPS=10.9.8.7\nUVICORN_WORKERS=0\nRATE_LIMIT_BACKEND=memory\n",
                encoding="utf-8",
            )
            fake_bin = temp_root / "bin"
            fake_bin.mkdir()
            fake_uv = fake_bin / "uv"
            fake_uv.write_text(
                "#!/bin/sh\n"
                "mkdir -p .venv/bin\n"
                "cat > .venv/bin/python <<'PYEOF'\n"
                "#!/bin/sh\n"
                "cat >/dev/null\n"
                "case \"$3\" in\n"
                "  UVICORN_WORKERS) echo 0 ;;\n"
                "  RATE_LIMIT_BACKEND) echo memory ;;\n"
                "  *) echo 10.9.8.7 ;;\n"
                "esac\n"
                "PYEOF\n"
                "chmod +x .venv/bin/python\n",
                encoding="utf-8",
            )
            fake_uv.chmod(0o755)
            env = {
                **os.environ,
                "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
                "FORWARDED_ALLOW_IPS": "",
                "UVICORN_WORKERS": "",
                "RATE_LIMIT_BACKEND": "",
            }
            env.pop("FORWARDED_ALLOW_IPS", None)
            env.pop("UVICORN_WORKERS", None)
            env.pop("RATE_LIMIT_BACKEND", None)
            result = subprocess.run(
                [
                    "bash", "-c",
                    f'source "{script}"; rc=0; start || rc=$?; '
                    'printf "PROXY_IPS=%s rc=%s\\n" "$PROXY_IPS" "$rc"',
                ],
                capture_output=True, text=True, env=env, timeout=10,
            )
            self.assertIn("PROXY_IPS=10.9.8.7", result.stdout)
            self.assertIn("rc=1", result.stdout)


if __name__ == "__main__":
    unittest.main()
