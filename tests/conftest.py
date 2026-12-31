"""Helpers for the tests that start real krabice. Run them as an ordinary user, never as root.

Every test file gets its own folder in .tests, with its own settings, data and projects, so the real krabice
of the user are never touched. Everything is removed afterwards. Only Podman's images and containers, and
notes in /run/user about what runs, are elsewhere.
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

SOURCE = Path(os.environ.get("KRABICE_TEST_SOURCE") or Path(__file__).resolve().parent.parent).resolve()  # an installed one is in /usr/share/krabice
sys.path.insert(0, str(SOURCE))
os.environ["PYTHONPATH"] = str(SOURCE)  # for programs that the tests start
MARKER = "PRIVATE-MARKER-7f3a"
os.environ["PATH"] += ":/usr/sbin"
FILES = Path(__file__).resolve().parent.parent / ".tests"  # Git ignores it
os.environ["GIT_CEILING_DIRECTORIES"] = str(FILES)  # a test folder without Git must not count as part of this project


def pytest_configure(config):
    """The temporary folders of the fast tests go there too, instead of /tmp."""
    if not config.option.basetemp:
        FILES.mkdir(exist_ok=True)
        config.option.basetemp = config.own_files = FILES / f"tmp-{secrets.token_hex(3)}"


def pytest_unconfigure(config):
    if own := getattr(config, "own_files", None):
        shutil.rmtree(own, ignore_errors=True)
        try:
            FILES.rmdir()
        except OSError:
            pass  # other tests are running, or a test left something behind


def run(*command, env=None, stdin="", timeout=100, cwd="/"):
    """Not in the present folder, because Podman may leave a file “oom” there, see krabice/podman.py."""
    return subprocess.run([str(c) for c in command], input=stdin, capture_output=True, text=True,
                          timeout=timeout, env=env, cwd=cwd)


def snapshot(folder):
    """Everything about the files in a folder that somebody could change, seen from the computer."""
    found = {}
    for path in [folder, *folder.rglob("*")]:
        status = path.lstat()
        found[str(path)] = (status.st_ino, status.st_mode, status.st_size, status.st_mtime_ns)
    return found


def tamper(folder):
    """A script that tries to change, move and delete what is in a folder, and the folder itself."""
    return f"""( cd /; touch {folder}/new; mkdir {folder}/newdir
        find {folder} -type f | head -5 | while read -r file; do
          echo x >> "$file"; chmod 777 "$file"; mv "$file" "$file.moved"; rm -f "$file"; done
        mount -o remount,bind,rw {folder}; umount -l {folder}
        mv {folder} {folder}.moved; ln -sfn /tmp {folder}/link; rm -rf {folder} ) >/dev/null 2>&1
        echo tried
        """


def repository(path):
    run("git", "init", "-q", "-b", "main", path)
    run("git", "-C", path, "config", "user.name", "Owner")
    run("git", "-C", path, "config", "user.email", "owner@x.invalid")
    (path / "file").write_text("one")
    run("git", "-C", path, "add", "file")
    assert run("git", "-C", path, "commit", "-qm", "one").returncode == 0


def put_row(opened, table, **values):
    """Add a row to T3's database, with something in every column that needs a value."""
    columns = opened.execute(f"PRAGMA table_info({table})").fetchall()
    row = {c[1]: 0 if c[2] == "INTEGER" else "x" for c in columns if c[3] and c[4] is None or c[5]}
    row |= values
    opened.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))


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
        self.root = FILES / self.id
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
        defaults.write_text("agents = []\n[software]\nbundles = []\n")

    def folder(self, name, **files):
        path = self.work / name
        path.mkdir(parents=True)
        for file, text in files.items():
            (path / file).write_text(text)
        return path

    def krabice(self, *words, ok=True, env=None, stdin="", timeout=100):
        result = run(sys.executable, "-B", SOURCE / "bin/krabice", *words, env={**self.env, **(env or {})}, stdin=stdin, timeout=timeout, cwd=self.work)
        result.text = re.sub(r"token=[\w-]+", "token=…", result.stdout + result.stderr)
        assert "Traceback" not in result.text, result.text
        lines = result.stderr.splitlines()
        for number, line in enumerate(lines):  # every command says what it does, and shows no secret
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


