"""Spawn a disposable local Redis-compatible server for integration tests."""

import shutil
import socket
import subprocess
import tempfile
import time

import redis


class LocalRedis:
    """Start redis-server or valkey-server on a free localhost port."""

    def __init__(self, *, maxmemory: str = "32mb"):
        self.binary = shutil.which("redis-server") or shutil.which("valkey-server")
        if not self.binary:
            raise RuntimeError("redis-server or valkey-server is required for Redis tests")
        self.maxmemory = maxmemory
        self.tmp = tempfile.TemporaryDirectory(prefix="my-restaurant-redis-")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.url = f"redis://127.0.0.1:{self.port}/0"
        self.process = None

    def start(self):
        self.process = subprocess.Popen(
            [
                self.binary,
                "--bind", "127.0.0.1",
                "--port", str(self.port),
                "--save", "",
                "--appendonly", "no",
                "--dir", self.tmp.name,
                "--maxmemory", self.maxmemory,
                "--maxmemory-policy", "noeviction",
                "--loglevel", "warning",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 5
        client = redis.Redis.from_url(self.url, socket_timeout=0.2, socket_connect_timeout=0.2)
        while time.monotonic() < deadline:
            try:
                if client.ping():
                    client.close()
                    return self
            except Exception:
                time.sleep(0.05)
        self.stop()
        raise RuntimeError("local Redis server did not start")

    def _terminate(self):
        if self.process is not None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
            self.process = None

    def stop(self):
        self._terminate()
        self.tmp.cleanup()

    def restart(self):
        """Restart the server on the same URL with empty state."""
        self._terminate()
        return self.start()

    def restart_empty(self):
        self.stop()
        self.tmp = tempfile.TemporaryDirectory(prefix="my-restaurant-redis-")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.url = f"redis://127.0.0.1:{self.port}/0"
        return self.start()
