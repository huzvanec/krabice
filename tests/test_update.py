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
    assert f"“{name}” is updated." in text.stdout and f"“{never}” was never opened" in text.stdout
    assert image(name) != old and answers(world, name)
    assert world.agent(name, "cat /opt/krabice/agent/version").stdout == "second\n"
    assert foreign.state() == before
    assert list((world.root / f"data/krabice/backups/{name}").glob("t3-*.tar.gz"))
    # Another krabice of this user, outside the test, may still need the old base.
    others = old in run("podman", "ps", "-a", "--format", "{{.Image}}").stdout.split()
    assert run("podman", "image", "exists", old).returncode == (0 if others else 1)
