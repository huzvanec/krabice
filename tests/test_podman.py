"""The bundle Podman: containers inside a krabice, and what stays closed. Needs Docker Hub."""

import json
from pathlib import Path

import pytest
from conftest import run, wait_until

IMAGE = "docker.io/library/alpine:3"


def rights(world, name, process):
    text = world.agent(name, f"grep -E '^(Uid|Cap|NoNew)' /proc/{process}/status").stdout
    return dict(line.split(":\t", 1) for line in text.splitlines())


def ident(name):
    return run("podman", "container", "inspect", "-f", "{{.Id}}", f"krabice-{name}").stdout


@pytest.fixture(scope="module")
def name(world):
    name = world.new("podman", world.folder("alpha", file="alpha"))
    before = ident(name)
    assert "kernel vulnerabilities" in world.krabice(name, "bundle", "install", "podman", ok=False).text
    text = world.krabice(name, "bundle", "install", "podman", "--yes").text
    assert "in a new container" in text and "Restart needed" in text and ident(name) == before
    world.krabice(name, "restart", "--yes")
    assert ident(name) != before
    return name


def test_the_agent_itself_gets_no_rights(world, name):
    for process in ("self", "1", "$(pgrep -f 't3 serve' | head -1)"):
        found = rights(world, name, process)
        assert {found[f"Cap{kind}"] for kind in ("Inh", "Prm", "Eff", "Amb")} == {"0" * 16}, (process, found)
        assert found["CapBnd"] == "00000000000000c0" and found["Uid"].split()[0] != "0"  # only SETUID and SETGID
    assert world.agent(name, "python3 -c 'import os; os.setuid(0)'").returncode != 0
    mapped = world.agent(name, "podman unshare cat /proc/self/uid_map").stdout.split()
    assert len(mapped) == 9 and "0" not in mapped[1::3] and sum(map(int, mapped[2::3])) >= 65536  # all, but not the krabice's root
    found = world.agent(name, "cd /usr/bin; stat -c %a su mount umount passwd newuidmap newgidmap").stdout.split()
    assert found == ["755"] * 6  # none of them runs as root
    assert world.agent(name, "find / -xdev -type f -perm /6000 2>/dev/null").stdout == ""
    result = world.agent(name, "/usr/sbin/nft flush ruleset; mount -t tmpfs x /mnt; umount /opt/krabice; echo x > /etc/x; echo x > /proc/sys/kernel/hostname")
    assert len(result.stderr.splitlines()) >= 5, result.stderr


def test_containers(world, name):
    result = world.agent(name, f"podman run --rm {IMAGE} sh -c 'id -u; hostname; su nobody -s /bin/sh -c \"id -u\"; ps | wc -l; "
                               "wget -qO- http://example.com | grep -c Example'", 180)
    root, host, nobody, processes, page = result.stdout.split() or [""] * 5
    assert (root, nobody) == ("0", "65534") and host != name and int(processes) < 8 and int(page), result.stdout + result.stderr


def test_systemd(world, name):
    """Only for the agent's own services, which have no more rights than the agent."""
    state = world.agent(name, "systemctl --user is-system-running --wait").stdout
    assert state == "running\n", world.agent(name, "systemctl --user --failed").stdout
    result = world.agent(name, "systemd-run --user --pipe --wait --quiet grep -E '^Cap(Prm|Eff|Bnd|Amb)' /proc/self/status")
    assert [int(line.split()[1], 16) for line in result.stdout.splitlines()] == [0, 0, 0xc0, 0], result.stdout + result.stderr


def test_services_wait_for_the_protections(world, name):
    """A service that the agent has set up starts with the krabice, but only when T3 may start too."""
    done = world.agent(name, """mkdir -p ~/.config/systemd/user; cd ~/.config/systemd/user
        printf '[Service]\\nType=oneshot\\nExecStart=sh -c "date +%%s.%%N > %%h/started; curl -s -m 9 -o %%h/page http://example.com; ls %%h/page > %%h/result"\\n[Install]\\nWantedBy=default.target\\n' > early.service
        systemctl --user enable early.service""")
    assert done.returncode == 0, done.stderr
    world.krabice(name, "net", "blocked", "add", "example.com")
    world.krabice(name, "restart", "--yes")
    assert wait_until(lambda: world.agent(name, "test -e ~/result").returncode == 0, 30)
    assert world.agent(name, "cat ~/result; rm ~/result ~/started; systemctl --user disable early.service").stdout == ""
    world.krabice(name, "net", "blocked", "remove", "example.com")


