"""The dialogs of the screen, and the questions for a new krabice."""

from pathlib import Path

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, SelectionList, Static
from textual.widgets.option_list import Option
from textual.widgets.selection_list import Selection

from krabice import cli, folders, network, settings, templates
from krabice.common import HOME, KrabiceError, short

BACK = object()  # what a dialog returns after Esc
IDLE = ["10m", "30m", "1h", "2h", "3h", "12h", "never"]


class Dialog(ModalScreen):
    BINDINGS = [Binding("escape", "back", "Back")]
    KEYS = "Enter choose   Esc back"

    def __init__(self, title: str, help: str = "", keys: str = ""):
        super().__init__()
        self.heading, self.help, self.keys = title, help, keys or self.KEYS

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog") as frame:
            frame.border_title = Text(self.heading)
            if self.help:
                yield Static(Text(self.help), id="help")
            yield from self.content()
            yield Static("", id="wrong")
            yield Static(Text(self.keys), id="keys")

    def content(self) -> ComposeResult:
        yield from ()

    def wrong(self, text) -> None:
        self.query_one("#wrong", Static).update(Text(str(text)))

    def action_back(self) -> None:
        self.dismiss(BACK)

    def answer_with(self, dialog: "Dialog") -> None:
        """Ask in another dialog, and use its answer for this one too."""
        def use(answer) -> None:
            if answer is not BACK:
                self.dismiss(answer)

        self.app.push_screen(dialog, use)


class Message(Dialog):
    BINDINGS = [Binding("enter", "back", "Close")]
    KEYS = "Enter close"


class Choose(Dialog):
    """One of a few options, each with a value, a label and maybe a description."""

    def __init__(self, title: str, options: list[tuple], start=None, help: str = "", keys: str = ""):
        super().__init__(title, help, keys or "↑↓ choose   Enter confirm   Esc back")
        self.options, self.start = options, start

    def content(self) -> ComposeResult:
        rows = []
        for _, label, *more in self.options:
            text = Text(label)
            if more and more[0]:
                text.append(f"\n  {more[0]}", "dim")
            rows.append(Option(text))
        yield OptionList(*rows)

    def on_mount(self) -> None:
        values = [option[0] for option in self.options]
        self.query_one(OptionList).highlighted = values.index(self.start) if self.start in values else 0

    def on_option_list_option_selected(self, event) -> None:
        self.dismiss(self.options[event.option_index][0])


class IdleTime(Choose):
    """The usual times, and any other one."""

    def __init__(self, title: str, now: str, help: str = ""):
        now = settings.idle_text(now, short=True)
        known = IDLE if now in IDLE else sorted([*IDLE, now], key=lambda text: settings.idle_seconds(text) or 1e9)
        super().__init__(title, [*((time, settings.idle_text(time).capitalize()) for time in known), ("other", "Other…")], now, help)

    def on_option_list_option_selected(self, event) -> None:
        chosen = self.options[event.option_index][0]
        if chosen != "other":
            self.dismiss(chosen)
            return
        ask = Write("After how much time?", help="For example 45m, 1h30m or 1:30. The shortest time is 5 minutes.",
                    check=lambda typed: settings.idle_text(typed, short=True))
        self.answer_with(ask)


def yes_or_no(question: str, no: str = "No", yes: str = "Yes") -> Choose:
    title, _, rest = question.partition("\n") if len(question.partition("\n")[0]) < 60 else ("Please confirm", "", question)
    return Choose(title, [(False, no), (True, yes)], help=rest)


class Write(Dialog):
    """A line of text. `check` returns what to keep, or raises KrabiceError."""

    def __init__(self, title: str, value: str = "", help: str = "", check=None, example: str = ""):
        super().__init__(title, help, "Enter confirm   Esc back")
        self.value, self.check, self.example = value, check or (lambda text: text), example

    def content(self) -> ComposeResult:
        yield Input(self.value, placeholder=self.example)

    def on_input_changed(self) -> None:
        self.wrong("")

    def on_input_submitted(self, event) -> None:
        try:
            self.dismiss(self.check(event.value.strip()))
        except KrabiceError as error:
            self.wrong(error)


class Several(Dialog):
    BINDINGS = [Binding("enter", "done", "Continue", priority=True)]

    def __init__(self, title: str, options: list[tuple[str, str]], chosen: list[str], help: str = ""):
        super().__init__(title, help, "↑↓ move   Space select   Enter continue   Esc back")
        self.options, self.chosen = options, chosen

    def content(self) -> ComposeResult:
        yield SelectionList(*(Selection(Text(label), value, value in self.chosen) for value, label in self.options))

    def action_done(self) -> None:
        picked = self.query_one(SelectionList).selected
        self.dismiss([value for value, _ in self.options if value in picked])


