"""Idle stop, the button in T3, saved T3 settings, and a newer version of krabice."""

import json
import re
import socket
import sqlite3
import time
from pathlib import Path

import pytest
from conftest import put_row, run, wait_until

from krabice import settings


@pytest.fixture(scope="module")
def name(world):
    folder = world.folder("project")
    for command in (["init", "-q", "-b", "main"], ["-c", "user.name=O", "-c", "user.email=o@x.invalid", "commit", "-q", "--allow-empty", "-m", "Start"]):
        run("git", "-C", folder, *command)
    return world.new("comfort", folder)


def rules(name, seconds, *ports):
    """Shorter times than the settings allow, set the way krabice does it."""
    done = run("podman", "exec", "-i", "--user", "0", f"krabice-{name}", "sh", "-c", "cat > /run/krabice/idle",
               stdin=json.dumps({"seconds": seconds, "ports": ports}))
    assert done.returncode == 0, done.stderr


def note(world, name):
    return json.loads((world.data(name) / "t3/krabice-status.json").read_text())


def database(world, name):
    return sqlite3.connect(world.data(name) / "t3/userdata/statev2.sqlite", timeout=10)


def test_stops_when_idle_and_says_why(world, name):
    assert "idle for" in world.krabice("list").stdout or wait_until(lambda: "idle for" in world.krabice("list").stdout, 10)
    assert "now stops after 10 minutes" in world.krabice(name, "idle", "10m").text
    assert "stops in 10 min" in world.krabice("list").stdout or wait_until(lambda: "stops in 10 min" in world.krabice("list").stdout, 8)
    rules(name, 3)
    assert wait_until(lambda: not world.running(name), 25)
    text = world.krabice(name, "open").text
    assert "stopped by itself" in text and "nobody used it" in text
    world.krabice(name, "stop")
    assert "stopped by itself" not in world.krabice(name, "open").text


def stays(world, name, why, seconds=3):
    rules(name, seconds)
    assert wait_until(lambda: note(world, name).get("busy") == why, 10), note(world, name)
    time.sleep(seconds + 4)
    assert world.running(name) and note(world, name)["busy"] == why


def test_never(world, name):
    rules(name, 0)
    time.sleep(6)
    assert world.running(name) and note(world, name)["stops_at"] == 0


def test_open_page_keeps_it_running(world, name):
    port = int(re.search(r"port = (\d+)", world.settings(name).read_text())[1])
    with socket.create_connection(("127.0.0.1", port)) as page:
        page.sendall(b"GET /")  # not finished, so the connection stays
        stays(world, name, "page")
        assert "T3 is open" in world.krabice("list").stdout
    rules(name, 0)


def test_opened_port_keeps_it_running(world, name):
    run("podman", "exec", "-d", f"krabice-{name}", "python3", "-m", "http.server", "5999", "--bind", "127.0.0.1")
    assert wait_until(lambda: world.agent(name, "curl -s -o /dev/null http://127.0.0.1:5999").returncode == 0)
    run("podman", "exec", "-d", f"krabice-{name}", "python3", "-c", "import socket,time; s=socket.create_connection(('127.0.0.1',5999)); time.sleep(40)")
    rules(name, 3, 5999)
    assert wait_until(lambda: note(world, name).get("busy") == "port", 10)
    time.sleep(6)
    assert world.running(name)
    rules(name, 0)


