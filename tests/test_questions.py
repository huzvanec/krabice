"""The questions for a new krabice, and the dialogs."""

import pytest
from screen_app import app, drive, text  # noqa: F401
from textual import events
from textual.widgets import OptionList

from krabice import cli, network, screen, settings, bundles
from krabice.common import short
from krabice.questions import Choose, Dialog, Folder, Limit, Reach, Several, yes_or_no


@pytest.fixture
def created(app, tmp_path, monkeypatch):
    """The answers that a new krabice is created with, instead of creating it."""
    (tmp_path / "code/My Project/src").mkdir(parents=True)
    (tmp_path / "code/bluetooth/deep").mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "code/My Project")
    answers = []
    monkeypatch.setattr(cli, "create", lambda given, _: answers.append(given))
    return answers


def usual(tmp_path):
    return {"folder": short(tmp_path / "code/My Project"), "name": "my-project", "agents": ["claude"], "bundles": ["python"], "agreed": set(),
            "network": network.PUBLIC_ONLY, "idle": "1h", "git_name": "my-project agent", "git_email": "agent@my-project.invalid"}


def test_only_enter(app, created, tmp_path):
    seen = []

    async def steps(press, pilot):
        await press("n")
        assert isinstance(app.screen, Folder)
        for _ in range(10):  # eight questions, "use this folder?", and "sign in now?"
            seen.append(text(app))
            await press("enter")
        assert created == [usual(tmp_path)]
        for number, part in enumerate(["Which folder", "Use ", "called?", "Which agents", "Sign in now?", "Which software", "reach in the network?", "stop by itself?", "name in Git", "email in Git"]):
            assert part in seen[number], seen[number]
        assert "New krabice, 1 of 8" in seen[0] and "New krabice, 8 of 8" in seen[-1]
        assert "Always included: bash" in seen[5]
    drive(app, steps)


def test_no_question_about_a_known_sign_in(app, created, tmp_path):
    (tmp_path / "logins/claude").mkdir(parents=True)
    (tmp_path / "logins/claude/token").write_text("x")

    async def steps(press, pilot):
        await press("n")
        for _ in range(9):
            await press("enter")
        assert created == [usual(tmp_path)]
    drive(app, steps)


def test_folders_like_a_tree(app, created, tmp_path):
    code = tmp_path / "code"

    async def steps(press, pilot):
        def rows():
            menu = app.screen.query_one(OptionList)
            return [str(menu.get_option_at_index(number).prompt) for number in range(menu.option_count)], menu.highlighted

        await press("n")
        assert rows() == ([short(code / "My Project"), "└── src", "No project folder"], 0)
        await press("left")
        assert rows() == ([short(code), "├── bluetooth", "└── My Project", "No project folder"], 2)  # where it came from
        await press("up", "right")
        assert rows()[0][:2] == [short(code / "bluetooth"), "└── deep"]
        await press("left", "enter")
        assert f"Use {short(code)}/bluetooth?" in text(app).replace("│", "").replace("\n", "").replace("  ", "") or "bluetooth?" in text(app)
        await press("down", "enter")  # no, choose another one
        assert isinstance(app.screen, Folder)
        await press("enter", "enter")
        assert app.screen.query_one("Input").value == "bluetooth"
        await press("home", *["delete"] * 9, *"exams", "enter")
        assert "exists already" in text(app)
        await press("escape")  # one step back
        assert isinstance(app.screen, Folder) and rows()[0][0].endswith("bluetooth")
        await press("end", "enter")
        assert app.screen.query_one("Input").value == "project"  # without a folder
    drive(app, steps)


def test_hidden_folders_come_last(app, created, tmp_path):
    (tmp_path / "code/My Project/.github/workflows").mkdir(parents=True)
    (tmp_path / "code/My Project/.env").write_text("")

    async def steps(press, pilot):
        def rows():
            menu = app.screen.query_one(OptionList)
            return [str(menu.get_option_at_index(number).prompt) for number in range(menu.option_count)]

        await press("n")
        assert rows() == [short(tmp_path / "code/My Project"), "├── src", "└── .github", "No project folder"]
        await press("down", "down", "right")
        assert rows()[:2] == [short(tmp_path / "code/My Project/.github"), "└── workflows"]
    drive(app, steps)