class Folder(Dialog):
    """Walk through folders with the arrow keys."""

    BINDINGS = [Binding("left,backspace", "up", "Up"), Binding("slash", "type", "Type")]

    def __init__(self, title: str, start: Path, help: str = "", none: bool = False):
        super().__init__(title, help, "↑↓ move   Enter choose or open   ← up   / type a path   Esc back")
        self.place, self.none = start, none

    def content(self) -> ComposeResult:
        yield OptionList()

    def on_mount(self) -> None:
        self.fill()

    def fill(self, came_from: str = "") -> None:
        self.wrong("")
        try:
            inside = sorted((path for path in self.place.iterdir() if path.is_dir() and not path.name.startswith(".")),
                            key=lambda path: path.name.lower())
        except OSError as error:
            inside = []
            self.wrong(f"{short(self.place)} can't be opened: {error.strerror}.")
        self.rows: list[tuple[str, Path | None]] = []
        try:
            folders.check_folder(self.place)
            self.rows.append(("use", self.place))
        except KrabiceError:
            pass  # such as the home folder itself, which no krabice may see
        if self.none:
            self.rows.append(("none", None))
        if self.place.parent != self.place:
            self.rows.append(("up", self.place.parent))
        self.rows += [("open", path) for path in inside]
        texts = {"use": lambda path: Text.assemble("Use ", (short(path), "bold")), "none": lambda _: Text("No project folder"),
                 "up": lambda path: Text(f"↑ {short(path)}", "dim"), "open": lambda path: Text(f"  {path.name}/")}
        menu = self.query_one(OptionList)
        menu.clear_options()
        menu.add_options([Option(texts[kind](path)) for kind, path in self.rows])
        names = [path.name if kind == "open" else "" for kind, path in self.rows]
        menu.highlighted = names.index(came_from) if came_from in names and came_from else 0

    def on_option_list_option_selected(self, event) -> None:
        kind, path = self.rows[event.option_index]
        if kind == "use":
            self.dismiss(short(path))
        elif kind == "none":
            self.dismiss("none")
        elif kind == "up":
            self.action_up()
        else:
            self.place = path
            self.fill()

    def action_up(self) -> None:
        before, self.place = self.place, self.place.parent
        self.fill(before.name)

    def action_type(self) -> None:
        def check(typed):
            return short(folders.check_folder(Path(typed).expanduser()))

        self.answer_with(Write("Type a path", f"{short(self.place)}/", check=check))


ALWAYS = "Always included: bash, git, ripgrep, jq, curl, plain Python and other small tools."


async def new_krabice(app, answers: dict) -> dict | None:
    """Ask everything about a new krabice. Every question has an answer, so Enter through all of them works."""
    answers, named = dict(answers), answers["name"] != cli.suggest_name(answers["folder"])

    def folder():
        known = Path(answers["folder"]).expanduser()
        start = Path.cwd() if answers["folder"] == "none" else known if known.is_dir() else known.parent
        return Folder("Which folder should the agents work in?", start if start.is_dir() else HOME, none=True,
                      help="The krabice sees only this folder. You can add more later.")

    questions = [
        ("folder", folder),
        ("name", lambda: Write("What is the krabice called?", answers["name"], check=cli.new_name,
                               help="Lowercase letters, digits and hyphens. T3's address contains the name.")),
        ("agents", lambda: Several("Which agents may it use?", [(agent.key, agent.name) for agent in templates.agents()], answers["agents"],
                                   help="You sign in once for all krabice. A tick only means that this one may use the agent.")),
        ("templates", lambda: Several("Which tools does it need?", [(tool.key, tool.name) for tool in templates.tools()],
                                      answers["templates"], help=f"{ALWAYS} You can add and remove tools at any time.")),
        ("network", lambda: Several("What may it reach in the network?", [(tick, f"{label}: {what}") for tick, (label, what) in network.TICKS.items()],
                                    [tick for tick in network.TICKS if answers["network"][tick]])),
        ("idle", lambda: IdleTime("When should it stop by itself?", answers["idle"],
                                  help="Only when no agent works or waits, T3 is closed, and nobody uses an opened port.")),
        ("git_name", lambda: Write("The agent's name in Git", answers["git_name"] or f"{answers['name']} agent",
                                   help="Its commits carry this name, so you can tell them from yours.")),
        ("git_email", lambda: Write("The agent's email in Git", answers["git_email"] or f"agent@{answers['name']}.invalid",
                                    help="An address that doesn't exist is fine.")),
    ]
    step = 0
    while step < len(questions):
        key, make = questions[step]
        dialog = make()
        dialog.heading = f"New krabice, {step + 1} of {len(questions)}: {dialog.heading}"
        answer = await app.push_screen_wait(dialog)
        if answer is BACK:
            if step == 0:
                return None
            step -= 1
            continue
        if key == "folder" and not named:
            answers["name"] = cli.suggest_name(answer)
        if key == "network":
            answer = {**answers["network"], **{tick: tick in answer for tick in network.TICKS}}
        answers[key] = answer
        step += 1
    return answers


ACCESS = [("read", "Read-only", "The agents can look at it"), ("write", "Writable", "The agents can change everything in it")]
