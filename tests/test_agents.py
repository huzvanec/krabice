"""The real Claude Code and Java. Signing in needs the owner, so it is not part of the automated tests."""

import json
import subprocess
import sys
import time

import pytest
from conftest import SOURCE, run, snapshot, tamper, wait_until


def test_real_agents(world):
    """The real programs install, start and can't be changed. Signing in needs the owner."""
    defaults = world.root / "config/krabice/config.toml"
    before = defaults.read_text()
    defaults.unlink()  # what a new user gets
    name = world.new("agents", world.folder("alpha"), opened=False)
    defaults.write_text(before)
    world.krabice(name, "bundle", "install", "web")  # before the start, because a running one finds the programs only after a restart
    world.krabice(name, "open")
    assert "Not signed in to Claude Code" in world.krabice(name, "agent", "remove", "claude").text + world.krabice(name, "agent", "add", "claude").text
    assert world.agent(name, ". /run/krabice/env; node --version && npm --version && pnpm --version && uv --version && npx --version").returncode == 0
    assert world.agent(name, ". /run/krabice/env; npm install -g cowsay").returncode != 0
    result = world.agent(name, """
        . /run/krabice/env; claude --version; echo $DISABLE_TELEMETRY
        readlink ~/.claude/skills ~/.claude/CLAUDE.md; rm -rf "$(dirname "$(readlink -f "$(command -v claude)")")" 2>/dev/null; claude --version""")
    assert result.stdout.count("(Claude Code)") == 2 and "/opt/krabice/skills" in result.stdout, result.stdout + result.stderr
    assert "/etc/krabice/about.md" in result.stdout
    # artifacts are off. "/cost" makes Claude Code list its tools without asking a model. It has them only if T3 starts it
    def claude_tools(without=""):
        result = world.agent(name, f". /run/krabice/env; env {without} CLAUDE_CODE_ENTRYPOINT=t3-code claude -p /cost --output-format stream-json --verbose")
        events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
        found = [event["tools"] for event in events if event.get("subtype") == "init"]
        assert found, result.stdout + result.stderr
        return found[0]
    assert "Artifact" in claude_tools("-u CLAUDE_CODE_DISABLE_ARTIFACT")  # else the next line proves nothing
    assert "Artifact" not in claude_tools()
    # nothing that an agent or the root shell tries changes the program that all krabice share
    shared = world.root / "data/krabice/shared/claude"
    before = snapshot(shared)
    assert str(shared / "bin/claude") in before
    assert world.agent(name, tamper("/opt/krabice/claude")).stdout == "tried\n"
    world.admin(name, tamper("/opt/krabice/claude"))
    assert snapshot(shared) == before
    assert "(Claude Code)" in world.agent(name, ". /run/krabice/env; claude --version").stdout


def test_without_node_and_uv(world):
    """T3, Claude Code and krabice's own programs work without the two bundles that most projects use."""
    name = world.new("bare", world.folder("bare"))
    world.krabice(name, "agent", "add", "claude")
    world.krabice(name, "stop")
    world.krabice(name, "open")
    result = world.agent(name, ". /run/krabice/env; t3 --version; claude --version; python3 -m venv /tmp/v && echo venv; command -v node npm uv")
    assert "(Claude Code)" in result.stdout and result.stdout.endswith("venv\n"), result.stdout + result.stderr


def test_two_krabice_prepare_the_same_shared_folder(world):
    names = [world.new(name, world.folder(name), opened=False) for name in ("java1", "java2")]
    commands = [[sys.executable, "-B", SOURCE / "bin/krabice", name, "bundle", "install", "android", "--yes"] for name in names]
    running = [subprocess.Popen(command, env=world.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
               for command in commands]
    for process in running:
        output = process.communicate(timeout=150)[0]
        assert process.returncode == 0, output[-1500:]
    world.krabice(names[0], "open")
    result = world.agent(names[0], ". /run/krabice/env; java -version 2>&1; ls $ANDROID_HOME/licenses; touch $ANDROID_HOME/x")
    assert "Temurin-21." in result.stdout and "android-sdk-license" in result.stdout and not result.stderr


@pytest.mark.parametrize("signal", [1, 9])
def test_ended_command_leaves_nothing_behind(world, signal):
    """A closed terminal lets krabice tidy up. After a hard kill, the next command does it."""
    folder = world.root / "config/krabice/bundles" / f"slow{signal}"
    folder.mkdir(parents=True)
    (folder / "bundle.toml").write_text('script = "s.sh"\nshared = "read"\n')
    (folder / "s.sh").write_text("echo started; sleep 300")
    name = world.new(f"slow{signal}", world.folder(f"slow{signal}"), opened=False)
    text = world.settings(name).read_text()
    world.settings(name).write_text(text.replace("bundles = []", f'bundles = ["slow{signal}"]'))
    process = subprocess.Popen([sys.executable, "-B", SOURCE / "bin/krabice", name, "open"], env=world.env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def workshop():
        return run("podman", "container", "exists", f"krabice-workshop.{process.pid}").returncode == 0

    assert wait_until(workshop, 30)
    time.sleep(2)
    world.krabice("list")
    assert workshop()  # the command still runs, so this is not a left-over
    process.send_signal(signal)
    if not wait_until(lambda: process.poll() is not None, 30):  # seen once, and never again in 1600 tries
        pytest.fail("It still runs:\n" + run("ps", "-eo", "pid,ppid,etimes,stat,wchan:22,args").stdout)
    assert process.returncode == (130 if signal == 1 else -9)
    if signal == 9:
        world.krabice("list")  # or a command of a test that runs at the same time has done it already
    assert wait_until(lambda: not workshop()) and not world.running(name)
    assert not (world.root / "data/krabice/shared" / f"slow{signal}").exists()
