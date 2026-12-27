"""Helpers for the tests that start real krabice. Run them as an ordinary user, never as root.

Every test file gets its own folder with its own settings, data and projects, so the real krabice
of the user are never touched. Everything is removed afterwards.
"""

import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parent.parent
MARKER = "PRIVATE-MARKER-7f3a"
os.environ["PATH"] += ":/usr/sbin"


def run(*command, env=None, stdin="", timeout=100):
    return subprocess.run([str(c) for c in command], input=stdin, capture_output=True, text=True,
                          timeout=timeout, env=env)


def wait_until(check, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.2)
    return False


class World:
    def __init__(self):
        self.id, self.source = secrets.token_hex(3), SOURCE
        self.root = Path.home().resolve() / f"krabice-test-{self.id}"
        self.work = self.root / "work"
        self.work.mkdir(parents=True)
        self.env = {**os.environ, "XDG_CONFIG_HOME": str(self.root / "config"), "XDG_DATA_HOME": str(self.root / "data")}
        # Podman follows XDG_DATA_HOME too. Keep its usual storage, so the base isn't built again.
        storage = self.root / "storage.conf"
        usual = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "containers/storage"
        storage.write_text(f'[storage]\ndriver = "overlay"\nrootless_storage_path = "{usual}"\n')
        self.env["CONTAINERS_STORAGE_CONF"] = str(storage)
        for name in ("DISPLAY", "WAYLAND_DISPLAY"):
            self.env.pop(name, None)
        self.names = []
        # Only the tests that need agents and tools download them.
        defaults = self.root / "config/krabice/config.toml"
        defaults.parent.mkdir(parents=True)
        defaults.write_text("agents = []\n[tools]\ntemplates = []\n")

    def folder(self, name, **files):
        path = self.work / name
        path.mkdir(parents=True)
        for file, text in files.items():
            (path / file).write_text(text)
        return path

    def krabice(self, *words, ok=True, env=None, stdin=""):
        result = run(sys.executable, "-B", SOURCE / "bin/krabice", *words, env={**self.env, **(env or {})}, stdin=stdin)
        result.text = re.sub(r"token=[\w-]+", "token=…", result.stdout + result.stderr)
        assert "Traceback" not in result.text, result.text
        lines = result.stderr.splitlines()
        for number, line in enumerate(lines):  # every command says why, and shows no secret
            if line.startswith("$ "):
                assert number and lines[number - 1].startswith("# "), line
        assert "token=" not in result.stderr
        if ok is not None:
            assert (result.returncode == 0) == ok, result.text
        return result

    def new(self, short_name, folder, *options, opened=True, own_port=True):
        name = f"t{self.id}-{short_name}"
        self.names.append(name)
        self.krabice("new", name, folder, *options)
        if own_port:  # test files run at the same time and don't know of each other
            path = self.settings(name)
            port = 10000 + int(self.id, 16) % 20000 + len(self.names)  # below those for outgoing connections
            path.write_text(re.sub(r"port = \d+", f"port = {port}", path.read_text(), count=1))
        if opened:
            self.krabice(name, "open")
        return name

    def settings(self, name):
        return self.root / "config/krabice/krabice" / f"{name}.toml"

    def data(self, name):
        return self.root / "data/krabice/krabice" / name

    def agent(self, name, script, timeout=60):
        """Run a script in the krabice with the agent's rights."""
        return run("podman", "exec", "-i", f"krabice-{name}", "bash", stdin=script, timeout=timeout)

    def admin(self, name, script):
        """Run a script through `krabice <name> shell`."""
        return self.krabice(name, "shell", stdin=script, ok=None)

    def running(self, name):
        result = run("podman", "container", "inspect", "-f", "{{.State.Running}}", f"krabice-{name}")
        return result.stdout.strip() == "true"

    def close(self):
        problems = []
        for name in self.names:
            if self.settings(name).exists():
                result = self.krabice(name, "delete", "--yes", ok=None)
                if result.returncode:
                    problems.append(result.text)
        assert not problems, problems
        assert str(self.root) not in Path("/proc/self/mountinfo").read_text()
        assert str(self.root) not in run("podman", "unshare", "cat", "/proc/self/mountinfo").stdout
        shutil.rmtree(self.root)


@pytest.fixture(scope="module")
def world():
    if os.getuid() == 0:
        pytest.exit("Run these tests as an ordinary user.")
    made = World()
    yield made
    made.close()