class Foreign:
    """Containers of the user that have nothing to do with krabice, although some names look like it.
    `state()` has everything about them that a mistake of krabice could change."""

    def __init__(self, world):
        name = f"foreign-{world.id}"
        base = run(sys.executable, "-B", "-c", f"import sys; sys.path.insert(0, '{SOURCE}'); from krabice import podman; print(podman.base_image())",
                   env=world.env, timeout=600).stdout.split()[-1]
        self.image, self.volume, self.network = f"localhost/{name}", f"krabice-{name}", f"krabice-{name}"
        self.containers = [f"krabice-{name}", f"krabice-{name}.old", f"krabice-workshop.{name}", name]
        run("podman", "build", "-q", "--layers=false", "-t", self.image, "-", stdin=f"FROM {base}\nLABEL krabice.recipe= krabice.name=\nRUN echo {name} > /theirs\nCMD [\"sleep\", \"infinity\"]\n")
        run("podman", "volume", "create", self.volume)
        run("podman", "network", "create", self.network)
        for number, container in enumerate(self.containers):
            result = run("podman", "run", "-d", "--name", container, "--label", "krabice.test=1", "--network", self.network, "--stop-timeout", "0",
                         "-v", f"{self.volume}:/data", self.image)
            assert result.returncode == 0, result.stderr
            run("podman", "exec", "--user", "0", container, "sh", "-c", f"echo {number} >> /data/rows; echo inside > /inside")
        run("podman", "stop", self.containers[-1])

    def state(self):
        shown = "{{.Id}} {{.Image}} {{.State.Status}} {{.State.Pid}} {{.State.StartedAt}} {{.RestartCount}} {{.NetworkSettings.Networks}} {{.Mounts}}"
        found = [run("podman", "container", "inspect", "-f", shown.replace("{{.NetworkSettings.Networks}} ", ""), container).stdout for container in self.containers]
        found += [run("podman", "exec", self.containers[0], "cat", "/data/rows", "/inside", "/theirs").stdout]
        found += [run("podman", kind, "inspect", name).stdout for kind, name in (("volume", self.volume), ("network", self.network))]
        found += [run("podman", "image", "inspect", "-f", "{{.Id}} {{.RepoTags}}", self.image).stdout]
        assert all(part.strip(" \n[]") for part in found), found
        return found

    def close(self):
        run("podman", "rm", "-f", "-t", "0", *self.containers)
        run("podman", "volume", "rm", self.volume)
        run("podman", "network", "rm", self.network)
        run("podman", "rmi", self.image)


@pytest.fixture(scope="module")
def foreign(world):
    made = Foreign(world)
    yield made
    made.close()


def bases(label="krabice.recipe"):
    """The bases of all krabice, the newest first."""
    lines = run("podman", "images", "--filter", f"label={label}", "--format", "{{.Repository}}:{{.Tag}}").stdout.split()
    return [tag for tag in lines if tag.startswith("localhost/krabice:")]


@pytest.fixture(scope="session")
def bases_stay():
    """The tests share Podman's images with the user's krabice, and `krabice` deletes bases that no container
    uses. So one container holds each base that is there already. Of the new ones at most one stays: the base
    of this version of krabice, if it was missing. The next tests don't have to build it again then."""
    if os.getuid() == 0:
        pytest.exit("Run these tests as an ordinary user.")
    if not FILES.is_relative_to(Path.home().resolve()):
        pytest.exit("These tests need a folder in your home. Copy the project there.")
    from krabice import podman
    present = f"krabice.recipe={podman.recipe()}"
    before, missing, holders = bases(), not bases(present), []
    try:
        for number, tag in enumerate(before):
            holders.append(f"keep-{secrets.token_hex(3)}-{number}")
            made = run("podman", "create", "--name", holders[-1], "--label", "krabice.test=1", tag, "true")
            assert made.returncode == 0, made.stderr
        yield
    finally:
        if holders:
            run("podman", "rm", "-f", "-t", "0", *holders)
        stays = bases(present)[:1] if missing else []
        for tag in bases():
            if tag not in [*before, *stays]:
                run("podman", "rmi", tag)  # Podman refuses that for one in use


@pytest.fixture(scope="module")
def world(bases_stay):
    made = World()
    yield made
    made.close()