def test_other_answers(app, created):
    async def steps(press, pilot):
        await press("n", "enter", "enter", "enter")
        await press("space", "enter")  # no agent
        assert isinstance(app.screen, Several)
        await press("space")  # Python: first says what no longer works
        assert "Leave out Python?" in text(app)
        await press("enter")
        assert app.screen.query_one("SelectionList").selected == ["python"]
        await press("space")
        await press("down", "enter")
        await press(*["down"] * [bundle.key for bundle in bundles.software()].index("web"), "space")
        await press("enter")
        assert isinstance(app.screen, Reach)
        await press("space", "down", "space", "down")  # internet off, computer on
        assert "Webdev" in text(app) and "Claude Code" not in text(app) and "[ ] registry.npmjs.org" in text(app)
        await press("down", "space")  # all sites of a bundle
        assert "[✓] Webdev" in text(app) and "[✓] nodejs.org" in text(app)
        await press("down", "space")
        assert "[–] Webdev" in text(app) and "[ ] registry.npmjs.org" in text(app) and "[✓] nodejs.org" in text(app)
        await press(*["down"] * len(bundles.load("web").sites), "enter")
        await press(*"github.com", "enter")
        await press("down", "down", "space")
        await press(*"bad.example", "enter")
        assert "Always allowed: github.com" in text(app) and "Always blocked: bad.example" in text(app)
        await press("up", "enter")
        await press(*"api.github.com", "enter")
        assert "already always allowed" in text(app)
        await press("escape", "up", "enter")
        await press("end", "enter", *"30m", "enter")  # an own time
        await press("enter", "enter")
        answers = created[0]
        assert answers["agents"] == [] and answers["bundles"] == ["web"] and answers["idle"] == "30m"
        assert answers["network"] == {**network.PUBLIC_ONLY, "internet": False, "computer": True, "allowed": [*bundles.load("web").sites[1:], "github.com"], "blocked": ["bad.example"]}
    drive(app, steps)


@pytest.mark.parametrize("key, danger", [("podman", "kernel vulnerabilities"), ("nvidia", "vulnerabilities in NVIDIA's driver")])
def test_looser_rules_warn_as_soon_as_they_are_ticked(app, created, monkeypatch, key, danger):
    monkeypatch.setattr(cli, "check_computer", lambda bundle: None)

    async def steps(press, pilot):
        def ticked():
            return key in app.screen.query_one("SelectionList").selected

        await press("n", *["enter"] * 5)
        await press(*["down"] * [bundle.key for bundle in bundles.software()].index(key), "space")
        said = " ".join(text(app).replace("│", " ").split())  # without the frame, because the lines are wrapped
        assert f"The bundle {bundles.load(key).name} loosens the restrictions" in said and f"less protected against {danger}." in said
        assert "Cancel" in text(app) and "Add anyway" in text(app)
        await press("enter")  # Cancel comes first
        assert not ticked()
        await press("space", "escape")
        assert not ticked()
        await press("space", "down", "enter")
        assert ticked()
        await press("space")  # no warning when it loses its tick
        assert isinstance(app.screen, Several) and not ticked()
        await press("space", "down", "enter", *["enter"] * 5)
        assert created[0]["bundles"] == ["python", key] and created[0]["agreed"] == {key}
    drive(app, steps)


def test_no_tick_without_a_graphics_card(app, created, monkeypatch, tmp_path):
    """The message comes at once, and the other answers stay."""
    monkeypatch.setattr(cli.nvidia, "VERSION", tmp_path / "no-driver")
    monkeypatch.setattr(cli.nvidia.shutil, "which", lambda *_, **__: None)

    async def steps(press, pilot):
        await press("n", *["enter"] * 5)
        await press(*["down"] * [bundle.key for bundle in bundles.software()].index("nvidia"), "space")
        assert isinstance(app.screen, screen.Message) and "NVIDIA's own driver doesn't run on this computer" in text(app)
        await press("enter")
        assert isinstance(app.screen, Several) and app.screen.query_one("SelectionList").selected == ["python"]
        await press(*["enter"] * 6)
        assert created == [usual(tmp_path)]
    drive(app, steps)


def test_leaving_without_a_krabice(app, created):
    async def steps(press, pilot):
        def closed():
            return isinstance(app.screen, screen.Home) and not any(isinstance(page, Dialog) for page in app.screen_stack)

        await press("n", "escape")
        assert closed()
        await press("n", "q")
        assert "Discard this new krabice?" in text(app)
        await press("enter")
        assert isinstance(app.screen, Folder)
        await press("q", "down", "enter")
        assert closed()
        await press("n", "enter", "enter", "end", "q")  # the name: here it is a letter
        assert app.screen.query_one("Input").value == "my-projectq"
        await press("backspace", "enter", "enter", "q", "down", "enter")  # at the sign-in
        assert closed() and not created
        await press("n", "enter", "q", "down", "enter")  # at "use this folder?"
        assert closed() and not created
    drive(app, steps)


