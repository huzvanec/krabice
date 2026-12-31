"""The screen. It shows the krabice, and runs the same commands as the terminal."""

import textwrap
import time
from collections import deque
from concurrent.futures import CancelledError, Future
from pathlib import Path

from rich.table import Table
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen, Screen
from textual.widgets import OptionList, RichLog, Static, Tab, Tabs
from textual.widgets.option_list import Option

from krabice import bundles, cli, common, containers, network, podman, progress, settings, tools
from krabice.common import HOME, Declined, KrabiceError, short
from krabice.questions import (
    ACCESS, ALWAYS, BACK, GRAY, KEY, MAY_REACH, Choose, Dialog, Folder, Limit, Message, Several, Write, add_your_own, Keys, new_krabice, other_sites,
    shown_name, site_rows, with_contents, wrapped, yes_or_no,
)

DOTS = {"busy": ("●", "green"), "running": ("●", "cyan"), "idle": ("○", "yellow"), "stopped": (" ", "dim"), "problem": ("!", "red")}
SMALLEST = (44, 16)  # columns and lines. Below that, a page shows too little to be of use
THEMES = [("", "T3's own"), ("t3-chat", "T3 Chat"), ("grove", "Grove"), ("ocean", "Ocean"), ("ember", "Ember"), ("iris", "Iris")]

STYLE = """
Screen { background: $background; }
#frame { border: round $primary-darken-1; border-title-color: $primary-darken-1; border-title-background: $background; height: 1fr; padding: 0 1; }
#head { height: 1; color: $text-muted; }
#keys { height: auto; padding: 0 1; }
#note { height: auto; padding: 0 1; }
#tabs { height: 2; margin-bottom: 1; }
#tabs Tabs { width: 1fr; }
.more { width: 2; color: $text-muted; }
TooSmall { align: center middle; }
#small { width: auto; height: auto; max-width: 100%; border: round $primary; padding: 0 1; }
#activity { height: auto; max-height: 7; color: $text-muted; padding: 0 1; border-top: solid $surface-lighten-2; }
Tabs { height: 2; }
OptionList { height: 1fr; border: none; background: transparent; padding: 0; scrollbar-size-vertical: 1; }
OptionList:focus { border: none; }
OptionList > .option-list--option-disabled { color: $text-muted; }
SelectionList > .selection-list--button, SelectionList > .selection-list--button-highlighted { color: $panel; background: $panel; }
SelectionList > .selection-list--button-selected, SelectionList > .selection-list--button-selected-highlighted { color: $success; background: $panel; }
Dialog { align: center middle; background: $background 60%; }
#dialog { width: 80; max-width: 100%; height: auto; max-height: 100%; overflow-y: auto; scrollbar-size-vertical: 1; border: round $primary; padding: 1; background: $surface; }
#dialog OptionList { height: auto; max-height: 13; }
#dialog SelectionList { max-height: 46vh; }  /* scrolls by itself, so the question stays visible with many bundles */
#dialog Input { margin: 0; }
#question, #help { margin-bottom: 1; }
#help { color: $text-muted; }
#wrong { color: $error; height: auto; }
#dialog #keys { margin-top: 1; padding: 0; }
RichLog { background: transparent; scrollbar-gutter: stable; scrollbar-size-vertical: 1; }
"""


class Questions(cli.Input):
    """Lets a command ask and answer on the screen instead of in the terminal. Runs in a thread."""

    app: "KrabiceApp"

    interactive = property(lambda self: True)

    def tell(self, text: str) -> None:
        self.app.said.append(text)

    def ask(self, question: str, default: str) -> str:
        answer = self.app.wait_for(Write(question, default))
        if answer is BACK:
            raise Declined()
        return answer or default

    def tick(self, question: str, options: list[str]) -> list[int]:
        answer = self.app.wait_for(Several(question, [(str(number), text) for number, text in enumerate(options)], []))
        if answer is BACK:
            raise Declined("Nothing was deleted.")
        return [int(number) for number in answer]

    def read(self, title: str, text: str) -> None:
        self.app.wait_for(Message(title, text))

    def confirm(self, question: str, no: str = "No", yes: str = "Yes") -> bool:
        title, _, rest = question.partition("\n")
        width = min(self.app.size.width, 80) - 5  # without the frame and a scroll bar
        lines = sum(len(textwrap.wrap(line, width, break_on_hyphens=False)) or 1 for line in question.splitlines())
        if rest and lines + 12 > self.app.size.height:  # the question would be out of sight. The rest of the dialog has 12 lines
            self.read("Read this first", rest.strip("\n"))
            question = title
        return self.app.wait_for(yes_or_no(question, no, yes)) is True

    def after_internet_off(self, name: str) -> None:
        """The tab “Network” has rows for that now."""

    def sign_in(self, bundle) -> None:
        self.app.call_from_thread(self.app.leave_for, lambda: super(Questions, self).sign_in(bundle))

    def visit(self, name: str, link: str) -> None:
        if cli.browse(link):
            self.tell("T3 is open in your browser.")
        else:
            self.app.wait_for(Message(f"“{name}” is running", f"Open this address in your browser:\n\n{link}"))

    def hand_over(self, name: str, link: str) -> None:
        options = [("copy", "Copy the link"), ("open", "Open in my default browser"), ("close", "Close")]
        note, answer = "", None
        while True:  # the link stays in sight, because not every terminal lets a program copy
            help = f"Open this address in the browser that you want to sign in. {cli.LINK_LIMITS}\n\n{link}" + (f"\n\n{note}" if note else "")
            answer = self.app.wait_for(Choose(f"Sign in to “{name}” with another browser", options, answer, help))
            if answer == "copy":
                self.app.call_from_thread(self.app.copy_to_clipboard, link)
                note = "Copied, if your terminal allows it. If not, select the link with the mouse. Many terminals need Shift for that."
            elif answer == "open":
                if cli.browse(link):
                    self.tell("T3 is open in your browser.")
                    return
                note = "No browser could be opened."
            else:
                return


