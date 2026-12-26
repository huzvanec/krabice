"""The real agent programs. Signing in needs the owner, so it is not part of the automated tests."""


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