def test_sign_in_right_there(app, created, monkeypatch):
    signed = []
    monkeypatch.setattr(screen.tools, "sign_in", lambda agent: signed.append(agent.key))
    monkeypatch.setattr(app, "leave_for", lambda program: program())

    async def steps(press, pilot):
        await press("n", "enter", "enter", "enter", "enter")
        assert isinstance(app.screen, Choose) and "Once is enough for all your krabice" in text(app)
        await press("down", "enter")
        assert signed == ["claude"] and isinstance(app.screen, Several)
    drive(app, steps)


def test_own_bundles_and_agents_are_marked(app, created, tmp_path, monkeypatch):
    monkeypatch.setattr(bundles, "PLACES", (tmp_path / "own", bundles.PLACES[1]))
    for kind, extra in (("bundles", ""), ("agents", "login = { command = ['x'], variable = 'X', pattern = 'x' }")):
        (tmp_path / "own" / kind / "aaa").mkdir(parents=True) if kind == "bundles" else (tmp_path / "own" / kind / "bbb").mkdir(parents=True)
        (tmp_path / "own" / kind / ("aaa" if kind == "bundles" else "bbb") / bundles.FILES[kind]).write_text(f"name = 'My {kind}'\n{extra}")

    async def steps(press, pilot):
        def choices():
            menu = app.screen.query_one(OptionList)
            return [str(menu.get_option_at_index(number).prompt) for number in range(menu.option_count)]

        await press("n", "enter", "enter", "enter")
        assert choices() == ["Claude Code", "My agents  added by you"] and "You can add your own agents in" in " ".join(text(app).replace("│", "").split())
        await press("enter", "enter")
        assert choices()[-1].split("  ")[0] == "My bundles" and choices()[-1].endswith("  added by you") and not any("added by you" in label for label in choices()[:-1])
        assert "You can add your own bundles in" in " ".join(text(app).replace("│", "").split())
    drive(app, steps, size=(120, 40))  # the help shows the path of the test's folder, which can be long


def test_a_typed_folder(app, created, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    async def steps(press, pilot):
        await press("n")
        await press("slash")
        await press("end", *"nothing", "enter")
        assert "spelling" in text(app)
        await press(*["backspace"] * 7, *"code/bluetooth", "enter")
        assert "New krabice, 2 of 8" in text(app) and app.screen.query_one("Input").value == "bluetooth"
    drive(app, steps)


@pytest.mark.parametrize("kind, usual, none, own, shown, refused", [
    ("idle", "1h", "never", "3h", "3 hours", "4m"), ("memory", settings.DEFAULTS["memory"], "unlimited", "2.5g", "2.5 GB", "100m")])
def test_limits_work_the_same(app, kind, usual, none, own, shown, refused):
    answers = []

    async def steps(press, pilot):
        def rows():
            menu = app.screen.query_one(OptionList)
            return [str(menu.get_option_at_index(number).prompt) for number in range(menu.option_count)], menu.highlighted

        async def ask(now):
            app.push_screen(Limit(kind, now), answers.append)
            await pilot.pause(0.2)

        await ask(usual)
        assert rows()[0][0].endswith(" (default)") and rows()[0][1:] == [none.capitalize(), "Custom…"] and rows()[1] == 0
        await press("enter")
        await ask(none)
        assert rows()[1] == 1
        await press("enter")
        await ask(own)  # an own value is shown, and Enter changes it
        assert rows()[0][2] == f"Custom ({shown})…" and len(rows()[0]) == 3 and rows()[1] == 2
        await press("enter")
        assert app.screen.query_one("Input").value == own
        await press("escape")
        assert rows()[1] == 2
        await press("enter", *["backspace"] * len(own), *refused, "enter")
        assert "too" in text(app)
        await press(*["backspace"] * len(refused), *own, "enter")
        assert answers == [usual, none, own]
    drive(app, steps)


def test_two_quick_enters_answer_only_once(app):
    async def steps(press, pilot):
        await press("enter")
        page, answers = app.screen, []
        assert isinstance(page, screen.One)
        app.push_screen(yes_or_no("Really?"), answers.append)
        await pilot.pause(0.3)
        for _ in range(2):  # without a pause, unlike `press`
            app.post_message(events.Key("enter", "\r"))
        await pilot.pause(0.3)
        assert answers == [False] and app.screen is page
    drive(app, steps)
