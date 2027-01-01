"""Fast tests of the logic. They start nothing."""

import contextlib
import dataclasses
import json
import os
import re
import subprocess
import time
from pathlib import Path

import pytest

from krabice import __version__, cli, common, completion, containers, folders, help, network, nvidia, podman, settings, bundles, tools, update
from krabice.common import KrabiceError
from krabice.sites import covers, parse_site

real_sync_all = containers.sync_all
HOME, PRIVATE, STARTS_PROGRAMS = folders.HOME, list(folders.PRIVATE), list(folders.STARTS_PROGRAMS)  # the real ones, because every test gets a home of its own


@pytest.fixture(autouse=True)
def own_home(tmp_path, monkeypatch):
    home = tmp_path / "anna"
    for path in ("code/touchpad", ".ssh", ".config/niri", ".config/krabice", ".local/share/krabice"):
        (home / path).mkdir(parents=True)
    for module in (common, folders, settings):
        monkeypatch.setattr(module, "HOME", home, raising=False)
        monkeypatch.setattr(module, "CONFIG", home / ".config/krabice", raising=False)
        monkeypatch.setattr(module, "DATA", home / ".local/share/krabice", raising=False)
    monkeypatch.setattr(tools, "CACHE", home / ".local/share/krabice/shared/cache")
    monkeypatch.setattr(tools, "SKILLS", home / ".config/krabice/skills")
    monkeypatch.setattr(folders, "PRIVATE", [home / ".ssh", home / ".config/krabice", home / ".local/share/krabice"])
    monkeypatch.setattr(folders, "STARTS_PROGRAMS", [home / ".config"])
    monkeypatch.setattr(folders, "SYSTEM", [Path("/etc"), Path("/usr"), Path("/proc")])
    return home


@pytest.mark.parametrize("typed, stored", [
    ("github.com", "github.com"),
    ("GitHub.com", "github.com"),
    ("https://github.com/owner/repo?x=1", "github.com"),
    ("https://user:secret@github.com:8443/x", "github.com"),
    ("github.com/owner", "github.com"),
    ("github.com:443", "github.com"),
    ("*.github.com", "github.com"),
    (".github.com", "github.com"),
    ("bücher.de", "xn--bcher-kva.de"),
    ("203.0.113.7", "203.0.113.7"),
    ("203.0.113.7/32", "203.0.113.7"),
    ("203.0.113.9/24", "203.0.113.0/24"),
    ("http://203.0.113.7:80/", "203.0.113.7"),
])
def test_sites(typed, stored):
    entry, note = parse_site(typed)
    assert entry == stored
    assert bool(note) == (typed != stored)


@pytest.mark.parametrize("typed", [
    "", "*", "*.com", "com", ".", "co.uk", "*.co.uk", "0.0.0.0/0", "10.0.0.0/7", "300.1.1.1", "1.2.3",
    "2001:db8::1", "[::1]", "git hub.com", "github..com", "-x.com", "a/b", "github.com\nserver=/x/1.1.1.1",
    "x;}.com", "http://[broken", "https://",
])
def test_refused_sites(typed):
    with pytest.raises(KrabiceError):
        parse_site(typed)


def test_covers():
    assert covers("github.com", "api.github.com") and covers("github.com", "github.com")
    assert not covers("github.com", "notgithub.com") and not covers("api.github.com", "github.com")
    assert covers("203.0.113.0/24", "203.0.113.7") and not covers("203.0.113.7", "203.0.113.0/24")
    assert not covers("203.0.113.0/24", "github.com")


@pytest.mark.parametrize("name", ["", "A", "1a", "a b", "a/b", "../x", "a.b", "-a", "a-", "new", "help", "a\n", "x" * 41, "ä"])
def test_refused_names(name):
    with pytest.raises(KrabiceError):
        common.check_new_name(name)


def test_internal_locks_never_have_the_name_of_a_krabice():
    """A krabice called “shared” would wait for its own lock otherwise."""
    source = Path(common.__file__).parent
    found = {name for file in source.glob("*.py") for name in re.findall(r"""\block\(["']([^"']+)""", file.read_text())}
    assert len(found) >= 3
    for name in found:
        with pytest.raises(KrabiceError):
            common.check_name(name)


def rules(*ticks, allowed=(), blocked=(), computer=("8.8.4.4",)):
    return network.firewall({**{tick: tick in ticks for tick in network.TICKS}, "allowed": list(allowed), "blocked": list(blocked)}, list(computer))