class Activity(Static):
    """What krabice is doing: its last commands while it works, and the result afterwards."""

    def on_mount(self) -> None:
        self.set_interval(0.15, self.draw)
        self.shown = None

    def draw(self) -> None:
        app, lines = self.app, []
        if app.job:
            spin = progress.SPINNER[int(time.monotonic() * 7) % len(progress.SPINNER)]
            lines.append(Text(f"{spin} {app.job}  {progress.clock(time.monotonic() - app.since)}", "bold"))
            if time.monotonic() < app.asked_to_wait + 4:
                lines.append(Text("Wait until this is finished, or cancel it with Ctrl+C", "yellow"))
            lines += [Text(line, f"color({common.shade(line)})") for line in list(app.log_lines)[-4:]]
        elif app.result:
            lines += [Text(line, app.result_style) for line in app.result.splitlines()[-5:]]
        else:
            lines.append(Text("L", KEY).append(" command log", "dim"))
        if (new := [line.plain for line in lines]) != self.shown:
            self.shown = new
            for line in lines:
                line.truncate(max(self.size.width - 2, 20), overflow="ellipsis")
            self.update(Text("\n").join(lines))


class Page(Screen):
    """A list in a frame, with the keys and the activity below it. While krabice works, what would change
    something is gray. Looking around still works."""

    KEYS = ""
    CHANGES = ()  # the keys that change something

    def compose(self) -> ComposeResult:
        with Vertical(id="frame"):
            yield from self.top()
            yield OptionList()
        yield Keys(self.KEYS)
        yield Activity(id="activity")

    def top(self) -> ComposeResult:
        yield from ()

    def on_mount(self) -> None:
        self.rows: list = []
        self.query_one(OptionList).focus()
        self.draw()

    def on_screen_resume(self) -> None:
        self.app.refresh_now()

    def on_resize(self) -> None:
        self.draw()

    def fill(self, rows: list[tuple]) -> None:
        """Rows of (text, action). Titles have no action, and the cursor skips them. It starts at the first
        row that does something, and can also go to those that only show something."""
        menu = self.query_one(OptionList)
        at = menu.highlighted
        if self.app.job:
            rows = [(text, action) if action in (None, only_shown) or getattr(action, "looks", False) else
                    (Text(text.plain, GRAY, no_wrap=text.no_wrap, overflow=text.overflow), self.app.wait) for text, action in rows]
        self.query_one(Keys).turn_gray(self.CHANGES if self.app.job else ())
        self.rows = rows
        menu.clear_options()
        menu.add_options([Option(text, disabled=action is None) for text, action in rows])
        usable = [number for number, (_, action) in enumerate(rows) if action]
        if at is None:
            at = next((number for number in usable if rows[number][1] is not only_shown), 0)
        if usable:
            menu.highlighted = min(usable, key=lambda number: abs(number - at))

    def on_option_list_option_selected(self, event) -> None:
        if action := self.rows[event.option_index][1]:
            action()

    def draw(self) -> None: ...


def only_shown() -> None:
    """The action of a row that only shows something."""


def looks(action):
    """Marks the action of a row that changes nothing, so it also works while krabice is busy."""
    action.looks = True
    return action


def line(label, value="", width: int = 20, style: str = "") -> Text:
    """A row whose value stands right after its label, however wide the terminal is."""
    text = Text(no_wrap=True, overflow="ellipsis").append("  " + str(label).ljust(width), style)
    return text.append(" ").append(value) if value else text


def widest(labels, most: int = 44) -> int:
    return min(max((len(str(label)) for label in labels), default=0) + 1, most)


