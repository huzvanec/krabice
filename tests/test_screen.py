"""The pages of the screen."""

import pytest
from screen_app import ROWS, WORK, app, drive, settles, text  # noqa: F401
from textual.widgets import Tabs

from krabice import bundles, cli, common, containers, network, questions, screen, settings
from krabice.cli import dispatch as real_dispatch
from krabice.common import KrabiceError
from krabice.questions import Choose, Dialog, Message


def test_overview(app):
    async def steps(press, pilot):
        shown = text(app)
        for part in ("exams", "idle for 20 min, stops in 40 min", "310 MB", "1.2 GB", "1 agent busy", "I stop idle", "All krabice"):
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
        await press("enter", "end", "enter", *"1:45", "enter")  # Stop when idle: another time
        assert app.typed.pop() == ["touchpad", "idle", "1h45m"]
        await press("enter", "end", "up", "enter")
        assert app.typed.pop() == ["touchpad", "idle", "never"]
        await press("down", "enter", "end", "enter", *"2 GB", "enter")
        assert app.typed.pop() == ["touchpad", "memory", "2g"]
        await press("enter", "end", "up", "enter")
        assert app.typed.pop() == ["touchpad", "memory", "unlimited"]
        await press("right")
        assert "/srv/docs" in text(app) and "read-only" in text(app)
        await press("enter", "enter")
        assert app.typed.pop() == ["touchpad", "folder", "add", "/srv/docs"]
        await press("right")
        assert "Claude Code" in text(app) and "Shared skills" in text(app)
        await press("right")
        assert "npm, npx, pnpm" in text(app) and "Debian packages (apt)" in text(app)
        await press("end", "enter", *"gnuplot  jq", "enter")
        assert app.typed.pop() == ["touchpad", "apt", "install", "gnuplot", "jq"]
        await press("right", "down", "down", "enter")
        assert app.typed.pop() == ["touchpad", "net", "local", "on"]
        await press("down", "enter")
        await press(*"github.com", "enter")
        assert app.typed.pop() == ["touchpad", "net", "allowed", "add", "github.com"]
        await press("right", "enter", *"5173", "enter")
        assert "Port on your computer" in text(app)
        await press("enter")
        assert app.typed.pop() == ["touchpad", "port", "add", "5173", "--as", "5173"]
        assert "touchpad → your computer" in text(app) and "Your computer → touchpad" in text(app)
        await press("end", "enter", *"5432", "enter")
        assert app.typed.pop() == ["touchpad", "host-port", "add", "5432"]
        await press("right", "enter")
        assert app.typed.pop() == ["touchpad", "backup", "on"]
        await press("right")
        assert "Sign in with another browser" in text(app)
        await press("right")
        assert "agent@touchpad.invalid" in text(app)
        await press("right")
        assert app.screen.query_one(Tabs).active == "overview"
        await press("escape")
        assert isinstance(app.screen, screen.Home)
    drive(app, steps)


@pytest.mark.parametrize("size", [(80, 24), (140, 40), screen.SMALLEST])
def test_internal_folders_are_dim(app, size):
    """Only their paths are dim, not the titles. The cursor scrolls through them, and Enter does nothing."""
    async def steps(press, pilot):
        await press("enter", "right")
        rows, menu = app.screen.rows, app.screen.query_one("OptionList")
        title = next(number for number, (label, _) in enumerate(rows) if "Internal folders" in str(label))
        assert title > next(number for number, (label, _) in enumerate(rows) if "+ Add a folder" in str(label))
        assert len(rows) - title > 5 and all(action in (None, screen.only_shown) for _, action in rows[title:])
        assert rows[title][0].style == "bold"
        below = [label for label, _ in rows[title + 1:]]
        assert {label.style for label in below} == {"", "dim"}
        assert all((label.style == "") == label.plain.startswith(("  Agent ", "  Bundle ")) for label in below)
        for number in range(title + 1, len(rows)):
            menu.highlighted = number
            await press("enter")
            assert isinstance(app.screen, screen.One) and not app.typed
        await press("home", "end")
        assert "~/.local/share/krabice/shared/web " in text(app), text(app)
    drive(app, steps, size=size)