def test_firewall_is_valid():
    for number in range(4):
        text = rules(*list(network.TICKS)[:number], allowed=["github.com", "203.0.113.7"], blocked=["example.com", "1.1.1.0/24"])
        result = subprocess.run(
            ["unshare", "-rn", "/usr/sbin/nft", "-f", "-"], input=text, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr


def test_firewall_order():
    text = rules("internet", "local", blocked=["1.2.3.4"])
    out = text[text.index("chain out"):text.index("chain in")]
    assert out.count("established") == 1 and "ct direction reply ct state established" in out  # what is closed also ends open connections
    order = ["@blocked goto refuse", "ipv6 goto refuse", "dport 53 goto refuse", "@allowed accept", "@computer goto refuse", "@local accept", "@never goto refuse", "    accept\n  }"]
    assert sorted(order, key=text.index) == order
    assert "8.8.4.4" in text
    text = rules(allowed=["10.1.2.3", "github.com"], blocked=["10.0.0.0/8"])
    assert "10.1.2.3" not in text and "    goto refuse\n  }" in text  # what is blocked wins
    assert text.index("@allowed accept") < text.index("@site_") < text.index("@computer")


def test_addresses_of_allowed_sites_stay():
    """Else a change of something else would end the connections to them."""
    def chosen(*allowed, blocked=()):
        return {**network.PUBLIC_ONLY, "internet": False, "allowed": list(allowed), "blocked": list(blocked)}

    github = network.site_set(chosen(), "github.com")
    listing = {"nftables": [{"metainfo": {}}, {"set": {"table": "krabice", "name": github, "elem": ["140.82.1.1", "140.82.1.2"]}},
                            {"set": {"table": "krabice", "name": "site_empty"}}, {"set": {"table": "krabice", "name": "blocked", "elem": ["1.2.3.4"]}},
                            {"set": {"table": "another", "name": "site_x", "elem": ["1.2.3.4"]}}]}
    known = network.known_addresses(json.dumps(listing))
    assert known == {github: ["140.82.1.1", "140.82.1.2"], "site_empty": []} and network.known_addresses("") == {}
    for stays in (chosen("github.com"), chosen("github.com", "example.com"), chosen("github.com", blocked=["example.com", "1.1.1.1"])):
        text = network.firewall(stays, [], known=known)
        assert "140.82.1.1, 140.82.1.2" in text and f"@{github} accept" in text
        result = subprocess.run(["unshare", "-rn", "/usr/sbin/nft", "-f", "-"], input=text, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
    assert "140.82.1.1" in network.firewall(chosen(), [], ["github.com"], known)  # a bundle needs it
    for gone in (chosen("example.com"), chosen("github.com", blocked=["github.com"]), chosen("github.com", blocked=["api.github.com"])):
        assert "140.82.1.1" not in network.firewall(gone, [], known=known)


def test_resolver():
    chosen = {**network.PUBLIC_ONLY, "internet": False, "allowed": ["github.com", "bad.org", "1.2.3.4"], "blocked": ["bad.org", "x.github.com"]}
    text = network.resolver(chosen)
    assert "server=/github.com/169.254.1.1" in text and f"nftset=/github.com/4#inet#krabice#{network.site_set(chosen, 'github.com')}\n" in text
    assert network.site_set(chosen, "github.com") in network.firewall(chosen, [])
    # an address found for the narrower site also counts for the wider one
    both = {**network.PUBLIC_ONLY, "allowed": ["github.com", "api.github.com"]}
    wide, narrow = (network.site_set(both, site) for site in both["allowed"])
    assert f"nftset=/api.github.com/4#inet#krabice#{wide},4#inet#krabice#{narrow}\n" in network.resolver(both)
    assert "address=/x.github.com/" in text and "server=/bad.org" not in text and "1.2.3.4" not in text
    assert "\nserver=169" not in text
    assert "server=169.254.1.1" in network.resolver({**chosen, "internet": True}) and "filter-AAAA" in text


FILE = """# my notes
version = 1

[t3]
port = 4101  # do not move

[network]
internet = true
"""


@pytest.fixture
def file(own_home, monkeypatch):
    monkeypatch.setattr(settings, "settings_file", lambda name: own_home / f".config/krabice/krabice/{name}.toml")
    monkeypatch.setattr(settings, "data_folder", lambda name: own_home / f".local/share/krabice/krabice/{name}")

    def write(text):
        path = own_home / ".config/krabice/krabice/touchpad.toml"
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
        return path
    return write


def test_missing_options_and_comments(file, own_home):
    path = file(FILE)
    values = settings.load("touchpad")
    assert values["idle"] == "1h" and values["t3"]["name"] == "touchpad" and values["folders"] == []
    settings.change("touchpad", lambda d: settings.add_entry(d, "folders", {"path": "~/code/touchpad", "access": "read"}))
    settings.change("touchpad", lambda d: settings.add_entry(d, "ports", {"krabice": 5173, "computer": 5173}))
    values = settings.change("touchpad", lambda d: settings.set_option(d, "network.local", True))
    assert values.folders == [{"path": str(own_home / "code/touchpad"), "readonly": True}]
    text = path.read_text()
    assert "# my notes" in text and "# do not move" in text and "[[folders]]" in text
    values = settings.change("touchpad", lambda d: settings.remove_entry(d, "folders", lambda e: True))
    assert values["folders"] == [] and values["ports"] and values["network"]["local"] is True
    settings.change("touchpad", lambda d: settings.add_entry(d, "folders", {"path": "~/code/touchpad", "access": "read"}))


def test_list_written_by_hand(file):
    file('folders = [{ path = "~/a" }]\n' + FILE)
    values = settings.change("touchpad", lambda d: settings.add_entry(d, "folders", {"path": "~/b", "access": "write"}))
    assert [entry["path"] for entry in values["folders"]] == ["~/a", "~/b"]


def test_unknown_option_is_kept(file):
    path = file("colour = 'red'\n" + FILE)
    values = settings.change("touchpad", lambda d: settings.set_option(d, "idle", "2h"))
    assert "colour" in values.warnings[0] and "colour" in path.read_text()


@pytest.mark.parametrize("wrong, told", [
    ("idle = '4m'", "too short"), ("idle = 'soon'", "idle"), ("idle = 3", "idle"), ("memory = '500m'", "too low"), ("memory = 'lots'", "memory"), ("memory = 4", "memory"), ("version = 9", "newer"), ("version = true", "version"),
    ("idle = ", "line 1"), ("folders = [{ path = 'code' }]", "folders.path"), ("folders = 'x'", "folders"),
    ("folders = [{ path = '~/../bob' }]", "folders.path"), ("folders = [{ path = '~/a', access = 'all' }]", "folders.access"),
    ("ports = [{ krabice = 0, computer = 5000 }]", "ports.krabice"), ("ports = [{ krabice = 80, computer = 80 }]", "1024"),
    ("ports = [{ krabice = 1, computer = 4101 }]", "4101"), ("ports = [{ krabice = 3773, computer = 5000 }]", "T3"),
    ("ports = [{ krabice = 1, computer = 5000 }, { krabice = 1, computer = 5001 }]", "duplicate port 1"),
    ("network = { host_ports = [4101] }", "T3"), ("network = { host_ports = ['x'] }", "whole number"), ("network = 3\nidle='1h'", "network"),
    ("git = { name = \"a\\nb\" }", "git.name"), ("network = { allowed = ['*'] }", "network.allowed"), ("network = { local = 'yes' }", "true or false"),
])
def test_bad_files(file, wrong, told):
    text = FILE.replace("version = 1\n", "") if "version" in wrong else FILE
    if "network" in wrong:
        text = text[:text.index("[network]")]
    path = file(wrong + "\n" + text)
    with pytest.raises(KrabiceError, match=told):
        settings.load("touchpad")
    before = path.read_text()
    with pytest.raises(KrabiceError):
        settings.change("touchpad", lambda d: settings.set_option(d, "idle", "1h"))
    assert path.read_text() == before


def test_last_working_settings(file):
    file(FILE)
    settings.remember("touchpad")
    file("broken = ")
    values = settings.load_working("touchpad")
    assert values["t3"]["port"] == 4101 and "Last working settings" in values.warnings[0]


def test_new_file_is_valid():
    values = settings.defaults()
    values["t3"]["port"] = 4101
    values["folders"] = [{"path": "~/x", "access": "write"}]
    again, warnings = settings.check(settings.parse(settings.new_document(values), "x"), "x")
    assert again == values and not warnings


def test_folders(own_home):
    assert folders.check_folder(own_home / "code/touchpad") == own_home / "code/touchpad"
    (own_home / "link").symlink_to(own_home / "code/touchpad")
    assert folders.check_folder(own_home / "link") == own_home / "code/touchpad"
    assert folders.starts_programs(own_home / ".config/niri") and not folders.starts_programs(own_home / "code")
    assert {HOME / ".bashrc.d", HOME / ".nvm"} <= set(STARTS_PROGRAMS)
    for allowed in ("code/touchpad/.github", "code/project.git"):
        (own_home / allowed).mkdir()
        assert folders.check_folder(own_home / allowed) == own_home / allowed


@pytest.mark.parametrize("path", [
    "/", "/etc", "/etc/ssl", "/proc", "..", ".", ".ssh", ".config", ".config/krabice", ".local", ".local/share/krabice",
    "sneaky", "code/../.ssh", "missing", "file", "code/touchpad/.git", "code/touchpad/.git/hooks", "innocent",
])
def test_refused_folders(own_home, path):
    (own_home / "code/touchpad/.git/hooks").mkdir(parents=True)
    (own_home / "sneaky").symlink_to(own_home / ".ssh")
    (own_home / "innocent").symlink_to(own_home / "code/touchpad/.git")
    (own_home / "file").write_text("x")
    with pytest.raises(KrabiceError):
        folders.check_folder(own_home / path)


@pytest.mark.parametrize("path, message", [
    (".local/share", "Private data in ~/.local/share: ~/.local/share/krabice. Pick a more specific folder."),
    (".ssh/keys", "Private data: ~/.ssh/keys is inside ~/.ssh. Pick another folder."),
    (".ssh", "Private data: ~/.ssh. Pick another folder."),
    ("sneaky", "Private data: ~/sneaky (leads to ~/.ssh/keys) is inside ~/.ssh. Pick another folder."),
    (".local/share/krabice", "Private data: ~/.local/share/krabice. Pick another folder."),
    (".local/share/krabice/web/t3", "Krabice's own data: ~/.local/share/krabice/web/t3 is inside ~/.local/share/krabice. Pick another folder."),
    (".config/krabice/skills", "Krabice's own data: ~/.config/krabice/skills is inside ~/.config/krabice. Pick another folder."),
])
def test_why_a_private_folder_is_refused(own_home, path, message):
    for folder in (".ssh/keys", ".local/share/krabice/web/t3", ".config/krabice/skills"):
        (own_home / folder).mkdir(parents=True)
    (own_home / "sneaky").symlink_to(own_home / ".ssh/keys")
    with pytest.raises(KrabiceError) as error:
        folders.check_folder(own_home / path)
    assert str(error.value) == message


def test_logins_of_other_programs():
    for path in (".ssh", ".claude", ".codex", ".gemini", ".azure", ".config/gcloud", ".config/rclone", ".var/app", ".m2",
                 ".cargo", ".gradle"):
        assert any(folders.overlaps(HOME / path, private) for private in PRIVATE), path
    assert {HOME / ".cargo/credentials.toml", HOME / ".cargo/credentials", HOME / ".gradle/gradle.properties"} <= set(PRIVATE)
    for path in ("code/project", ".cargo/registry", ".gradle/caches"):
        assert not any(folders.overlaps(HOME / path, private) for private in PRIVATE), path


def files(folder):
    return {str(path.relative_to(folder)): path.read_text() for path in folder.rglob("*") if path.is_file()}


@pytest.fixture
def saved(tmp_path, monkeypatch):
    """T3's data, its backup, and then what a newer T3 made of it."""
    monkeypatch.setattr(tools, "BACKUPS", tmp_path / "backups")
    folder = tmp_path / "t3"
    for file, text in {"userdata/db": "good", "userdata/secrets/key": "good", "id": "good", "worktrees/copy": "work"}.items():
        (folder / file).parent.mkdir(parents=True, exist_ok=True)
        (folder / file).write_text(text)
    before, backup = files(folder), tools.back_up_t3("touchpad", folder)
    (folder / "userdata/db").write_text("converted")
    (folder / "userdata/more").write_text("converted")
    (folder / "id").write_text("converted")
    return folder, backup, before


@pytest.mark.parametrize("left", ["nothing", "failed", "failed only", "both", "no userdata", "links"])
def test_restore_after_an_interrupted_one(saved, tmp_path, left):
    folder, backup, before = saved
    private = tmp_path / "private"
    private.mkdir()
    (private / "file").write_text("private")
    if left in ("failed", "both"):
        (folder / "userdata.failed/logs").mkdir(parents=True)
    if left == "failed only":
        (folder / "userdata").rename(folder / "userdata.failed")
    if left == "both":
        (folder / "userdata.restored/userdata").mkdir(parents=True)
        (folder / "userdata.restored/userdata/db").write_text("half")
    if left == "no userdata":
        subprocess.run(["rm", "-r", folder / "userdata"], check=True)
    if left == "links":
        subprocess.run(["rm", "-r", folder / "userdata"], check=True)
        for name in ("userdata", "userdata.failed", "userdata.restored"):
            (folder / name).symlink_to(private)
    tools.restore_t3(backup, folder)
    assert files(folder) == before and not (folder / "userdata").is_symlink()
    assert files(private) == {"file": "private"} and backup.exists()


@pytest.mark.parametrize("stop", range(4))  # two things are moved away, and two into their place
def test_restore_can_be_interrupted_at_every_move(saved, monkeypatch, stop):
    folder, backup, before = saved
    real, moves = Path.rename, []

    def counted(path, target):
        if len(moves) == stop:
            raise KeyboardInterrupt
        moves.append(path)
        return real(path, target)

    monkeypatch.setattr(Path, "rename", counted)
    with pytest.raises(KeyboardInterrupt):
        tools.restore_t3(backup, folder)
    assert backup.exists()
    monkeypatch.setattr(Path, "rename", real)
    tools.restore_t3(backup, folder)
    assert files(folder) == before


def test_damaged_backup_changes_nothing(saved):
    folder, backup, _ = saved
    present = files(folder)
    backup.write_bytes(backup.read_bytes()[:100])
    with pytest.raises(KrabiceError, match="Couldn't restore"):
        tools.restore_t3(backup, folder)
    assert {path: text for path, text in files(folder).items() if not path.startswith("userdata.restored")} == present


def test_half_a_backup_does_not_count(saved, monkeypatch):
    """An interrupted backup must not push out a good one."""
    folder, backup, _ = saved

    def interrupted(*command, **_):
        Path(command[command.index("--file") + 1]).write_text("half")
        raise KeyboardInterrupt

    monkeypatch.setattr(tools, "run", interrupted)
    for _ in range(3):
        with pytest.raises(KeyboardInterrupt):
            tools.back_up_t3("touchpad", folder)
    assert [one["file"] for one in tools.t3_backups("touchpad")] == [backup]


def test_delete_takes_the_saved_conversations_along(saved, own_home, monkeypatch):
    """After a problem it can be done again, and a new krabice with this name finds only the Git backups."""
    _, backup, _ = saved
    place, file = backup.parent, own_home / ".config/krabice/touchpad.toml"
    other = place.parent / "exams/t3-20261230-013320.tar.gz"
    other.parent.mkdir()
    for path in (place / "t3.part", place / "site-aaaaaa-20261230-063320.bundle", other, file):
        path.touch()
    monkeypatch.setattr(containers, "DATA", own_home / ".local/share/krabice")
    monkeypatch.setattr(containers, "settings_file", lambda name: file)
    monkeypatch.setattr(containers, "must_exist", lambda name: None)
    monkeypatch.setattr(containers, "_stop", lambda name: None)
    monkeypatch.setattr(containers, "leftover", lambda *_: None)
    monkeypatch.setattr(containers.podman, "inspect", lambda name: None)
    monkeypatch.setattr(containers.podman, "in_podman", lambda *_: [])
    real = Path.unlink

    def refused(path, *rest, **options):
        if path == backup:
            raise PermissionError(13, "Permission denied")
        real(path, *rest, **options)

    monkeypatch.setattr(Path, "unlink", refused)
    with pytest.raises(KrabiceError, match="Permission denied. Delete the krabice again"):
        containers.delete("touchpad")
    assert file.exists() and backup.exists()
    monkeypatch.setattr(Path, "unlink", real)
    containers.delete("touchpad")
    assert not file.exists() and tools.t3_backups("touchpad") == [] and other.exists()
    assert [path.name for path in place.iterdir()] == ["site-aaaaaa-20261230-063320.bundle"]
    tools.delete_t3_backups("exams")
    assert not other.parent.exists()  # nothing else was in it
    tools.delete_t3_backups("exams")


def test_backups_after_a_flight_to_the_west(tmp_path, monkeypatch):
    """The newest one has the earliest local time in its name, and must stay."""
    monkeypatch.setattr(tools, "BACKUPS", tmp_path / "backups")
    place = tmp_path / "backups/touchpad"
    place.mkdir(parents=True)
    for hour, when in enumerate(("20261230-063320", "20261230-073320", "20261230-013320")):
        for file in (place / f"site-aaaaaa-{when}.bundle", place / f"t3-{when}.tar.gz"):
            file.touch()
            os.utime(file, (1700000000 + hour * 3600,) * 2)
    assert [file.name for file in tools.too_many_backups("touchpad", 1)] == ["site-aaaaaa-20261230-063320.bundle", "site-aaaaaa-20261230-073320.bundle"]
    assert tools.t3_backups("touchpad")[0]["file"].name == "t3-20261230-013320.tar.gz"
    shown = tools.backups("touchpad", [])
    assert [one["file"].name[-13:-7] for one in shown] == ["013320", "073320", "063320"] and [one["time"] for one in shown] == [1700007200, 1700003600, 1700000000]
    (tmp_path / "t3").mkdir()
    monkeypatch.setattr(tools.time, "strftime", lambda form: "20261230-003320")
    made = tools.back_up_t3("touchpad", tmp_path / "t3")
    assert [one["file"].name for one in tools.t3_backups("touchpad")] == [made.name, "t3-20261230-013320.tar.gz"]


def test_mistakes_in_commands(monkeypatch):
    monkeypatch.setattr(settings, "names", lambda: ["touchpad"])
    for words, told in [
        (["touchpda"], "touchpad"), (["touchpad", "opne"], "open"), (["open", "touchpad"], "krabice touchpad open"),
        (["touchpad", "stop", "now"], "now"), (["touchpad", "port", "add", "x"], "Invalid port “x”"),
        (["touchpad", "port", "add"], r"^Usage: krabice touchpad port add <port> \[--as <port>\] \[--network\]$"),
        (["touchpad", "bundles"], "Did you mean “bundle”"), (["touchpad", "folders", "add"], "Did you mean “folder”"),
        (["touchpad", "bundle", "instal", "latex"], "Did you mean “install”"), (["touchpad", "bundle", "install", "latx"], "Did you mean “latex”"),
        (["touchpad", "apt", "install", "a;b"], "Invalid Debian package name “a;b”"),
        (["touchpad", "apt", "install", "gnuplot", "a;b"], "Invalid Debian package name “a;b”"), (["touchpad", "apt", "install", "gnuplot", "curl-"], "Invalid Debian package name “curl-”"),
        (["touchpad", "apt", "install"], r"^Usage: krabice touchpad apt install <package>\.\.\.$"), (["touchpad", "net", "local"], "Usage: krabice touchpad net local on"),
        (["touchpad", "agent", "add", "claud"], "Did you mean “claude”"), (["touchpad", "backup", "yes"], "backup on\nUsage: krabice touchpad backup off"),
        (["agents", "sign-in"], "^Usage: krabice agents sign-in <agent>$"), (["touchpad", "host-port", "add", "0"], "Invalid port “0”"),
        (["touchpad", "folder", "add", "/missing-folder"], "missing-folder"),
    ]:
        # A mistake in the typed words is found before anything runs.
        monkeypatch.setattr(cli.containers, "sync_all", lambda: pytest.fail("this came too early"))
        with pytest.raises(KrabiceError, match=told):
            cli.dispatch(words)


def test_several_packages(monkeypatch, file, capsys):
    file(FILE + "[software]\napt = ['gnuplot', 'jq', 'figlet']\n")
    monkeypatch.setattr(settings, "names", lambda: ["touchpad"])
    monkeypatch.setattr(cli.containers, "sync_all", lambda: [])
    monkeypatch.setattr(cli.containers, "sync", lambda name: [])
    monkeypatch.setattr(cli.Input, "confirm", lambda given, question: asked.append(question) or agree)
    asked, installed, agree = [], [], True

    def install(name, packages, scripts, confirm, allow, save):
        if not confirm("5 MB"):
            return False
        installed.append(packages)
        save()
        return True

    def apt(*words):
        cli.dispatch(["touchpad", "apt", *words])
        return capsys.readouterr().out

    def now():
        return settings.load("touchpad")["software"]["apt"]

    monkeypatch.setattr(cli.containers, "install_software", install)
    # What is already there, and what was typed twice, is left out.
    shown = apt("install", "sl", "jq", "hello", "sl", "cowsay")
    assert "Already installed in “touchpad”: jq\n" in shown and "Installed sl, hello and cowsay in “touchpad”" in shown
    assert installed == [["sl", "hello", "cowsay"]] and asked == ["Install sl, hello and cowsay (5 MB)?"]
    assert now() == ["gnuplot", "jq", "figlet", "sl", "hello", "cowsay"]
    assert "Installed tree in" in apt("install", "tree") and asked[-1] == "Install tree (5 MB)?"
    with pytest.raises(KrabiceError, match="^Already installed in “touchpad”: jq and sl$"):
        apt("install", "jq", "sl")
    agree = False
    with pytest.raises(cli.Declined):
        apt("install", "less", "more")
    # One that isn't there keeps the others too.
    before = now()
    with pytest.raises(KrabiceError, match="^Not installed in “touchpad”: nope and nada\\. "):
        apt("remove", "jq", "nope", "nada")
    with pytest.raises(KrabiceError, match="^Not installed in “touchpad”: nope\\. "):
        apt("remove", "nope")
    assert now() == before
    shown = apt("remove", "jq", "sl", "jq", "hello", "cowsay", "tree")
    assert "Removed jq, sl, hello, cowsay and tree from" in shown and now() == ["gnuplot", "figlet"]
    assert "Removed figlet from" in apt("remove", "figlet") and now() == ["gnuplot"]


def test_nouns_show_their_state(monkeypatch, file, capsys, tmp_path):
    file(FILE + "allowed = ['github.com']\nhost_ports = [5432]\n[software]\nbundles = ['java21']\napt = ['gnuplot']\n")
    monkeypatch.setattr(settings, "names", lambda: ["touchpad"])
    monkeypatch.setattr(cli.containers, "sync_all", lambda: [])
    monkeypatch.setattr(cli.containers, "is_open", lambda name, info: False)
    monkeypatch.setattr(cli.podman, "inspect", lambda name: None)
    monkeypatch.setattr(cli.containers, "overview", lambda disk=True: [{"name": "touchpad", "status": "stopped", "memory": None}])
    monkeypatch.setattr(tools, "BACKUPS", tmp_path)
    (tmp_path / "touchpad").mkdir()
    (tmp_path / "touchpad" / f"{tools._label('/srv/site')}-20261227-101500.bundle").write_text("x")
    monkeypatch.setattr(cli.containers, "state", lambda name: {"backups": {"/srv/site": "x"}})
    for noun, told in (("net", ["[x] internet", "100.64.0.0/10", "github.com"]), ("bundle", ["temurin-21-jdk", "Available bundles", "libreoffice"]),
                       ("apt", ["gnuplot"]), ("host-port", ["localhost:5432"]), ("port", ["none"]), ("folder", ["none", "Internal folders of “touchpad”", "shared/cache"]),
                       ("agent", ["Claude Code"]), ("idle", ["Idle limit of “touchpad”: 1 hour", "stopped"]), ("memory", [f"Memory limit of “touchpad”: {settings.memory_text(settings.DEFAULTS['memory'])}", "stopped"]), ("backup", ["“touchpad”: off", "/srv/site", "-20261227-101500.bundle", "git clone"])):
        cli.dispatch(["touchpad", noun])
        shown = capsys.readouterr().out
        assert all(part in shown for part in told), shown


def test_package_source_of_a_bundle(tmp_path, monkeypatch):
    java = bundles.load("java21")
    assert "Signed-By:\n -----BEGIN PGP PUBLIC KEY BLOCK-----\n .\n " in java.apt_source and "\n\n" not in java.apt_source
    assert tools.install_sites(["temurin-21-jdk"], []) == [*tools.DEBIAN, "packages.adoptium.net"]
    assert tools.install_sites(["gnuplot"], []) == tools.DEBIAN
    monkeypatch.setattr(bundles, "PLACES", (tmp_path, bundles.PLACES[1]))
    (tmp_path / "bundles/x").mkdir(parents=True)
    for source in ("{ url = 'http://x', suite = 'a', key = 'bundle.toml' }", "{ url = 'https://x', suite = 'a', key = 'missing' }", "{ url = 'https://x' }"):
        (tmp_path / "bundles/x/bundle.toml").write_text(f"source = {source}")
        with pytest.raises(KrabiceError, match="source"):
            bundles.load("x")


def test_policy_turns_telemetry_off():
    image = Path(common.__file__).parent / "image"
    assert json.loads((image / "policy.json").read_text())["limits"]["telemetry"] is False
    text = (image / "Containerfile").read_text()
    for switch in ("DO_NOT_TRACK=1", "T3CODE_TELEMETRY_TIER=off", "T3CODE_TELEMETRY_ENABLED=false"):
        assert switch in text


@pytest.mark.parametrize("typed, seconds, stored, shown", [
    ("45m", 2700, "45m", "45 minutes"), ("1h30m", 5400, "1h30m", "1 hour 30 minutes"), ("1:30", 5400, "1h30m", "1 hour 30 minutes"),
    ("90m", 5400, "1h30m", "1 hour 30 minutes"), ("2H", 7200, "2h", "2 hours"), ("5m", 300, "5m", "5 minutes"), ("Never", 0, "never", "never"),
])
def test_idle_times(typed, seconds, stored, shown):
    assert settings.idle_seconds(typed) == seconds == settings.idle_seconds(stored)
    assert settings.idle_text(typed, short=True) == stored and settings.idle_text(typed) == shown


@pytest.mark.parametrize("typed", ["", "4m", "0m", "0h", "h", "1:5", "1:75", "-1h", "1h30", "ever", "10"])
def test_refused_idle_times(typed):
    with pytest.raises(KrabiceError):
        settings.idle_seconds(typed)


@pytest.mark.parametrize("typed, amount, stored, shown", [
    ("4g", 4 * 2**30, "4g", "4 GB"), ("4 GB", 4 * 2**30, "4g", "4 GB"), ("1.5g", 1536 * 2**20, "1.5g", "1.5 GB"), ("1,5 gb", 1536 * 2**20, "1.5g", "1.5 GB"),
    ("1500M", 1500 * 2**20, "1500m", "1500 MB"), ("2048m", 2 * 2**30, "2g", "2 GB"), ("Unlimited", settings.UNLIMITED, "unlimited", "unlimited"),
])
def test_amounts_of_memory(typed, amount, stored, shown):
    assert settings.memory_bytes(typed) == amount == settings.memory_bytes(stored)
    assert settings.memory_text(typed, short=True) == stored and settings.memory_text(typed) == shown


@pytest.mark.parametrize("typed", ["", "4", "0", "0g", "0.9g", "1000m", "-4g", "g", "4t", "1.55g", "never", "much"])
def test_refused_amounts_of_memory(typed):
    with pytest.raises(KrabiceError):
        settings.memory_bytes(typed)


def test_usual_memory():
    """Three quarters, rounded down to whole GB, from 1 to 8."""
    sizes = {0.5: "1g", 2: "1g", 3.9: "2g", 4: "3g", 7.7: "5g", 10.6: "7g", 11: "8g", 64: "8g"}
    assert {total: settings.usual_memory(int(total * 2**30)) for total in sizes} == sizes


def test_new_file_has_the_memory_limit():
    assert f'memory = "{settings.DEFAULTS["memory"]}" # the most it may use' in settings.new_document(settings.defaults())


def test_memory_in_an_older_file(file):
    """A file without the option gets the default, and a new line stands above the sections."""
    path = file(FILE + "\n[[folders]]\npath = '~/a'\n")
    assert settings.load("touchpad")["memory"] == settings.DEFAULTS["memory"]
    assert settings.change("touchpad", lambda d: settings.set_option(d, "memory", "2g"))["memory"] == "2g"
    text = path.read_text()
    assert text.index("memory = ") < text.index("[t3]") and "# do not move" in text


def test_sizes():
    assert [common.size(number) for number in (82, 82_000, 2_083_000, 310e6, 1.23e9, None)] == ["82 bytes", "82 kB", "2.1 MB", "310 MB", "1.2 GB", "-"]


def test_help_after_every_command(monkeypatch, capsys):
    monkeypatch.setattr(settings, "names", lambda: ["website"])

    def shown(*words):
        cli.dispatch(list(words))
        return capsys.readouterr().out

    assert "completion" not in shown("help") and "internet | computer | local" in shown("help") and len(shown("help").splitlines()) <= 24
    for action in filter(None, help.ONE):
        text = shown("website", action, "--help")
        assert text.startswith(f"krabice <name> {action}") and text == shown(action, "-h") == shown("help", action) == shown("unknown", action, "--help")
        assert action in cli.ACTIONS and action in shown("--help") and len(text.splitlines()) <= 10
    assert set(cli.ACTIONS) == set(filter(None, help.ONE))
    for command in filter(None, help.GENERAL):
        assert shown(command, "--help").startswith(f"krabice {command}")
        assert command in common.RESERVED
    assert "touchpad" not in shown("help") and "always wins" in shown("website", "net", "add", "x", "--help")
    with pytest.raises(KrabiceError, match="Did you mean “net”"):
        cli.dispatch(["nett", "--help"])


def test_version(capsys):
    cli.dispatch(["--version"])
    text = capsys.readouterr().out
    assert text.startswith(f"krabice v{__version__}\n") and common.short(cli.CONFIG) in text
    cli.dispatch(["version"])
    assert capsys.readouterr().out == text
    with pytest.raises(KrabiceError, match="Unexpected word “x”"):
        cli.dispatch(["version", "x"])


def test_completion(monkeypatch, file, capsys):
    file(FILE + "blocked = ['bad.example']\n[software]\nbundles = ['java21']\napt = ['figlet', 'jq']\n")
    monkeypatch.setattr(settings, "names", lambda: ["touchpad"])

    def fits(*typed):
        cli.dispatch(["__complete", *typed])
        return capsys.readouterr().out.split()

    assert "touchpad" in fits("") and "new" in fits("") and fits("to") == ["touchpad"] and fits("up") == ["update"]
    assert fits("touchpad", "st") == ["start", "stop"] and fits("touchpad", "open", "--") == ["--sign-in", "--help"]
    assert "latex" in fits("touchpad", "bundle", "install", "") and "java21" not in fits("touchpad", "bundle", "install", "") and "claude" not in fits("touchpad", "bundle", "install", "")
    assert fits("touchpad", "bundle", "remove", "") == ["java21"]
    assert fits("touchpad", "apt", "") == ["install", "remove"] and fits("touchpad", "apt", "install", "jq", "") == []
    assert fits("touchpad", "apt", "remove", "") == ["figlet", "jq"] and fits("touchpad", "apt", "remove", "figlet", "") == ["jq"]
    assert fits("touchpad", "net", "blocked", "remove", "") == ["bad.example"]
    assert fits("touchpad", "folder", "add", "~/co") == ["<folder>"] == fits("new", "name", "")
    assert fits("touchpad", "idle", "") == ["1h", "never"] and fits("touchpad", "memory", "") == [settings.DEFAULTS["memory"], "unlimited"]
    assert fits("nobody", "") == [] and fits("help", "id") == ["idle"]


def test_agents_and_tools_are_separate():
    usual = settings.defaults()
    assert usual["agents"] == ["claude"] and usual["software"]["bundles"] == ["python"]
    assert [agent.key for agent in bundles.agents()] == ["claude"]
    names = [tool.key for tool in bundles.software()]
    assert names[0] == "python" and {"java21", "java25", "android", "web"} < set(names) and "claude" not in names
    assert names[names.index("documents") + 1] == "podman"
    assert {"build-tools", "conversion"} < set(names)
    usual["software"]["bundles"].append("web")
    needed = tools.needed_sites(settings.Settings("x", usual))
    assert needed["api.anthropic.com"] == "Claude Code" and needed["registry.npmjs.org"] == needed["yarnpkg.com"] == "Webdev" and needed["pypi.org"] == "Python"


@pytest.fixture
def net(file, monkeypatch, capsys, tmp_path):
    """Runs `krabice touchpad …` with the internet off and a real settings file, but without a container. Returns what it says."""
    path = file(FILE.replace("internet = true", "internet = false") + "[software]\nbundles = ['python', 'java21', 'java25', 'latex']\n")
    for name, value in {"sync_all": lambda: [], "sync": lambda name: [], "is_open": lambda name, info: True, "tools_hub": lambda name: tmp_path,
                        "lock": lambda name, wait=True: contextlib.nullcontext(True), "data_folder": lambda name: tmp_path}.items():
        monkeypatch.setattr(containers, name, value)
    monkeypatch.setattr(settings, "names", lambda: ["touchpad"])
    monkeypatch.setattr(containers.podman, "inspect", lambda name: {})
    monkeypatch.setattr(tools, "fill", lambda bundle: None)

    def run(*words):
        cli.dispatch(["touchpad", *words])
        return capsys.readouterr().out

    run.path, run.allowed = path, lambda: settings.load("touchpad")["network"]["allowed"]
    return run


CLAUDE = ["api.anthropic.com", "claude.ai", "platform.claude.com", "mcp-proxy.anthropic.com"]


def test_internet_off_is_really_off(net):
    """Nothing of what agents and bundles need stays open by itself, and `net` says what is closed."""
    values = settings.load("touchpad")
    assert "@site_" not in network.firewall(values["network"], []) and "server=" not in network.resolver(values["network"])
    shown = net("net", "internet", "off")
    assert "Reachable from “touchpad”: nothing\n" in shown and "net allowed add claude python java21 java25" in shown and "Still allowed" not in shown
    shown = net("net")
    assert "Always allowed: none" in shown and re.search(r"claude +Claude Code +api\.anthropic\.com\n +claude\.ai", shown) and "github.com" in shown
    assert "latex" not in shown  # it needs no sites
    assert net("net", "allowed", "add", "claude") == "Always allowed in “touchpad”: Claude Code's sites\n" and net.allowed() == CLAUDE
    values = settings.load("touchpad")
    assert network.firewall(values["network"], []).count("@site_") == 4 and tools.closed_sites(values).keys() == {"python", "java21", "java25"}
    shown = net("net", "internet", "off")
    assert "only 4 allowed sites\n" in shown and "Still allowed: api.anthropic.com, " in shown
    assert "for Claude Code" in net("net")
    shown = net("net", "internet", "on")
    assert "Reachable from “touchpad”: Internet\n" in shown and "Needed sites" not in net("net") and net.allowed() == CLAUDE


def test_allowed_sites_by_name_of_a_bundle(net):
    assert "Always allowed in “touchpad”: Python's sites and example.com" in net("net", "allowed", "add", "python", "example.com")
    assert net.allowed() == ["pypi.org", "files.pythonhosted.org", "example.com"]
    for words, told in ((["add", "python"], "Already always allowed: Python's sites"), (["add", "latex"], "No sites needed by LaTeX"), (["add", "new.example", "example.com"], "Already always allowed: example.com"),
                        (["remove", "claude"], "Not in the allowed list: Claude Code's sites"), (["remove", "example.com", "x.example"], "Not in the allowed list: x.example"),
                        (["remove", "www.example.com"], "Covered by example.com, remove that instead"), (["add", "nothing"], "Too broad or incomplete")):
        with pytest.raises(KrabiceError, match=told):
            net("net", "allowed", *words)
        assert net.allowed() == ["pypi.org", "files.pythonhosted.org", "example.com"]  # all or nothing
    assert "No longer always allowed in “touchpad”: pypi.org" in net("net", "allowed", "remove", "pypi.org")
    net("net", "allowed", "remove", "python", "example.com")
    assert net.allowed() == []
    # A wider entry keeps them open.
    net("net", "allowed", "add", "anthropic.com", "claude.ai")
    assert "Still allowed through anthropic.com: api.anthropic.com" in net("net", "allowed", "remove", "claude") and net.allowed() == ["anthropic.com"]
    with pytest.raises(KrabiceError, match="Covered by anthropic.com, remove that instead"):
        net("net", "allowed", "remove", "claude")
    net("net", "blocked", "add", "claude.ai")
    assert "Also in the blocked list, which wins: claude.ai" in net("net", "allowed", "add", "claude")
    with pytest.raises(KrabiceError, match="Too broad"):
        net("net", "blocked", "add", "claude")


def test_blocked_name_and_open_connections(net):
    """The firewall doesn't know the addresses of a site that is only blocked by its name."""
    assert "restart" not in net("net", "blocked", "add", "a.example")  # off, so an open connection to it ends anyway
    net("net", "internet", "on")
    assert "Existing connections to b.example stay open" in net("net", "blocked", "add", "b.example", "1.2.3.4")
    assert "restart" not in net("net", "blocked", "add", "1.2.3.5")


def test_new_software_asks_for_its_sites(net, monkeypatch):
    """--yes installs, but opens nothing."""
    asked, answer = [], [False]
    shown = net("agent", "remove", "claude")
    assert "Still" not in shown
    shown = net("agent", "add", "claude", "--yes")
    assert "blocked sites of Claude Code: api.anthropic.com" in shown and "net allowed add claude" in shown and net.allowed() == []
    monkeypatch.setattr(cli.Input, "interactive", True)
    monkeypatch.setattr(cli, "offer_sign_in", lambda *_: None)
    monkeypatch.setattr(cli.Input, "confirm", lambda given, question, *_: asked.append(question) or answer[0])
    net("agent", "remove", "claude")
    net("agent", "add", "claude")
    assert len(asked) == 1 and asked[0].startswith("Allow Claude Code's sites?\n") and net.allowed() == []
    net("agent", "remove", "claude")
    answer[0] = True
    net("agent", "add", "claude")
    assert net.allowed() == CLAUDE
    net("agent", "remove", "claude")
    assert asked[-1].startswith("Remove Claude Code's sites too?\nNo longer needed: api.") and net.allowed() == []
    # Java 25 still needs those of Java 21, so nobody asks.
    net("net", "allowed", "add", "java21")
    before = len(asked)
    net("bundle", "remove", "java21")
    assert len(asked) == before and "github.com" in net.allowed()
    monkeypatch.setattr(cli.Input, "tick", lambda given, question, options: [options.index("Python")])
    assert "Needed sites, blocked" in net("net", "internet", "off") and "pypi.org" in net.allowed()


def test_closed_sites_are_told_once(net, monkeypatch):
    """After a new version of krabice, of a bundle, or an edit by hand."""
    def told():
        return containers.newly_closed("touchpad")

    first = told()
    assert len(first) == 1 and "blocked sites of Claude Code, Python, Java 21 and Java 25: api.anthropic.com" in first[0] and told() == []
    load = bundles.load

    def newer(key):
        bundle = load(key)
        return dataclasses.replace(bundle, sites=[*bundle.sites, "new.example"]) if key == "python" else bundle

    monkeypatch.setattr(bundles, "load", newer)
    assert told() == ["Internet off for “touchpad”, blocked sites of Python: new.example. Allow with: krabice touchpad net allowed add python"] and told() == []
    net("net", "internet", "on")
    net.path.write_text(net.path.read_text().replace("internet = true", "internet = false"))
    assert len(told()) == 1


@pytest.mark.parametrize("agree", [True, False])
def test_servers_for_an_installation_open_only_after_a_question(net, monkeypatch, agree):
    done, asked = [], []
    monkeypatch.setattr(containers, "_remember_running", lambda *_, **__: None)
    monkeypatch.setattr(tools, "set_network", lambda name, rules, extra=(), why="": done.append(list(extra)))
    monkeypatch.setattr(tools, "package_size", lambda *_: done.append("size") or "5 MB")
    monkeypatch.setattr(tools, "install", lambda *_: done.append("install"))
    monkeypatch.setattr(containers, "_installed", lambda *_: None)

    def confirm(given, question, *_):
        asked.append((question, list(done)))
        return agree

    monkeypatch.setattr(cli.Input, "confirm", confirm)
    if agree:
        net("apt", "install", "figlet")
        assert done == [tools.DEBIAN, "size", "install", []] and len(asked) == 2
    else:
        with pytest.raises(cli.Declined):
            net("apt", "install", "figlet")
        assert done == [] and len(asked) == 1
    assert asked[0][0].startswith("Allow deb.debian.org and security.debian.org during the installation?") and asked[0][1] == []


def test_newer_rules_apply_to_what_runs_already(net, monkeypatch):
    values = settings.load("touchpad")
    before = containers._applied(values, 1), containers._rules(values, 1)
    assert before == (containers._applied(values, 1), containers._rules(values, 1)) and before != (containers._applied(values, 2), containers._rules(values, 2))
    monkeypatch.setattr(network, "firewall", lambda *_: "the rules of another version")
    assert containers._applied(values, 1) != before[0] and containers._rules(values, 1) != before[1]


def test_summary_of_the_network():
    def said(**changes):
        return network.summary({**network.PUBLIC_ONLY, "internet": False, **changes})

    assert said() == "nothing" and said(internet=True, local=True) == "Internet, Local network"
    assert said(allowed=["a.example", "b.example"], blocked=["a.example"], host_ports=[5432]) == "only 1 allowed site and port 5432 of this computer"
    assert said(computer=True, allowed=["a.example", "b.example"]) == "This computer, 2 allowed sites"


def test_completion_of_sites(net):
    assert completion.words(["touchpad", "net", "allowed", "add", "cl"]) == ["claude", "claude.ai"]
    net("net", "allowed", "add", "claude", "x.example")
    assert completion.words(["touchpad", "net", "allowed", "add", "claude."]) == []
    assert completion.words(["touchpad", "net", "allowed", "remove", "x.example", ""]) == ["claude", "python", "java21", "java25", *CLAUDE]


def test_the_folder_decides_what_is_an_agent(tmp_path, monkeypatch):
    monkeypatch.setattr(bundles, "PLACES", (tmp_path, bundles.PLACES[1]))

    def write(kind, name, text):
        (tmp_path / kind / name).mkdir(parents=True)
        (tmp_path / kind / name / bundles.FILES[kind]).write_text(text)

    login = "login = { command = ['x'], variable = 'X', pattern = 'x' }"
    write("agents", "mine", login)
    write("bundles", "tool", "packages = ['hello']")
    assert [agent.key for agent in bundles.agents()] == ["claude", "mine"] and bundles.load("mine").agent
    assert not bundles.load("tool").agent and "tool" in bundles.keys("bundles") and "tool" not in bundles.keys("agents")
    write("agents", "no-login", "")
    write("bundles", "with-login", login)
    write("bundles", "claude", "packages = ['hello']")
    for name, text in (("no-login", "required for agents"), ("with-login", "required for agents"), ("claude", "Rename one"), ("nothing", "Unknown agent or bundle “nothing”")):
        with pytest.raises(KrabiceError, match=text):
            bundles.load(name)


def test_a_new_base_is_always_the_newest():
    today = "localhost/krabice:20261227"
    assert podman._next_tag(today, ["localhost/krabice:20261226-7"]) == today
    assert podman._next_tag(today, [today]) == f"{today}-2"
    assert podman._next_tag(today, [f"{today}-3"]) == f"{today}-4"  # the first ones are deleted already


def test_number_of_backups(tmp_path, monkeypatch):
    from krabice import tools
    monkeypatch.setattr(tools, "BACKUPS", tmp_path)
    (tmp_path / "a").mkdir()
    for label in ("one-aaaaaa", "two-bbbbbb"):
        for day in range(1, 5 if label[0] == "o" else 2):
            (tmp_path / "a" / f"{label}-2026120{day}-120000.bundle").touch()
    (tmp_path / "a" / "t3-20261201-120000.tar.gz").touch()
    assert not tools.too_many_backups("a", 4)
    tools.forget_backups("a", 2)  # the newest of each project stay, and so do T3's own backups
    assert sorted(file.name for file in (tmp_path / "a").iterdir()) == [
        "one-aaaaaa-20261203-120000.bundle", "one-aaaaaa-20261204-120000.bundle", "t3-20261201-120000.tar.gz", "two-bbbbbb-20261201-120000.bundle"]
    for typed in ("0", "51", "x", "-1", ""):
        with pytest.raises(KrabiceError, match="Use 1 to 50"):
            cli.backup_count(typed)
    with pytest.raises(KrabiceError, match="backup_keep.*from 1 to 50"):
        settings.check({"backup_keep": 0}, "here")
    assert settings.check({"backup": True}, "here")[0]["backup_keep"] == 5  # a file from before this option


def test_a_bundle_that_had_another_name(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "CONFIG", tmp_path)
    given = {"software": {"bundles": ["ocr", "python", "conversion"]}}
    assert settings.check(given, "here")[0]["software"]["bundles"] == ["conversion", "python"]
    (tmp_path / "bundles/ocr").mkdir(parents=True)  # the owner's own one
    assert settings.check(given, "here")[0]["software"]["bundles"] == ["ocr", "python", "conversion"]


def test_a_krabice_called_like_a_command(monkeypatch, capsys):
    """A later version may have a command with the name of an existing krabice."""
    monkeypatch.setattr(settings, "names", lambda: ["agents", "website"])
    monkeypatch.setattr(cli.containers, "sync_all", lambda ends="": [])
    ran = []
    monkeypatch.setitem(cli.ACTIONS, "stop", lambda name, given: (given.done("stop"), ran.append(name)))
    for words in (["--", "agents", "stop"], ["--", "website", "stop"], ["website", "stop"]):
        cli.dispatch(words)
        cli.dispatch(words, lambda _, words=words: cli.Input([]).with_words(list(words)))  # as the screen does it
    assert ran == ["agents"] * 2 + ["website"] * 4
    with pytest.raises(KrabiceError, match="krabice agents sign-in"):
        cli.dispatch(["agents", "stop"])  # without the two dashes it is the command
    with pytest.raises(KrabiceError, match="Unknown krabice “help”"):
        cli.dispatch(["--", "help", "stop"])
    cli.dispatch(["--", "agents", "stop", "--help"])
    assert capsys.readouterr().out.startswith("krabice <name> stop")
    common.data_folder("agents")  # its data can still be found
    with pytest.raises(KrabiceError, match="Reserved name"):
        cli.new_name("agents")


def test_a_browser_never_prints_in_the_terminal(tmp_path, monkeypatch, capfd):
    program, printed = tmp_path / "bin/xdg-open", tmp_path / "printed"
    program.parent.mkdir()
    program.write_text(f"#!/bin/sh\nsleep 0.5\necho page message\necho page problem >&2\necho \"$1\" > '{printed}.new'\n"
                       f"mv '{printed}.new' '{printed}'\n")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{program.parent}:/usr/bin:/bin")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("BROWSER", raising=False)
    assert cli.browse("http://localhost:1/pair#token=a")
    assert not printed.exists()  # krabice doesn't wait for the browser
    end = time.monotonic() + 10
    while not printed.exists() and time.monotonic() < end:
        time.sleep(0.05)
    assert printed.read_text() == "http://localhost:1/pair#token=a\n"
    assert capfd.readouterr() == ("", "")


def test_without_a_browser_the_owner_gets_the_link(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("BROWSER", raising=False)
    assert not cli.browse("http://localhost:1/")
    monkeypatch.delenv("DISPLAY")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert not cli.browse("http://localhost:1/")


def test_version_is_the_same_everywhere():
    source = Path(__file__).resolve().parent.parent
    if not (source / "debian").exists():
        pytest.skip("only in the source folder")
    version = re.search(r'__version__ = "(.+)"', (source / "krabice/__init__.py").read_text())[1]
    assert f'version = "{version}"' in (source / "pyproject.toml").read_text()
    assert (source / "debian/changelog").read_text().startswith(f"krabice ({version}) ")


# ---------------------------------------------------------------- looser restrictions

STRICT = ["--cap-drop=ALL", "--security-opt=no-new-privileges"]
SESSION = ["--env", f"XDG_RUNTIME_DIR=/run/user/{os.getuid()}", "--env", f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{os.getuid()}/bus"]


def options(*names):
    values = settings.defaults()
    values["t3"]["port"], values["software"]["bundles"] = 4101, list(names)
    return containers.container_options("touchpad", settings.Settings("touchpad", values))


def test_only_a_bundle_with_rules_loosens_the_container():
    """Other krabice keep exactly the options they had, so they keep their container too."""
    usual = options("python", "web")
    assert options(*(one.key for one in bundles.software() if not one.rules and not one.folder)) == usual
    assert usual[4:9] == ["--userns=keep-id", *STRICT, "--init", "--passwd-entry"]
    assert not any(word in option for option in usual for word in ("seccomp", "unmask", "--device", "--cap-add"))
    looser = options("podman")
    assert [option for option in usual if option not in looser] == STRICT
    dropped, *others = [option for option in looser if option not in usual]
    assert others == [f"--security-opt=seccomp={containers.SYSTEM_CALLS}", "--security-opt=unmask=ALL", *SESSION[1::2], "--device=/dev/net/tun", "/run/user:rw,mode=1777,size=64m"]
    names = dropped.partition("=")[2].split(",")
    assert len(set(names)) == 39 and not {"SETUID", "SETGID"} & set(names) and {"SYS_ADMIN", "NET_ADMIN"} < set(names)
    assert not any("cap-add" in option or "privileged" in option for option in looser)


def test_rules_of_own_bundles(tmp_path, monkeypatch):
    monkeypatch.setattr(bundles, "PLACES", (tmp_path, bundles.PLACES[1]))
    file = tmp_path / "bundles/vpn/bundle.toml"
    file.parent.mkdir(parents=True)
    file.write_text("[container]\nadd_tun_device = true\nunmask_proc_and_sys = false\n")
    assert bundles.load("vpn").rules == {"add_tun_device"}
    assert [option for option in options("vpn") if option not in options()] == ["--device=/dev/net/tun", "/run/user:rw,mode=1777,size=64m"] and set(STRICT) < set(options("vpn"))
    file.write_text("[container]\nallow_systemd = true\n")  # without the other rules, it opens only the control groups
    assert [option for option in options("vpn") if option not in options()] == ["--security-opt=unmask=/sys/fs/cgroup", *SESSION[1::2], "/run/user:rw,mode=1777,size=64m"]
    for text, told in (("privileged = true", "unknown rule “privileged”"), ("add_tun_device = 'yes'", "true or false")):
        file.write_text(f"[container]\n{text}\n")
        with pytest.raises(KrabiceError, match=told):
            bundles.load("vpn")


@pytest.fixture
def computer(tmp_path, monkeypatch):
    """A made-up computer with NVIDIA's driver. Its helper creates devices like the real one: with -u those of CUDA."""
    place, ran, lines = tmp_path / "computer", [], []
    (place / "dev").mkdir(parents=True), (place / "bin").mkdir(), (place / "sbin").mkdir()
    for name, path in (("VERSION", "version"), ("CARDS", "gpus"), ("DEVICES", "dev")):
        monkeypatch.setattr(nvidia, name, place / path)

    def install(cards=(0,), helper=True, devices=("nvidiactl", "nvidia0"), version="595.104.02", libraries=()):
        """`libraries` are lines as in the system's list, with the file that each one is a link to."""
        for number in cards:
            (place / f"gpus/0000:0{number}:00.0").mkdir(parents=True)
            (place / f"gpus/0000:0{number}:00.0/information").write_text(f"Model: \t\t NVIDIA GeForce\nDevice Minor: \t {number}\nGPU Excluded:\t No\n")
        (place / "version").write_text(f"{version}\n")
        for name in devices:
            (place / "dev" / name).touch()
        if helper:
            (place / "sbin/nvidia-modprobe").write_text("#!/bin/sh\n"), (place / "sbin/nvidia-modprobe").chmod(0o755)

        for name, kind, folder, file in libraries:
            (place / folder).mkdir(parents=True, exist_ok=True)
            (place / folder / file).write_text(file)
            if name != file and not (place / folder / name).exists():
                (place / folder / name).symlink_to(file)
            lines.append(f"\t{name} ({kind}) => {place / folder / name}")

    def run(*command, why, **_):
        ran.append(" ".join(map(str, command)))
        assert why
        if command[0] == "ldconfig":
            return subprocess.CompletedProcess(command, 0, f"{len(lines)} libs found in cache “/etc/ld.so.cache”\n" + "\n".join(lines) + "\nCache generated by: x\n", "")
        for number in (str(part) for part in command[1:] if str(part).isdigit()):
            (place / "dev" / ("nvidia-uvm" if "-u" in command else "nvidiactl" if number == "255" else f"nvidia{number}")).touch()

    monkeypatch.setattr(nvidia, "LIBRARIES", place / "libraries")
    monkeypatch.setattr(nvidia.podman, "PATH", f"{place}/bin:{place}/sbin")
    monkeypatch.setattr(nvidia.podman, "run", run)
    install.place, install.ran = place, ran
    return install


def test_nvidias_devices(computer):
    computer(cards=(0, 1))
    nvidia.prepare_devices()
    assert computer.ran == ["nvidia-modprobe -c 255 -c 0 -c 1", "nvidia-modprobe -u -c 0"]
    assert sorted(path.name for path in computer.place.glob("dev/*")) == ["nvidia-uvm", "nvidia0", "nvidia1", "nvidiactl"]
    nvidia.prepare_devices()
    assert len(computer.ran) == 2  # nothing is missing any more
    assert [path.name for path in nvidia.devices()] == ["nvidiactl", "nvidia-uvm", "nvidia0", "nvidia1"]


def test_only_cudas_device_is_missing(computer):
    """That is usual after the computer has started."""
    computer()
    nvidia.prepare_devices()
    assert computer.ran == ["nvidia-modprobe -u -c 0"]


def test_nvidia_does_not_work(computer, monkeypatch):
    with pytest.raises(KrabiceError, match="No running NVIDIA driver"):
        nvidia.prepare_devices()
    assert computer.ran == []
    computer(helper=False)
    with pytest.raises(KrabiceError, match="Missing .*nvidia-uvm and.*sudo apt install nvidia-modprobe"):
        nvidia.prepare_devices()
    computer.place.joinpath("dev/nvidia-uvm").touch()
    nvidia.prepare_devices()  # without the helper, but it isn't needed
    computer.place.joinpath("dev/nvidia-uvm").unlink()
    computer(cards=())
    monkeypatch.setattr(nvidia.podman, "run", lambda *command, why: None)
    with pytest.raises(KrabiceError, match="Couldn't create .*nvidia-uvm. Restart"):
        nvidia.prepare_devices()


def test_nvidias_devices_loosen_nothing_else(computer, tmp_path, monkeypatch):
    computer(cards=(0, 1))
    monkeypatch.setattr(bundles, "PLACES", (tmp_path, bundles.PLACES[1]))
    file = tmp_path / "bundles/cuda/bundle.toml"
    file.parent.mkdir(parents=True)
    file.write_text("[container]\nadd_nvidia_devices = true\n")
    dev = computer.place / "dev"
    added = [f"--device={dev}/{name}" for name in ("nvidiactl", "nvidia-uvm", "nvidia0", "nvidia1")]
    assert [option for option in options("cuda") if option not in options()] == added
    assert [option for option in options("cuda") if option not in added] == options() and set(STRICT) < set(options("cuda"))
    assert [option for option in options("podman", "cuda") if option not in options("podman")] == added


LIB = "usr/lib/x86_64-linux-gnu"


@pytest.mark.parametrize("folder", [LIB, f"{LIB}/nvidia/current", "usr/lib64", "opt/nvidia/lib"])
def test_files_of_the_nvidia_driver(computer, folder):
    """Wherever they are, only those of the running version, for computing and for 64 bits."""
    new, old, both = "595.104.02", "580.1", "libc6,x86-64"
    computer(libraries=[
        ("libcuda.so.1", both, folder, f"libcuda.so.{new}"), ("libcuda.so", both, folder, f"libcuda.so.{new}"),
        ("libcuda.so.1", "libc6", "usr/lib/i386-linux-gnu", f"libcuda.so.{new}"),
        ("libnvidia-ml.so.1", both, folder, f"libnvidia-ml.so.{new}"),
        (f"libnvidia-gpucomp.so.{new}", both, folder, f"libnvidia-gpucomp.so.{new}"),
        (f"libnvidia-glcore.so.{new}", both, folder, f"libnvidia-glcore.so.{new}"),
        ("libGLX_nvidia.so.0", both, folder, f"libGLX_nvidia.so.{new}"),
        ("libnvidia-encode.so.1", both, "old", f"libnvidia-encode.so.{old}"),
        ("libssl.so.3", both, LIB, "libssl.so.3")])
    (computer.place / "real-smi").write_text("smi"), (computer.place / "real-smi").chmod(0o755)
    (computer.place / "bin/nvidia-smi").symlink_to(computer.place / "real-smi")
    place = computer.place / folder
    assert nvidia.driver_files() == {
        "libcuda.so.1": place / f"libcuda.so.{new}", "libcuda.so": place / f"libcuda.so.{new}", "libnvidia-ml.so.1": place / f"libnvidia-ml.so.{new}",
        f"libnvidia-gpucomp.so.{new}": place / f"libnvidia-gpucomp.so.{new}", "nvidia-smi": computer.place / "real-smi"}
    assert computer.ran == ["ldconfig -p"]


def test_nvidia_driver_without_its_files(computer):
    with pytest.raises(KrabiceError, match="No running NVIDIA driver"):
        nvidia.driver_files()
    computer()
    with pytest.raises(KrabiceError, match="Missing CUDA library.*libcuda1"):
        nvidia.driver_files()
    computer(cards=(), libraries=[("libcuda.so.1", "libc6,x86-64", LIB, "libcuda.so.600.1")])
    with pytest.raises(KrabiceError, match="CUDA library doesn't match .* 595.104.02.*Restart the computer"):
        nvidia.driver_files()


@pytest.fixture
def cuda(tmp_path, monkeypatch):
    """A bundle that has both, and a krabice that uses it."""
    monkeypatch.setattr(bundles, "PLACES", (tmp_path, bundles.PLACES[1]))
    file = tmp_path / "bundles/cuda/bundle.toml"
    file.parent.mkdir(parents=True)
    file.write_text("mount_nvidia_driver = true\n[env]\nLD_LIBRARY_PATH = '{shared}'\n[container]\nadd_nvidia_devices = true\n")
    values = settings.defaults()
    values["software"]["bundles"] = ["cuda"]
    values = settings.Settings("touchpad", values)
    values.file = file
    return values


def test_nvidia_driver_in_a_krabice(computer, cuda, monkeypatch, tmp_path):
    computer(devices=("nvidiactl", "nvidia0", "nvidia-uvm"), libraries=[("libcuda.so.1", "libc6,x86-64", LIB, "libcuda.so.595.104.02")])
    libraries = [{"path": f"{computer.place}/{LIB}/libcuda.so.595.104.02", "target": f"/opt/krabice/cuda/{name}", "readonly": True, "file": True}
                 for name in ("libcuda.so.1", "libcuda.so")]
    assert containers._prepare_nvidia("touchpad", cuda) == libraries
    with monkeypatch.context() as patch:  # the start mounts what this check returns
        for place, name, value in ((containers, "new_rules", set()), (containers, "host_ports", {}), (tools, "fill", None),
                                   (containers, "connections", []), (containers.podman, "base_image", "")):
            patch.setattr(place, name, lambda *_, value=value, **__: value)
        assert containers.check_start("touchpad", cuda) == libraries
    assert tools.variables("touchpad", cuda)[0]["LD_LIBRARY_PATH"] == "/opt/krabice/cuda"
    monkeypatch.setattr(containers, "data_folder", lambda name: tmp_path / "data")
    monkeypatch.setattr(containers, "mount", lambda name, wanted, keep=(): asked.append(wanted) or kept.append(sorted(keep)) or [])
    asked, kept, computer.ran[:] = [], [], []
    assert containers.connect_folders("touchpad", cuda, libraries) == [] and all(library in asked[-1] for library in libraries) and computer.ran == []
    assert containers.connect_folders("touchpad", cuda) == [] and asked[-1] == asked[0]
    assert containers.state("touchpad")["driver_places"] == ["cuda/libcuda.so", "cuda/libcuda.so.1"]
    # updated while the krabice runs: it keeps the files from before, which fit to the running driver
    (computer.place / "version").write_text("594\n")
    assert containers.connect_folders("touchpad", cuda) == [] and kept == [[], [], ["/opt/krabice/cuda/libcuda.so", "/opt/krabice/cuda/libcuda.so.1"]]
    assert asked[-1] == [folder for folder in asked[0] if folder not in libraries]
    with monkeypatch.context() as patch:  # the bundle is new in the settings, so there is nothing to keep, and the owner hears why
        patch.setattr(containers, "state", lambda name: {"driver_places": ["other/libcuda.so.1"]})
        assert "Restart the computer" in containers.connect_folders("touchpad", cuda)[0] and kept[-1] == []
    with pytest.raises(KrabiceError, match="Restart the computer.*\n  Without the graphics card: krabice touchpad bundle remove cuda"):
        containers._prepare_nvidia("touchpad", cuda)
    # the options never depend on the driver's files, so an update needs no new container
    assert not any("libcuda" in option for option in containers.container_options("touchpad", cuda))
    cuda["software"]["bundles"] = []
    assert containers._prepare_nvidia("touchpad", cuda) == []
    assert containers.connect_folders("touchpad", cuda) == [] and kept[-1] == []  # without the bundle, nothing stays


def files_in(hub):
    return {str(file.relative_to(hub)) for file in hub.glob("*/*")}


@pytest.fixture
def places(monkeypatch, tmp_path):
    """The hub of a krabice whose driver was mounted before, next to other bundles. Returns what is left in it."""
    monkeypatch.setattr(containers, "data_folder", lambda name: tmp_path)
    for name in ("cuda/libcuda.so.1", "cuda/old.so.1", "cuda/not-noted", "android/empty", "elsewhere/x"):
        (tmp_path / "tools" / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "tools" / name).touch()
    containers.note("touchpad", driver_places=["cuda/libcuda.so.1", "cuda/old.so.1"])

    def tidy(*driver, still_mounted=()):
        containers._tidy_driver("touchpad", [{"target": f"/opt/krabice/{name}"} for name in driver], list(still_mounted))
        return files_in(tmp_path / "tools")

    tidy.hub, tidy.before = tmp_path / "tools", files_in(tmp_path / "tools")
    return tidy


def test_old_places_of_the_nvidia_driver_go(places):
    """Only what krabice noted, and never anything of another bundle."""
    assert places("cuda/libcuda.so.1", "cuda/new.so.1") == places.before - {"cuda/old.so.1"}
    assert containers.state("touchpad")["driver_places"] == ["cuda/libcuda.so.1", "cuda/new.so.1"]
    assert places() == places.before - {"cuda/old.so.1", "cuda/libcuda.so.1"}  # the bundle is removed
    assert "driver_places" not in containers.state("touchpad")


@pytest.mark.parametrize("seen_by", ["podman", "computer"])
def test_nothing_is_deleted_while_something_is_mounted(places, monkeypatch, seen_by):
    with monkeypatch.context() as patch:
        patch.setattr(containers.mounts, "mounted", lambda below: [{"path": f"{below}/android"}] * (seen_by == "computer"))
        assert places(still_mounted=["Couldn't disconnect x"] * (seen_by == "podman")) == places.before
    assert containers.state("touchpad")["driver_places"] == ["cuda/libcuda.so.1", "cuda/old.so.1"]  # the next start tries again
    assert places() == places.before - {"cuda/old.so.1", "cuda/libcuda.so.1"}


def test_only_empty_files_and_no_links_are_deleted(places):
    hub = places.hub
    (hub / "cuda/libcuda.so.1").write_text("something")
    (hub / "cuda/old.so.1").unlink(), (hub / "cuda/old.so.1").symlink_to(hub / "elsewhere/x")
    (hub / "linked").symlink_to(hub / "elsewhere")
    noted = ["cuda/libcuda.so.1", "cuda/old.so.1", "linked/x", "../tools/elsewhere/x", "elsewhere/../android/empty", "../empty", "gone/x", "cuda/gone"]
    (hub.parent / "empty").touch()
    containers.note("touchpad", driver_places=noted)
    assert places() == files_in(hub) >= places.before and (hub.parent / "empty").exists()


def test_the_nvidia_driver_needs_its_own_folder(cuda):
    cuda.file.write_text("mount_nvidia_driver = true\nshared = 'read'\n")
    with pytest.raises(KrabiceError, match="can't be combined with “shared”"):
        bundles.load("cuda")
    cuda.file.write_text("mount_nvidia_driver = 'yes'\n")
    with pytest.raises(KrabiceError, match="true or false"):
        bundles.load("cuda")


@pytest.mark.parametrize("rules, told", [
    ({"add_nvidia_devices"}, "Less protection against vulnerabilities in NVIDIA's driver.\n"),
    ({"add_tun_device"}, "Less protection against kernel vulnerabilities.\n"),
    ({"add_tun_device", "add_nvidia_devices"}, "against kernel vulnerabilities and vulnerabilities in NVIDIA's driver.\n"),
])
def test_the_question_names_the_danger(rules, told):
    bundle = bundles.Bundle("x", Path("/x/bundles/x"), "X", container=dict.fromkeys(rules, True))
    with pytest.raises(KrabiceError, match="The bundle X loosens .*\\nLess protection against") as asked:
        cli.allow_rules([bundle], cli.Input([]), "Install it?")
    assert told in str(asked.value)


def test_a_missing_graphics_card_is_told_before_any_question(computer):
    with pytest.raises(KrabiceError, match="^No running NVIDIA driver"):
        cli.allow_bundle(bundles.load("nvidia"), cli.Input([]))


def test_commands_during_the_questions_are_shown_afterwards(monkeypatch, capsys):
    """On the terminal they would be in the middle of the questions."""
    def ask(answers):
        common.show("Why", "$ ldconfig -p")
        assert not capsys.readouterr().err
        return answers

    monkeypatch.setattr(cli, "ready", lambda: None)
    monkeypatch.setattr("krabice.screen.ask_for_krabice", ask)
    monkeypatch.setattr(cli, "create", lambda *_: None)
    monkeypatch.setattr(cli.Input, "interactive", True)
    cli.command_new(cli.Input([]))
    assert "$ ldconfig -p" in capsys.readouterr().err


def test_two_more_system_calls():
    usual = {"defaultAction": "SCMP_ACT_ERRNO", "syscalls": [
        {"names": ["read", "setns"], "action": "SCMP_ACT_ALLOW"},
        {"names": ["chroot"], "action": "SCMP_ACT_ERRNO", "excludes": {"caps": ["CAP_SYS_CHROOT"]}},
        {"names": ["bpf", "sethostname"], "action": "SCMP_ACT_ERRNO", "excludes": {"caps": ["CAP_SYS_ADMIN"]}}]}
    assert containers.allow_system_calls(usual, ["chroot", "sethostname"]) == {"defaultAction": "SCMP_ACT_ERRNO", "syscalls": [
        {"names": ["read", "setns"], "action": "SCMP_ACT_ALLOW"},
        {"names": ["bpf"], "action": "SCMP_ACT_ERRNO", "excludes": {"caps": ["CAP_SYS_ADMIN"]}},
        {"names": ["chroot", "sethostname"], "action": "SCMP_ACT_ALLOW"}]}


def test_rules_need_an_agreement(monkeypatch, file, tmp_path):
    file(FILE)
    monkeypatch.setattr(settings, "names", lambda: ["touchpad"])
    monkeypatch.setattr(containers, "data_folder", lambda name: tmp_path)
    monkeypatch.setattr(containers, "lock", lambda name: contextlib.nullcontext())
    monkeypatch.setattr(containers, "sync", lambda name: [])
    monkeypatch.setattr(containers, "sync_all", lambda: [])
    monkeypatch.setattr(containers.podman, "inspect", lambda name: None)
    monkeypatch.setattr(containers, "open_krabice", lambda name, sign_in=False, link=True: ("", []))
    with pytest.raises(KrabiceError, match="Less protection against kernel vulnerabilities"):
        cli.dispatch(["touchpad", "bundle", "install", "podman"])
    assert "podman" not in settings.load("touchpad")["software"]["bundles"] and not containers.new_rules("touchpad")
    cli.dispatch(["touchpad", "bundle", "install", "podman", "--yes"])
    assert "podman" in settings.load("touchpad")["software"]["bundles"] and not containers.new_rules("touchpad")
    cli.dispatch(["touchpad", "bundle", "remove", "podman"])
    assert not containers.state("touchpad").get("container_rules")
    # now the settings file is edited by hand
    containers.set_option("touchpad", "software.bundles", ["podman"])
    with pytest.raises(KrabiceError, match="not confirmed yet"):
        containers.prepare("touchpad", settings.load("touchpad"))
    with pytest.raises(KrabiceError, match="Allow it for “touchpad”"):
        cli.dispatch(["touchpad", "start"])
    cli.dispatch(["touchpad", "start", "--yes"])
    assert containers.new_rules("touchpad") == set()


@pytest.mark.parametrize("own, there, given", [
    (1000, ["0 1 1000", "1000 0 1", "1001 1001 64536"], ["anna:1:999", "anna:1001:64536"]),
    (1200000, ["0 1 65536", "1200000 0 1"], ["anna:1:65535"]),  # such as a domain account
    (1, ["0 1 1", "1 0 1", "2 2 65535"], ["anna:2:65535"]),
    (5, ["0 0 65536"], ["anna:1:4", "anna:6:65530"]),
])
def test_id_ranges_of_the_podman_bundle(own, there, given, tmp_path):
    """Everything except the krabice's root and the agent's own ID. With that one, a nested container has 65536."""
    text = (bundles.PLACES[1] / "bundles/podman/install.sh").read_text()
    function = text[text.index("ranges() {"):text.index("ranges /proc")]
    (tmp_path / "map").write_text("".join(f"{line}\n" for line in there))
    done = subprocess.run(["sh", "-c", f"name=anna\n{function}\nranges {tmp_path}/map {own}"], capture_output=True, text=True)
    assert done.stdout.splitlines() == given, done.stderr


@pytest.mark.parametrize("notes, added", [({}, {"newWorktreesStartFromOrigin": False}), ({"t3_name": "touchpad"}, {})])
def test_first_t3_settings(notes, added, monkeypatch):
    """New worktrees start from the local branch only in a new krabice."""
    inputs, notes = [], dict(notes)
    monkeypatch.setattr(containers, "state", lambda name: notes)
    monkeypatch.setattr(containers, "note", lambda name, **new: notes.update(new))
    monkeypatch.setattr(containers, "execute", lambda name, *command, stdin, **_: inputs.append(json.loads(stdin)))
    containers._first_t3_settings("touchpad")
    containers._first_t3_settings("touchpad")
    assert inputs == [{**added, "githubStarPromptDismissed": True, "defaultProjectScripts": [containers.STOP_BUTTON]}]


@pytest.fixture
def zones(tmp_path, monkeypatch):
    """A computer's time zone files. Old names are links, as in Debian's package tzdata-legacy."""
    place = tmp_path / "zoneinfo"
    for zone in ("Europe/Prague", "America/Los_Angeles", "Asia/Tokyo", "Etc/UTC"):
        (place / zone).parent.mkdir(parents=True, exist_ok=True)
        (place / zone).write_bytes(Path("/usr/share/zoneinfo", zone).read_bytes())
    (place / "US").mkdir()
    (place / "US/Pacific").symlink_to("../America/Los_Angeles")
    before = containers.zoneinfo.TZPATH
    containers.zoneinfo.reset_tzpath([str(place)])
    containers.zoneinfo.ZoneInfo.clear_cache()
    monkeypatch.setattr(containers, "LOCAL_TIME", tmp_path / "localtime")
    monkeypatch.setattr(containers, "ZONE_NAME", tmp_path / "timezone")
    monkeypatch.delenv("TZ", raising=False)
    yield place
    containers.zoneinfo.reset_tzpath(before)
    containers.zoneinfo.ZoneInfo.clear_cache()


@pytest.mark.parametrize("variable, link, name, zone", [
    ("", "Europe/Prague", "", "Europe/Prague"),
    ("", "Europe/Prague", "Asia/Tokyo", "Europe/Prague"),  # the file with the name can be out of date
    ("", "US/Pacific", "", "America/Los_Angeles"),
    ("", "copy", "Asia/Tokyo\n", "Asia/Tokyo"),
    ("", "copy", "", ""),
    ("", "copy", "x; rm -rf /", ""),
    ("", "", "", "Etc/UTC"),
    ("Asia/Tokyo", "Europe/Prague", "", "Asia/Tokyo"),
    (":US/Pacific", "Europe/Prague", "", "America/Los_Angeles"),
    ("CET-1CEST", "Europe/Prague", "", "Europe/Prague"),
    ("../../etc/passwd", "Europe/Prague", "", "Europe/Prague"),
    ("LINK", "Europe/Prague", "", "Europe/Prague"),
])
def test_time_zone_of_the_computer(variable, link, name, zone, zones, monkeypatch):
    if link == "copy":
        containers.LOCAL_TIME.write_bytes((zones / "Europe/Prague").read_bytes())
    elif link:
        containers.LOCAL_TIME.symlink_to(zones / link)
    if name:
        containers.ZONE_NAME.write_text(name)
    if variable:
        monkeypatch.setenv("TZ", f":{containers.LOCAL_TIME}" if variable == "LINK" else variable)
    assert containers.time_zone() == zone


def test_time_zone_that_a_krabice_does_not_know(monkeypatch):
    code = 0
    monkeypatch.setattr(containers, "execute", lambda *_, **__: subprocess.CompletedProcess([], code))
    assert containers._zone_variable("touchpad", "Asia/Tokyo") == ("export TZ=Asia/Tokyo\n", [])
    code = 1
    for zone, told in (("Asia/Tokyo", "Unknown time zone Asia/Tokyo"), ("", "Unknown time zone of this computer")):
        variable, warnings = containers._zone_variable("touchpad", zone)
        assert not variable and told in warnings[0] and "UTC" in warnings[0]


def test_flight_while_a_krabice_runs(tmp_path, monkeypatch):
    running, zone = {"applied": "same", "zone": "Europe/Prague"}, "Europe/Prague"
    monkeypatch.setattr(containers, "RUNTIME", tmp_path)
    monkeypatch.setattr(containers, "time_zone", lambda: zone)
    monkeypatch.setattr(containers, "run", lambda *_, **__: subprocess.CompletedProcess([], 0, ""))
    monkeypatch.setattr(containers, "_repair", lambda rows: {"touchpad": "1"})
    monkeypatch.setattr(containers, "_applied", lambda values, process: "same")
    monkeypatch.setattr(settings, "names", lambda: ["touchpad"])
    monkeypatch.setattr(settings, "load", lambda name: None)
    (tmp_path / "touchpad.json").write_text(json.dumps(running))
    assert not containers.sync_all()
    zone = "Asia/Tokyo"
    assert not containers.sync_all(ends="touchpad")  # it restarts now, and if not, the next command says it
    assert "Time zone changed to Asia/Tokyo" in containers.sync_all()[0]
    assert not containers.sync_all()  # once is enough
    zone = "Europe/Prague"
    assert not containers.sync_all()  # back home
    zone = ""
    assert not containers.sync_all()


def test_podman_leaves_no_file_where_the_owner_is(monkeypatch):
    """At the memory limit, Podman's helper creates “oom” in the folder where it was started."""
    assert podman.run("pwd", why="x").stdout == "/\n"
    assert podman.watch("x", ["pwd"], "x") == (0, "/")
    places = []
    monkeypatch.setattr(containers, "is_open", lambda name, info: True)
    monkeypatch.setattr(podman, "inspect", lambda name: {})
    monkeypatch.setattr(cli.subprocess, "run", lambda *_, cwd=None, **__: places.append(cwd))
    cli.shell("touchpad", cli.Input([]))
    assert places == ["/"]


# ---------------------------------------------------------------- T3's project copies

@pytest.fixture
def copies(tmp_path, monkeypatch):
    """A project with a merged copy. `branches` runs the real worktrees.py with the real Git, but here."""
    project, place = tmp_path / "project", tmp_path / "copies"
    git = lambda *words: subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@x.invalid", "-C", project, *words], check=True, capture_output=True)
    project.mkdir()
    git("init", "-q", "-b", "main")
    (project / "file").write_text("one")
    (project / ".gitignore").write_text("ignored/\n")
    git("add", ".")
    git("commit", "-qm", "one")
    git("worktree", "add", "-q", "-b", "agent", place / "copy")

    def branches(name, remove=None, measure=False):
        request = {"copies": str(place), "projects": [str(project)], "database": str(tmp_path / "none"), "busy_threads": "", "email": "x",
                   "remove": remove or {}, "measure": True}
        done = subprocess.run([common.sys.executable, "-I", containers.HERE / "worktrees.py", json.dumps(request)], capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    monkeypatch.setattr(settings, "names", lambda: ["touchpad"])
    monkeypatch.setattr(settings, "load_working", lambda name: None)
    monkeypatch.setattr(containers, "must_exist", lambda name: None)
    monkeypatch.setattr(containers, "lock", lambda name: contextlib.nullcontext())
    monkeypatch.setattr(containers, "is_open", lambda name, info: True)
    monkeypatch.setattr(containers, "t3_data", lambda name: tmp_path)
    monkeypatch.setattr(containers.podman, "inspect", lambda name: {"State": {"Running": True}})
    monkeypatch.setattr(containers, "branches", branches)
    monkeypatch.setattr(containers, "sync_all", lambda: [])
    (tmp_path / "worktrees").mkdir()
    yield place / "copy"
    for folder in place.rglob("pgdata"):
        folder.chmod(0o700)


@pytest.mark.parametrize("parent", [".", "ignored"])  # Git doesn't tell about either
@pytest.mark.parametrize("mode", [0o000, 0o555])
def test_copy_with_a_closed_folder_stays_whole(copies, parent, mode, capsys):
    """For example the data of a database that runs in a container. Git would delete all other files."""
    data = copies / parent / "pgdata"
    data.mkdir(parents=True)
    (data / "base").write_text("data")
    data.chmod(mode)
    before = sorted(copies.rglob("*"))
    cli.dispatch(["touchpad", "clean", "--yes"])
    shown = capsys.readouterr().out
    assert "Kept project copy “agent”" in shown and "Deleted" not in shown
    if (parent, mode) == (".", 0o555):
        assert "uncommitted changes" in shown  # Git itself sees that one
    else:
        assert "pgdata/" in shown and f"  chmod -R u+rwX {data}\n" in shown and "podman unshare" not in shown
        subprocess.run(["chmod", "-R", "u+rwX", data], check=True)  # what it says helps
        assert containers.branches("touchpad")["left"][0]["closed"] == []
        data.chmod(mode)
    # also if the owner agreed to lose everything
    left = containers.branches("touchpad", {str(copies): ["ignored/", "pgdata/"]})
    assert not left["removed"] and sorted(copies.rglob("*")) == before and (copies / "file").exists()
    with pytest.raises(KrabiceError, match="(?s)Delete “touchpad”.*will be lost.*pgdata/.*Nothing changed"):
        cli.dispatch(["touchpad", "delete"])  # nobody is there to answer


def test_copy_without_closed_folders_is_deleted(copies, capsys):
    (copies / "ignored/empty").mkdir(parents=True)
    (copies / "ignored/link").symlink_to("/root")
    assert containers.branches("touchpad")["left"][0]["closed"] == []
    (copies / "ignored/link").unlink()
    cli.dispatch(["touchpad", "clean", "--yes"])
    assert "Deleted project copy “agent”" in capsys.readouterr().out and not copies.exists()


def test_command_for_a_folder_of_a_container():
    copy = {"path": "/t3/my copy", "closed": [{"name": "pgdata/", "own": False}, {"name": "go/pkg/", "own": True}]}
    assert cli.open_folders(copy) == "  podman unshare rm -r '/t3/my copy/pgdata'\n  chmod -R u+rwX '/t3/my copy/go/pkg'"


def test_half_deleted_copy_is_not_called_kept(copies, tmp_path, monkeypatch, capsys):
    """If Git fails for a reason that krabice didn't see before."""
    (copies / "pgdata").mkdir()
    (copies / "pgdata/base").write_text("data")
    (copies / "pgdata").chmod(0o000)
    program = (containers.HERE / "worktrees.py").read_text()
    (tmp_path / "worktrees.py").write_text(program.replace("closed=closed(path)", "closed=[]"))
    monkeypatch.setattr(containers, "HERE", tmp_path)
    cli.dispatch(["touchpad", "clean", "--yes"])
    shown = capsys.readouterr().out
    assert "Only partly deleted project copy" in shown and "Kept" not in shown


@pytest.mark.parametrize("before, now, less", [
    ({}, {"/a": True}, []), ({"/a": True}, {"/a": False}, []), ({"/a": False}, {"/a": False, "/b": False}, []),
    ({"/a": False}, {"/a": True}, ["/a"]), ({"/a": True}, {}, ["/a"]),
    ({"/a": False}, {"/a": False, "/a/docs": True}, ["/a/docs"]),  # a part of it becomes read-only
    ({"/a": True}, {"/a": True, "/a/docs": True}, []), ({"/a": False}, {"/a": False, "/ab": True}, []),
    ({"/a": True, "/a/out": False}, {"/a": True}, ["/a/out"]), ({"/a": False, "/a/docs": True}, {"/a": False}, []),
])
def test_less_access(before, now, less):
    assert containers.less_access(before, now) == less


def test_less_access_to_a_folder_needs_a_restart_to_be_sure(monkeypatch, file, own_home, tmp_path):
    """A program that already uses the folder keeps the way it was mounted. Also after an edit by hand."""
    path, note, broken = file(FILE), {"applied": "x", "folders": {}}, []

    def idle(*_):
        if broken:
            raise KrabiceError("Couldn't set the idle time")

    monkeypatch.setattr(containers, "HOME", own_home)
    for name, value in {"running_note": lambda name: note, "_remember_running": lambda name, **new: note.update(new), "connect_folders": lambda *_: [],
                        "_set_idle": idle, "_memory": lambda info: 0, "_set_memory": lambda *_: None, "_sync_ports": lambda *_: [],
                        "prepare_t3": lambda *_: [], "needs_restart": lambda *_: note.get("started"), "data_folder": lambda name: tmp_path}.items():
        monkeypatch.setattr(containers, name, value)
    monkeypatch.setattr(tools, "set_network", lambda *_: None)

    def told(*folders):
        path.write_text(FILE + "".join(f'[[folders]]\npath = "~/{place}"\naccess = "{access}"\n' for place, access in folders))
        return " ".join(containers._sync("touchpad", settings.load("touchpad"), {"State": {"Pid": 1}}))

    assert not told(("code", "write"))
    assert "keep their old access to ~/code/touchpad" in told(("code", "write"), ("code/touchpad", "read"))
    assert not told(("code", "write"), ("code/touchpad", "read"))  # once
    worked = note["applied"]
    broken.append(True)
    with pytest.raises(KrabiceError, match="idle time"):
        told()
    assert note["applied"] not in ("", worked)  # so also going back to the old settings applies them again
    broken.clear()
    assert "keep their old access to ~/code and ~/code/touchpad" in told()  # not lost with the error
    assert not told()


@pytest.mark.parametrize("running", [True, False])
def test_folder_outside_the_home_changes_with_a_restart(one, file, tmp_path, running, own_home, monkeypatch, capsys):
    """It is a part of the container, so also new programs keep the old access until then."""
    file(FILE)
    one.running, place = running, tmp_path / "outside"
    place.mkdir()
    monkeypatch.setattr(containers, "HOME", own_home)

    def told(*words):
        cli.dispatch(["touchpad", "folder", *map(str, words)])
        return capsys.readouterr().out

    assert ("to “touchpad” (read-only), active after a restart" in told("add", place, "--read-only")) == running
    assert "from “touchpad”\n" in told("remove", place)  # it never was in there
    monkeypatch.setattr(containers, "running_note", lambda name: {"first_folders": {str(place): False}})
    told("add", place)
    assert ("active after a restart" in told("remove", place)) == running
    assert "to “touchpad” (writable)\n" in told("add", place)  # it still is
    told("remove", place)
    assert told("add", own_home / "code") == "Added ~/code to “touchpad” (writable)\n"
    assert told("add", own_home / "code", "--read-only") == "Made ~/code read-only in “touchpad”\n"
    assert told("remove", own_home / "code") == "Removed ~/code from “touchpad”\n"
    note = {"applied": "x", "folders": {str(place): False, str(own_home / "code"): False}, "first_folders": {str(place): False}}
    for name, value in {"running_note": lambda name: note, "_remember_running": lambda name, **new: None, "connect_folders": lambda *_: [],
                        "_set_idle": lambda *_: None, "_memory": lambda info: 0, "_set_memory": lambda *_: None, "_sync_ports": lambda *_: [],
                        "prepare_t3": lambda *_: [], "needs_restart": lambda *_: None}.items():
        monkeypatch.setattr(containers, name, value)
    monkeypatch.setattr(tools, "set_network", lambda *_: None)
    fixed, others = containers._sync("touchpad", settings.load("touchpad"), {"State": {"Pid": 1}})
    assert "stays until a restart" in fixed and str(place) in fixed and "~/code" not in fixed
    assert "keep their old access to ~/code." in others and str(place) not in others
    note["first_folders"] = {}  # added and removed again without a restart
    assert str(place) not in " ".join(containers._sync("touchpad", settings.load("touchpad"), {"State": {"Pid": 1}}))


def test_internal_folders_are_shown(own_home, file, monkeypatch, capsys, computer):
    """Those of a running krabice are compared with the kernel's list, so a Git project that is new since the start isn't called protected."""
    file(FILE + "[software]\nbundles = ['python', 'latex-host', 'nvidia', 'gone']\nfolders = { latex-host = '~/texlive' }\n"
         "[[folders]]\npath = '~/code'\n[[folders]]\npath = '~/docs'\naccess = 'read'\n")
    for name in ("HOME", "DATA"):
        monkeypatch.setattr(containers, name, getattr(common, name))
    monkeypatch.setattr(containers, "data_folder", settings.data_folder)
    monkeypatch.setattr(settings, "names", lambda: ["touchpad"])
    monkeypatch.setattr(containers, "sync_all", lambda: [])
    for project in ("code/touchpad", "code/linked", "docs"):
        (own_home / project / ".git").mkdir(parents=True)
    (own_home / "code/linked/.git/hooks").symlink_to("/tmp")
    containers.set_option("touchpad", "agents", [])
    values = settings.load("touchpad")

    def shown(folder):
        return common.short(folder["path"]) + (f" at {folder['target']}" if folder["target"] != folder["path"] else "")

    def found(process=None):
        return {shown(folder): folder["readonly"] for folder in containers.internal_folders("touchpad", values, process)}

    data, git = "~/.local/share/krabice/krabice/touchpad", "~/code/touchpad/.git"
    assert not any("nvidia" in path or "cuda" in path for path in found())  # there is no driver, which the start tells
    computer(libraries=[("libcuda.so.1", "libc6,x86-64", LIB, "libcuda.so.595.104.02")])
    library = common.short(f"{computer.place}/{LIB}/libcuda.so.595.104.02 at /opt/krabice/nvidia/libcuda.so")
    stopped = found()
    owners = [folder["bundle"].key if folder.get("bundle") else "" for folder in containers.internal_folders("touchpad", values)]
    assert owners == [""] * 7 + ["python", "latex-host", "nvidia", "nvidia"]
    assert found() == stopped and computer.ran == ["ldconfig -p"]  # the screen asks again and again
    assert stopped == {
        f"{data}/home at {common.HOME}": False, f"{data}/t3": False, f"{data}/tools at /opt/krabice": True, "~/.local/share/krabice/shared/cache": False, "~/.config/krabice/skills at /opt/krabice/skills": True,
        common.short(bundles.SHARED / "python") + " at /opt/krabice/python": True, "~/texlive": True, library: True, f"{library}.1": True, git: False, f"{git}/hooks": True}
    assert not (own_home / "code/touchpad/.git/hooks").exists() and not (own_home / ".config/krabice/skills").exists()  # looking changes nothing

    seen = [{"path": f"{own_home}/code", "readonly": False}, {"path": f"{own_home}/code/old/.git", "readonly": False}]
    monkeypatch.setattr(containers.mounts, "mounted", lambda below, process: seen if process == 7 and below == f"{own_home}/code" else pytest.fail(below))
    monkeypatch.setattr(containers.mounts, "sources", lambda below, process: [{"path": "/usr/lib/old.so", "target": f"{below}/a.so", "readonly": True}] if (below, process) == ("/opt/krabice/nvidia", 7) else pytest.fail(below))
    assert "/usr/lib/old.so at /opt/krabice/nvidia/a.so" in found(7) and library not in found(7)
    assert "~/code/old/.git" in found(7) and git not in found(7) and "~/code" not in found(7)
    for function in ("mounted", "sources"):
        monkeypatch.setattr(containers.mounts, function, lambda *_: (_ for _ in ()).throw(FileNotFoundError()))
    assert found(7) == stopped  # it stopped in between

    monkeypatch.setattr(cli.podman, "inspect", lambda name: None)
    monkeypatch.setattr(containers, "overview", lambda disk=True: [{"name": "touchpad", "status": "stopped", "disk": 0, "address": ""}])
    for words in (["folder"], []):
        cli.dispatch(["touchpad", *words])
        told = " ".join(capsys.readouterr().out.split())
        assert all(path in told for path in (*stopped, "~/docs")), told


def test_internal_folders_fit_into_the_room():
    folders = [{"path": "/srv/a", "target": "/opt/krabice/a", "readonly": True}, {"path": "/srv/long", "target": "/srv/long", "readonly": False}]
    columns = ["/srv/a     at /opt/krabice/a  read-only", "/srv/long                     writable"]
    assert cli.internal_rows(folders, 39) == columns
    assert cli.internal_rows(folders, 38) == ["/srv/a\n  at /opt/krabice/a  read-only", "/srv/long\n  writable"]
    assert cli.internal_rows([], 80) == []
    folders[1]["bundle"] = bundles.load("web")
    folders.append({**folders[1], "bundle": bundles.load("claude")})
    assert cli.internal_rows(folders, 41) == ["/srv/a       at /opt/krabice/a  read-only", "Bundle web", "  /srv/long                     writable",
                                              "Agent claude", "  /srv/long                     writable"]
    assert cli.internal_rows(folders, 40)[1:3] == ["Bundle web", "  /srv/long\n    writable"]


def test_git_of_a_read_only_project_stays_read_only(own_home, file, monkeypatch):
    """Also if a folder around it is writable. A writable folder inside it is protected as usual."""
    file(FILE + "[[folders]]\npath = '~/code'\n[[folders]]\npath = '~/code/closed'\naccess = 'read'\n[[folders]]\npath = '~/code/closed/open'\n")
    monkeypatch.setattr(containers, "HOME", own_home)
    for project in ("code/touchpad", "code/closed", "code/closed/sub", "code/closed/open", "code/closed2"):
        (own_home / project / ".git").mkdir(parents=True)
    asked = []
    monkeypatch.setattr(containers, "mount", lambda name, wanted, keep=(): asked.extend(wanted) or [])
    values = settings.load("touchpad")
    assert containers.connect_folders("touchpad", values, []) == []
    git = {common.short(folder["path"]): folder["readonly"] for folder in asked if "/.git" in folder["path"]}
    assert git == {f"~/code/{project}/.git{end}": bool(end) for project in ("touchpad", "closed/open", "closed2") for end in ("", "/hooks")}
    assert not (own_home / "code/closed/.git/hooks").exists()
    assert git == {common.short(path): readonly for path, readonly in containers._git_mounts(values, None).items()}  # what the owner sees


def test_sources_of_mounts(monkeypatch):
    """Also if /usr is a file system of its own or a part of one, as with Btrfs."""
    def line(device, root, point, options="rw"):
        return {"device": device, "root": root, "path": point, "readonly": options == "ro"}
    here = [line("8:1", "/", "/"), line("8:2", "/@usr", "/usr"), line("8:2", "/@home", "/home"), line("8:3", "/", "/nowhere")]
    there = [line("8:1", "/opt/smi", "/x/smi", "ro"), line("8:2", "/@usr/lib/a.so.1//deleted", "/x/a.so", "ro"),
             line("8:2", "/@usr/lib/a.so.1", "/x/a.so.1", "ro"), line("9:9", "/b", "/x/b")]
    monkeypatch.setattr(containers.mounts, "mounted", lambda below, process="self": there if (below, process) == ("/x", 7) else here)
    assert containers.mounts.sources("/x", 7) == [{"path": path, "target": target, "readonly": True} for path, target in (
        ("/opt/smi", "/x/smi"), ("/usr/lib/a.so.1", "/x/a.so"), ("/usr/lib/a.so.1", "/x/a.so.1"))]


def test_mounts_of_another_process():
    assert containers.mounts.mounted("/", os.getpid()) == containers.mounts.mounted("/")
    with pytest.raises(OSError):
        containers.mounts.mounted("/", 2**22 + 1)


def test_warning_after_a_blocked_name(monkeypatch, file, capsys):
    file(FILE)
    monkeypatch.setattr(settings, "names", lambda: ["touchpad"])
    monkeypatch.setattr(containers, "sync_all", lambda: [])
    monkeypatch.setattr(containers, "sync", lambda name: [])
    monkeypatch.setattr(containers.podman, "inspect", lambda name: None)
    for words, warned in ((["blocked", "add", "example.com"], True), (["blocked", "add", "1.1.1.0/24"], False),
                          (["blocked", "remove", "example.com"], False), (["allowed", "add", "example.org"], False)):
        cli.dispatch(["touchpad", "net", *words])
        assert ("Blocks by name can be bypassed" in capsys.readouterr().out) == warned, words


def test_warning_after_signing_out(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(bundles, "LOGINS", tmp_path / "logins")
    monkeypatch.setattr(containers, "sync_all", lambda: [])
    token = tmp_path / "logins/claude/token"
    token.parent.mkdir(parents=True)
    token.write_text("x")
    cli.dispatch(["agents", "sign-out", "claude", "--yes"])
    shown = capsys.readouterr().out
    assert "Signed out of " in shown and "The token is still valid" in shown and not token.exists()


VISIT = cli.Input.visit  # the real one, because `one` replaces it


@pytest.fixture
def one(monkeypatch, file, tmp_path):
    """A krabice whose container exists only here. `one.done` collects what happens to it."""
    class One:
        running, done = True, []

        def bundle(self, text):
            place = tmp_path / "own/bundles/vpn"
            place.mkdir(parents=True, exist_ok=True)
            (place / "bundle.toml").write_text(text)

    one = One()
    one.done = []
    file(FILE + "[software]\nbundles = ['vpn']\n")
    monkeypatch.setattr(bundles, "PLACES", (tmp_path / "own", bundles.PLACES[1]))
    monkeypatch.setattr(settings, "names", lambda: ["touchpad"])
    for name, value in {
        "data_folder": lambda name: tmp_path, "lock": lambda name, wait=True: contextlib.nullcontext(True), "RUNTIME": tmp_path / "run",
        "is_open": lambda name, info: one.running, "signed_in": lambda name: True, "check_folders": lambda values: {}, "sync_all": lambda ends="": [],
        "host_ports": lambda except_for="": {}, "why_stopped": lambda name: "", "sync": lambda name: [],
        "run": lambda *command, **_: pytest.fail(f"a real command: {command}"), "_stop": lambda name, info=None: one.done.append("stop"),
    }.items():
        monkeypatch.setattr(containers, name, value)
    monkeypatch.setattr(containers.podman, "inspect", lambda name: {"State": {"Running": one.running, "Pid": 1}, "Config": {"Labels": {}}})
    monkeypatch.setattr(containers.podman, "base_image", lambda: "localhost/krabice:20261230")
    monkeypatch.setattr(tools, "fill", lambda bundle: None)
    monkeypatch.setattr(cli.Input, "visit", lambda given, name, link: one.done.append("page"))
    return one


@pytest.mark.parametrize("text", ["", "[container]\nadd_tun_device = true\n", "[container]\nunknown = true\n", None])
def test_a_running_krabice_always_opens(one, text, monkeypatch, capsys):
    """Whatever its bundles need, are, or if they are gone: what runs doesn't change."""
    monkeypatch.setattr(containers, "_sync", lambda name, values, info: tools.chosen(values) and [])
    if text is not None:
        one.bundle(text)
    cli.dispatch(["touchpad", "open"])
    assert one.done == ["page"] and ("still in use" in capsys.readouterr().out) == (text is None or "unknown" in text)


def test_only_a_plain_open_starts_the_browser(one, monkeypatch, capsys):
    """The default browser would use up a link that is meant for another one."""
    one.bundle("")
    monkeypatch.setattr(cli.Input, "visit", VISIT)
    browsed, link = [], "http://touchpad.localhost:4101/pair#token=a"
    monkeypatch.setattr(cli, "browse", lambda link: browsed.append(link) or True)
    monkeypatch.setattr(containers, "open_krabice", lambda name, sign_in=False, link_too=True: (link, []))
    cli.dispatch(["touchpad", "open", "--sign-in"])
    assert not browsed and link in capsys.readouterr().out.splitlines()
    cli.dispatch(["touchpad", "open"])
    assert browsed == [link] and "token" not in capsys.readouterr().out


def test_looser_rules_are_asked_for_when_it_has_to_start(one, monkeypatch):
    one.bundle("[container]\nadd_tun_device = true\n")
    one.running = False
    monkeypatch.setattr(containers, "start", lambda name, values: one.done.append("start"))
    for command in ("open", "start", "restart"):
        with pytest.raises(KrabiceError, match="Allow it for “touchpad”"):
            cli.dispatch(["touchpad", command])
    assert not one.done
    cli.dispatch(["touchpad", "open", "--yes"])
    assert one.done == ["start", "page"]
    one.running, one.done = True, []
    one.bundle("[container]\nunmask_proc_and_sys = true\n")
    with pytest.raises(KrabiceError, match="Allow it for “touchpad”"):
        cli.dispatch(["touchpad", "restart"])  # this one makes a new container
    assert not one.done


@pytest.mark.parametrize("text, told", [
    ("[container]\nadd_tun_device = true\n", "not confirmed yet"), ("nonsense = 1\n", "nonsense"), (None, "Unknown agent or bundle"),
    ("[folder]\nplaces = []\n", "Missing folder"), ("", ""),
])
@pytest.mark.parametrize("running", [True, False])
def test_update_checks_before_it_stops(one, text, told, running, monkeypatch):
    """What can't start again keeps running, with its old version."""
    monkeypatch.setattr(update, "lock", lambda name: contextlib.nullcontext())
    monkeypatch.setattr(containers, "start", lambda name, values, image: one.done.append("start"))
    one.running = running
    if text is not None:
        one.bundle(text)
    if not told:
        assert update.update_one("touchpad", "base") and one.done == ["stop", "start"] + ["stop"] * (not running)
        return
    with pytest.raises(KrabiceError, match=told) as error:
        update.update_one("touchpad", "base")
    assert not one.done and "Stopped. Start with" not in str(error.value)


@pytest.mark.parametrize("command", ["update", "restart"])
def test_the_nvidia_driver_is_checked_before_a_krabice_stops(one, computer, monkeypatch, command):
    """For example after an update of the driver, before the computer has restarted."""
    monkeypatch.setattr(update, "lock", lambda name: contextlib.nullcontext())
    for name, value in {"new_rules": lambda *_: set(), "busy_agents": lambda name: 0, "needs_new_container": lambda name: False,
                        "stop": lambda name: one.done.append("stop"), "open_krabice": lambda name, link: one.done.append("open") or ("", [])}.items():
        monkeypatch.setattr(containers, name, value)
    one.bundle("mount_nvidia_driver = true\n[container]\nadd_nvidia_devices = true\n")
    computer(libraries=[("libcuda.so.1", "libc6,x86-64", LIB, "libcuda.so.600.1")])
    with pytest.raises(KrabiceError, match="Restart the computer.*\\n.*krabice touchpad bundle remove vpn"):
        update.update_one("touchpad", "base") if command == "update" else cli.dispatch(["touchpad", "restart", "--yes"])
    assert not one.done


@pytest.mark.parametrize("running", [True, False])
def test_failed_update_says_that_the_krabice_is_off(one, running, monkeypatch):
    def fails(*_):
        raise KrabiceError("T3 didn't start.")
    monkeypatch.setattr(update, "lock", lambda name: contextlib.nullcontext())
    monkeypatch.setattr(containers, "start", fails)
    one.running = running
    one.bundle("")
    with pytest.raises(KrabiceError, match="T3 didn't start") as error:
        update.update_one("touchpad", "base")
    assert ("Stopped. Start with: krabice touchpad start" in str(error.value)) == running


@pytest.mark.parametrize("more", ["", "packages = ['hello']\n"])
def test_bundle_with_a_folder_and_looser_rules(one, more, file, tmp_path):
    (place := tmp_path / "texlive").mkdir()
    file(FILE)
    one.bundle(f"{more}[folder]\nplaces = ['{place}']\n[container]\nadd_tun_device = true\n")
    cli.dispatch(["touchpad", "bundle", "install", "vpn", "--yes"])
    software = settings.load("touchpad")["software"]
    assert "vpn" in software["bundles"] and common.expand(software["folders"]["vpn"]) == place


def test_podman_bundle_twice_in_the_same_container(tmp_path):
    """The whole script, with its folders here, and with programs that only write down what they are asked for."""
    text = (bundles.PLACES[1] / "bundles/podman/install.sh").read_text()
    for path in ("/etc/", "/usr/local/bin/"):
        text = text.replace(path, f"{tmp_path}{path}")
        (tmp_path / path[1:]).mkdir(parents=True, exist_ok=True)
    text = text.replace("chmod u-s /usr/bin/newuidmap /usr/bin/newgidmap", f"chmod u-s {tmp_path}/usr/bin/newuidmap {tmp_path}/usr/bin/newgidmap")
    text = text.replace("/proc/1", "/proc/self")
    text = text.replace("/usr/lib/dbus-1.0", f"{tmp_path}/usr/bin")
    for folder in ("etc/containers", "usr/bin"):
        (tmp_path / folder).mkdir(parents=True)
    for program, mode in (("theirs", 0o4755), ("newuidmap", 0o4755), ("newgidmap", 0o4755), ("dbus-daemon-launch-helper", 0o4754)):
        (tmp_path / "usr/bin" / program).touch()
        (tmp_path / "usr/bin" / program).chmod(mode)
    for _ in range(2):
        done = subprocess.run(["sh", "-c", f"setcap() {{ echo \"$@\"; }}\n{text}"], capture_output=True, text=True)
        assert done.returncode == 0 and "cap_setuid=ep /usr/bin/newuidmap" in done.stdout, done.stderr
    # what another bundle brings keeps its rights
    assert {path.name: oct(path.stat().st_mode & 0o7777) for path in (tmp_path / "usr/bin").iterdir()} == {"theirs": "0o4755", "newuidmap": "0o755", "newgidmap": "0o755",
                                                                                                             "dbus-daemon-launch-helper": "0o754"}


def test_bundles_add_to_the_instructions_for_agents(one):
    base = (containers.podman.IMAGE_FOLDER / "about.md").read_text()
    one.bundle("")
    assert tools.about(settings.load("touchpad")) == base
    one.bundle('about = """\n- Use `vpn`.\n  - Twice.\n"""\n')
    assert tools.about(settings.load("touchpad")) == base + "- Use `vpn`.\n  - Twice.\n"
    one.bundle("about = ['no list']\n")
    with pytest.raises(KrabiceError, match="about"):
        tools.about(settings.load("touchpad"))


def test_disk_space_also_of_private_files(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(containers, "data_folder", lambda name: tmp_path)
    monkeypatch.setattr(containers, "run", lambda *command, why: asked.append(command) or subprocess.CompletedProcess(command, 1, "5\t/a\n12\ttotal\n"))
    assert containers._disk("touchpad") == 12 * 1024
    assert asked[0][:6] == ("unshare", "--user", "--map-auto", "--map-root-user", "--mount", "du")


def test_only_a_krabice_that_goes_on_is_told_to_restart(one, monkeypatch):
    seen = []
    one.bundle("")
    monkeypatch.setattr(containers, "sync_all", lambda ends="": seen.append(ends) or [])
    monkeypatch.setattr(containers, "busy_agents", lambda name: 0)
    monkeypatch.setattr(containers, "needs_new_container", lambda name: False)
    monkeypatch.setattr(containers, "stop", lambda name: True)
    monkeypatch.setattr(containers, "open_krabice", lambda name, sign_in=False, link=True: ("", []))
    for command in ("restart", "stop", "open", "start"):
        cli.dispatch(["touchpad", command, *["--yes"] * (command == "restart")])
    assert seen == ["touchpad", "touchpad", "", ""]


def test_question_about_looser_rules_names_what_needs_them(one, tmp_path):
    rules = "[container]\nadd_tun_device = true\n"
    one.bundle(rules)
    (tmp_path / "own/agents/robot").mkdir(parents=True)
    (tmp_path / "own/agents/robot/agent.toml").write_text(f"name = 'Robot'\nlogin = {{ command = ['x'], variable = 'X', pattern = 'x' }}\n{rules}")
    vpn, robot, given = bundles.load("vpn"), bundles.load("robot"), cli.Input([])
    for chosen, told in (([vpn], "^The bundle vpn loosens the"), ([robot], "^The agent Robot loosens the"), ([robot, vpn], "^The agent Robot and the bundle vpn loosen the")):
        with pytest.raises(KrabiceError, match=told):
            cli.allow_rules(chosen, given, "Use it?")


def test_question_after_an_update_that_loosens_more(one, monkeypatch):
    one.running = False
    one.bundle("[container]\nadd_tun_device = true\n")
    monkeypatch.setattr(containers, "start", lambda name, values: None)
    cli.dispatch(["touchpad", "open", "--yes"])
    one.bundle("[container]\nadd_tun_device = true\nallow_systemd = true\n")
    with pytest.raises(KrabiceError, match="^The bundle vpn also needs allow_systemd. Allow it\\?"):
        cli.dispatch(["touchpad", "restart"])
    one.bundle("[container]\nadd_tun_device = true\nadd_nvidia_devices = true\n")  # another danger
    with pytest.raises(KrabiceError, match="vulnerabilities in NVIDIA's driver"):
        cli.dispatch(["touchpad", "restart"])


@pytest.mark.parametrize("printed, told", [
    ("STEP 12\nT3 Code 2.0.0 didn't start properly. It ended by itself.\nport 1 is in use\nT3 Code 2.0.0 couldn't be installed.\nError: building at STEP\n",
     "Couldn't build the base:\n  T3 Code 2.0.0 didn't start properly. It ended by itself.\n  port 1 is in use\n  Details: "),
    ("STEP 1\nError: no route\n", "Couldn't build the base:\n  Error: no route\n  Check the internet connection. Details: "),
])
def test_why_the_base_could_not_be_built(printed, told, tmp_path, monkeypatch):
    for name, value in {"DATA": tmp_path, "_bases": lambda label: [], "_known_t3": lambda bases: [], "watch": lambda *_, **__: (1, printed)}.items():
        monkeypatch.setattr(containers.podman, name, value)
    monkeypatch.setattr(containers.podman.shutil, "disk_usage", lambda place: type("Disk", (), {"free": 9**12}))
    with pytest.raises(KrabiceError) as error:
        containers.podman._build_base()
    assert str(error.value).startswith(told)


def test_why_t3_did_not_start(tmp_path, monkeypatch):
    log, found = tmp_path / "t3-errors.log", 0
    monkeypatch.setattr(containers, "data_folder", lambda name: tmp_path)
    monkeypatch.setattr(containers, "run", lambda *_, **__: subprocess.CompletedProcess([], found))
    assert containers._last_errors("touchpad") == ""  # nothing there
    log.write_bytes(b"first\n\n/pair#token=secret\n\x1b[31mport\x07 is taken\xff\n")
    text = containers._last_errors("touchpad")
    assert text.startswith(" Its last messages:\n    first\n    port is taken�\n  All of them: ") and "secret" not in text
    log.write_bytes(b"old\n" * 10**6 + b"new\n")
    assert containers._last_errors("touchpad").startswith(" Its last messages:\n    old\n    old\n    old\n    new\n")
    found = 1
    assert containers._last_errors("touchpad") == ""


@pytest.mark.parametrize("make", [os.mkfifo, os.mkdir, lambda path: os.symlink("/etc/passwd", path)], ids=["pipe", "folder", "link"])
def test_an_agent_cannot_stop_krabice_with_the_log_of_t3(tmp_path, monkeypatch, make):
    """Reading a named pipe would never end."""
    monkeypatch.setattr(containers, "data_folder", lambda name: tmp_path)
    monkeypatch.setattr(containers, "run", lambda *_, **__: subprocess.CompletedProcess([], 0))
    make(tmp_path / "t3-errors.log")
    assert containers._last_errors("touchpad") == ""


def test_a_new_krabice_asks_only_about_rules_without_agreement(monkeypatch):
    made = []
    monkeypatch.setattr(containers, "create", lambda *words: made.append(words[7]))
    monkeypatch.setattr(containers, "agree_to_rules", lambda name, rules: made.append(rules))
    monkeypatch.setattr(containers, "newly_closed", lambda name: [])
    answers = {**cli.proposal("fresh", "none"), "agents": [], "bundles": ["podman"]}
    with pytest.raises(KrabiceError, match="The bundle Podman loosens"):  # it was ticked from the start
        cli.create(answers, cli.Input([]))
    assert not made
    cli.create({**answers, "agreed": {"podman"}}, cli.Input([]))
    assert made == [["podman"], bundles.load("podman").rules]


def test_restart_checks_before_it_stops(one, monkeypatch):
    """A project folder was moved: better the running krabice than none."""
    problems = {"/gone": "/gone doesn't exist."}
    one.bundle("")
    for name, value in {"busy_agents": lambda name: 0, "needs_new_container": lambda name: False, "stop": lambda name: one.done.append("stop"),
                        "check_folders": lambda values: problems, "open_krabice": lambda name, link: one.done.append("open") or ("", [])}.items():
        monkeypatch.setattr(containers, name, value)
    with pytest.raises(KrabiceError, match="/gone doesn't exist"):
        cli.dispatch(["touchpad", "restart", "--yes"])
    assert not one.done
    problems = {}

    def fails(*_, **__):
        raise KrabiceError("Couldn't build the base")

    with monkeypatch.context() as patch:  # the first restart after an update of krabice, without the internet
        patch.setattr(containers.podman, "base_image", fails)
        with pytest.raises(KrabiceError, match="Couldn't build the base"):
            cli.dispatch(["touchpad", "restart", "--yes"])
        assert not one.done
    cli.dispatch(["touchpad", "restart", "--yes"])
    assert one.done == ["stop", "open"]
    monkeypatch.setattr(containers, "open_krabice", fails)
    with pytest.raises(KrabiceError, match="is stopped. Start with: krabice touchpad start"):
        cli.dispatch(["touchpad", "restart", "--yes"])


def test_nothing_is_said_twice(capsys):
    given = cli.Input([])
    given.about = "touchpad"
    given.warn(["“touchpad”: The bundle is gone", "“exams”: The folder is gone"])
    given.warn(["The bundle is gone", "The folder is gone", "Another one", "Another one"])
    told = capsys.readouterr().out
    assert told.count("bundle is gone") == 1 and told.count("folder is gone") == 2 and told.count("Another one") == 1  # “exams” is another krabice


def test_broken_settings_are_told_once(one, file, tmp_path, monkeypatch, capsys):
    """By the look at all krabice, and not again by the command."""
    one.bundle("")
    good = file(FILE).read_text()
    (tmp_path / "last-good.toml").write_text(good)
    monkeypatch.setattr(settings, "_last_good", lambda name: tmp_path / "last-good.toml")
    monkeypatch.setattr(containers, "sync_all", real_sync_all)
    monkeypatch.setattr(containers, "run", lambda *_, **__: subprocess.CompletedProcess([], 0, ""))
    monkeypatch.setattr(containers, "_repair", lambda rows: {"touchpad": "1"})
    monkeypatch.setattr(containers, "_zone_changed", lambda name: [])
    monkeypatch.setattr(containers, "_sync", lambda *_: [])
    file(good.replace("internet = true", 'internet = "yes"'))
    cli.dispatch(["touchpad", "open"])
    told = capsys.readouterr().out
    assert told.count("true or false") == 1 and told.count("Last working settings still in use") == 1 and one.done == ["page"]


def test_notes_that_a_restart_takes_care_of(monkeypatch, tmp_path):
    """They aren't told before a restart. If it doesn't happen, the next command tells those that are still true, once."""
    path = {"touchpad": "old", "exams": "old"}

    def sync(name):
        note = containers.running_note(name)
        less = note.get("folders") == {"/a": False} and path[name] == "new"
        containers._remember_running(name, applied=path[name], folders={} if path[name] == "new" else {"/a": False})
        return [containers.AfterRestart("Programs keep /a")] * less + ["The folder is gone"] * (name == "exams")

    for name, value in {"run": lambda *_, **__: subprocess.CompletedProcess([], 0, ""), "_repair": lambda rows: {"touchpad": "1", "exams": "2"},
                        "_zone_changed": lambda name: [], "RUNTIME": tmp_path, "_applied": lambda values, process: values, "sync": sync}.items():
        monkeypatch.setattr(containers, name, value)
    monkeypatch.setattr(settings, "names", lambda: ["touchpad", "exams"])
    monkeypatch.setattr(settings, "load", path.get)
    containers.sync_all()
    path.update(touchpad="new", exams="new")
    assert containers.sync_all(ends="touchpad") == ["“exams”: Programs keep /a", "“exams”: The folder is gone"]
    assert containers.sync_all(ends="touchpad") == []  # asked again, and declined again
    assert containers.sync_all() == ["“touchpad”: Programs keep /a"]
    assert containers.sync_all() == []
    path["touchpad"] = "old"
    containers.sync_all()
    path["touchpad"] = "new"
    assert containers.sync_all(ends="touchpad") == []
    path["touchpad"] = "old"  # declined, and the edit is undone
    assert containers.sync_all() == []
