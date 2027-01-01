"""Opening, stopping, settings files, and what the agent can find or change in its own krabice."""

import json
import re
import socket

import pytest
from conftest import run, wait_until

from krabice import common, containers


@pytest.fixture(scope="module")
def name(world):
    project = world.folder("alpha", file="alpha")
    run("git", "init", "-q", "-b", "main", project)
    return world.new("life", project, opened=False)


def t3(world, name):
    port = re.search(r"port = (\d+)", world.settings(name).read_text())[1]
    return run("curl", "-s", "-m", "3", "-o", "/dev/null", "-w", "%{http_code}", f"http://127.0.0.1:{port}/").stdout


def test_first_open_and_the_next(world, name):
    first = world.krabice(name, "open")
    assert "/pair#token=" in first.stdout and f"http://{name}.localhost:" in first.stdout
    assert t3(world, name) == "200"
    assert "/pair#token=" in world.krabice(name, "open").stdout  # nobody used the first link
    assert world.agent(name, "t3 auth session issue >/dev/null").returncode == 0  # like a browser that signs in
    assert "token" not in world.krabice(name, "open").text
    assert "/pair#token=" in world.krabice(name, "open", "--sign-in").stdout
    projects = world.agent(name, "t3 thread list --project " + str(world.work / "alpha"))
    assert projects.returncode == 0, projects.stderr
    world.agent(name, "echo keep > ~/kept")
    world.krabice(name, "stop")
    assert t3(world, name) == "000"
    assert "wasn't running" in world.krabice(name, "stop").text
    world.krabice(name, "open")
    assert t3(world, name) == "200" and world.agent(name, "cat ~/kept").stdout == "keep\n"


def test_commands_are_shown(world, name):
    text = world.krabice(name, "stop").stderr
    assert f"# Stop “{name}”\n$ podman stop --time 10 krabice-" + name in text
    assert text.count("podman container inspect") == 2  # before asking about busy agents, and once more when nobody else can change it
    result = world.krabice(name, "open")
    assert "$ podman start krabice-" + name in result.stderr and "$ podman unshare" in result.stderr
    assert "mount" in result.stderr and "\033" not in result.stderr
    assert "$ podman" not in result.stdout
    assert (common.RUNTIME / f"{name}.json").exists()


def test_plain_podman_start(world, name):
    world.krabice(name, "stop")
    run("podman", "start", f"krabice-{name}")
    assert world.running(name)
    attack = "touch /run/krabice/start; mkdir -p /run/krabice; echo x > /run/krabice/env; ls -A /run/krabice | wc -l"
    assert world.agent(name, attack).stdout.strip() == "0"
    assert not wait_until(lambda: t3(world, name) == "200", 4)
    world.krabice(name, "open")  # notices that the protections are missing
    assert t3(world, name) == "200"
    assert world.agent(name, "curl -s -m 4 http://169.254.1.2:22").returncode != 0


def test_removed_container(world, name):
    run("podman", "rm", "-f", "-t", "5", f"krabice-{name}")
    world.krabice(name, "open")
    assert world.agent(name, "cat ~/kept").stdout == "keep\n"


def test_rights(world, name):
    result = world.agent(name, """
        id -u; grep -E 'Cap(Eff|Prm|Bnd|Inh|Amb)|NoNewPrivs' /proc/self/status
        su -c id root </dev/null; sudo id; apt-get install -y hello
        for path in /usr/local/bin/t3 /opt/t3/t3 /etc/t3code/policy.json /usr/local/bin/krabice-init /etc/passwd; do
          echo x >> $path && echo CHANGED $path; done 2>/dev/null
        npm install -g cowsay >/dev/null 2>&1 && echo CHANGED npm
        true""")
    assert result.stdout.count("0000000000000000") == 5 and "NoNewPrivs:\t1" in result.stdout, result.stdout
    assert "CHANGED" not in result.stdout and "uid=0" not in result.stdout


def test_no_program_of_the_base_runs_as_root(world, name):
    """It couldn't here anyway, but a bundle may loosen that."""
    assert world.agent(name, "test -x /usr/bin/su && find /usr -xdev -type f -perm /6000").stdout == ""


