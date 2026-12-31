"""The dialogs of the screen, and the questions for a new krabice."""

import re
import textwrap
from pathlib import Path

from rich.text import Text
from textual.app import ComposeResult
from textual.await_complete import AwaitComplete
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, SelectionList, Static
from textual.widgets.option_list import Option
from textual.widgets.selection_list import Selection

from krabice import cli, folders, network, settings, bundles, tools
from krabice.common import HOME, KrabiceError, short
from krabice.sites import covers, parse_site

BACK = object()  # what a dialog returns after Esc
DISCARD = object()  # after Q while a new krabice is being described
KEY = "bold cyan"
GRAY = "bright_black"  # what isn't available while krabice works


class Keys(Static):
    """“Enter choose   Esc back” with the keys in colour and the words dim. A key stays together with its words."""

    def __init__(self, text: str):
        super().__init__(id="keys")
        self.parts, self.gray = re.split(r" {3,}", text), frozenset()

    def on_mount(self) -> None:
        self.on_resize()

    def turn_gray(self, keys) -> None:
        """Show these keys as not available right now."""
        if (keys := frozenset(keys)) != self.gray:
            self.gray = keys
            self.on_resize()

    def on_resize(self) -> None:
        shown, used = Text(), 0
        for part in self.parts:
            key, _, words = part.partition(" ")
            if used and used + 2 + len(part) > (self.content_size.width or 80):
                shown.append("\n")
                used = 0
            shown.append("  " if used else "").append(key, GRAY if key in self.gray else KEY).append(f" {words}", GRAY if key in self.gray else "dim")
            used += len(part) + (2 if used else 0)
        self.update(shown)


def wrapped(label, value: str, width: int, room: int, indent: int = 2) -> Text:
    """A row with a label and a value, which goes on below itself if it is too long."""
    parts = textwrap.wrap(value, max(room - width - indent - 1, 12), break_on_hyphens=False)
    text = Text(" " * indent).append(label)
    return text.append(" " * (width + indent + 1 - len(text))).append(("\n" + " " * (width + indent + 1)).join(parts), "dim")


def shown_name(bundle: bundles.Bundle) -> Text:
    """The name of an agent or a bundle. The owner's own ones are marked."""
    return Text(bundle.name).append("  added by you" if bundle.own else "", "dim")


def with_contents(found: list[bundles.Bundle]) -> list[tuple[str, Text]]:
    """Bundles to choose from, in two columns: the name, and what is in it."""
    width = max((len(bundle.name) for bundle in found), default=0) + 2
    return [(bundle.key, Text(bundle.name.ljust(width)).append(bundle.contents, "dim").append("  added by you" if bundle.own else "", "dim")) for bundle in found]


MAY_REACH = "Sites needed by agents and bundles"


def site_rows(rules: dict, needing: list[bundles.Bundle]) -> list[tuple[Text, str, bool]]:
    """What to tick while the internet is off: each agent and bundle, and below it its sites. Returns the text, what it
    is for `net allowed`, and whether it is ticked. A line stands for a part of the sites."""
    rows = []
    for bundle in needing:
        allowed = [site for site in bundle.sites if network.entry_for(rules, "allowed", site)]
        whole = len(allowed) == len(bundle.sites)
        rows.append((Text.assemble("[", ("✓" if whole else "–" if allowed else " ", "green"), "] ", bundle.short_name), bundle.key, whole))
        for site in bundle.sites:
            text = Text.assemble("    [", ("✓" if site in allowed else " ", "green"), "] ", site)
            if network.entry_for(rules, "blocked", site):
                text.append("  but blocked, which wins", "yellow")
            elif site in allowed and site not in rules["allowed"]:
                text.append(f"  through {network.entry_for(rules, 'allowed', site)}", "dim")
            rows.append((text, site, site in allowed))
    return rows


def other_sites(rules: dict, needing: list[bundles.Bundle]) -> list[str]:
    """The allowed ones without a row above."""
    shown = {site for bundle in needing for site in bundle.sites}
    return [site for site in rules["allowed"] if site not in shown]


def add_your_own(kind: str) -> str:
    return f"You can add your own {kind} in {short(bundles.PLACES[0] / kind)}."