class Home(Page):
    BINDINGS = [Binding("n", "new", "New"), Binding("o", "open", "Open"), Binding("s", "stop", "Stop"),
                Binding("r", "restart", "Restart"), Binding("i", "stop_idle", "Stop idle"), Binding("a", "agents", "Agents"), Binding("q,escape", "quit", "Quit")]
    KEYS = "Enter edit   N new   O open   S stop   R restart   I stop idle   A agents   Q quit"
    CHANGES = ("N", "O", "S", "R", "I")

    def top(self) -> ComposeResult:
        yield Static(id="head")

    def draw(self) -> None:
        self.query_one("#frame").border_title = Text("All krabice", "bold white")
        rows = self.app.krabice
        self.query_one("#head", Static).update(self.columns(Text("Krabice"), Text("Status"), "Memory", "Disk") if rows else "")
        if rows is None:
            self.fill([(Text("Looking at your krabice…", "dim"), None)])
        elif not rows:
            self.fill([(Text("Create your first krabice"), self.action_new)])
        else:
            self.fill([(self.line(row), looks(lambda row=row: self.app.push_screen(One(row["name"])))) for row in rows])

    def columns(self, *cells) -> Table:
        small = self.size.width < 64  # then the memory and disk space are only in the krabice's own page
        rows, room = self.app.krabice, self.size.width - (7 if small else 25)
        name = min(widest([row["name"] for row in rows]) + 1, max(14, room - 45))
        status = min(widest([row["status"] for row in rows], 60) + 2, room - name)
        table = Table.grid(padding=(0, 1, 0, 0))
        for justify, width in (("left", name), ("left", status), ("right", 8), ("right", 8))[:2 if small else 4]:
            table.add_column(justify=justify, width=width, no_wrap=True, overflow="ellipsis")
        table.add_row(*cells[:2 if small else 4])
        return table

    def line(self, row: dict) -> Table:
        dot, color = DOTS[row["kind"]]
        status = Text.assemble((dot, color), " ", (row["status"], "dim" if row["kind"] == "stopped" else ""))
        return self.columns(Text(row["name"]), status, common.size(row["memory"]), common.size(row["disk"]))

    def action_agents(self) -> None:
        self.app.push_screen(Agents())

    def current(self) -> str:
        at = self.query_one(OptionList).highlighted
        return self.app.krabice[at]["name"] if self.app.krabice and at is not None else ""

    def action_new(self) -> None:
        self.app.create_krabice()

    def action_open(self) -> None:
        if name := self.current():
            self.app.command(f"Opening “{name}”", "--", name, "open")

    def action_stop(self) -> None:
        if name := self.current():
            self.app.command(f"Stopping “{name}”", "--", name, "stop")

    def action_restart(self) -> None:
        if name := self.current():
            self.app.command(f"Restarting “{name}”", "--", name, "restart")

    def action_stop_idle(self) -> None:
        if self.app.job:
            self.app.wait()
            return
        idle = [row["name"] for row in self.app.krabice or [] if row["kind"] == "idle"]
        if not idle:
            self.app.say("No krabice is idle.")
            return

        def stop(given):
            for name in idle:
                if name in {row["name"] for row in containers.overview(disk=False) if row["kind"] == "idle"}:  # still
                    containers.stop(name)
                    given.tell(f"“{name}” is stopped.")

        self.app.do("Stopping all idle krabice", stop)

    def action_quit(self) -> None:
        self.app.leave()


class Agents(Page):
    """The sign-ins, which count for all krabice. `krabice setup` shows this page too, as a welcome."""

    BINDINGS = [Binding("escape,q", "app.pop_screen", "Back"), Binding("n", "new", "New")]
    KEYS = "Enter choose   N new krabice   Esc back"
    CHANGES = ("Enter", "N")

    def __init__(self, welcome: bool = False):
        super().__init__()
        self.welcome, self.first = welcome, not settings.names()

    def draw(self) -> None:
        if self.welcome and self.first and self.app.krabice:  # the first one was created here
            if self.app.screen is self:  # not below a dialog, which would be closed instead
                self.app.pop_screen()
            return
        self.query_one("#frame").border_title = Text("Welcome to krabice" if self.first and self.welcome else "Setup" if self.welcome else "Agents", "bold white")
        rows, found = [], [(agent, containers.used_by(agent.key)) for agent in bundles.agents()]
        if self.welcome:
            rows += [(line("Create your first krabice" if self.first else "Create a krabice", style="cyan"), self.action_new), One.heading("\nAgents")]
        shown = [(agent, uses) for agent, uses in found if len(found) == 1 or uses or agent.secret.exists()]
        width = widest([agent.name for agent, _ in shown]) + 1
        for agent, uses in shown:
            state = "signed in" if agent.secret.exists() else "not signed in"
            note = f"{state.ljust(15)}used by {len(uses)} krabice" if uses else f"{state.ljust(15)}not used by any krabice"
            rows.append((line(agent.name, note, width), lambda agent=agent: self.choose(agent)))
        if more := [agent for agent, _ in found if agent.key not in {one.key for one, _ in shown}]:
            rows.append((line("+ Add an agent", style="cyan"), lambda: self.app.push_screen(
                Choose("Which agent do you want to sign in to?", [(agent.key, shown_name(agent)) for agent in more]),
                lambda key: None if key is BACK else self.app.command("Signing in", "agents", "sign-in", key))))
        self.fill(rows + ([] if self.welcome else [(Text("\n" + add_your_own("agents"), "dim"), None)]))

    def on_screen_resume(self) -> None:
        super().on_screen_resume()
        self.call_after_refresh(self.draw)

    def choose(self, agent) -> None:
        if agent.secret.exists():
            options = [("sign-in", "Sign in again, or with another account"), ("sign-out", "Sign out", "No krabice can use it then")]
        else:
            options = [("sign-in", "Sign in")]
        self.app.push_screen(Choose(agent.name, options, help="This counts for all krabice that may use it."),
                             lambda answer: None if answer is BACK else self.app.command("Signing in" if answer == "sign-in" else "Signing out", "agents", answer, agent.key))

    def action_new(self) -> None:
        self.app.create_krabice()


TABS = ["Overview", "Folders", "Agents", "Software", "Network", "Ports", "Backups", "T3", "Git"]


