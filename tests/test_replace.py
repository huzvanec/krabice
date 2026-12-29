"""A new container is only kept when T3 has started in it. Run it alone: it makes damaged bases for a moment."""

import json
import re
import tarfile

import pytest
from conftest import run
from test_update import answers, image, python

DAMAGED = """RUN rm /usr/local/bin/t3 && printf '#!/bin/sh\\necho damaged > "$T3CODE_HOME/userdata/settings.json"; exit 1\\n' > /usr/local/bin/t3 && chmod 755 /usr/local/bin/t3
"""
OPEN = """
try: containers.open_krabice({name!r}, link=False)
except containers.KrabiceError as error: print(error)
"""
# The process ends right before the step whose reason has this text, as if the computer crashed.
CRASH = """
import os
def crashing(function):
    def call(*arguments, **options):
        if {text!r} in " ".join(map(str, [*arguments, options.get("why")])): os._exit(9)
        return function(*arguments, **options)
    return call
for module, names in ((containers, ("run", "execute", "write_file", "leftover")), (tools, ("run",))):
    for each in names: setattr(module, each, crashing(getattr(module, each)))
"""
T3_NEVER_ANSWERS = """
def never(*_): raise containers.KrabiceError("T3 didn't start.")
containers._wait_for_t3 = never
"""


@pytest.fixture(scope="module")
def name(world):
    return world.new("replace", world.folder("project"))


@pytest.fixture
def base(name):
    """Makes a base from the present one, and removes it in any case."""
    made = []

    def build(tag, recipe, more=""):
        made.append(f"localhost/krabice:{tag}")
        done = run("podman", "build", "-q", "--layers=false", "--network=none", "-t", made[-1], "-",
                   stdin=f"FROM {image(name)}\n{more}LABEL krabice.recipe={recipe}\n")
        assert done.returncode == 0, done.stderr
        return made[-1]

    yield build
    for tag in made:
        run("podman", "rmi", tag)
        if run("podman", "image", "exists", tag).returncode == 0:  # a failed test left its container with it
            run("podman", "rm", "-f", "-t", "0", *(f"krabice-{name}{half}" for half in ("", ".old", ".new")))
            assert run("podman", "rmi", tag).returncode == 0


def new_recipe(world):
    """As if a newer krabice was installed. Its base has an early date, so it is never the newest one of other tests."""
    return f"podman.recipe = lambda: 'test-{world.id}'\n"


def old_tag(world):
    return f"20200101-{int(world.id, 16) + 1}"


def kept(world, name):
    """What has to be the same after going back."""
    info = json.loads(run("podman", "container", "inspect", f"krabice-{name}").stdout)[0]
    return info["Id"], (world.data(name) / "state.json").read_text(), (world.data(name) / "t3/userdata/settings.json").read_text()


def nothing_left(world, name):
    halves = [run("podman", "container", "exists", f"krabice-{name}.{half}").returncode for half in ("old", "new")]
    return halves == [1, 1] and "replaced" not in (world.data(name) / "state.json").read_text() and not list((world.data(name) / "t3").glob("userdata.*"))


def change_port(world, name):
    path = world.settings(name)
    port = int(re.search(r"port = (\d+)", path.read_text())[1])
    path.write_text(path.read_text().replace(f"port = {port}", f"port = {port + 100}", 1))


def test_new_recipe_whose_t3_does_not_start(world, name, base):
    """Three times, because only two backups of T3's data are kept."""
    world.krabice(name, "stop")
    before = kept(world, name)
    base(old_tag(world), f"test-{world.id}", DAMAGED)
    for _ in range(3):
        done = python(world, new_recipe(world) + OPEN.format(name=name))
        assert "T3 didn't start." in done.stdout and "install the previous version of krabice" in done.stdout, done.stdout + done.stderr
        assert kept(world, name) == before and nothing_left(world, name)
    backups = list((world.root / f"data/krabice/backups/{name}").glob("t3-*.tar.gz"))
    assert len(backups) == 2
    for backup in backups:
        with tarfile.open(backup) as archive:
            assert archive.extractfile("./userdata/settings.json").read().decode() == before[2]
    world.krabice(name, "open")  # the previous version of krabice
    assert answers(world, name) and kept(world, name)[0] == before[0]


def test_new_recipe_whose_data_krabice_cannot_read(world, name, base):
    world.krabice(name, "stop")
    before = kept(world, name)
    base(old_tag(world), f"test-{world.id}")
    done = python(world, new_recipe(world) + f"""
import sqlite3
def changed(database):
    (containers.t3_data({name!r}) / "userdata/settings.json").write_text("converted")
    raise sqlite3.OperationalError("no such column: status")
containers.krabice_idle.check = changed""" + OPEN.format(name=name))
    assert "can't read yet: no such column" in done.stdout and "previous version" in done.stdout, done.stdout + done.stderr
    assert kept(world, name) == before and nothing_left(world, name)


def test_new_recipe_that_works(world, name, base):
    """The old bases go only after the old container, which needs one."""
    world.krabice(name, "stop")
    new, old = base(old_tag(world), f"test-{world.id}"), image(name)
    done = python(world, new_recipe(world) + f"""
podman.remove_old_bases = lambda: print("old container:", podman.leftover({name!r}, "old", "x"))""" + OPEN.format(name=name))
    assert done.stdout == "old container: False\n", done.stdout + done.stderr
    assert image(name) == new and nothing_left(world, name)
    world.krabice(name, "stop")
    world.krabice(name, "open")
    assert image(name) == old and answers(world, name)