def test_admin_shell(world, name):
    result = world.admin(name, "id -u; apt-get update -qq && apt-get install -y -qq hello >/dev/null 2>&1; hello; "
                               "mount -t tmpfs x /mnt && echo MOUNTED; grep CapEff /proc/self/status")
    assert f"Opening a root shell in “{name}”" in result.stdout
    assert "Changes made here may be lost" in result.stdout.splitlines()[1]
    assert result.stdout.splitlines()[2] == "0" and "Hello, world!" in result.stdout
    assert "MOUNTED" not in result.stdout


def test_nothing_of_the_owner(world, name):
    secret = {"SSH_AUTH_SOCK": "/tmp/owner-agent", "OWNER_SECRET": "owner-secret-value", "http_proxy": "http://owner:pw@localhost:1",
              "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1/bus"}
    world.krabice(name, "stop")
    run("podman", "rm", f"krabice-{name}")
    world.krabice(name, "open", env=secret)
    result = world.agent(name, """
        cat /proc/[0-9]*/environ 2>/dev/null | tr '\\0' '\\n'; env
        find / -xdev -type s 2>/dev/null; ls /run/user /run/podman /tmp/.X11-unix 2>/dev/null""")
    for word in ("owner", "SSH_AUTH", "DBUS", "podman.sock", "DISPLAY"):
        assert word not in result.stdout, word
    info = run("podman", "container", "inspect", f"krabice-{name}").stdout
    assert "token=" not in info and "owner-secret" not in info
    assert json.loads(info)[0]["HostConfig"]["LogConfig"]["Type"] == "none"


def test_git_identity(world, name):
    text = world.settings(name).read_text()
    world.settings(name).write_text(re.sub(r"(\[git\]\nname = ).*", r'''\1"Al's \\"agent\\" $(id)"''', text))
    world.krabice(name, "stop")
    world.krabice(name, "open")
    result = world.agent(name, "tr '\\0' '\\n' < /proc/$(pgrep -f 't3 serve' | sort -n | tail -1)/environ | grep ^GIT_")
    assert "GIT_AUTHOR_NAME=Al's \"agent\" $(id)" in result.stdout, result.stdout
    assert f"GIT_COMMITTER_EMAIL=agent@{name}.invalid" in result.stdout


def test_edited_file_is_noticed(world, name):
    path, docs = world.settings(name), world.folder("docs", file="docs")
    good = path.read_text()
    path.write_text(good + f'\n[[folders]]\npath = "{docs}"\naccess = "read"\n')
    world.krabice("list")
    assert world.agent(name, f"cat {docs}/file").stdout == "docs"
    path.write_text(good.replace('internet = true', 'internet = "yes"'))
    result = world.krabice("list")
    assert "network.internet" in result.text and "true or false" in result.text
    assert world.agent(name, f"cat {docs}/file").stdout == "docs"  # nothing changed
    world.krabice(name, "port", "add", "5000", ok=False)
    world.krabice(name, "stop")
    assert "Last working settings" in world.krabice(name, "open").text
    path.write_text(good)
    world.krabice("list")
    assert world.agent(name, f"cat {docs}/file").returncode != 0


def test_reopened_right_after_a_stop(world, name):
    for _ in range(4):
        for _ in range(10):
            assert t3(world, name) == "200"
        world.krabice(name, "stop")
        world.krabice(name, "open")


def test_used_port(world, name):
    world.krabice(name, "stop")
    port = int(re.search(r"port = (\d+)", world.settings(name).read_text())[1])
    assert wait_until(lambda: containers.port_is_free(port), 3)
    with socket.create_server(("127.0.0.1", port)):
        assert f"Port {port}" in world.krabice(name, "open", ok=False).text
    world.krabice(name, "open")


