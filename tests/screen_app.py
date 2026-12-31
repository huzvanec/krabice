"""The screen, driven by keys, with krabice that exist only in the tests."""

import asyncio
import time

import pytest

from krabice import cli, common, containers, folders, screen, settings, bundles

ROWS = [
    {"name": "exams", "kind": "idle", "status": "idle for 20 min, stops in 40 min", "memory": 310e6, "address": "", "disk": 4e8},
    {"name": "touchpad", "kind": "busy", "status": "1 agent busy", "memory": 9e8, "address": "", "disk": 1.2e9},
]
WORK = {"project": "/srv/touchpad", "branch": "agent/hello", "path": "/x", "merged": False, "unsaved": False, "busy": False, "commits": 2, "files": 1}


@pytest.fixture
def app(tmp_path, monkeypatch):
    """The screen with two krabice that exist only here. `app.typed` collects the commands it runs."""
    for name in ("exams", "touchpad"):
        values = settings.defaults()
        values["t3"].update(name=name, port=4101)
        values["folders"] = [{"path": "/srv/docs", "access": "read"}]
        values["software"]["bundles"] = ["python", "web"]
        (tmp_path / f"{name}.toml").write_text(settings.new_document(values))
    for module in (settings, common):
        monkeypatch.setattr(module, "settings_file", lambda name: tmp_path / f"{name}.toml")
    monkeypatch.setattr(settings, "data_folder", lambda name: tmp_path / name)
    monkeypatch.setattr(settings, "names", lambda: ["exams", "touchpad"])
    monkeypatch.setattr(containers, "overview", lambda disk=True: [dict(row) for row in ROWS])
    monkeypatch.setattr(containers, "sync_all", lambda: [])
    monkeypatch.setattr(folders, "SYSTEM", [])  # the test's folders can be in /tmp
    monkeypatch.setattr(folders, "PRIVATE", [])  # or in krabice's own data, where T3's copies of this project are
    monkeypatch.setattr(containers, "is_open", lambda name, info: True)
    monkeypatch.setattr(screen.podman, "inspect", lambda name: {})
    monkeypatch.setattr(containers, "branches", lambda name: {"left": [WORK]})
    monkeypatch.setattr(bundles, "LOGINS", tmp_path / "logins")
    monkeypatch.setattr(containers, "suggest_port", lambda name, port: port)
    made = screen.KrabiceApp()
    made.typed = []
    monkeypatch.setattr(cli, "dispatch", lambda words, kind: made.typed.append(words[1:] if words[0] == "--" else words))
    return made


def drive(app, steps, size=(80, 24)):
    async def go():
        async with app.run_test(size=size) as pilot:
            await pilot.pause(0.4)

            async def press(*keys):
                await pilot.press(*keys)
                await pilot.pause(0.12)
            await steps(press, pilot)
    asyncio.run(go())


async def settles(pilot, check, seconds=10):
    """Whether the screen gets to a state and stays there. A busy computer needs longer, so this doesn't rely on a fixed pause."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            await pilot.pause()  # let it finish drawing
            if check():
                return True
        await pilot.pause(0.02)
    return False


def text(app):
    """What is visible, line by line."""
    return "\n".join("".join(part.text for part in strip) for strip in app.screen._compositor.render_strips())
