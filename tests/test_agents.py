"""The real agent programs and Java. Signing in needs the owner, so it is not part of the automated tests."""

import subprocess
import sys
import time

from conftest import SOURCE, run, wait_until


def test_real_agents(world):
    """The real programs install, start and can't be changed. Signing in needs the owner."""
    name = world.new("agents", world.folder("alpha"))
    world.box(name, "install", "template", "claude", "--yes")
    world.box(name, "install", "template", "codex", "--yes")
    world.box(name, "stop")
    assert "Claude Code isn't signed in" in world.box(name, "open").text
    result = world.agent(name, """
        . /run/box/env; claude --version; codex --version; echo $DISABLE_TELEMETRY; cat ~/.codex/config.toml | grep -c false
        readlink ~/.claude/skills ~/.claude/CLAUDE.md; rm -rf "$(dirname "$(readlink -f "$(command -v claude)")")" 2>/dev/null; claude --version""")
    assert result.stdout.count("(Claude Code)") == 2 and "codex-cli" in result.stdout, result.stdout + result.stderr
    assert "/etc/box/about.md" in result.stdout


def test_two_boxes_prepare_the_same_shared_folder(world):
    names = [world.new(name, world.folder(name), opened=False) for name in ("java1", "java2")]
    commands = [[sys.executable, "-B", SOURCE / "bin/box", name, "install", "template", "android", "--yes"] for name in names]
    running = [subprocess.Popen(command, env=world.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
               for command in commands]
    for process in running:
        output = process.communicate(timeout=150)[0]
        assert process.returncode == 0, output[-1500:]
    world.box(names[0], "open")
    result = world.agent(names[0], ". /run/box/env; java -version 2>&1; ls $ANDROID_HOME/licenses; touch $ANDROID_HOME/x")
    assert 'openjdk version "21' in result.stdout and "android-sdk-license" in result.stdout and not result.stderr


def test_closed_terminal_leaves_nothing_behind(world):
    folder = world.root / "config/box/templates/slow"
    folder.mkdir(parents=True)
    (folder / "template.toml").write_text('script = "s.sh"\nshared = "read"\n')
    (folder / "s.sh").write_text("echo started; sleep 300")
    name = world.new("slow", world.folder("slow"), opened=False)
    text = world.settings(name).read_text()
    world.settings(name).write_text(text.replace("templates = []", 'templates = ["slow"]'))
    process = subprocess.Popen([sys.executable, "-B", SOURCE / "bin/box", name, "open"], env=world.env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def workshop():
        return run("podman", "container", "exists", f"box-workshop.{process.pid}").returncode == 0

    assert wait_until(workshop, 30)
    time.sleep(2)
    process.send_signal(1)
    assert process.wait(30) == 130
    assert not workshop() and not world.running(name)
    assert not (world.root / "data/box/shared/slow").exists()