CHANGES = {
    "overview": ("idle", "3h", "3 hours"),
    "folders": ("folders", [{"path": "/srv/newdocs", "access": "read"}], "newdocs"),
    "agents": ("agents", [], "+ Add an agent"),
    "software": ("software.bundles", ["documents"], "poppler-utils"),
    "backups": ("backup", True, "[✓] Back up commits"),
    "network": ("network.blocked", ["evil.example"], "evil.example"),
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
        await press("end", "up", "enter")
        assert "git -C /srv/touchpad merge agent/hello" in text(app)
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


def test_no_is_not_a_problem(app, monkeypatch):
    def command(words, kind):
        if not kind(words).confirm("Really?"):
            raise common.Declined()

    monkeypatch.setattr(cli, "dispatch", command)

    async def steps(press, pilot):
        for answer in ("escape", "enter"):
            await press("o")
            assert isinstance(app.screen, Choose)
            await press(answer)
            assert isinstance(app.screen, screen.Home)
            assert "Nothing changed" in text(app) and "Error" not in text(app)
    drive(app, steps)


def test_lines_from_before_the_screen_are_in_the_log(app, monkeypatch, capsys):
    monkeypatch.setattr(cli, "ready", lambda: common.show("Look at the machine", "$ podman info"))
    monkeypatch.setattr(screen.KrabiceApp, "run", lambda self: app.typed.append(list(self.log_lines)))
    monkeypatch.setattr(cli.Input, "interactive", True)
    real_dispatch([], cli.Input)
    assert app.typed == [["# Look at the machine", "$ podman info"]]
    printed = capsys.readouterr()
    assert not printed.out and not printed.err


def test_one_thing_at_a_time(app, monkeypatch):
    import threading
    done = threading.Event()
    monkeypatch.setattr(cli, "dispatch", lambda words, kind: (app.typed.append(words[1:]), common.show("$ podman start"), done.wait(5)))

    async def steps(press, pilot):
        await press("o")
        assert "Opening “exams”" in text(app) and "$ podman start" in text(app)
        await press("s")
        assert app.typed == [["exams", "open"]]
        await press("q")
        assert app.is_running
        done.set()
        await pilot.pause(0.4)
        app.log_lines.append("word " * 40 + "end")
        await press("l")
        await pilot.pause(0.2)
        shown = text(app)
        assert "$ podman start" in shown and shown.count("word") == 40 and "end" in shown  # nothing is cut off
    drive(app, steps)


def test_q_closes_one_page_at_a_time(app):
    async def steps(press, pilot):
        await press("enter", "l", "q")
        assert isinstance(app.screen, screen.One)
        await press("enter")
        assert isinstance(app.screen, Choose)
        await press("q")
        assert isinstance(app.screen, screen.One)
        await press("right")  # folders
        await press("down", "enter", "slash", "q")
        assert app.screen.query_one("Input").value.endswith("q")  # a letter in a text field
        await press("escape", "q", "q")
        assert isinstance(app.screen, screen.Home)
        await press("q")
        assert not app.is_running or app._exit
    drive(app, steps)


def test_values_stand_next_to_their_labels(app):
    async def steps(press, pilot):
        await press("down", "enter")
        await pilot.pause(0.5)
        shown = text(app).splitlines()
        for label, value in (("Memory ", "900 MB"), ("Stop when idle", "after 1 hour"), ("Memory limit", settings.memory_text(settings.DEFAULTS["memory"])), ("Open T3", "O"), ("agent/hello", "2 commits")):
            line = next(line for line in shown if label in line)
            assert 0 < line.rindex(value) - line.index(label) <= 24, line
        merged = next(line for line in shown if "merged project copies" in line)
        assert merged.split("copies")[1].split()[0] == "0"
        order = [next(number for number, line in enumerate(shown) if line.strip("│ ").startswith(title)) for title in ("Status", "Settings", "Actions", "Unmerged", "Danger")]
        assert order == sorted(order)
    drive(app, steps, size=(160, 40))


def test_the_cursor_also_goes_to_rows_that_only_show_something(app):
    async def steps(press, pilot):
        await press("enter")
        await pilot.pause(0.3)
        menu = app.screen.query_one("OptionList")
        at = menu.highlighted
        assert "Stop when idle" in str(app.screen.rows[at][0])
        await press("up")
        assert "Disk" in str(app.screen.rows[menu.highlighted][0])
        await press("enter")
        assert isinstance(app.screen, screen.One) and not app.typed
        await press("up")
        assert "Memory" in str(app.screen.rows[menu.highlighted][0])
        app.redraw()
        await pilot.pause(0.2)
        assert "Memory" in str(app.screen.rows[menu.highlighted][0])
    drive(app, steps)


@pytest.mark.parametrize("size", [(80, 24), (60, 20), screen.SMALLEST])
def test_every_tab_fits_the_window(app, size):
    async def steps(press, pilot):
        await press("enter")
        for number, tab in enumerate(screen.TABS):
            await pilot.pause(0.5)  # the tabs scroll
            shown = text(app).splitlines()
            line = next(line for line in shown if tab in line)
            assert ("›" in line) == (size[0] < 80 and number < 5) or 0 < number < 8, line
            assert ("‹" in line) == (size[0] < 80 and number > 4) or 0 < number < 8, line
            assert any("↑↓" in line for line in shown) and "Esc" in "".join(shown[-6:]) and "command log" in "".join(shown[-3:])
            await press("right")
    drive(app, steps, size=size)


def test_gray_while_it_works(app):  # noqa: F811
    from krabice.questions import GRAY, Keys

    async def steps(press, pilot):
        await press("enter")
        app.job, app.since = "Installing", 0.0
        app.redraw()
        await pilot.pause(0.2)
        page = app.screen
        styles = {str(option.prompt).strip().split("  ")[0]: option.prompt.style for option in page.query_one("OptionList")._options}
        assert styles["Stop when idle"] == styles["Delete this krabice"] == GRAY != styles["Memory"]
        assert page.query_one(Keys).gray == {"Enter", "O", "S", "R"}
        await press("enter", "o", "s", "r")
        assert not app.typed and app.screen is page and "Still busy" in text(app)
        await press("right")
        assert "/srv/docs" in text(app)  # looking around still works
        await press("l")
        assert "Command log" in text(app)
        await press("escape", "left")
        app.finished("")
        await pilot.pause(0.2)
        assert not page.query_one(Keys).gray and "Still busy" not in text(app)
        await press("o")
        assert app.typed.pop() == ["exams", "open"]
    drive(app, steps)


def test_command_log_has_colors(app):  # noqa: F811
    async def steps(press, pilot):
        app.log_lines.extend(["# Stop it", "$ podman stop", "> write a", "> delete a", "  output"])
        await press("l")
        await pilot.pause(0.2)
        colors = [next(part.style.color.number for part in line if part.text.strip()) for line in app.screen.query_one("RichLog").lines]
        assert colors == [common.GRAY, common.BLUE, common.GREEN, common.RED, common.GRAY]
    drive(app, steps)


def test_done(app):  # noqa: F811
    """A command to type has its own line, and the ranges of the local network fit on one."""
    async def steps(press, pilot):
        app.said = ["Reachable from “exams”: Internet", "\nAllow it:\n  krabice exams host-port add <port>"]
        app.finished("")
        await pilot.pause(0.2)
        assert "Done" in text(app) and "  krabice exams host-port add <port>  " in text(app)
        await press("enter")
        assert "Done" not in text(app) and "Reachable from" in text(app) and "Allow it" not in text(app)
        app.push_screen(questions.Reach("Reachable networks", network.PUBLIC_ONLY))
        await pilot.pause(0.2)
        assert any("10.0.0.0/8" in line and "100.64.0.0/10" in line for line in text(app).splitlines()), text(app)
    drive(app, steps)


def test_sites_to_tick(app):  # noqa: F811
    """With the internet off, there is a row for each agent and bundle, and for each of their sites. Nothing is ticked at first."""
    async def steps(press, pilot):
        await press("enter")
        app.screen.query_one(Tabs).active = "network"
        await pilot.pause(0.2)
        assert "Claude Code" not in text(app)
        await press("enter")
        assert app.typed.pop() == ["exams", "net", "internet", "off"]
        containers.set_option("exams", "network.internet", False)
        app.redraw()
        await pilot.pause(0.2)
        shown = text(app)
        assert "[ ] Claude Code" in shown and "[ ] pypi.org" in shown and "Sites needed by agents and bundles" in shown and "✓" not in shown and "–" not in shown
        await press("down", "down", "down", "enter")
        assert app.typed.pop() == ["exams", "net", "allowed", "add", "claude"]
        await press("down", "space")  # as in the questions for a new krabice
        assert app.typed.pop() == ["exams", "net", "allowed", "add", "api.anthropic.com"]
        containers.set_option("exams", "network.allowed", ["anthropic.com", "pypi.org", "files.pythonhosted.org", "other.example"])
        containers.set_option("exams", "network.blocked", ["claude.ai"])
        app.redraw()
        await pilot.pause(0.2)
        shown = text(app)
        assert "[–] Claude Code" in shown and "[✓] api.anthropic.com  covered by anthropic.com" in shown and "claude.ai  overridden by the blocked list" in shown and "[✓] Python" in shown
        assert shown.count("pypi.org") == 1 and "  other.example" in shown  # each allowed site has one row
        await press(*["down"] * 4, "enter")
        assert app.typed.pop() == ["exams", "net", "allowed", "remove", "python"]
    drive(app, steps, size=(80, 40))


def test_backups_to_keep(app):  # noqa: F811
    async def steps(press, pilot):
        await press("enter")
        app.screen.query_one(Tabs).active = "backups"
        await pilot.pause(0.2)
        assert "Backups per project" not in text(app)
        containers.set_option("exams", "backup", True)
        app.redraw()
        await pilot.pause(0.2)
        assert "Backups per project" in text(app)
        await press("down", "enter", "backspace", *"99", "enter")
        assert "Use 1 to 50" in text(app) and not app.typed
        await press("backspace", "backspace", *"12", "enter")
        assert app.typed.pop() == ["exams", "backup", "keep", "12"]
    drive(app, steps)


def test_too_small_a_window(app):  # noqa: F811
    async def steps(press, pilot):
        await press("enter")
        await pilot.resize_terminal(30, 10)
        await pilot.pause(0.4)
        assert isinstance(app.screen, screen.TooSmall) and "Window too small" in text(app) and "30×10" in text(app)
        await press("enter", "s", "q")  # keys don't reach what is hidden
        assert not app.typed and isinstance(app.screen, screen.TooSmall)
        await pilot.resize_terminal(80, 24)
        await pilot.pause(0.4)
        assert isinstance(app.screen, screen.One) and "Stop when idle" in text(app)
    drive(app, steps)

    async def small_from_the_start(press, pilot):
        assert isinstance(app.screen, screen.TooSmall) and "30×10" in text(app) and "44×16" in text(app)
    app = screen.KrabiceApp()
    drive(app, small_from_the_start, size=(30, 10))


def test_backups_can_be_got_back(app, tmp_path, monkeypatch):
    monkeypatch.setattr(screen.tools, "BACKUPS", tmp_path)
    (tmp_path / "exams").mkdir()
    (tmp_path / "exams/website-123456-20261227-101500.bundle").write_text("x" * 5000)

    async def steps(press, pilot):
        await press("enter")
        app.screen.query_one(Tabs).active = "backups"
        await pilot.pause(0.3)
        assert "website" in text(app) and "5.0 kB" in text(app)
        await press("down", "enter")
        await press("enter")
        assert "git clone" in app.clipboard and "website-restored" in app.clipboard
    drive(app, steps)


def test_agents(app, tmp_path):
    async def steps(press, pilot):
        await press("a")
        assert "Claude Code" in text(app) and "not signed in" in text(app) and "used by 2 krabice" in text(app) and "Add an agent" not in text(app)
        await press("enter", "enter")
        assert app.typed.pop() == ["agents", "sign-in", "claude"]
        (tmp_path / "logins/claude").mkdir(parents=True)
        (tmp_path / "logins/claude/token").write_text("x")
        app.redraw()
        await pilot.pause(0.2)
        assert "not signed in" not in text(app)
        await press("enter")
        assert "switch account" in text(app)
        await press("end", "enter")
        assert app.typed.pop() == ["agents", "sign-out", "claude"]
        await press("q")
        assert isinstance(app.screen, screen.Home)
    drive(app, steps)


def test_a_second_agent_can_be_added(app, tmp_path, monkeypatch):
    from krabice import bundles
    monkeypatch.setattr(bundles, "PLACES", (tmp_path, bundles.PLACES[1]))
    (tmp_path / "agents/other").mkdir(parents=True)
    (tmp_path / "agents/other/agent.toml").write_text("name = 'Other agent'\nlogin = { command = ['x'], variable = 'X', pattern = 'x' }")

    async def steps(press, pilot):
        await press("a")
        assert "+ Add an agent" in text(app) and "Other agent" not in text(app)
        await press("end", "enter", "enter")
        assert app.typed.pop() == ["agents", "sign-in", "other"]
    drive(app, steps)


def test_welcome_without_a_krabice(app, monkeypatch):
    rows = []
    monkeypatch.setattr(containers, "overview", lambda disk=True: list(rows))
    monkeypatch.setattr(settings, "names", lambda: [row["name"] for row in rows])

    async def steps(press, pilot):
        assert "Welcome to krabice" in text(app) and "Create your first krabice" in text(app) and "Claude Code" in text(app)
        await press("enter")
        assert "New krabice, 1 of 8" in text(app)
        await press("escape")
        rows.append(dict(ROWS[0]))
        app.refresh_now()
        await pilot.pause(0.3)
        assert isinstance(app.screen, screen.Home) and "exams" in text(app)
    drive(app, steps)


LEFT = {**WORK, "branch": "agent/hello", "unsaved": True, "lost": [], "closed": [], "broken": False}


@pytest.mark.parametrize("copies", [1, 40])
def test_delete_shows_what_is_lost_before_it_asks(app, monkeypatch, copies):
    deleted = []
    monkeypatch.setattr(cli, "dispatch", real_dispatch)
    monkeypatch.setattr(containers, "unfinished_work", lambda name: [{**LEFT, "branch": f"agent/{number}"} for number in range(copies)])
    monkeypatch.setattr(containers, "delete", deleted.append)

    async def steps(press, pilot):
        await press("enter")
        app.screen.run_command("delete")
        await pilot.pause(0.5)
        if copies > 1:  # a page of its own, from the start
            assert "agent/0:" in text(app) and "scroll for more" in text(app) and "agent/39:" not in text(app) and "Delete “exams”" not in text(app)
            await press(*["pagedown"] * 12)
            assert "agent/39:" in text(app) and not deleted
            await press("enter")
        else:
            assert "agent/0:" in text(app) and "uncommitted changes will be lost" in " ".join(text(app).replace("│", "").split())
        assert "Delete “exams”" in text(app) and "Yes" in text(app) and not deleted
        await press("enter")  # No comes first
        assert not deleted
    drive(app, steps)


def test_script_of_an_own_bundle_is_shown_before_it_runs(app, tmp_path, monkeypatch):
    place = tmp_path / "bundles/mine"
    place.mkdir(parents=True)
    (place / "bundle.toml").write_text("name = 'Mine'\nscript = 'in.sh'\n")
    (place / "in.sh").write_text("echo the first line\n" + "true\n" * 60 + "echo the last line\n")
    monkeypatch.setattr(bundles, "PLACES", (tmp_path, bundles.PLACES[1]))
    monkeypatch.setattr(cli, "dispatch", real_dispatch)
    monkeypatch.setattr(containers, "add_bundle", lambda *_: pytest.fail("nobody agreed"))

    async def steps(press, pilot):
        await press("enter")
        app.screen.run_command("bundle", "install", "mine")
        await pilot.pause(0.5)
        assert "The script of Mine" in text(app) and "echo the first line" in text(app) and "Run this script" not in text(app)
        await press(*["pagedown"] * 8)
        assert "echo the last line" in text(app)
        await press("enter")
        assert "Run this script" in text(app)
        await press("enter")
    drive(app, steps)


@pytest.mark.parametrize("width", [44, 50, 63, 80, 120])
def test_question_stays_in_sight(app, width):
    """With a list of any length in any window: together, or the list first on a page of its own."""
    question = "Delete “touchpad” with its conversations and settings?\nProject folders and Git backups stay.\n\n"

    async def steps(press, pilot):
        for height in (16, 20, 24, 30, 40):
            await pilot.resize_terminal(width, height)
            for number in (1, 3, 5, 8, 12, 20):
                rows = "\n".join(f"  ~/code/touchpad, agent/{row}: uncommitted changes will be lost and unmerged, the branch stays in your project" for row in range(number))
                app.do("Asking", lambda given: given.confirm(question + rows))
                case = width, height, number
                assert await settles(pilot, lambda: isinstance(app.screen, Dialog) and "agent/0:" in text(app)), (case, text(app))
                alone = isinstance(app.screen, Message)
                if alone:
                    await pilot.press("enter")

                def in_sight():
                    shown = text(app)
                    return (isinstance(app.screen, Choose) and "Delete “touchpad”" in shown and " No " in shown and " Yes " in shown
                            and (alone or "agent/0:" in shown and f"agent/{number - 1}:" in shown))
                assert await settles(pilot, in_sight), (case, text(app))
                await pilot.press("enter")
                assert await settles(pilot, lambda: not app.job and not isinstance(app.screen, Dialog)), (case, text(app))
    drive(app, steps)


def test_sign_in_link_for_another_browser(app, monkeypatch):
    """The link stays in sight after copying it, and only opens in the default browser if the owner says so."""
    link, browsed, copied, works = "http://touchpad.localhost:4101/pair#token=ABCDEFGH2345", [], [], []
    monkeypatch.setattr(cli, "browse", lambda link: browsed.append(link) or bool(works))
    monkeypatch.setattr(app, "copy_to_clipboard", copied.append)

    async def steps(press, pilot):
        def ask():
            app.do("Opening", lambda given: given.hand_over("touchpad", link))

        ask()
        await pilot.pause(0.2)
        assert link in text(app) and "Valid once" in text(app) and not browsed
        await press("enter")
        assert copied == [link] and not browsed
        assert link in text(app) and "Copied, if your terminal supports it" in text(app) and " Close " in text(app)
        await press("down", "enter")
        assert browsed == [link] and link in text(app) and "Couldn't open a browser" in text(app)
        works.append(True)
        await press("enter")
        assert len(browsed) == 2 and not isinstance(app.screen, Choose)
        assert "Opened T3 in your browser" in text(app) and "token" not in text(app)
        ask()
        await pilot.pause(0.2)
        await press("escape")
        assert len(browsed) == 2 and not isinstance(app.screen, Choose) and "token" not in text(app)
    drive(app, steps)


def test_menu_offers_a_sign_in_link(app):
    async def steps(press, pilot):
        await press("down", "enter", *["right"] * screen.TABS.index("T3"))
        await press("end", "enter")
        assert app.typed.pop() == ["touchpad", "open", "--sign-in"]
    drive(app, steps)
