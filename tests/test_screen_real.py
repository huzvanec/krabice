"""The screen with a real krabice: create, open and stop it with keys."""

import sys

from conftest import run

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
        await pilot.press("enter")  # the welcome page
        await pilot.pause(0.5)
        await pilot.press("enter", "enter", "home", *["delete"] * 9, *{name!r}, "enter", *["enter"] * 6)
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
