"""T3's merged project copies."""

import json
import os
import pty
import re
import select
import sqlite3
import subprocess

import pytest
from conftest import put_row, run


@pytest.fixture(scope="module")
def name(world):
    folder = world.folder("project")
    for command in (["init", "-q", "-b", "main"], ["-c", "user.name=O", "-c", "user.email=o@x.invalid", "commit", "-q", "--allow-empty", "-m", "Start"]):
        run("git", "-C", folder, *command)
    return world.new("clean", folder)


def clean_by_hand(world, name, *keys):
    """Run `clean` in a terminal and press keys, each once the text before it has appeared."""
    main, side = pty.openpty()
    process = subprocess.Popen(["python3", "-B", str(world.source / "bin/krabice"), name, "clean"], stdin=side, stdout=side, stderr=subprocess.DEVNULL, env=world.env, start_new_session=True)
    os.close(side)
    shown, seen = "", 0
    for text, key in keys:
        while text not in shown[seen:]:
            assert select.select([main], [], [], 30)[0], shown
            shown += os.read(main, 4096).decode()
        seen = len(shown)
        os.write(main, key.encode())
    while True:
        try:
            shown += os.read(main, 4096).decode()
        except OSError:
            break
    assert process.wait(10) == 0, shown
    os.close(main)
    return shown.replace("\r", "")


def test_clean(world, name):
    project, copies = world.work / "project", world.data(name) / "t3/worktrees/project"
    done = world.agent(name, f"""set -e; . /run/krabice/env; cd {project}; mkdir -p {copies}
        printf '.env\\nmade/\\n*.db\\n' > .gitignore; git add .gitignore; git commit -qm ignore
        for b in merged open unsaved secret one two; do git worktree add -q -b agent/$b {copies}/$b; cd {copies}/$b; echo $b > $b; git add $b; git commit -qm $b; cd {project}; done
        git merge -q agent/merged agent/secret agent/one agent/two; echo more >> {copies}/unsaved/unsaved
        echo same > .env; echo same > {copies}/merged/.env
        cd {copies}/secret; echo other > .env; mkdir made; for i in $(seq 300); do echo $i > made/$i; done; echo same > "a b.db"; echo same > "{project}/a b.db"
        cd {project}; git branch lonely agent/open; git -c user.email=o@x.invalid -c user.name=O branch other-owner""")
    assert done.returncode == 0, done.stderr
    left = lambda: sorted(path.name for path in copies.iterdir())
    text = world.krabice(name, "clean", ok=False).text
    assert "4 merged project copies" in text and len(left()) == 6
    # In a terminal: choose two of four, and keep the one that would lose files.
    text = clean_by_hand(world, name, ("agent/two", "\x1b[A \x1b[A \r"), ("Delete it", "\r"))  # the last two in the list
    assert "last used" in text and "Deleted T3's copy “agent/two”" in text and "agent/secret" in text
    assert "secret" in left() and "two" not in left() and "one" in left()
    world.agent(name, f"cd {project} && git worktree add -q {copies}/two agent/two")
    # --yes deletes only what loses nothing. The .env that is the same in the project counts as nothing.
    text = world.krabice(name, "clean", "--yes").text
    for branch in ("merged", "one", "two"):
        assert f"Deleted T3's copy “agent/{branch}”" in text
    assert "“agent/open”, because 1 commit isn't merged" in text and "aren't committed" in text
    assert re.search(r"  \.env +6 bytes", text) and re.search(r"  made/ +300 files", text) and "a b.db" not in text
    assert left() == ["open", "secret", "unsaved"]
    world.krabice(name, "stop")
    text = world.krabice(name, "delete", ok=False).text
    assert "agent/open: not merged" in text and "changes that aren't committed will be lost" in text and "made/" in text
    # A single one, also for a stopped krabice. Keeping it is the first answer.
    text = clean_by_hand(world, name, ("Delete it", "\r"))
    assert "Deleted" not in text and "you chose to keep it" in text and "secret" in left()
    text = clean_by_hand(world, name, ("Delete it", "\x1b[B\r"))
    assert "Deleted T3's copy “agent/secret”" in text and "secret" not in left() and not world.running(name)
    assert "agent/secret" in run("git", "-C", project, "branch").stdout


def test_copy_with_background_work_is_kept(world, name):
    """The agent ended its turn, but waits for a job that runs in the copy."""
    project, copies = world.work / "project", world.data(name) / "t3/worktrees/project"
    world.krabice(name, "open")
    done = world.agent(name, f"cd {project} && git worktree add -q -b agent/job {copies}/job")
    assert done.returncode == 0, done.stderr
    world.krabice(name, "stop")
    providers, threads = "orchestration_v2_projection_provider_threads", "orchestration_v2_projection_threads"
    with sqlite3.connect(world.data(name) / "t3/userdata/statev2.sqlite", timeout=10) as opened:
        put_row(opened, threads, thread_id="one", payload_json=json.dumps({"worktreePath": str(copies / "job")}))
        put_row(opened, providers, thread_id="one", payload_json=json.dumps({"pendingBackgroundTasks": [{"taskId": "a", "kind": "command", "awaited": True}]}))
    assert "because an agent uses it" in world.krabice(name, "clean", "--yes").text and (copies / "job").is_dir()
    with sqlite3.connect(world.data(name) / "t3/userdata/statev2.sqlite", timeout=10) as opened:
        opened.execute(f"DELETE FROM {providers}")
        opened.execute(f"DELETE FROM {threads}")
    assert "Deleted T3's copy “agent/job”" in world.krabice(name, "clean", "--yes").text