def test_unfinished_work_is_listed(world, name):
    project, copies = world.work / "alpha", world.data(name) / "t3/worktrees/alpha"
    done = world.agent(name, f"""
        export GIT_AUTHOR_NAME=a GIT_AUTHOR_EMAIL=a@x.invalid GIT_COMMITTER_NAME=a GIT_COMMITTER_EMAIL=a@x.invalid
        cd {project}; git add file; git commit -qm one; mkdir -p {copies}
        for b in merged unmerged unsaved; do git worktree add -q -b $b {copies}/$b; done
        cd {copies}/unmerged; echo 1 > new; git add new; git commit -qm new; echo 2 > {copies}/unsaved/loose""")
    assert done.returncode == 0, done.stderr
    # Git settings in the project must not start programs on the computer
    bait = world.root / "ran-on-the-computer"
    run("git", "-C", project, "config", "core.fsmonitor", f"touch {bait}; false")
    result = world.krabice(name, "delete", ok=False)
    assert "unmerged: unmerged" in result.text and "unsaved: uncommitted changes" in result.text
    assert ", merged:" not in result.text and not bait.exists()


def test_foreign_container_is_left_alone(world, name):
    foreign = f"t{world.id}-foreign"
    image = run("podman", "container", "inspect", "-f", "{{.Image}}", f"krabice-{name}").stdout.strip()
    run("podman", "create", "--name", f"krabice-{foreign}", "--label", "krabice.test=1", image)
    try:
        assert "not created by krabice" in world.krabice("new", foreign, world.work / "alpha", ok=False).text
    finally:
        run("podman", "rm", f"krabice-{foreign}")


@pytest.mark.parametrize("half", ["old", "new"])
def test_only_own_leftovers_are_removed(world, name, half):
    """An interrupted update leaves a second container. Somebody else's container with that name must stay."""
    image = run("podman", "container", "inspect", "-f", "{{.Image}}", f"krabice-{name}").stdout.strip()
    second = world.new(half, world.folder(half))
    theirs, ours = f"krabice-{second}.{half}", f"krabice-{second}.{'new' if half == 'old' else 'old'}"
    run("podman", "create", "--name", theirs, "--label", "krabice.test=1", image, "sleep", "60")
    run("podman", "create", "--name", ours, "--label", f"krabice.name={second}", image, "sleep", "60")
    try:
        run("podman", "start", theirs)
        world.krabice("list")
        world.krabice(second, "delete", "--yes")
        assert run("podman", "container", "inspect", "-f", "{{.State.Running}}", theirs).stdout.strip() == "true"
        assert run("podman", "container", "exists", ours).returncode == 1
    finally:
        run("podman", "rm", "-f", "-t", "0", theirs, ours)


def test_half_started_krabice_is_stopped(world, name):
    """Started by Podman alone, or by a command that was killed: the protections are missing."""
    world.krabice(name, "stop")
    run("podman", "start", f"krabice-{name}")
    assert "hasn't started completely" in world.krabice("list").stderr and not world.running(name)
    world.krabice(name, "open")
    assert "hasn't started completely" not in world.krabice("list").stderr and world.running(name)


def container_id(name):
    return run("podman", "container", "inspect", "-f", "{{.Id}}", f"krabice-{name}").stdout


def test_start_and_restart(world, name):
    world.krabice(name, "stop")
    result = world.krabice(name, "start")
    assert "token" not in result.text and f"http://{name}.localhost:" in result.stdout and t3(world, name) == "200"
    before = container_id(name)
    run("podman", "exec", "-d", f"krabice-{name}", "sleep", "777")
    world.agent(name, "echo kept > /tmp/kept")
    refused = world.krabice(name, "restart", ok=False).text  # it asks, because something may run
    assert "Conversations and files stay" in refused and "new container" not in refused and world.running(name)
    world.krabice(name, "restart", "--yes")
    assert container_id(name) == before and t3(world, name) == "200"
    assert world.agent(name, "cat /tmp/kept; pgrep -f 'sleep 777'").stdout == "kept\n"


def test_restart_says_when_it_needs_a_new_container(world, name):
    path, before = world.settings(name), container_id(name)
    port = int(re.search(r"port = (\d+)", path.read_text())[1])
    path.write_text(path.read_text().replace(f"port = {port}", f"port = {port + 7}"))
    refused = world.krabice(name, "restart", ok=False).text
    assert "needs a new container" in refused and "root shell are lost" in refused and container_id(name) == before
    world.krabice(name, "restart", "--yes")
    assert container_id(name) != before and t3(world, name) == "200"
    assert "needs a new container" not in world.krabice(name, "restart", ok=False).text
