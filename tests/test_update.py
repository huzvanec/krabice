"""New versions for all boxes. Run it alone: it deletes bases that no container uses."""

import json
import re

import pytest
from conftest import run


@pytest.fixture(scope="module")
def name(world):
    template = world.root / "config/box/templates/agent"
    template.mkdir(parents=True)
    (template / "template.toml").write_text('script = "install.sh"\nshared = "read"\n')
    (template / "install.sh").write_text("echo first > $SHARED/version\n")
    name = world.new("update", world.folder("project"), opened=False)
    world.box(name, "install", "template", "agent", "--yes")
    world.box(name, "open")
    return name


def image(name):
    return json.loads(run("podman", "container", "inspect", f"box-{name}").stdout)[0]["ImageName"]


def python(world, code):
    return run("python3", "-B", "-c", f"import sys; sys.path.insert(0, '{world.source}')\nfrom box import boxes, tools, update, podman\n{code}", env=world.env)


def answers(world, name):
    port = re.search(r"port = (\d+)", world.settings(name).read_text())[1]
    return run("curl", "-s", "-m", "3", "-o", "/dev/null", "-w", "%{http_code}", f"http://127.0.0.1:{port}/").stdout == "200"


def test_t3_that_does_not_start_brings_the_old_container_back(world, name):
    before = json.loads(run("podman", "container", "inspect", f"box-{name}").stdout)[0]["Id"]
    settings = world.data(name) / "t3/userdata/settings.json"
    known = settings.read_text()
    done = python(world, f"""
def broken(name, *_):
    (boxes.t3_data(name) / "userdata/settings.json").write_text("changed by the new version")
    raise boxes.BoxError("T3 didn't start.")
boxes._wait_for_t3 = broken
try: update.update_box({name!r}, podman.base_image())
except boxes.BoxError as error: print(error)""")
    assert "T3 didn't start." in done.stdout, done.stdout + done.stderr
    assert json.loads(run("podman", "container", "inspect", f"box-{name}").stdout)[0]["Id"] == before
    assert settings.read_text() == known
    assert run("podman", "container", "exists", f"box-{name}.old").returncode == 1
    world.box(name, "open")
    assert answers(world, name)


def test_failed_program_keeps_the_old_one(world, name):
    script = world.root / "config/box/templates/agent/install.sh"
    script.write_text("echo half > $SHARED/version; echo no network; exit 1\n")
    done = python(world, "from box import templates\ntry: tools.renew(templates.load('agent'))\nexcept boxes.BoxError as error: print(error)")
    assert "no network" in done.stdout
    assert world.agent(name, "cat /opt/box/agent/version").stdout == "first\n"
    script.write_text("echo second > $SHARED/version\n")


def test_update(world, name):
    never = world.new("never", "none", opened=False)
    old = image(name)
    world.box("update", ok=False)  # asks first, because a box runs
    text = run("python3", "-B", world.source / "bin/box", "update", "--yes", env=world.env, timeout=170)
    assert text.returncode == 0, text.stdout + text.stderr
    assert f"{name} is updated." in text.stdout and f"{never} was never opened" in text.stdout
    assert image(name) != old and answers(world, name)
    assert world.agent(name, "cat /opt/box/agent/version").stdout == "second\n"
    assert list((world.root / f"data/box/backups/{name}").glob("t3-*.tar.gz"))
    # Another box of this user, outside the test, may still need the old base.
    others = run("podman", "ps", "-a", "--filter", f"ancestor={old}", "--format", "{{.Names}}").stdout.split()
    assert run("podman", "image", "exists", old).returncode == (0 if others else 1)