class Dialog(ModalScreen):
    BINDINGS = [Binding("escape", "back", "Back"), Binding("q", "close", "Close")]
    KEYS = "Enter choose   Esc back"

    def __init__(self, title: str, help: str = "", keys: str = ""):
        super().__init__()
        self.heading, self.help, self.keys = title, help, keys or self.KEYS
        self.frame = ""  # what the frame says, such as "New krabice, 3 of 8"

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog") as frame:
            if self.frame:
                frame.border_title = Text(self.frame)
            yield Static(Text(self.heading, "bold"), id="question")
            if self.help:
                yield Static(Text(self.help), id="help")
            yield from self.content()
            yield Static("", id="wrong")
            yield Keys(self.keys)

    def content(self) -> ComposeResult:
        yield from ()

    def wrong(self, text) -> None:
        self.query_one("#wrong", Static).update(Text(str(text)))

    def dismiss(self, result=None) -> AwaitComplete:
        """Only the dialog on top can be closed. Since Textual 8, a second answer would close the page below it."""
        return super().dismiss(result) if self.is_active else AwaitComplete()

    def action_back(self) -> None:
        self.dismiss(BACK)

    def action_close(self) -> None:
        """Q closes the dialog. In a text field it is a letter, so it never gets here."""
        if not self.frame:
            self.dismiss(BACK)
            return

        def use(answer) -> None:
            if answer is True:
                self.dismiss(DISCARD)

        self.app.push_screen(yes_or_no("Discard this new krabice?"), use)

    def answer_with(self, dialog: "Dialog", use=None) -> None:
        """Ask in another dialog. Its answer is used for this one too, or given to `use`."""
        def answered(answer) -> None:
            self.query_one("#dialog").styles.opacity = 1
            if answer is DISCARD or answer is not BACK and not use:
                self.dismiss(answer)
            elif answer is not BACK:
                use(answer)

        dialog.frame = self.frame
        self.query_one("#dialog").styles.opacity = 0  # so it doesn't show around the edges of the other one
        self.app.push_screen(dialog, answered)


class Message(Dialog):
    """Something to read. Lines that start with two spaces are commands to type, so they stand out."""

    BINDINGS = [Binding("enter", "back", "Close"), Binding("up", "scroll(-1)", "Up"), Binding("down", "scroll(1)", "Down"),
                Binding("pageup", "scroll(-10)", "Page up"), Binding("pagedown,space", "scroll(10)", "Page down")]
    KEYS = "Enter close"

    def on_mount(self) -> None:
        self.call_after_refresh(self.tell_about_more)

    def tell_about_more(self) -> None:
        frame = self.query_one("#dialog")
        if frame.max_scroll_y > 0:
            frame.border_subtitle = "↑↓ scroll, there is more below"

    def action_scroll(self, lines: int) -> None:
        self.query_one("#dialog").scroll_relative(y=lines, animate=False)

    def content(self) -> ComposeResult:
        text = Text()
        for line in self.said.splitlines():
            text.append(line + "\n", "cyan" if line.startswith("  krabice ") or line.startswith("  systemctl ") else "")
        yield Static(text, id="said")

    def __init__(self, title: str, said: str):
        super().__init__(title)
        self.said = said


class Choose(Dialog):
    """One of a few options, each with a value, a label and maybe a description."""

    def __init__(self, title: str, options: list[tuple], start=None, help: str = "", keys: str = ""):
        super().__init__(title, help, keys or "↑↓ choose   Enter confirm   Esc back")
        self.options, self.start = options, start

    def content(self) -> ComposeResult:
        rows = []
        for _, label, *more in self.options:
            text = label.copy() if isinstance(label, Text) else Text(label)
            if more and more[0]:
                text.append(f"\n  {more[0]}", "dim")
            rows.append(Option(text))
        yield OptionList(*rows)

    def on_mount(self) -> None:
        values = [option[0] for option in self.options]
        self.query_one(OptionList).highlighted = values.index(self.start) if self.start in values else 0

    def on_option_list_option_selected(self, event) -> None:
        self.dismiss(self.options[event.option_index][0])


class Limit(Choose):
    """The default, no limit at all, or an own value."""

    KINDS = {
        "idle": ("When should it stop by itself?", settings.idle_text, "never", "After how much time?",
                 "For example 45m, 1h30m or 1:30. The shortest time is 5 minutes.",
                 "Only when no agent works or waits, T3 is closed, and nobody uses an opened port."),
        "memory": ("How much memory may it use?", settings.memory_text, "unlimited", "How much memory at most?",
                   "For example 4g, 1.5g or 1500m. The smallest limit is 1 GB.",
                   f"This computer has {settings.COMPUTER_MEMORY / settings.GB:.1f} GB. At the limit, a program in the krabice is ended, "
                   "and your computer keeps working."),
    }

    def __init__(self, kind: str, now: str):
        title, self.text, none, *self.own, help = self.KINDS[kind]
        now, usual = self.text(now, short=True), settings.DEFAULTS[kind]
        self.value = "" if now in (usual, none) else now
        own = f"Custom ({self.text(now)})…" if self.value else "Custom…"
        super().__init__(title, [(usual, f"{self.text(usual)} (default)"), (none, none.capitalize()), ("own", own)], "own" if self.value else now, help)

    def on_option_list_option_selected(self, event) -> None:
        chosen = self.options[event.option_index][0]
        if chosen != "own":
            self.dismiss(chosen)
            return
        title, help = self.own
        self.answer_with(Write(title, self.value, help, check=lambda typed: self.text(typed, short=True)))


