"""Debian packages, bundles, logins and shared folders."""

import os
import pty
import re
import select
import subprocess
import sys

import pytest
from conftest import SOURCE, run, snapshot, tamper, wait_until

TOKEN = "fake-login-" + "x" * 70


def bundle(world, name, text, agent=False, **files):
    folder = world.root / "config/krabice" / ("agents" if agent else "bundles") / name
    folder.mkdir(parents=True)
    (folder / ("agent.toml" if agent else "bundle.toml")).write_text(text)
    for file, content in files.items():
        (folder / file.replace("_", ".")).write_text(content)


@pytest.fixture(scope="module")
def name(world):
    bundle(world, "agent", '''
        name = "Fake agent"
        script = "install.sh"
        shared = "read"
        path = ["{shared}/bin"]
        sites = ["example.com"]
        env = { AGENT_HOME = "{shared}/x", QUIET = "it's \\"quiet\\"" }
        home = { ".agent/skills" = "skills", ".agent/ABOUT.md" = "about", ".agent/config" = "config" }
        login = { command = ["fakeagent", "login"], variable = "FAKE_TOKEN", pattern = "fake-login-x{70}" }
        ''', agent=True, config="from the bundle", install_sh='''
        set -e
        ls -A ~ /home/*/* 2>/dev/null | grep -c marker && exit 1
        curl -s -m 3 http://169.254.1.2:22 && exit 1
        mkdir -p "$SHARED/bin"
        printf '#!/bin/sh\\nprintf "Your token:\\\\r\\\\n\\\\033[1m%%s\\\\033[0m\\\\r\\\\n" ''' + TOKEN + '''\\n' > "$SHARED/bin/fakeagent"
        chmod +x "$SHARED/bin/fakeagent"
        ''')
    bundle(world, "inside", '''
        packages = ["hello"]
        script = "in.sh"
        env = { INSIDE = "yes" }
        about = "- Use the inside."
        ''', in_sh=f'''
        id -u; echo "INSIDE=$INSIDE" > /etc/inside
        ls {world.work}/alpha/file && touch /etc/saw-project
        ls {world.root}/data/krabice/logins/* && touch /etc/saw-logins
        mount -t tmpfs none /mnt && touch /etc/could-mount
        true''')
    skills = world.root / "config/krabice/skills/greet"
    skills.mkdir(parents=True)
    (skills / "SKILL.md").write_text("a skill")
    return world.new("tools", world.folder("alpha", file="alpha"))


def test_package(world, name):
    assert world.agent(name, "sl --version; figlet x").returncode != 0
    refused = world.krabice(name, "apt", "install", "figlet", ok=False)  # nobody there to agree
    assert re.search(r"Install figlet \([\d.]+ (kB|MB)\)", refused.text)
    world.krabice(name, "apt", "install", "figlet", "--yes")
    assert world.agent(name, "figlet x").returncode == 0
    assert "figlet" in world.settings(name).read_text()
    assert "Unable to locate" in world.krabice(name, "apt", "install", "no-such-package-x", "--yes", ok=False).text
    world.krabice(name, "apt", "install", "figlet;id", "--yes", ok=False)
    text = world.krabice(name, "apt", "install", "sl", "no-such-package-x", "no-such-package-y", "--yes", ok=False).text
    assert "no-such-package-x" in text and "no-such-package-y" in text
    assert "no-such" not in world.settings(name).read_text() and '"sl"' not in world.settings(name).read_text()


def test_several_packages(world, name):
    text = world.krabice(name, "apt", "install", "figlet", "sl", "cowsay", "--yes").text
    assert f"Already installed in “{name}”: figlet" in text and f"Installed sl and cowsay in “{name}”" in text
    assert world.agent(name, "test -x /usr/games/sl -a -x /usr/games/cowsay").returncode == 0
    world.krabice(name, "apt", "remove", "sl", "no-such-package-x", ok=False)
    assert "sl" in world.krabice(name, "apt").text
    world.krabice(name, "apt", "remove", "sl", "cowsay")
    assert '"figlet"]' in world.settings(name).read_text()


def test_package_survives_a_new_container(world, name):
    world.krabice(name, "stop")
    run("podman", "rm", f"krabice-{name}")
    world.krabice(name, "open")
    assert world.agent(name, "figlet x").returncode == 0


def test_impossible_package_in_the_file(world, name):
    path = world.settings(name)
    good = path.read_text()
    path.write_text(good.replace('apt = ["figlet"]', 'apt = ["figlet", "no-such-package-x"]'))
    assert "no-such-package-x" in path.read_text()
    world.krabice(name, "stop")
    assert "Unable to locate" in world.krabice(name, "open").text
    assert world.agent(name, "figlet x").returncode == 0
    path.write_text(good)


