"""The screen, driven by keys. The last test uses a real krabice."""

import asyncio
import sys

import pytest
from conftest import run
from textual.widgets import Tabs

from krabice import containers, cli, common, folders, screen, settings, templates
from krabice.common import KrabiceError
from krabice.questions import Choose, Dialog, Folder, Message

ROWS = [
    {"name": "exams", "kind": "idle", "status": "idle for 20 min, stops in 40 min", "memory": 310e6, "address": "", "disk": 4e8},
    {"name": "touchpad", "kind": "busy", "status": "1 agent busy", "memory": 9e8, "address": "", "disk": 1.2e9},
]
WORK = {"project": "/home/anna/touchpad", "branch": "agent/hello", "path": "/x", "merged": False, "unsaved": False, "busy": False, "commits": 2, "files": 1}


@pytest.fixture
def app(tmp_path, monkeypatch):
    """The screen with two krabice that exist only here. `app.typed` collects the commands it runs."""
    for name in ("exams", "touchpad"):
        values = settings.defaults()
        values["t3"].update(name=name, port=4101)
        values["folders"] = [{"path": "/srv/docs", "access": "read"}]
        (tmp_path / f"{name}.toml").write_text(settings.new_document(values))
    for module in (settings, common):
        monkeypatch.setattr(module, "settings_file", lambda name: tmp_path / f"{name}.toml")
    monkeypatch.setattr(settings, "data_folder", lambda name: tmp_path / name)
    monkeypatch.setattr(settings, "names", lambda: ["exams", "touchpad"])
    monkeypatch.setattr(containers, "overview", lambda disk=True: [dict(row) for row in ROWS])
    monkeypatch.setattr(containers, "sync_all", lambda: [])
    monkeypatch.setattr(folders, "SYSTEM", [])  # the test's folders are in /tmp
    monkeypatch.setattr(containers, "is_open", lambda name, info: True)
    monkeypatch.setattr(screen.podman, "inspect", lambda name: {})
    monkeypatch.setattr(containers, "branches", lambda name: {"left": [WORK]})
    made = screen.KrabiceApp()
    made.typed = []
    monkeypatch.setattr(cli, "dispatch", lambda words, kind: made.typed.append(words))
    return made


def drive(app, steps):
    async def go():
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause(0.6)

            async def press(*keys):
                await pilot.press(*keys)
                await pilot.pause(0.3)
            await steps(press, pilot)
    asyncio.run(go())


def text(app):
    """What is visible, line by line."""
    return "\n".join("".join(part.text for part in strip) for strip in app.screen._compositor.render_strips())


def test_overview(app):
    async def steps(press, pilot):
        shown = text(app)
        for part in ("exams", "idle for 20 min, stops in 40 min", "310 MB", "1.2 GB", "1 agent busy", "I stop all idle krabice"):
            assert part in shown
        assert all(len(line) <= 80 for line in shown.splitlines())
        await press("o")
        await press("down", "s")
        assert app.typed == [["exams", "open"], ["touchpad", "stop"]]
    drive(app, steps)


def test_only_idle_krabice_are_stopped(app, monkeypatch):
    stopped = []
    monkeypatch.setattr(containers, "stop", stopped.append)

    async def steps(press, pilot):
        await press("i")
        assert stopped == ["exams"]
    drive(app, steps)


def test_tabs_and_changes(app):
    async def steps(press, pilot):
        await press("down", "enter")
        await pilot.pause(0.5)
        shown = text(app)
        assert "touchpad" in shown and "agent/hello" in shown and "2 commits, 1 file" in shown
        await press("enter", "end", "enter")  # Stop when idle: never
        assert app.typed.pop() == ["touchpad", "idle", "never"]
        await press("right")
        assert "/srv/docs" in text(app) and "read-only" in text(app)
        await press("enter", "enter")
        assert app.typed.pop() == ["touchpad", "folder", "add", "/srv/docs"]
        await press("right", "right", "enter", "down", "enter")
        assert app.typed.pop() == ["touchpad", "net", "mode", "selected"]
        await press("down", "enter", *"github.com", "enter")
        assert app.typed.pop() == ["touchpad", "net", "whitelist", "add", "github.com"]
        await press("right", "enter", *"5173", "enter")
        assert app.typed.pop() == ["touchpad", "port", "add", "5173"]
        await press("right")
        assert "Sign in this browser again" in text(app) and "Save as default for new krabice" in text(app)
        await press("right")
        assert "agent@touchpad.invalid" in text(app)
        await press("right")
        assert app.screen.query_one(Tabs).active == "overview"
        await press("escape")
        assert isinstance(app.screen, screen.Home)
    drive(app, steps)