class One(Page):
    BINDINGS = [Binding("left", "tab(-1)", "Left", priority=True), Binding("right", "tab(1)", "Right", priority=True),
                Binding("escape,q", "back", "Back"), Binding("o", "run('open')", "Open"), Binding("s", "run('stop')", "Stop"),
                Binding("r", "run('restart')", "Restart"), Binding("space", "choose", "Change")]  # Space ticks in the dialogs too
    KEYS = "←→ tabs   ↑↓ settings   Enter change   O open   S stop   R restart   Esc back"
    CHANGES = ("Enter", "O", "S", "R")

    def __init__(self, name: str):
        super().__init__()
        self.krabice, self.branches, self.values, self.trouble = name, None, None, ""

    def top(self) -> ComposeResult:
        with Horizontal(id="tabs"):
            yield Static(classes="more", id="before")
            yield Tabs(*(Tab(label, id=label.lower()) for label in TABS))
            yield Static(classes="more", id="after")

    def on_mount(self) -> None:
        self.query_one(Tabs).can_focus = False
        scroll = self.query_one("#tabs-scroll")
        for changes in ("scroll_x", "virtual_size", "size"):
            self.watch(scroll, changes, self.show_arrows)

    def show_arrows(self) -> None:
        """Arrows where more tabs are hidden."""
        scroll, tabs = self.query_one("#tabs-scroll"), self.query(Tab)
        left, right = tabs.first().virtual_region.x + 1, tabs.last().virtual_region.right - 1  # without the empty cells
        self.query_one("#before", Static).update("‹" if scroll.scroll_x > left else "")
        self.query_one("#after", Static).update(" ›" if scroll.scroll_x + scroll.size.width < right else "")

    def on_tabs_tab_activated(self) -> None:
        self.query_one(OptionList).highlighted = None
        self.draw()

    def action_tab(self, step: int) -> None:
        tabs = self.query_one(Tabs)
        tabs.action_next_tab() if step > 0 else tabs.action_previous_tab()

    def action_back(self) -> None:
        self.app.pop_screen() if len(self.app.screen_stack) > 2 else self.app.leave()

    def action_choose(self) -> None:
        self.query_one(OptionList).action_select()

    def action_run(self, action: str) -> None:
        self.run_command(action)

    def run_command(self, *words: str) -> None:
        titles = {"open": "Opening", "stop": "Stopping", "restart": "Restarting", "delete": "Deleting", "clean": "Cleaning up"}
        title = "Installing in" if "install" in words else titles.get(words[0], "Changing")
        self.app.command(f"{title} “{self.krabice}”", "--", self.krabice, *words)

    def change(self, option: str, value) -> None:
        def change(given):
            containers.set_option(self.krabice, option, value)
            given.warn(containers.sync(self.krabice))
            given.tell("Saved.")

        self.app.do(f"Changing “{self.krabice}”", change)

    def ask(self, dialog: Dialog, use) -> None:
        self.app.push_screen(dialog, lambda answer: None if answer is BACK else use(answer))

    # -------------------------------------------------------- what the tabs show

    def draw(self) -> None:
        row = next((row for row in self.app.krabice or [] if row["name"] == self.krabice), None)
        if self.app.krabice is not None and row is None:  # deleted
            if self.app.screen is self:
                self.action_back()
            return
        frame = self.query_one("#frame")
        dot, color = DOTS[row["kind"] if row else "stopped"]
        status = f" {dot} {row['status']} " if row else ""
        room = self.size.width - len(self.krabice) - len(status) - 8
        frame.border_title = Text.assemble((self.krabice, "bold white"), " " + "─" * max(room, 1), (status, color))
        try:
            self.values = settings.load_working(self.krabice)
        except (KrabiceError, OSError) as error:
            self.fill([(Text(str(error), "red"), None)])
            return
        tab = self.query_one(Tabs).active or "overview"
        rows = [(Text(f"{warning}\n", "yellow"), None) for warning in self.values.warnings]
        self.fill(rows + getattr(self, f"tab_{tab}")(row or {"kind": "stopped", "status": "…", "memory": None, "disk": None, "address": ""}))

    @staticmethod
    def pair(left, right="", action=only_shown, style="", width: int = 20) -> tuple:
        return line(left, right, width, style), action

    @staticmethod
    def heading(text: str, style: str = "bold") -> tuple:
        return Text(text, style), None

    def tab_overview(self, row: dict) -> list:
        running = row["kind"] not in ("stopped", "problem")
        label = settings.idle_text(self.values["idle"])
        rows = [
            self.heading("Status"),
            self.pair("Memory", common.size(row["memory"])),
            self.pair("Disk", common.size(row["disk"])),
            self.heading("Settings"),
            self.pair("Stop when idle", label if label == "never" else f"after {label}", lambda: self.ask(
                Limit("idle", self.values["idle"]), lambda time: self.run_command("idle", time))),
            self.pair("Memory limit", settings.memory_text(self.values["memory"]), lambda: self.ask(
                Limit("memory", self.values["memory"]), lambda limit: self.run_command("memory", limit))),
            self.heading("Actions"),
            self.pair("Open T3" if running else "Open", Text("O", KEY), lambda: self.run_command("open")),
        ]
        if running:
            rows += [self.pair("Stop", Text("S", KEY), lambda: self.run_command("stop")),
                     self.pair("Restart", Text("R", KEY), lambda: self.run_command("restart"))]
        merged = sum(1 for copy in self.branches or [] if copy["path"] and copy["merged"])
        rows += [
            self.pair("Delete T3's merged project copies", str(merged) if running and self.branches is not None else "", lambda: self.run_command("clean"), width=34),
            self.heading("Unmerged agent branches"),
        ]
        if not running:
            rows.append(self.pair(Text("Open the krabice to see them", "dim")))
        elif self.branches is None:
            rows.append(self.pair("Looking…"))
        elif not (open_work := [copy for copy in self.branches if copy["branch"] and not copy["merged"] or copy["unsaved"]]):
            rows.append(self.pair("None"))
        else:
            width = max(20, widest([copy["branch"] for copy in open_work]))
            for copy in open_work:
                numbers = [f"{copy[key]} {word if copy[key] != 1 else word[:-1]}" for key, word in (("commits", "commits"), ("files", "files")) if copy[key]]
                notes = ", ".join(numbers + ["uncommitted changes"] * copy["unsaved"])
                rows.append(self.pair(copy["branch"] or "no branch", notes, looks(lambda copy=copy: self.show_merge(copy)), width=width))
        return rows + [self.heading("Danger zone", "bold red"), self.pair("Delete this krabice", "", lambda: self.run_command("delete"))]

    def show_merge(self, copy: dict) -> None:
        command = f"git -C {short(copy['project'])} merge {copy['branch']}"
        text = f"Look at the changes in T3 first. To merge them as yourself, run this on your computer:\n\n{command}"
        if copy["unsaved"]:
            text += "\n\nThis working copy also has changes that aren't committed. Ask the agent to commit them first."
        if copy["merged"]:
            self.app.push_screen(Message(copy["branch"] or "Working copy", "It has changes that aren't committed yet."))
            return

        self.offer_command(copy["branch"], command, text)

    def tab_folders(self, row: dict) -> list:
        width = widest([short(folder["path"]) for folder in self.values.folders])
        rows = [self.pair(short(folder["path"]), "read-only" if folder["readonly"] else "writable", lambda folder=folder: self.edit_folder(folder), width=width)
                for folder in self.values.folders]
        rows = [self.heading("Folders the agents see")] + rows + [self.pair("+ Add a folder", "", self.add_folder, "cyan"), self.heading("\nInternal folders", GRAY)]
        internal = [(short(folder["path"]), cli.access(folder)) for folder in containers.internal_folders(self.krabice, self.values, row.get("process"))]
        width = widest([path for path, _ in internal], self.size.width - 18)
        for path, access in internal:  # the cursor can go there, because the list only scrolls with it, but Enter does nothing
            rows.append((Text(f"  {path.ljust(width)}{access}" if len(path) < width else f"  {path}\n    {access}", GRAY), only_shown))
        return rows

    def edit_folder(self, folder: dict) -> None:
        path = folder["path"]
        other = ("write", "Make it writable") if folder["readonly"] else ("read", "Make it read-only")

        def use(answer):
            if answer == "remove":
                self.run_command("folder", "remove", path)
            else:
                self.run_command("folder", "add", path, *(["--read-only"] if answer == "read" else []))

        self.ask(Choose(short(path), [other, ("remove", "Remove it from this krabice", "Nothing in the folder is deleted")]), use)

    def add_folder(self) -> None:
        def access(path):
            self.ask(Choose(f"May the agents change {path}?", ACCESS, "write"), lambda answer: self.run_command(
                "folder", "add", str(common.expand(path)), *(["--read-only"] if answer == "read" else [])))

        known = [folder["path"] for folder in self.values.folders]
        self.ask(Folder("Add a folder", common.expand(known[0]).parent if known else HOME), access)

    def tab_agents(self, row: dict) -> list:
        known = {agent.key: agent for agent in bundles.agents()}
        rows = [self.heading("Agents it may use")]
        for key in self.values["agents"]:
            state = "signed in" if key in known and known[key].secret.exists() else "not signed in"
            rows.append(self.pair(self.name_of(key), state, lambda key=key: self.ask(yes_or_no(f"Should “{self.krabice}” stop using {self.name_of(key)}?"), (
                lambda yes: self.run_command("agent", "remove", key) if yes else None))))
        if more := [agent for agent in known.values() if agent.key not in self.values["agents"]]:
            rows.append(self.pair("+ Add an agent", "", lambda: self.ask(Choose("Which agent may it use?", [(agent.key, shown_name(agent)) for agent in more], help=add_your_own("agents")), (
                lambda key: self.run_command("agent", "add", key))), "cyan"))
        return rows + [(Text(f"\nSkills for all krabice: {short(tools.SKILLS)}", "dim"), None)]

    def tab_software(self, row: dict) -> list:
        chosen = {key: self.contents_of(key) for key in self.values["software"]["bundles"]}
        width = widest([self.name_of(key) for key in chosen])
        rows = [self.heading("Bundles")]
        rows += [(wrapped(self.name_of(key), contents, width, self.size.width - 6), lambda key=key: self.remove_software("bundle", key)) for key, contents in chosen.items()]
        rows += [self.pair("+ Install a bundle", "", self.add_bundle, "cyan"), self.heading("Debian packages (apt)")]
        rows += [self.pair(package, "", lambda package=package: self.remove_software("apt", package)) for package in self.values["software"]["apt"]]
        rows += [self.pair("+ Install Debian packages", "", lambda: self.ask(
            Write("Which Debian packages?", example="gnuplot", help="Put spaces between several. krabice shows their size and asks before installing."),
            lambda names: self.run_command("apt", "install", *names.split())), "cyan")]
        return rows + [(Text(f"\n{ALWAYS}", "dim"), None)]

    @staticmethod
    def name_of(key: str) -> str:
        try:
            return bundles.load(key).name
        except KrabiceError:
            return key

    @staticmethod
    def contents_of(key: str) -> str:
        try:
            return bundles.load(key).contents
        except KrabiceError:
            return "its description is missing"

    def add_bundle(self) -> None:
        found = [bundle for bundle in bundles.software() if bundle.key not in self.values["software"]["bundles"]]
        self.ask(Choose("Which bundle?", with_contents(found), help=add_your_own("bundles")), lambda key: self.run_command("bundle", "install", key)) if found else \
            self.app.say("All bundles are in this krabice already.")

    def remove_software(self, kind: str, name: str) -> None:
        if kind == "bundle" and self.warns(name):
            self.run_command("bundle", "remove", name)  # it asks by itself
            return
        self.ask(yes_or_no(f"Remove {name if kind == 'apt' else self.name_of(name)}?"), lambda yes: self.run_command(kind, "remove", name) if yes else None)

    @staticmethod
    def warns(key: str) -> bool:
        try:
            return bool(bundles.load(key).warning)
        except KrabiceError:
            return False

    def tab_network(self, row: dict) -> list:
        rules = self.values["network"]
        rows = [self.heading("What it can reach")]
        rows += [(wrapped(f"[{'✓' if rules[tick] else ' '}] {label}", network.addresses(tick), 18, self.size.width - 6),
                  lambda tick=tick: self.run_command("net", tick, "off" if rules[tick] else "on")) for tick, label in network.TICKS.items()]
        needing = [] if rules["internet"] else tools.with_sites(self.values)
        if needing:
            rows.append(self.heading(MAY_REACH))
            rows += [(Text("  ", no_wrap=True, overflow="ellipsis").append_text(text), lambda what=what, ticked=ticked: self.run_command(
                "net", "allowed", "remove" if ticked else "add", what)) for text, what, ticked in site_rows(rules, needing)]
        for kind, title, add in (("allowed", "Always allowed", "+ Allow a site or address"), ("blocked", "Always blocked, which wins over everything", "+ Block a site or address")):
            rows.append(self.heading(title))
            rows += [self.pair(site, "", lambda kind=kind, site=site: self.ask(yes_or_no(f"Remove {site} from this list?"), lambda yes: (
                self.run_command("net", kind, "remove", site) if yes else None))) for site in (other_sites(rules, needing) if kind == "allowed" else rules[kind])]
            rows.append(self.pair(add, "", lambda kind=kind, add=add: self.ask(
                Write(add[2:], example="github.com", help="A site covers its subdomains. IPv4 addresses and ranges work too."),
                lambda site: self.run_command("net", kind, "add", site)), "cyan"))
        return rows

    def tab_ports(self, row: dict) -> list:
        running = row["kind"] not in ("stopped", "problem")
        shared = containers.shared_ports(self.krabice) if running else []
        rows = [self.heading(f"{self.krabice} → your computer")]
        for entry in self.values["ports"]:
            rows.append(self.pair(f"{entry['krabice']} inside", f"http://localhost:{entry['computer']}", lambda entry=entry: self.edit_port(entry, running, shared)))
            if entry["krabice"] in shared:
                rows.append(self.pair("  in your network", Text(f"http://{network.address_in_network()}:{entry['computer']}", "yellow")))
        rows += [self.pair("+ Open a port", "", self.add_port, "cyan"), self.heading(f"Your computer → {self.krabice}")]
        rows += [self.pair(port, f"localhost:{port} inside", lambda port=port: self.ask(yes_or_no(f"Stop “{self.krabice}” from using port {port} of your computer?"), lambda yes: (
            self.run_command("host-port", "remove", str(port)) if yes else None))) for port in self.values["network"]["host_ports"]]
        rows.append(self.pair("+ Give access to a port", "", lambda: self.ask(
            Write("Which port of your computer?", example="5432", check=lambda typed: str(cli.number(typed)),
                  help="For services that listen only on 127.0.0.1, as many databases do. Programs inside use localhost with the same number."),
            lambda port: self.run_command("host-port", "add", port)), "cyan", width=26))
        return rows

    def tab_backups(self, row: dict) -> list:
        on = self.values["backup"]
        rows = [self.heading("Git backups"),
                self.pair(f"[{'✓' if on else ' '}] Save all commits at every start", "", lambda: self.run_command("backup", "off" if on else "on"), width=36)]
        if on:
            keep = str(self.values["backup_keep"])
            rows.append(self.pair("Backups to keep for each project", keep, lambda: self.ask(
                Write("How many backups should stay for each project?", keep, check=lambda typed: str(cli.backup_count(typed)),
                      help=f"From 1 to {settings.MOST_BACKUPS}. Each one has all commits, so it is about as large as the project's Git data."),
                lambda number: self.run_command("backup", "keep", number)), width=36))
        found = tools.backups(self.krabice, containers.state(self.krabice).get("backups", {}))
        for project in dict.fromkeys(one["project"] for one in found):
            rows.append(self.heading(project))
            rows += [self.pair(common.ago(one["time"]), common.size(one["size"]), looks(lambda one=one: self.show_backup(one))) for one in found if one["project"] == project]
        if saved := tools.t3_backups(self.krabice):
            rows.append(self.heading("T3's conversations, saved before an update"))
            rows += [self.pair(common.ago(one["time"]), common.size(one["size"])) for one in saved]
        return rows

    def show_backup(self, one: dict) -> None:
        command = f"git clone {short(one['file'])} {Path(one['project']).name}-restored"
        self.offer_command(f"{one['project']}, {common.ago(one['time'])}", command,
                           f"All branches and commits from that moment. This puts them into a new folder:\n\n{command}")

    def offer_command(self, title: str, command: str, text: str) -> None:
        def use(answer):
            if answer == "copy":
                self.app.copy_to_clipboard(command)
                self.app.say(f"Copied, if your terminal allows it: {command}")

        self.ask(Choose(title, [("copy", "Copy the command"), ("close", "Close")], help=text), use)

    def add_port(self) -> None:
        def ask_computer(inside: str) -> None:
            self.ask_number(int(inside), containers.suggest_port(self.krabice, int(inside)))

        self.ask(Write("Which port inside?", example="5173", check=lambda typed: str(cli.number(typed)),
                       help="The number of a web server that runs in this krabice, such as a development server."), ask_computer)

    def ask_number(self, inside: int, suggested: int) -> None:
        self.ask(Write("Which number on your computer?", str(suggested), check=lambda typed: str(cli.number(typed)),
                       help=f"Your browser then finds port {inside} at http://localhost:<number>. This one is free."),
                 lambda typed: self.run_command("port", "add", str(inside), "--as", typed))

    def edit_port(self, entry: dict, running: bool, shared: list[int]) -> None:
        inside, computer = entry["krabice"], entry["computer"]
        link = f"http://localhost:{computer}"
        options = [("open", f"Open {link}")] if running else []
        options.append(("number", "Change the number on your computer"))
        if inside in shared:
            options.append(("alone", "Close it for other devices", "Your computer can still open it"))
        elif running:
            options.append(("network", "Also open it for devices in my network", "For example your phone. Everyone in that network can open it, until this krabice stops"))
        options.append(("remove", "Close this port"))

        def use(answer):
            if answer == "open":
                if not cli.browse(link):
                    self.app.say(f"Open this address in your browser: {link}")
            elif answer == "number":
                self.ask_number(inside, computer)
            elif answer == "remove":
                self.run_command("port", "remove", str(inside))
            else:
                self.run_command("port", "add", str(inside), *(["--network"] if answer == "network" else []))

        self.ask(Choose(f"Port {inside}", options), use)

    def tab_t3(self, row: dict) -> list:
        t3 = self.values["t3"]
        return [
            self.heading("Settings"),
            self.pair("Name", t3["name"], lambda: self.ask(Write("The krabice's name in T3", t3["name"]), lambda name: self.change("t3.name", name))),
            self.pair("Theme", dict(THEMES).get(t3["theme"], t3["theme"]), lambda: self.ask(
                Choose("T3's theme", THEMES, t3["theme"]), lambda theme: self.change("t3.theme", theme))),
            self.pair("Address", containers.address(self.krabice, t3["port"])),
            self.heading("Actions"),
            self.pair("Sign in with another browser", Text("with a new link", "dim"), lambda: self.run_command("open", "--sign-in"), width=32),
        ]

    def tab_git(self, row: dict) -> list:
        name, email = containers.agent(self.krabice, self.values)
        return [
            self.heading("Who the agent is in Git"),
            self.pair("The agent's name", name, lambda: self.ask(Write("The agent's name in Git", name), lambda new: self.change("git.name", new))),
            self.pair("The agent's email", email, lambda: self.ask(Write("The agent's email in Git", email), lambda new: self.change("git.email", new))),
        ]