def test_debian_is_open_only_while_installing(world, name):
    world.krabice(name, "net", "internet", "off")
    probe = "curl -s -m 5 -o /dev/null http://deb.debian.org/"
    assert world.agent(name, probe).returncode != 0
    refused = world.krabice(name, "apt", "install", "hello", ok=False)  # nobody there to agree
    assert "Allow deb.debian.org and security.debian.org" in refused.text and "nft" not in refused.stderr
    world.krabice(name, "bundle", "install", "inside", "--yes")
    assert world.agent(name, "hello").returncode == 0
    assert world.agent(name, probe).returncode != 0
    world.krabice(name, "net", "internet", "on")


def test_network_stays_as_it_is_when_debian_is_open_anyway(world, name):
    text = world.krabice(name, "apt", "install", "hello", "--yes").stderr
    assert "nft" not in text and "package servers" not in text
    text = world.krabice(name, "apt", "remove", "hello").stderr
    assert "nft" not in text


def test_killed_installation_does_not_leave_debian_open(world, name):
    bundle(world, "waits", 'script = "in.sh"', in_sh="touch /etc/waits; sleep 60")
    world.krabice(name, "net", "internet", "off")
    process = subprocess.Popen([sys.executable, "-B", SOURCE / "bin/krabice", name, "bundle", "install", "waits", "--yes"],
                               env=world.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    probe = "curl -s -m 5 -o /dev/null http://deb.debian.org/"
    try:
        assert wait_until(lambda: world.agent(name, "ls /etc/waits").returncode == 0, 60)
        # More than once: after a lost DNS answer the system asks again only after 5 seconds, when curl gives up.
        assert wait_until(lambda: world.agent(name, probe).returncode == 0, 20)
        assert process.poll() is None  # it is killed in the middle, not after it closed Debian's servers itself
    finally:
        process.kill()
        process.wait()
    assert "Limit the network" in world.krabice("list").stderr
    assert world.agent(name, probe).returncode != 0
    world.krabice(name, "net", "internet", "on")


def test_script_in_a_new_container_sees_nothing(world, name):
    result = world.agent(name, "cat /etc/inside; ls /etc/could-mount /etc/saw-logins")
    assert result.stdout == "INSIDE=yes\n"
    world.krabice(name, "stop")
    run("podman", "rm", f"krabice-{name}")
    world.krabice(name, "open")
    assert world.agent(name, "cat /etc/inside; ls /etc/saw-project /etc/saw-logins").stdout == "INSIDE=yes\n"
    assert world.agent(name, "tail -1 /etc/krabice/about.md; echo x >> /etc/krabice/about.md").stdout == "- Use the inside.\n"


def test_script_cannot_change_other_bundles(world, name):
    """Both kinds of scripts: one that fills its own shared folder, and one that runs in the krabice."""
    bundle(world, "victim", 'script = "s.sh"\nshared = "read"', s_sh='echo good > "$SHARED/program"')
    world.krabice(name, "bundle", "install", "victim", "--yes")
    shared, skills = world.root / "data/krabice/shared", world.root / "config/krabice/skills"
    before = snapshot(shared / "victim"), snapshot(skills)
    assert world.agent(name, "cat /opt/krabice/victim/program").stdout == "good\n"
    script = tamper("/opt/krabice/victim") + tamper("/opt/krabice/skills") + tamper(shared / "victim")
    bundle(world, "filler", 'script = "s.sh"\nshared = "read"', s_sh=script + 'echo mine > "$SHARED/program"')
    bundle(world, "runner", 'script = "s.sh"', s_sh=script + "echo ran > /etc/runner")
    for key in ("filler", "runner"):
        world.krabice(name, "bundle", "install", key, "--yes")
    assert (shared / "filler/program").read_text() == "mine\n" and world.agent(name, "cat /etc/runner").stdout == "ran\n"
    assert (snapshot(shared / "victim"), snapshot(skills)) == before
    world.krabice(name, "stop")
    run("podman", "rm", f"krabice-{name}")
    world.krabice(name, "open")  # once more, in a new container
    assert world.agent(name, "cat /etc/runner /opt/krabice/victim/program").stdout == "ran\ngood\n"
    assert (snapshot(shared / "victim"), snapshot(skills)) == before
    for key in ("filler", "runner", "victim"):
        world.krabice(name, "bundle", "remove", key)


def test_agent_bundle_and_login(world, name):
    result = world.krabice(name, "agent", "add", "agent")
    assert "restart" in result.text
    # Sign in, in a real terminal
    outer, inner = pty.openpty()
    child = subprocess.Popen([sys.executable, "-B", SOURCE / "bin/krabice", "agents", "sign-in", "agent"], stdin=inner, stdout=inner, stderr=inner,
                             env=world.env, start_new_session=True)
    os.close(inner)
    seen = ""
    while select.select([outer], [], [], 60)[0]:
        try:
            seen += os.read(outer, 4096).decode(errors="replace")
        except OSError:
            break
    try:
        code = child.wait(30)
    except subprocess.TimeoutExpired:
        child.kill()
        code = "still running"
    assert code == 0, f"{code}: " + seen.replace(TOKEN, "…")
    secret = world.root / "data/krabice/logins/agent/token"
    assert secret.read_text() == TOKEN and secret.stat().st_mode & 0o77 == 0
    world.krabice(name, "stop")
    result = world.krabice(name, "open")
    assert "Not signed in" not in result.text
    info = run("podman", "container", "inspect", f"krabice-{name}").stdout
    assert TOKEN not in result.text + info
    assert TOKEN not in world.settings(name).read_text()
    result = world.agent(name, """
        . /run/krabice/env; echo "$FAKE_TOKEN"; echo "$QUIET"; fakeagent >/dev/null && echo runs
        echo x > $(dirname $AGENT_HOME)/bin/fakeagent; cat ~/.agent/skills/greet/SKILL.md; echo; cat ~/.agent/config; echo
        echo x > ~/.agent/skills/greet/SKILL.md; grep -c krabice ~/.agent/ABOUT.md
        echo $AGENT_HOME; touch /opt/krabice/x""")
    lines = result.stdout.splitlines()
    assert lines[:3] == [TOKEN, "it's \"quiet\"", "runs"], len(lines)
    assert lines[3:5] == ["a skill", "from the bundle"] and lines[-1] == "/opt/krabice/agent/x", lines[3:]
    assert result.stderr.count("Read-only") == 3
    # a login terminal has the same programs
    assert world.agent(name, "bash -lc 'command -v fakeagent'").returncode == 0


def test_login_only_for_krabice_with_the_bundle(world, name):
    other = world.new("other", world.folder("beta"), opened=False)
    text = world.settings(other).read_text()
    world.settings(other).write_text(re.sub(r"bundles = .*", "bundles = []", text))
    world.krabice(other, "open")
    result = world.agent(other, f"cat /run/krabice/env; ls {world.root}/data/krabice/logins; ls {world.root}/data/krabice/shared /opt/krabice")
    assert "fake" not in result.stdout and "cache" in result.stdout.split() and result.stdout.split()[-1] == "skills"
    world.krabice(other, "delete", "--yes")


def test_removed_tools_are_gone(world, name):
    world.krabice(name, "apt", "remove", "figlet")
    world.krabice(name, "bundle", "remove", "inside")
    assert world.agent(name, "figlet x").returncode == 0
    world.krabice(name, "stop")
    world.krabice(name, "open")
    assert world.agent(name, "figlet x; hello; cat /etc/inside; grep -F 'the inside.' /etc/krabice/about.md").stdout == ""


def test_failing_bundle_keeps_the_old_container(world, name):
    before = run("podman", "container", "inspect", "-f", "{{.Id}}", f"krabice-{name}").stdout
    bundle(world, "broken", 'script = "b.sh"', b_sh="echo it is broken; exit 3")
    assert "it is broken" in world.krabice(name, "bundle", "install", "broken", "--yes", ok=False).text
    assert "broken" not in world.settings(name).read_text()
    assert run("podman", "container", "inspect", "-f", "{{.Id}}", f"krabice-{name}").stdout == before
    assert world.agent(name, "true").returncode == 0


def test_krabice_called_shared(world):
    """The name of something that krabice locks itself. World.krabice has a time limit, so a wrong lock fails here and doesn't hang."""
    bundle(world, "first", 'script = "in.sh"\nshared = "read"', in_sh="echo it works > $SHARED/file")
    world.names.append("shared")
    world.krabice("new", "shared", world.folder("shared"))
    path = world.settings("shared")
    text = path.read_text()
    assert "bundles = []" in text
    path.write_text(text.replace("bundles = []", 'bundles = ["first"]'))
    world.krabice("shared", "open")
    assert world.agent("shared", "cat /opt/krabice/first/file").stdout == "it works\n"
    world.krabice("shared", "delete", "--yes")