CHANGES = {
    "overview": ("idle", "3h", "3 hours"),
    "folders": ("folders", [{"path": "/srv/newdocs", "access": "read"}], "newdocs"),
    "tools": ("tools.templates", ["office"], "PDF and Office"),
    "network": ("network.blacklist", ["evil.example"], "evil.example"),
    "ports": ("ports", [{"krabice": 5173, "computer": 5173}], "5173"),
    "t3": ("t3.name", "Fresh name", "Fresh name"),
    "git": ("git.name", "Fresh agent", "Fresh agent"),
}


@pytest.mark.parametrize("kind", ["idle", "stopped"])
@pytest.mark.parametrize("tab", CHANGES)
def test_a_tab_shows_a_change_at_once(app, monkeypatch, tab, kind):
    """A command really changes the settings. No other key is pressed afterwards."""
    option, value, shown = CHANGES[tab]
    assert set(CHANGES) == {label.lower() for label in screen.TABS}
    monkeypatch.setitem(ROWS[0], "kind", kind)
    monkeypatch.setattr(cli, "dispatch", lambda words, _: containers.set_option("exams", option, value))

    async def steps(press, pilot):
        await press("enter")
        app.screen.query_one(Tabs).active = tab
        await pilot.pause(0.3)
        assert shown not in text(app)
        app.command("Changing", "exams", "x")
        await pilot.pause(0.6)
        assert shown in text(app)
    drive(app, steps)


def test_merge_command_is_shown(app):
    async def steps(press, pilot):
        await press("down", "enter")
        await pilot.pause(0.5)
        await press("end", "enter")
        assert "git -C /home/anna/touchpad merge agent/hello" in text(app)
        await press("enter")
        assert "merge agent/hello" in app.clipboard
    drive(app, steps)


def test_question_and_problem_from_a_command(app, monkeypatch):
    answers = []

    def command(words, kind):
        given = kind(words)
        answers.append(given.confirm("Really?"))
        raise KrabiceError("The [t3] port is taken.")

    monkeypatch.setattr(cli, "dispatch", command)

    async def steps(press, pilot):
        await press("o")
        assert isinstance(app.screen, Choose)
        await press("down", "enter")
        assert isinstance(app.screen, Message) and "The [t3] port is taken." in text(app)
        await press("enter")
        assert isinstance(app.screen, screen.Home) and answers == [True]
        await press("o", "escape", "enter")
        assert answers == [True, False]
    drive(app, steps)


def test_one_thing_at_a_time(app, monkeypatch):
    import threading
    done = threading.Event()
    monkeypatch.setattr(cli, "dispatch", lambda words, kind: (app.typed.append(words), common.show("$ podman start"), done.wait(5)))

    async def steps(press, pilot):
        await press("o")
        assert "Opening exams" in text(app) and "$ podman start" in text(app)
        await press("s")
        assert app.typed == [["exams", "open"]]
        await press("q")
        assert app.is_running
        done.set()
        await pilot.pause(0.4)
        await press("l")
        assert "$ podman start" in text(app)
    drive(app, steps)


def test_new_krabice_with_only_enter(app, tmp_path, monkeypatch):
    project = tmp_path / "My Project"
    (project / "src").mkdir(parents=True)
    monkeypatch.chdir(project)
    monkeypatch.setattr(templates, "LOGINS", tmp_path)
    created = []
    monkeypatch.setattr(cli, "create", lambda answers, given: created.append(answers))

    async def steps(press, pilot):
        await press("n")
        assert isinstance(app.screen, Folder)
        for _ in range(7):
            await press("enter")
        assert created == [{"folder": str(project), "name": "my-project", "templates": [], "mode": "internet", "idle": "1h",
                            "git_name": "my-project agent", "git_email": "agent@my-project.invalid"}]
    drive(app, steps)


