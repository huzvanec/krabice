"""New versions for all krabice. Run it alone: it deletes bases that no container uses."""

import json
import re

import pytest
from conftest import run


@pytest.fixture(scope="module")
def name(world):
    bundle = world.root / "config/krabice/bundles/agent"
    bundle.mkdir(parents=True)
    (bundle / "bundle.toml").write_text('script = "install.sh"\nshared = "read"\n')
    (bundle / "install.sh").write_text("echo first > $SHARED/version\n")
    name = world.new("update", world.folder("project"), opened=False)
    world.krabice(name, "bundle", "install", "agent", "--yes")
    world.krabice(name, "open")
    return name


def image(name):
    return json.loads(run("podman", "container", "inspect", f"krabice-{name}").stdout)[0]["ImageName"]


def python(world, code):
    return run("python3", "-B", "-c", f"import sys; sys.path.insert(0, '{world.source}')\nfrom krabice import containers, tools, update, podman\n{code}", env=world.env)


def answers(world, name):
    port = re.search(r"port = (\d+)", world.settings(name).read_text())[1]
    return run("curl", "-s", "-m", "3", "-o", "/dev/null", "-w", "%{http_code}", f"http://127.0.0.1:{port}/").stdout == "200"


def test_t3_that_does_not_start_brings_the_old_container_back(world, name):
    before = json.loads(run("podman", "container", "inspect", f"krabice-{name}").stdout)[0]["Id"]
    settings = world.data(name) / "t3/userdata/settings.json"
    known = settings.read_text()
    done = python(world, f"""
def broken(name, *_):
    (containers.t3_data(name) / "userdata/settings.json").write_text("changed by the new version")
    raise containers.KrabiceError("T3 didn't start.")
containers._wait_for_t3 = broken
try: update.update_one({name!r}, podman.base_image())
except containers.KrabiceError as error: print(error)""")
    assert "T3 didn't start." in done.stdout, done.stdout + done.stderr
    assert json.loads(run("podman", "container", "inspect", f"krabice-{name}").stdout)[0]["Id"] == before
    assert settings.read_text() == known
    assert run("podman", "container", "exists", f"krabice-{name}.old").returncode == 1
    world.krabice(name, "open")
    assert answers(world, name)


def test_failed_program_keeps_the_old_one(world, name):
    script = world.root / "config/krabice/bundles/agent/install.sh"
    script.write_text("echo half > $SHARED/version; echo no network; exit 1\n")
    done = python(world, "from krabice import bundles\ntry: tools.renew(bundles.load('agent'))\nexcept containers.KrabiceError as error: print(error)")
    assert "no network" in done.stdout
    assert world.agent(name, "cat /opt/krabice/agent/version").stdout == "first\n"
    script.write_text("echo second > $SHARED/version\n")


FAKE_CURL = """#!/bin/sh
for last; do :; done
case "$*" in
  *releases/latest) echo "https://x/releases/tag/v$NEWEST" ;;
  *127.0.0.1*) exec /usr/bin/curl "$@" ;;
  *) cp "/fake/$(basename "$(dirname "$last")")/$(basename "$last")" . ;;
esac
"""
FAKE_T3 = """#!/usr/bin/python3
import http.server, os, sqlite3, sys
folder = os.environ["T3CODE_HOME"] + "/userdata"
os.makedirs(folder)
for table in ("orchestration_v2_projection_runs (thread_id, status)", "orchestration_v2_projection_subagents (child_thread_id, thread_id, status)",
              "scheduled_tasks (enabled)", "orchestration_v2_projection_threads (thread_id, deleted_at, payload_json)",
              "orchestration_v2_projection_provider_threads (thread_id, payload_json)"):
    sqlite3.connect(folder + "/statev2.sqlite").execute("CREATE TABLE " + table.replace("status", COLUMN))
class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self): self.send_response(200); self.end_headers()
print("https://secret/pair#token=x", flush=True)
http.server.HTTPServer(("127.0.0.1", int(sys.argv[-1])), Page).serve_forever()
"""


@pytest.fixture(scope="module")
def releases(world):
    """A pretend server with three releases of T3. krabice can't read the tables of 2.0.0, and 3.0.0 is damaged."""
    import hashlib
    import io
    import tarfile
    place = world.root / "releases"
    (place / "bin").mkdir(parents=True)
    (place / "bin/curl").write_text(FAKE_CURL)
    (place / "bin/curl").chmod(0o755)
    for version, column in (("1.0.0", "status"), ("2.0.0", "state"), ("3.0.0", "status")):
        folder, program = place / f"v{version}", FAKE_T3.replace("COLUMN", repr(column)).encode()
        folder.mkdir()
        with tarfile.open(folder / f"t3-{version}-linux-x64.tar.gz", "w:gz") as archive:
            entry = tarfile.TarInfo(f"t3-{version}/t3")
            entry.size, entry.mode = len(program), 0o755
            archive.addfile(entry, io.BytesIO(program))
        digest = hashlib.sha256((folder / f"t3-{version}-linux-x64.tar.gz").read_bytes()).hexdigest()
        (folder / "SHA256SUMS").write_text(f"{digest if version != '3.0.0' else '0' * 64}  t3-{version}-linux-x64.tar.gz\n")
    script = (world.source / "krabice/image/install-t3").read_text()
    assert "-lt 60" in script
    (place / "install-t3").write_text(script.replace("-lt 60", "-lt 6") + "\ngrep -aq \"'status'\" /opt/t3/t3 && echo works\n")
    return place