def test_changed_setting_keeps_the_base(world, name, base):
    """The newest base has a T3 that doesn't start, as after an update that went back. Both bases have a recipe
    of their own, so no real krabice would ever use the damaged one, even if this test is killed."""
    usual, own = image(name), new_recipe(world) + "podman.remove_old_bases = lambda: []\n"
    world.krabice(name, "stop")
    good = base(old_tag(world), f"test-{world.id}")
    done = python(world, own + OPEN.format(name=name))
    assert image(name) == good and answers(world, name), done.stdout + done.stderr
    damaged = base(f"20200101-{int(world.id, 16) + 2}", f"test-{world.id}", DAMAGED)
    assert python(world, own + "print(podman.base_image())").stdout.strip() == damaged
    before = kept(world, name)[0]
    world.krabice(name, "stop")
    change_port(world, name)
    done = python(world, own + OPEN.format(name=name))
    assert answers(world, name) and image(name) == good, done.stdout + done.stderr
    assert kept(world, name)[0] != before and nothing_left(world, name)
    world.krabice(name, "stop")
    world.krabice(name, "open")
    assert image(name) == usual and answers(world, name)


def test_changed_setting_whose_start_fails(world, name):
    world.krabice(name, "stop")
    before = kept(world, name)
    backups = set((world.root / f"data/krabice/backups/{name}").iterdir())
    change_port(world, name)
    done = python(world, T3_NEVER_ANSWERS + OPEN.format(name=name))
    assert done.stdout.count("The old container is kept. Undo the last change") == 1, done.stdout + done.stderr
    assert kept(world, name) == before and nothing_left(world, name)
    assert set((world.root / f"data/krabice/backups/{name}").iterdir()) == backups  # it is the same T3
    world.krabice(name, "open")
    assert answers(world, name) and kept(world, name)[0] != before[0]


@pytest.mark.parametrize("text", ["Keep the old container until", "Give it its final name", "T3 waits until everything", "T3 may start", "so the old one can go"])
def test_interrupted_replacement(world, name, text):
    world.krabice(name, "stop")
    before = kept(world, name)
    change_port(world, name)
    done = python(world, CRASH.format(text=text) + OPEN.format(name=name))
    assert done.returncode == 9, done.stdout + done.stderr
    world.krabice(name, "open")
    assert answers(world, name) and kept(world, name)[0] != before[0]
    if text == "so the old one can go":  # T3 has started and runs, so the next start tidies up
        world.krabice(name, "stop")
        world.krabice(name, "open")
    assert nothing_left(world, name)


@pytest.mark.parametrize("text", ["", "Remove it", "Bring back T3's conversations", "Remember what the old container", "Go back to the old container"])
def test_interrupted_new_recipe(world, name, base, text):
    """The computer crashes while the new T3 converts the data, and maybe again while krabice goes back."""
    world.krabice(name, "open")
    world.krabice(name, "stop")
    before = kept(world, name)
    base(old_tag(world), f"test-{world.id}")
    done = python(world, new_recipe(world) + f"""
import os
def converting(name, *_):
    (containers.t3_data(name) / "userdata/settings.json").write_text("converted")
    os._exit(9)
containers._wait_for_t3 = converting""" + OPEN.format(name=name))
    assert done.returncode == 9, done.stdout + done.stderr
    assert run("podman", "container", "exists", f"krabice-{name}.old").returncode == 0
    if text:
        assert python(world, CRASH.format(text=text) + OPEN.format(name=name)).returncode == 9
    world.krabice(name, "open")  # with the previous version of krabice
    assert answers(world, name) and kept(world, name) == before and nothing_left(world, name)


def test_interrupted_twice_with_another_setting(world, name):
    """The new container from the interrupted try doesn't fit any more either."""
    world.krabice(name, "stop")
    for _ in range(2):
        change_port(world, name)
        assert python(world, CRASH.format(text="T3 waits until everything") + OPEN.format(name=name)).returncode == 9
    world.krabice(name, "open")
    assert answers(world, name) and nothing_left(world, name)


def test_update_after_an_interrupted_replacement(world, name):
    world.krabice(name, "stop")
    change_port(world, name)
    assert python(world, CRASH.format(text="Give it its final name") + OPEN.format(name=name)).returncode == 9
    done = python(world, f"print(update.update_one({name!r}, podman.base_image()))")
    assert done.stdout.endswith("True\n"), done.stdout + done.stderr
    assert nothing_left(world, name) and not world.running(name)


def test_software_installed_after_a_changed_setting(world, name):
    """This makes the new container without starting T3, so the old one stays until the next start."""
    world.krabice(name, "stop")
    change_port(world, name)
    world.krabice(name, "apt", "install", "hello", "--yes")
    assert run("podman", "container", "exists", f"krabice-{name}.old").returncode == 0
    new = kept(world, name)[0]
    world.krabice(name, "open")
    assert kept(world, name)[0] == new and nothing_left(world, name) and world.agent(name, "hello").returncode == 0


def test_delete_removes_all_containers(world, name):
    world.krabice(name, "stop")
    change_port(world, name)
    assert python(world, CRASH.format(text="T3 waits until everything") + OPEN.format(name=name)).returncode == 9
    world.krabice(name, "delete", "--yes")
    assert name not in run("podman", "ps", "-a", "--format", "{{.Names}}").stdout