class Log(Screen):
    """Every command krabice ran since the screen opened."""

    BINDINGS = [Binding("escape,l,q", "app.pop_screen", "Back")]

    def compose(self) -> ComposeResult:
        with Vertical(id="frame") as frame:
            frame.border_title = "Command log"
            yield RichLog(wrap=True, min_width=20)
        yield Static(Text("Looking at the status isn't listed, because it changes nothing.", "dim"), id="note")
        yield Keys("↑↓ scroll   Esc back")

    def on_mount(self) -> None:
        log = self.query_one(RichLog)
        for line in self.app.log_lines or ["Nothing yet."]:
            log.write(Text(line, f"color({common.shade(line)})"))
        log.focus()


class TooSmall(ModalScreen):
    """Covers everything while the window is too small, and goes away by itself."""

    def compose(self) -> ComposeResult:
        yield Static(id="small")

    def on_mount(self) -> None:
        self.check()

    def on_resize(self) -> None:
        self.check()

    def on_screen_resume(self) -> None:
        self.check()

    def check(self) -> None:
        if not self.app.too_small():
            if self.app.screen is self:
                self.app.pop_screen()
            return
        now, least = "×".join(map(str, self.app.size)), "×".join(map(str, SMALLEST))
        self.query_one("#small", Static).update(Text(f"Please enlarge this window\nIt is {now}, krabice needs {least}", justify="center"))