@pytest.mark.parametrize("newest, known, good, told", [
    ("1.0.0", "1.0.0", True, "T3 Code 1.0.0 is installed."),
    ("2.0.0", "1.0.0", True, "T3 Code 2.0.0 doesn't work with this krabice yet, so 1.0.0 stays."),
    ("0.9.0", "1.0.0", True, "T3 Code 1.0.0 is installed."),  # never an older one than before
    ("3.0.0", "1.0.0", False, "T3 Code 3.0.0 couldn't be installed."),  # a wrong checksum
    ("garbage", "1.0.0", False, "gave no version number"),
])
def test_a_new_t3_has_to_work_with_krabice(world, name, releases, newest, known, good, told):
    done = run("podman", "run", "--rm", "--label", "krabice.test=1", "--network=none", "--env", f"NEWEST={newest}",
               "--env", "PATH=/fake/bin:/usr/local/bin:/usr/bin:/bin", "--mount", f"type=bind,source={releases},destination=/fake,ro=true",
               image(name), "sh", "/fake/install-t3", known)
    assert (done.returncode == 0) == good and told in done.stdout and "token" not in done.stdout + done.stderr, done.stdout + done.stderr
    assert ("\nworks" in done.stdout) == good
    assert ("didn't start properly. krabice can't read its data: sqlite3.OperationalError: no such column: status" in done.stdout) == (newest == "2.0.0")


def test_data_that_krabice_cannot_read_brings_the_old_container_back(world, name):
    before = json.loads(run("podman", "container", "inspect", f"krabice-{name}").stdout)[0]["Id"]
    done = python(world, f"""
import sqlite3
def changed(database): raise sqlite3.OperationalError("no such column: status")
containers.krabice_idle.check = changed
try: update.update_one({name!r}, podman.base_image())
except containers.KrabiceError as error: print(error)""")
    assert "Unsupported data format of the new T3: no such column" in done.stdout, done.stdout + done.stderr
    assert json.loads(run("podman", "container", "inspect", f"krabice-{name}").stdout)[0]["Id"] == before
    world.krabice(name, "open")
    assert answers(world, name)


def test_nothing_is_downloaded_twice(world, name):
    """An installer that says there is nothing newer keeps what is there. A changed installer always runs."""
    folder = world.root / "config/krabice/bundles/twice"
    folder.mkdir()
    (folder / "bundle.toml").write_text('script = "install.sh"\nshared = "read"\n')
    script = "[ \"$INSTALLED\" != 1.0 ] || exit 10\ndate +%s%N > $SHARED/made\necho 1.0 > $SHARED/.version\n"
    (folder / "install.sh").write_text(script)
    made, renew = world.root / "data/krabice/shared/twice/made", "from krabice import bundles; tools.renew(bundles.load('twice'))"
    seen = []
    for text in (script, script, script + "# changed\n"):
        (folder / "install.sh").write_text(text)
        done = python(world, renew)
        assert done.returncode == 0, done.stderr
        seen.append(made.read_text())
    assert seen[0] == seen[1] != seen[2] and not list(made.parent.parent.glob(".twice*"))


def test_update(world, name, foreign):
    before = foreign.state()
    never = world.new("never", "none", opened=False)
    old = image(name)
    world.krabice("update", ok=False)  # asks first, because a krabice runs
    text = run("python3", "-B", world.source / "bin/krabice", "update", "--yes", env=world.env, timeout=170)
    assert text.returncode == 0, text.stdout + text.stderr
    assert re.search(r"^Installed T3 Code \d+\.\d+\.\d+$", text.stdout, re.M)
    assert f"Updated “{name}”" in text.stdout and f"“{never}” never opened" in text.stdout
    assert image(name) != old and answers(world, name)
    assert world.agent(name, "cat /opt/krabice/agent/version").stdout == "second\n"
    assert foreign.state() == before
    assert list((world.root / f"data/krabice/backups/{name}").glob("t3-*.tar.gz"))
    # Another krabice of this user, outside the test, may still need the old base.
    others = old in run("podman", "ps", "-a", "--format", "{{.Image}}").stdout.split()
    assert run("podman", "image", "exists", old).returncode == (0 if others else 1)
