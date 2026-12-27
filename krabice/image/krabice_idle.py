#!/usr/bin/python3 -I
"""Stop the krabice when it has been idle for the chosen time. Runs inside the krabice, next to T3.

`krabice` writes the rules to /run/krabice/idle, and reads what this program notes in T3's data folder.
"""
import json
import os
import signal
import sqlite3
import sys
import time
from pathlib import Path

RULES = "/run/krabice/idle"
T3_PORT = 3773
# Conversations with an agent that works or waits for an answer, also those started by other agents, or that waits for
# work in the background. A server that an agent left running doesn't count, the same as in T3's own check that keeps a
# computer awake. T3 clears old background work when it starts, but not in deleted conversations.
BUSY_THREADS = """
    SELECT thread_id FROM orchestration_v2_projection_runs WHERE status IN ('preparing', 'queued', 'starting', 'running', 'waiting')
    UNION SELECT coalesce(child_thread_id, thread_id) FROM orchestration_v2_projection_subagents
    WHERE status IN ('pending', 'running', 'waiting')
    UNION SELECT thread_id FROM orchestration_v2_projection_provider_threads AS agent
    WHERE EXISTS (SELECT 1 FROM json_each(agent.payload_json, '$.pendingBackgroundTasks') AS task
                  WHERE json_extract(task.value, '$.awaited') = 1 OR json_extract(task.value, '$.kind') IN ('subagent', 'background_task'))
    AND thread_id NOT IN (SELECT thread_id FROM orchestration_v2_projection_threads WHERE deleted_at IS NOT NULL)"""


def query(database, command):
    connection = sqlite3.connect(f"{Path(database).as_uri()}?mode=ro", uri=True, timeout=2)
    try:
        return connection.execute(command).fetchone()[0]
    finally:
        connection.close()


def busy_agents(database):
    return query(database, f"SELECT count(*) FROM ({BUSY_THREADS})")


def check(database):
    """Read everything once that krabice needs from T3's database. Raises sqlite3.Error if T3 changed it.
    worktrees.py reads the conversations."""
    busy_agents(database)
    query(database, "SELECT count(*) FROM scheduled_tasks WHERE enabled = 1")
    query(database, "SELECT count(payload_json) FROM orchestration_v2_projection_threads WHERE thread_id = ''")


def connected(ports, own_too):
    """Is somebody connected to one of these ports? Connections from the krabice to itself count with `own_too`."""
    for file in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = open(file).readlines()[1:]
        except FileNotFoundError:
            continue
        for line in lines:
            _, here, there, state = line.split()[:4]
            inside = there.split(":")[0][-8:] in ("0100007F", "01000000")
            if state == "01" and int(here.split(":")[1], 16) in ports and (own_too or not inside):
                return True
    return False


def activity(database, ports):
    """Why the krabice isn't idle, or nothing. Without a clear answer it isn't idle."""
    try:
        if busy_agents(database):
            return "agent"
        if connected([T3_PORT], own_too=False):
            return "page"
        if connected(ports, own_too=True):
            return "port"
        if query(database, "SELECT count(*) FROM scheduled_tasks WHERE enabled = 1"):
            return "task"
        return ""
    except (sqlite3.Error, OSError, ValueError, IndexError):
        return "unclear"


def note(**status):
    path = os.path.join(os.environ["T3CODE_HOME"], "krabice-status.json")
    with open(path + ".new", "w") as file:
        json.dump(status, file)
    os.replace(path + ".new", path)


def stop(why):
    note(stopped=int(time.time()), why=why)
    os.kill(1, signal.SIGTERM)


def main():
    database = os.path.join(os.environ["T3CODE_HOME"], "userdata/statev2.sqlite")
    rules, quiet_since, next_check = None, 0, 0
    while True:
        try:
            with open(RULES) as file:
                found = json.load(file)
        except (OSError, ValueError):
            found = rules
        now = time.monotonic()  # stands still while the computer sleeps
        if found != rules:
            rules, quiet_since, next_check = found, now, now
        if rules and now >= next_check:
            limit, why = rules["seconds"], activity(database, rules["ports"])
            if why:
                quiet_since = now
            left = limit - (now - quiet_since)
            if limit and left <= 0:
                return stop("idle")
            current = int(time.time())
            note(busy=why, idle_since=int(current - (now - quiet_since)), stops_at=int(current + left) if limit else 0)
            next_check = now + (min(60, limit / 10) if limit else 60)
        time.sleep(min(5, max(0.2, next_check - now)))


if __name__ == "__main__":
    if sys.argv[1:] == ["stop"]:
        stop("button")
    elif sys.argv[1:] == ["check"]:
        check(os.path.join(os.environ["T3CODE_HOME"], "userdata/statev2.sqlite"))
    else:
        main()