def yes_or_no(question: str, no: str = "No", yes: str = "Yes") -> Choose:
    title, _, rest = question.partition("\n")
    return Choose(title, [(False, no), (True, yes)], help=rest.strip("\n"))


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
    """Several of a few options. `careful` has what to say before some of them lose their tick,
    and `risky` before some get one. `agreed` collects the risky ones that the owner agreed to.
    `check` says with an error why one can't be used, and then it gets no tick."""

    BINDINGS = [Binding("enter", "done", "Continue", priority=True)]

    def __init__(self, title: str, options: list[tuple[str, str]], chosen: list[str], help: str = "", careful: dict[str, str] | None = None,
                 risky: dict[str, str] | None = None, agreed: set[str] | None = None, check=lambda value: None):
        super().__init__(title, help, "↑↓ move   Space select   Enter continue   Esc back")
        self.options, self.chosen, self.careful = options, chosen, careful or {}
        self.risky, self.agreed, self.check = risky or {}, set() if agreed is None else agreed, check

    def content(self) -> ComposeResult:
        yield SelectionList(*(Selection(label if isinstance(label, Text) else Text(label), value, value in self.chosen) for value, label in self.options))

    def on_selection_list_selection_toggled(self, event) -> None:
        menu, value = event.selection_list, event.selection.value
        if value in menu.selected:
            try:
                self.check(value)
            except KrabiceError as error:
                menu.deselect(value)
                self.app.push_screen(Message("This doesn't work on your computer yet", str(error)))
                return
            if value in self.risky:
                self.ask_about_risk(menu, value)
            return
        if value not in self.careful:
            return

        def use(answer) -> None:
            if answer is not True:
                menu.select(value)

        label = str(dict(self.options)[value]).partition("  ")[0]
        self.app.push_screen(yes_or_no(f"Leave out {label}?\n{self.careful[value]}"), use)

    def ask_about_risk(self, menu: SelectionList, value: str) -> None:
        def use(answer) -> None:
            if answer is True:
                self.agreed.add(value)
            else:
                menu.deselect(value)

        self.app.push_screen(yes_or_no(self.risky[value], "Cancel", "Add anyway"), use)

    def action_done(self) -> None:
        picked = self.query_one(SelectionList).selected
        self.dismiss([value for value, _ in self.options if value in picked])