class KrabiceApp(App):
    CSS = STYLE
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [Binding("l", "log", "Log"), Binding("ctrl+c", "cancel", "Cancel", priority=True), Binding("ctrl+q", "cancel", "Quit", priority=True)]
    TITLE = "krabice"

    def __init__(self, first: str = "", only_ask: dict | None = None, welcome: bool = False):
        super().__init__()
        self.first, self.only_ask, self.welcome = first, only_ask, welcome
        self.krabice: list[dict] | None = None
        self.disk: dict[str, int] = {}
        self.disk_time = 0.0
        self.log_lines: deque[str] = deque(maxlen=2000)
        self.said: list[str] = []
        self.job, self.since, self.result, self.result_style = "", 0.0, "", ""
        self.asked_to_wait = -9.0
        self.open_questions: set[Future] = set()

    def on_mount(self) -> None:
        self.theme = "textual-dark"
        if self.only_ask:
            self.ask_only()
            self.call_after_refresh(self.check_size)
            return
        common.listener = self.log_lines.append
        self.push_screen(Home())
        if self.first:
            self.push_screen(One(self.first))
        elif self.welcome or not settings.names():
            self.push_screen(Agents(welcome=True))
        self.call_after_refresh(self.check_size)
        self.set_interval(4, self.refresh_now)
        self.do("Checking the settings files", lambda given: given.warn(containers.sync_all()))

    def too_small(self) -> bool:
        return self.size.width < SMALLEST[0] or self.size.height < SMALLEST[1]

    def on_resize(self) -> None:
        if len(self.screen_stack) > 1:  # otherwise the first page would cover the box
            self.call_later(self.check_size)  # since Textual 6, the app still has its old size here

    def check_size(self) -> None:
        if self.too_small() and not any(isinstance(screen, TooSmall) for screen in self.screen_stack):
            self.push_screen(TooSmall())

    def on_unmount(self) -> None:
        common.listener = None
        for question in self.open_questions:
            question.cancel()

    # -------------------------------------------------------- looking

    @work(thread=True, exclusive=True, group="look")
    def refresh_now(self) -> None:
        """Look at all krabice, without listing the commands for it."""
        if self.only_ask:
            return
        try:
            with common.quiet():
                full = time.monotonic() - self.disk_time > 60 or set(self.disk) != set(settings.names())
                found = containers.overview(disk=full)
                if full:
                    self.disk, self.disk_time = {row["name"]: row["disk"] for row in found}, time.monotonic()
                for row in found:
                    row["disk"] = self.disk.get(row["name"])
                page, branches = self.screen, None
                running = {row["name"] for row in found if row["kind"] not in ("stopped", "problem")}
                if isinstance(page, One) and page.krabice in running and not self.job:
                    if containers.is_open(page.krabice, podman.inspect(page.krabice)):
                        branches = containers.branches(page.krabice)["left"]
        except (KrabiceError, OSError) as error:
            self.call_from_thread(self.say, str(error), "red")
            return
        self.call_from_thread(self.looked, found, page, branches)

    def looked(self, found: list[dict], page: Screen, branches: list | None) -> None:
        same = found == self.krabice and (branches is None or branches == getattr(page, "branches", None))
        self.krabice = found
        if branches is not None:
            page.branches = branches
        if not same:
            self.redraw()

    def redraw(self) -> None:
        for screen in self.screen_stack:
            if isinstance(screen, Page) and screen.is_mounted:
                screen.draw()

    # -------------------------------------------------------- working

    def command(self, title: str, *words: str) -> None:
        """Run a command as if it was typed after `krabice`."""
        self.do(title, lambda given: cli.dispatch(list(words), lambda _: given.with_words(list(words))))

    def wait(self) -> None:
        """Somebody chose something that isn't possible while krabice works."""
        self.asked_to_wait = time.monotonic()

    def do(self, title: str, work) -> None:
        if self.job:
            self.wait()
            return
        self.job, self.since, self.said = title, time.monotonic(), []
        self.redraw()
        progress.cancelled.clear()
        self.run_worker(lambda: self._do(work), thread=True, group="job", exit_on_error=False)

    def _do(self, work) -> None:
        error = ""
        given = Questions([])
        given.app = self
        try:
            work(given)
        except Declined as answer:
            self.said.append(str(answer))
        except KrabiceError as problem:
            error = str(problem)
        except CancelledError:
            return  # the screen was closed
        except Exception as problem:
            error = f"Something unexpected went wrong: {type(problem).__name__}: {problem}"
        self.call_from_thread(self.finished, error)

    def finished(self, error: str) -> None:
        self.job, self.asked_to_wait = "", -9.0
        self.result, self.result_style = "\n".join(self.said).strip(), ""
        if error:
            self.result = ""
            self.push_screen(Message("That didn't work", "\n".join([*self.said, error])))
        elif "\n" in self.result or len(self.result) > self.size.width - 2:
            self.push_screen(Message("Done", self.result))
            self.result = self.result.splitlines()[0]
        self.redraw()  # the command may have changed settings, which refresh_now doesn't look at
        self.refresh_now()

    def say(self, text: str, style: str = "") -> None:
        self.result, self.result_style = text, style

    def wait_for(self, dialog: Dialog):
        """Show a dialog from a working thread, and wait for the answer."""
        answer: Future = Future()
        self.open_questions.add(answer)
        self.call_from_thread(self.push_screen, dialog, answer.set_result)
        try:
            return answer.result()
        finally:
            self.open_questions.discard(answer)

    def leave_for(self, program) -> None:
        """Give the terminal to a program that needs it, such as an agent's sign-in."""
        with self.suspend():
            before, common.listener = common.listener, None
            try:
                program()
            finally:
                common.listener = before

    @work
    async def create_krabice(self) -> None:
        if self.job:
            self.wait()
        elif answers := await new_krabice(self, cli.proposal()):
            self.do(f"Creating “{answers['name']}”", lambda given: cli.create(answers, given))

    @work
    async def ask_only(self) -> None:
        self.exit(await new_krabice(self, self.only_ask))

    # -------------------------------------------------------- keys

    def action_log(self) -> None:
        if not isinstance(self.screen, Dialog | Log):
            self.push_screen(Log())

    def action_cancel(self) -> None:
        if self.job:
            progress.cancelled.set()
            self.job = "Cancelling…"
        else:
            self.exit()

    def leave(self) -> None:
        if self.job:
            self.wait()
        else:
            self.exit()


def run(first: str = "", welcome: bool = False, lines: list[str] = ()) -> None:
    app = KrabiceApp(first, welcome=welcome)
    app.log_lines.extend(lines)
    app.run()


def ask_for_krabice(answers: dict) -> dict | None:
    return KrabiceApp(only_ask=answers).run()