def test_agents_and_tasks_keep_it_running(world, name):
    """Rows as T3 writes them, so no real agent is needed."""
    def put(table, **values):
        with database(world, name) as opened:
            put_row(opened, table, **values)

    def clear(table):
        with database(world, name) as opened:
            opened.execute(f"DELETE FROM {table}")

    run_table, subagents = "orchestration_v2_projection_runs", "orchestration_v2_projection_subagents"
    put(run_table, status="waiting", thread_id="one")
    stays(world, name, "agent")
    put(subagents, status="running", child_thread_id="two")
    assert "2 agents busy" in world.krabice("list").stdout
    assert "2 agents are working or waiting" in world.krabice(name, "stop", ok=False).text and world.running(name)
    clear(run_table)
    stays(world, name, "agent")  # only the agent that another agent started
    clear(subagents)
    # An agent that ended its turn and waits for its work in the background. A server left running doesn't count.
    providers, threads = "orchestration_v2_projection_provider_threads", "orchestration_v2_projection_threads"
    put(providers, thread_id="one", payload_json=json.dumps({"pendingBackgroundTasks": [{"taskId": "a", "kind": "command"}]}))
    rules(name, 0)
    assert wait_until(lambda: note(world, name).get("busy") == "", 10), note(world, name)
    for task in ({"kind": "command", "awaited": True}, {"kind": "background_task"}, {"kind": "subagent"}):
        clear(providers)
        put(providers, thread_id="one", payload_json=json.dumps({"pendingBackgroundTasks": [{"taskId": "a", "kind": "command"}, {"taskId": "b", **task}]}))
        assert "1 agent busy" in world.krabice("list").stdout, task
    stays(world, name, "agent")
    assert "1 agent is working or waiting" in world.krabice(name, "stop", ok=False).text and world.running(name)
    put(threads, thread_id="one", deleted_at="2026-12-27")  # T3 never clears the work of a deleted conversation
    assert "busy" not in world.krabice("list").stdout
    clear(threads)
    clear(providers)
    put("scheduled_tasks", enabled=1)
    stays(world, name, "task")
    assert "scheduled task" in world.krabice("list").stdout
    clear("scheduled_tasks")
    rules(name, 0)


def test_unclear_means_busy(world, name):
    with database(world, name) as opened:
        opened.execute("ALTER TABLE scheduled_tasks RENAME TO hidden")
    try:
        stays(world, name, "unclear")
    finally:
        with database(world, name) as opened:
            opened.execute("ALTER TABLE hidden RENAME TO scheduled_tasks")
    rules(name, 0)


def test_memory_limit(world, name):
    """At the limit only the program that needs too much ends. A new limit needs no restart, unless more is in use already."""
    def limit():
        folder = run("podman", "container", "inspect", "-f", "{{.State.CgroupPath}}", f"krabice-{name}").stdout.strip()
        return int(Path(f"/sys/fs/cgroup{folder}/memory.max").read_text())

    def use(megabytes, then=""):
        return world.agent(name, f"python3 -c 'import time; x = bytearray({megabytes} * 2**20); print(1, flush=True); {then}'")

    before = run("podman", "container", "inspect", "-f", "{{.Id}}", f"krabice-{name}").stdout
    assert limit() == settings.memory_bytes(settings.DEFAULTS["memory"])
    assert f"The memory limit of “{name}” is 1 GB." in world.krabice(name, "memory", "1g").text and limit() == 2**30
    assert use(1500).returncode == 137 and world.running(name)
    assert "has no memory limit" in world.krabice(name, "memory", "unlimited").text
    assert limit() > 2**50 and use(1500).returncode == 0
    run("podman", "exec", "-d", f"krabice-{name}", "python3", "-c", "import time; x = bytearray(1300 * 2**20); time.sleep(300)")
    assert wait_until(lambda: re.search(r"Now: 1\.\d GB", world.krabice(name, "memory").text))
    assert f"applies after: krabice {name} restart" in world.krabice(name, "memory", "1g").text and limit() > 2**50
    world.krabice(name, "restart", "--yes")
    assert limit() == 2**30 and run("podman", "container", "inspect", "-f", "{{.Id}}", f"krabice-{name}").stdout == before
    assert not (world.work / "oom").exists()  # Podman leaves it where `krabice` runs, if krabice doesn't prevent it
    world.krabice(name, "memory", settings.DEFAULTS["memory"])
    rules(name, 0)


def test_planted_note_does_nothing(world, name):
    file = world.data(name) / "t3/krabice-status.json"
    secret = world.root / "secret"
    secret.write_text('{"stopped": 1, "why": "PRIVATE"}')
    for planted in (f"ln -sf {secret} {file}", f"rm {file}; mkfifo {file}", f"rm {file}; echo '[1]' > {file}",
                    f"echo '{{\"idle_since\": \"x\", \"busy\": {{}}}}' > {file}"):
        world.agent(name, planted)
        assert "PRIVATE" not in world.krabice("list").text
    world.agent(name, f"rm -f {file}")


def test_button_in_t3(world, name):
    path = world.data(name) / "t3/userdata/settings.json"
    settings = json.loads(path.read_text())
    assert settings["githubStarPromptDismissed"] is True and settings["newWorktreesStartFromOrigin"] is False
    scripts = settings["defaultProjectScripts"]
    assert [script["command"] for script in scripts] == ["krabice-stop"]
    world.agent(name, "krabice-stop")
    assert wait_until(lambda: not world.running(name), 15)
    assert "button in T3" in world.krabice(name, "open").text
    assert len(json.loads(path.read_text())["defaultProjectScripts"]) == 1