def outer_limits(name):
    """What the kernel enforces for the whole krabice, one level above everything that the krabice can see."""
    path = run("podman", "container", "inspect", "-f", "{{.State.CgroupPath}}", f"krabice-{name}").stdout.partition(".scope")[0]
    return [Path(f"/sys/fs/cgroup{path}.scope/{file}").read_text().strip() for file in ("memory.max", "pids.max")]


def test_limits(world, name):
    """The agent can give its containers less, but the krabice never gets more."""
    result = world.agent(name, f"podman run --rm --memory 100m --pids-limit 50 {IMAGE} cat /sys/fs/cgroup/memory.max /sys/fs/cgroup/pids.max")
    assert result.stdout.split() == [str(100 * 2**20), "50"], result.stderr
    result = world.agent(name, f"podman pod create --name together --memory 200m; podman run --rm --pod together {IMAGE} true && echo fine; podman pod rm -f -t 0 together")
    assert "fine" in result.stdout, result.stderr
    world.krabice(name, "memory", "1g")
    before = outer_limits(name)
    assert before == [str(2**30), "2048"]
    tries = "for file in memory.max pids.max user.slice/memory.max; do echo max > /sys/fs/cgroup/$file; done"
    result = world.agent(name, f"{tries}; unshare -UrC sh -c '{tries}'; cat /sys/fs/cgroup/memory.max")  # in a new namespace, other rules hold
    assert result.stdout.split() == [str(2**30)] and outer_limits(name) == before, result.stderr
    use = "python3 -c 'x = bytearray(1500 * 2**20)'"
    assert world.agent(name, f"systemd-run --user --pipe --wait --quiet {use}").returncode != 0 and world.running(name)
    world.krabice(name, "memory", "4g")
    assert outer_limits(name)[0] == str(4 * 2**30)


def test_the_name_server_is_out_of_reach(world, name):
    """Also after new network rules, which start it again."""
    for site in ("one.example", "two.example"):
        world.krabice(name, "net", "blocked", "add", site)
        group = world.agent(name, "cat /proc/$(cat /run/krabice/dns.pid)/cgroup").stdout
        assert group == "0::/root\n"
        result = world.agent(name, "cat /run/krabice/dns.pid > /sys/fs/cgroup/user.slice/krabice/cgroup.procs; echo 1 > /sys/fs/cgroup/root/cgroup.freeze; "
                                   "echo 1 > /sys/fs/cgroup/root/cgroup.kill; cat /proc/$(cat /run/krabice/dns.pid)/cgroup; getent hosts deb.debian.org | wc -l")
        assert result.stdout == "0::/root\n1\n" and len(result.stderr.splitlines()) == 3, result.stdout + result.stderr
        world.krabice(name, "net", "blocked", "remove", site)


def test_health_check(world, name):
    health = "podman container inspect -f '{{.State.Health.Status}}' healthy"
    world.agent(name, f"podman run -d --name healthy --health-cmd true --health-interval 2s {IMAGE} sleep 300")
    assert wait_until(lambda: world.agent(name, health).stdout == "healthy\n", 20)
    world.agent(name, "podman rm -f -t 0 healthy")


def test_build(world, name):
    result = world.agent(name, """mkdir -p /tmp/b; cd /tmp/b
        printf 'FROM debian:13-slim\\nRUN apt-get update -q && apt-get install -y -q hello\\nUSER nobody\\nCMD ["hello"]\\n' > Containerfile
        podman build -q -t mine . && podman run --rm mine""", 300)
    assert "Hello, world!" in result.stdout, result.stdout + result.stderr


def test_database_with_compose(world, name):
    folder = world.work / "alpha"
    (folder / "compose.yaml").write_text(
        "services:\n  db:\n    image: postgres:17-alpine\n    environment: {POSTGRES_PASSWORD: x}\n    ports: ['5433:5432']\n"
        "  other:\n    image: postgres:17-alpine\n    command: sh -c 'until pg_isready -h db; do sleep 1; done; echo found it'\n")
    result = world.agent(name, f"cd {folder}; podman-compose up -d", 300)
    assert result.returncode == 0, result.stdout + result.stderr
    logs = f"cd {folder}; podman-compose logs 2>&1"
    assert wait_until(lambda: "found it" in world.agent(name, logs).stdout, 60), world.agent(name, logs).stdout
    assert world.agent(name, "python3 -c \"import socket; socket.create_connection(('localhost', 5433), 3)\"").returncode == 0
    world.agent(name, f"cd {folder}; podman-compose down -v", 100)