def test_new_krabice_with_other_answers(app, tmp_path, monkeypatch):
    (tmp_path / "code/bluetooth").mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "code")
    monkeypatch.setattr(templates, "LOGINS", tmp_path)
    created = []
    monkeypatch.setattr(cli, "create", lambda answers, given: created.append(answers))

    async def steps(press, pilot):
        await press("n", "end", "enter", "enter")  # into bluetooth, use it
        await press("home", *["delete"] * 9, *"exams", "enter")
        assert "exists already" in text(app)
        await press("escape")  # back to the folder
        assert isinstance(app.screen, Folder)
        await press("enter", "enter", "space", "enter", "down", "enter", "up", "enter", "enter", "enter")
        answers = created[0]
        assert answers["name"] == "bluetooth" and answers["templates"] == ["android"]
        assert answers["mode"] == "selected" and answers["idle"] == "30m"
    drive(app, steps)


def test_nothing_is_created_after_escape(app, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "create", lambda *_: pytest.fail("created"))

    async def steps(press, pilot):
        await press("n", "escape")
        assert isinstance(app.screen, screen.Home)
        assert not any(isinstance(page, Dialog) for page in app.screen_stack)
    drive(app, steps)


REAL = """
import asyncio, sys
sys.path.insert(0, {source!r})
from krabice import screen
app = screen.KrabiceApp()
async def wait(pilot, check, seconds=40):
    for _ in range(seconds * 5):
        await pilot.pause(0.2)
        if check():
            await pilot.pause(0.5)  # a new dialog needs a moment before it takes keys
            return
    raise SystemExit(f"waited for nothing after {{done}}, {{app.krabice}}: {{app.job!r}} {{app.result!r}} {{app.screen}} {{list(app.log_lines)[-5:]}}")
def kind(): return app.krabice[0]["kind"] if app.krabice else ""
def free(): return not app.job
async def main():
    async with app.run_test(size=(80, 24)) as pilot:
        await wait(pilot, lambda: free() and app.krabice == [])
        await pilot.press("enter")
        await pilot.pause(0.5)
        await pilot.press("enter", "home", *["delete"] * 9, *{name!r}, "enter", *["enter"] * 5)
        await wait(pilot, lambda: free() and app.krabice and isinstance(app.screen, screen.Message))
        await pilot.press("enter")
        await wait(pilot, lambda: isinstance(app.screen, screen.Home))
        done.append(f"created {{app.krabice[0]['name']}} {{kind()}}")
        await pilot.press("o")
        await wait(pilot, lambda: isinstance(app.screen, screen.Message))
        await pilot.press("enter")
        await wait(pilot, lambda: free() and kind() in ("running", "idle"))
        done.append("open")
        await wait(pilot, lambda: isinstance(app.screen, screen.Home))
        await pilot.press("enter"); await wait(pilot, lambda: getattr(app.screen, "branches", None) == [])
        done.append("tabs")
        await pilot.press("s")
        await wait(pilot, lambda: free() and kind() == "stopped")
        done.append(f"stopped {{any('podman stop' in line for line in app.log_lines)}} {{any('token=' in line for line in app.log_lines)}}")
done = []
asyncio.run(main())
print(*done, sep=chr(10))
"""


def test_real_krabice(world):
    project, name = world.folder("project"), f"t{world.id}-real"
    run("git", "init", "-q", project)
    world.names.append(name)
    result = run(sys.executable, "-B", "-c", "import os; os.chdir({!r})\n".format(str(project)) + REAL.format(source=str(world.source), name=name),
                 env=world.env, timeout=170)
    assert result.stdout.splitlines() == [f"created {name} stopped", "open", "tabs", "stopped True False"], result.stdout + result.stderr[-3000:]
    assert str(project).replace(str(project.home()), "~") in world.settings(name).read_text()