def test_time_zone_of_the_computer(world, name):
    for zone, offset in (("Asia/Tokyo", "+0900"), ("Etc/UTC", "+0000")):
        world.krabice(name, "restart", "--yes", env={"TZ": zone})
        assert world.agent(name, "(. /run/krabice/env && date +%z); date +%z").stdout.split() == [offset, offset]  # in T3, and in a shell
        assert f"TZ={zone}" in world.agent(name, "cat /proc/$(pgrep -f 't3 serve' | head -1)/environ | tr '\\0' '\\n'").stdout


def test_t3_settings_for_new_krabice(world, name):
    path = world.data(name) / "t3/userdata/settings.json"
    world.krabice(name, "stop")
    settings = json.loads(path.read_text())
    settings |= {"defaultAutoPull": True, "defaultTheme": "ocean", "worktreesDirectory": "/x", "cloudSpeechCredentials": {"openai": "PRIVATE-1"},
                 "providerInstances": {"claudeAgent": {"config": {"homePath": str(world.root), "launchArgs": "--fast"}, "environment": [{"value": "PRIVATE-2"}]}},
                 "projectSettingsOverrides": {"abc": {"PRIVATE": 3}}}
    path.write_text(json.dumps(settings))
    code = f"import sys; sys.path.insert(0, '{world.source}'); from krabice import containers; containers.save_t3_settings('{name}')"
    done = run("python3", "-B", "-c", code, env=world.env)
    assert done.returncode == 0, done.stderr
    saved = (world.root / "config/krabice/t3-settings.json").read_text()
    assert "PRIVATE" not in saved and str(world.root) not in saved and "ocean" not in saved and name not in saved
    assert json.loads(saved)["providerInstances"]["claudeAgent"]["config"] == {"launchArgs": "--fast"}
    other = world.new("other", "none")
    found = json.loads((world.data(other) / "t3/userdata/settings.json").read_text())
    assert found["defaultAutoPull"] is True and found["environmentName"] == other
    assert [script["id"] for script in found["defaultProjectScripts"]] == ["krabice-stop"]
    world.krabice(name, "open")


def test_container_of_an_older_version_is_replaced(world, name):
    """After an update of krabice itself, the scripts in the old base wouldn't fit any more."""
    world.krabice(name, "stop")
    image = run("podman", "container", "inspect", "-f", "{{.ImageName}}", f"krabice-{name}").stdout.strip()
    old = f"localhost/krabice-test-{world.id}"
    made = run("podman", "build", "-q", "--label", "krabice.recipe=older", "-t", old, "-", stdin=f"FROM {image}\nUSER 0\nRUN rm /usr/local/bin/krabice-t3-settings /usr/local/bin/krabice-idle\n")
    assert made.returncode == 0, made.stderr
    unused = "localhost/krabice:20200101"  # an old base that nothing uses any more
    run("podman", "build", "-q", "--label", "krabice.recipe=oldest", "-t", unused, "-", stdin=f"FROM {image}\nENV OLD=1\n")
    try:
        options = json.loads(run("podman", "container", "inspect", f"krabice-{name}").stdout)[0]["Config"]["CreateCommand"]
        run("podman", "rm", f"krabice-{name}")
        options = [old if part == image else f"krabice-{name}" if part == f"krabice-{name}.new" else part for part in options]
        assert run(*options).returncode == 0
        info = json.loads(run("podman", "container", "inspect", f"krabice-{name}").stdout)[0]
        file = world.data(name) / "state.json"
        notes = json.loads(file.read_text())
        notes["installed"]["id"] = info["Id"]
        del notes["t3_settings"]
        file.write_text(json.dumps(notes))
        world.krabice(name, "open")
        now = json.loads(run("podman", "container", "inspect", f"krabice-{name}").stdout)[0]
        assert now["ImageName"] == image and list((world.root / f"data/krabice/backups/{name}").glob("t3-*.tar.gz"))
        assert run("podman", "image", "exists", unused).returncode == 1 and run("podman", "image", "exists", old).returncode == 0
    finally:
        run("podman", "rmi", old)