def test_network_rules_hold(world, name):
    probe = "; ".join(f"podman run --rm {network} {IMAGE} wget -T 5 -qO /dev/null http://example.com" for network in ("", "--network=host"))
    assert world.agent(name, probe).stderr == ""
    ask = f"podman run --rm --network=host {IMAGE} nslookup example.com"
    assert world.agent(name, ask).returncode == 0
    world.krabice(name, "net", "blocked", "add", "example.com")
    assert world.agent(name, probe).stderr.count("wget:") == 2
    # not even by asking Podman's name server for the krabice, which only root in the krabice may
    assert world.agent(name, f"{ask} 169.254.1.1").returncode != 0
    world.krabice(name, "net", "blocked", "remove", "example.com")


def test_folders(world, name):
    late, fixed = world.folder("late", file="late"), world.folder("fixed", file="fixed")
    world.krabice(name, "folder", "add", late)
    world.krabice(name, "folder", "add", fixed, "--read-only")
    result = world.agent(name, f"podman run --rm -v {late}:/a -v {fixed}:/b {IMAGE} sh -c "
                               "'cat /a/file /b/file; echo x > /a/new; echo x > /b/new; mount -o remount,rw /b'")
    assert result.stdout == "latefixed" and "Read-only" in result.stderr, result.stderr
    assert (late / "new").stat().st_uid == late.stat().st_uid and not (fixed / "new").exists()


def test_disk_space(world, name):
    """With a volume that only another user may read, and without the project."""
    code = f"import sys; sys.path.insert(0, '{world.source}'); from krabice import containers; print(containers._disk('{name}'))"
    disk = lambda: int(run("python3", "-B", "-c", code, env=world.env).stdout)
    before = disk()
    done = world.agent(name, f"dd if=/dev/zero of={world.work}/alpha/large bs=1M count=200 status=none; podman run --rm -v data:/d {IMAGE} "
                             "sh -c 'dd if=/dev/zero of=/d/file bs=1M count=50 2>/dev/null; chown -R 70 /d; chmod 700 /d'", 100)
    assert done.returncode == 0, done.stderr
    assert 50 * 2**20 <= disk() - before < 100 * 2**20
    world.agent(name, f"rm {world.work}/alpha/large; podman volume rm data")


def test_data_of_a_database_in_a_project_copy(world, name):
    """Only the database's own user can read it. Git says nothing about it, and would delete the rest of the copy."""
    project, copies = world.work / "alpha", world.data(name) / "t3/worktrees/alpha"
    done = world.agent(name, f"""set -e; . /run/krabice/env; cd {project}; git init -q -b main 2>/dev/null; git add file; git commit -qm one; mkdir -p {copies}
        git worktree add -q -b agent/db {copies}/db
        podman run --rm -v {copies}/db:/w {IMAGE} sh -c 'mkdir /w/pgdata; echo x > /w/pgdata/base; chown -R 70 /w/pgdata; chmod 700 /w/pgdata'""", 100)
    assert done.returncode == 0, done.stderr
    text = world.krabice(name, "clean", "--yes").text
    assert "Kept project copy “agent/db”" in text and f"podman unshare rm -r {copies}/db/pgdata" in text and (copies / "db/file").exists()
    assert "pgdata/" in world.krabice(name, "delete", ok=False).text
    assert world.agent(name, f"podman unshare rm -r {copies}/db/pgdata").returncode == 0
    assert "Deleted project copy “agent/db”" in world.krabice(name, "clean", "--yes").text and not (copies / "db").exists()


def test_restart_and_removal(world, name):
    assert world.agent(name, f"podman run -d --name stays {IMAGE} sleep 600").returncode == 0
    world.krabice(name, "restart", "--yes")
    found = json.loads(world.agent(name, "podman ps --all --filter name=stays --format json").stdout)
    assert found[0]["State"] != "running"
    assert world.agent(name, "podman start stays && podman exec stays true").returncode == 0
    world.krabice(name, "bundle", "remove", "podman")
    world.krabice(name, "restart", "--yes")
    found = rights(world, name, "self")
    assert found["CapBnd"] == "0" * 16 and found["NoNewPrivs"] == "1"
    assert world.agent(name, "command -v podman").returncode != 0