class Reach(Dialog):
    """What a krabice can reach: the three ticks, and the sites that are always allowed or blocked."""

    BINDINGS = [Binding("space", "change", "Change", priority=True)]

    def __init__(self, title: str, rules: dict, needing: list[bundles.Bundle] = ()):
        """`needing` are the agents and bundles with sites, which are offered when the internet is off."""
        super().__init__(title, "", "↑↓ move   Space change   Enter continue   Esc back")
        self.needing = [bundle for bundle in needing if bundle.sites]
        self.rules = {**rules, "allowed": list(rules["allowed"]), "blocked": list(rules["blocked"])}

    def content(self) -> ComposeResult:
        yield OptionList()

    def on_mount(self) -> None:
        self.fill()

    def on_resize(self) -> None:
        self.fill()

    def fill(self) -> None:
        self.rows = [("tick", tick) for tick in network.TICKS]
        offered = [] if self.rules["internet"] else self.needing
        self.offers = {f"{number}": row for number, row in enumerate(site_rows(self.rules, offered))}
        if offered:
            self.rows += [("title", MAY_REACH), *(("offer", number) for number in self.offers), ("title", "Exceptions")]
        for kind in ("allowed", "blocked"):
            self.rows += [(kind, site) for site in (other_sites(self.rules, offered) if kind == "allowed" else self.rules[kind])] + [("add", kind)]
        menu = self.query_one(OptionList)
        at = menu.highlighted or 0
        menu.clear_options()
        menu.add_options([Option(self.line(kind, value), disabled=kind == "title") for kind, value in self.rows])
        menu.highlighted = min(at, len(self.rows) - 1)

    def line(self, kind: str, value: str) -> Text:
        if kind == "tick":
            label = Text.assemble("[", ("✓" if self.rules[value] else " ", "green"), "] ", network.TICKS[value])
            return wrapped(label, network.addresses(value), 17, min(self.app.size.width, 80) - 4, indent=0)
        if kind == "title":
            return Text(value, "bold")
        if kind == "offer":
            return self.offers[value][0]
        if kind == "add":
            return Text("+ Always allow a site or address" if value == "allowed" else "+ Always block a site or address", "cyan")
        return Text(f"{'Always allowed' if kind == 'allowed' else 'Always blocked'}: {value}")

    def action_change(self) -> None:
        kind, value = self.rows[self.query_one(OptionList).highlighted or 0]
        if kind == "tick":
            self.rules[value] = not self.rules[value]
        elif kind == "offer":
            self.wrong("")
            _, what, ticked = self.offers[value]
            sites = next((bundle.sites for bundle in self.needing if bundle.key == what), [what])
            allowed = self.rules["allowed"]
            if ticked and not set(sites) & set(allowed):
                self.wrong(f"{network.entry_for(self.rules, 'allowed', sites[0])} covers it, so remove that instead.")
                return
            self.rules["allowed"] = [site for site in allowed if site not in sites] if ticked else [
                *allowed, *(site for site in sites if not network.entry_for(self.rules, "allowed", site))]
        elif kind == "title":
            return
        elif kind == "add":
            self.add(value)
            return
        else:
            self.rules[kind].remove(value)
        self.fill()

    def add(self, kind: str) -> None:
        def check(typed):
            site, _ = parse_site(typed)
            if any(covers(entry, site) for entry in self.rules[kind]):
                raise KrabiceError(f"{site} is already always {kind}.")
            return site

        def use(site) -> None:
            self.rules[kind].append(site)
            self.fill()

        self.answer_with(Write(f"What is always {kind}?", example="github.com", check=check,
                               help="A site covers its subdomains. IPv4 addresses and ranges work too. What is blocked always wins."), use)

    def on_option_list_option_selected(self, event) -> None:
        kind, value = self.rows[event.option_index]
        self.add(value) if kind == "add" else self.dismiss(self.rules)


class Folder(Dialog):
    """Walk through folders with the arrow keys. A folder stands above its contents, as in the output of `tree`."""

    BINDINGS = [Binding("left,backspace", "out", "Out"), Binding("right", "into", "Into"), Binding("slash", "type", "Type")]

    def __init__(self, title: str, start: Path, help: str = "", none: bool | None = None, sure: bool = False):
        """With `none`, no folder at all is possible too, and True suggests it. `sure` asks once more."""
        super().__init__(title, help, "↑↓ move   → into   ← out   Enter choose   / type a path   Esc back")
        self.place, self.none, self.sure = start, none, sure

    def content(self) -> ComposeResult:
        yield OptionList()

    def on_mount(self) -> None:
        self.fill()
        if self.none:
            self.query_one(OptionList).highlighted = len(self.rows) - 1

    def fill(self, highlight: Path | None = None) -> None:
        self.wrong("")
        try:
            inside = sorted((path for path in self.place.iterdir() if path.is_dir()),
                            key=lambda path: (path.name.startswith("."), path.name.lower()))  # hidden ones last
        except OSError as error:
            inside = []
            self.wrong(f"{short(self.place)} can't be opened: {error.strerror}.")
        self.rows: list[Path | None] = [self.place, *inside]
        lines = [Text(short(self.place), "bold")]
        lines += [Text.assemble(("└── " if path == inside[-1] else "├── ", "dim"), path.name) for path in inside]
        if self.none is not None:
            self.rows.append(None)
            lines.append(Text("No project folder", "cyan"))
        menu = self.query_one(OptionList)
        menu.clear_options()
        menu.add_options([Option(line) for line in lines])
        menu.highlighted = self.rows.index(highlight) if highlight and highlight in self.rows else 0

    def on_option_list_option_selected(self, event) -> None:
        path = self.rows[event.option_index]
        if not path:
            self.dismiss("none")
            return
        try:
            chosen = short(folders.check_folder(path))
        except KrabiceError as error:  # such as the home folder itself, which no krabice may see
            self.wrong(error)
            return
        if self.sure:
            self.answer_with(Choose(f"Use {chosen}?", [(True, "Yes"), (False, "No, choose another one")], help=self.help),
                             lambda yes: self.dismiss(chosen) if yes else None)
        else:
            self.dismiss(chosen)

    def action_out(self) -> None:
        before, self.place = self.place, self.place.parent
        self.fill(before)

    def action_into(self) -> None:
        if path := self.rows[self.query_one(OptionList).highlighted or 0]:
            if path != self.place:
                self.place = path
                self.fill()

    def action_type(self) -> None:
        def check(typed):
            return short(folders.check_folder(Path(typed).expanduser()))

        self.answer_with(Write("Type a path", f"{short(self.place)}/", check=check))


