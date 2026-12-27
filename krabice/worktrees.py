"""Look at the agents' branches and T3's working copies, and remove working copies. Runs inside the
krabice, never on the computer, because Git settings in a project can start programs."""

import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path


def git(folder, *command):
    result = subprocess.run(["git", "-C", folder, *command], capture_output=True, text=True, timeout=60)
    return result.stdout if result.returncode == 0 else None


def in_use(database):
    """What T3 stores about conversations with a busy agent, or None if that isn't clear."""
    if not os.path.exists(database):
        return ""
    try:
        connection = sqlite3.connect(f"{Path(database).as_uri()}?mode=ro", uri=True, timeout=5)
        rows = connection.execute("""SELECT payload_json FROM orchestration_v2_projection_threads WHERE thread_id IN
            (SELECT thread_id FROM orchestration_v2_projection_runs
             WHERE status IN ('preparing', 'queued', 'starting', 'running', 'waiting'))""").fetchall()
        return "\n".join(row[0] for row in rows)
    except sqlite3.Error:
        return None


def describe(project, commit, branch, path=""):
    merged = git(project, "merge-base", "--is-ancestor", commit, "HEAD") is not None
    changed = git(project, "diff", "--shortstat", f"HEAD...{commit}") or ""
    return {
        "project": project, "branch": branch, "path": path, "merged": merged, "unsaved": False, "busy": False,
        "commits": int(git(project, "rev-list", "--count", f"HEAD..{commit}") or 0),
        "files": int((re.search(r"\d+", changed) or ["0"])[0]),
    }


def look(copies, projects, database, email):
    found, busy = [], in_use(database)
    for project in projects:
        with_copy = set()
        for block in (git(project, "worktree", "list", "--porcelain") or "").strip().split("\n\n"):
            fields = dict(line.partition(" ")[::2] for line in block.splitlines())
            path = fields.get("worktree", "")
            if not path.startswith(copies + "/") or not os.path.isdir(path):
                continue
            branch = fields.get("branch", "").removeprefix("refs/heads/")
            with_copy.add(branch)
            copy = describe(project, fields.get("HEAD", ""), branch, path)
            state = git(path, "status", "--porcelain")
            copy["unsaved"] = state is None or bool(state)
            copy["busy"] = busy is None or path in busy
            found.append(copy)
        # Branches without a working copy count when their last commit is from the krabice's agent.
        listing = git(project, "for-each-ref", "--no-merged=HEAD", "--format=%(committeremail) %(refname:short)", "refs/heads")
        for line in (listing or "").splitlines():
            committer, _, branch = line.partition(" ")
            if committer == f"<{email}>" and branch not in with_copy:
                found.append(describe(project, f"refs/heads/{branch}", branch))
    return found


def main(request):
    found = look(request["copies"], request["projects"], request["database"], request["email"])
    removed = []
    for copy in found:
        wanted = copy["path"] in request["remove"] or (request["merged"] and copy["merged"])
        if copy["path"] and wanted and not copy["unsaved"] and not copy["busy"]:
            # Without --force, Git itself refuses when something would be lost. The branch stays.
            if git(copy["project"], "worktree", "remove", copy["path"]) is not None:
                removed.append(copy)
    return {"removed": removed, "left": [copy for copy in found if copy not in removed]}


print(json.dumps(main(json.loads(sys.argv[1]))))