ALWAYS = "Always included: bash, git, ripgrep, jq, curl, plain Python and other small tools."


async def sign_in_now(app, chosen: list[str], frame: str):
    """Offer the sign-in for chosen agents that miss it. Returns them, or BACK or DISCARD."""
    for agent in [bundles.load(key) for key in chosen]:
        if agent.secret.exists():
            continue
        ask = Choose(f"You aren't signed in to {agent.name} yet. Sign in now?",
                     [("later", "Later", f"With “krabice agents sign-in {agent.key}”, or A on the first screen"), ("now", "Sign in now")],
                     help="Once is enough for all your krabice.")
        ask.frame = frame
        answer = await app.push_screen_wait(ask)
        if answer in (BACK, DISCARD):
            return answer
        if answer == "now":
            try:
                app.leave_for(lambda: tools.sign_in(agent))
            except KrabiceError as error:
                await app.push_screen_wait(Message("That didn't work", str(error)))
    return chosen


async def new_krabice(app, answers: dict) -> dict | None:
    """Ask everything about a new krabice. Every question has an answer, so Enter through all of them works."""
    answers, named = {**answers, "agreed": set()}, answers["name"] != cli.suggest_name(answers["folder"])

    def folder():
        known = Path(answers["folder"]).expanduser()
        nothing = answers["folder"] == "none"
        start = Path.cwd() if nothing else known if known.is_dir() else known.parent
        return Folder("Which folder should the agents work in?", start if start.is_dir() else HOME, none=nothing, sure=True,
                      help="The krabice sees only this folder. You can add more later.")

    questions = [
        ("folder", folder),
        ("name", lambda: Write("What is the krabice called?", answers["name"], check=cli.new_name,
                               help="Lowercase letters, digits and hyphens. T3's address contains the name.")),
        ("agents", lambda: Several("Which agents may it use?", [(agent.key, shown_name(agent)) for agent in bundles.agents()], answers["agents"],
                                   help="You sign in once for all krabice. A tick only means that this one may use the agent. "
                                        + add_your_own("agents"))),
        ("bundles", lambda: Several("Which software does it need?", with_contents(bundles.software()),
                                    answers["bundles"], help=f"{ALWAYS} You can add and remove software at any time. {add_your_own('bundles')}",
                                    careful={bundle.key: bundle.warning for bundle in bundles.software() if bundle.warning},
                                    risky={bundle.key: cli.rules_warning([bundle]) for bundle in bundles.software() if bundle.rules},
                                    agreed=answers["agreed"], check=lambda key: cli.check_computer(bundles.load(key)))),
        ("network", lambda: Reach("What may it reach in the network?", answers["network"],
                                  [bundles.load(key) for key in (*answers["agents"], *answers["bundles"])])),
        ("idle", lambda: Limit("idle", answers["idle"])),
        ("git_name", lambda: Write("The agent's name in Git", answers["git_name"] or f"{answers['name']} agent",
                                   help="Its commits carry this name, so you can tell them from yours.")),
        ("git_email", lambda: Write("The agent's email in Git", answers["git_email"] or f"agent@{answers['name']}.invalid",
                                    help="An address that doesn't exist is fine.")),
    ]
    step = 0
    while step < len(questions):
        key, make = questions[step]
        dialog = make()
        dialog.frame = f"New krabice, {step + 1} of {len(questions)}"
        answer = await app.push_screen_wait(dialog)
        if key == "agents" and isinstance(answer, list):
            answer = await sign_in_now(app, answer, dialog.frame)
        if answer is DISCARD:
            return None
        if answer is BACK:
            if step == 0:
                return None
            step -= 1
            continue
        if key == "folder" and not named:
            answers["name"] = cli.suggest_name(answer)
        answers[key] = answer
        step += 1
    return answers


ACCESS = [("read", "Read-only", "The agents can look at it"), ("write", "Writable", "The agents can change everything in it")]
