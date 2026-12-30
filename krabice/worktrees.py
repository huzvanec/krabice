"""Look at the agents' branches and T3's working copies, and remove working copies. Runs inside the
krabice, never on the computer, because Git settings in a project can start programs."""

import filecmp
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path


def git(folder, *command):
    result = subprocess.run(["git", "-C", folder, *command], capture_output=True, text=True, errors="surrogateescape", timeout=60,
                            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})  # looking must not look like using
    return result.stdout if result.returncode == 0 else None


def in_use(database, busy_threads):
    """What T3 stores about conversations with a busy agent, or None if that isn't clear."""
    if not os.path.exists(database):
        return ""
    try:
        connection = sqlite3.connect(f"{Path(database).as_uri()}?mode=ro", uri=True, timeout=5)
        rows = connection.execute(f"SELECT payload_json FROM orchestration_v2_projection_threads WHERE thread_id IN ({busy_threads})").fetchall()
        return "\n".join(row[0] for row in rows)
    except sqlite3.Error:
        return None


def describe(project, commit, branch, path=""):
    merged = git(project, "merge-base", "--is-ancestor", commit, "HEAD") is not None
    changed = git(project, "diff", "--shortstat", f"HEAD...{commit}") or ""
    return {
        "project": project, "branch": branch, "path": path, "merged": merged, "unsaved": False, "busy": False, "closed": [], "broken": False,
        "commits": int(git(project, "rev-list", "--count", f"HEAD..{commit}") or 0),
        "files": int((re.search(r"\d+", changed) or ["0"])[0]),
    }


def files_in(path):
    """All files below a folder, or the file itself. Links aren't followed."""
    if os.path.islink(path) or not os.path.isdir(path):
        return [path]
    return [os.path.join(folder, name) for folder, folders, names in os.walk(path)
            for name in names + [name for name in folders if os.path.islink(os.path.join(folder, name))]]


def closed(path):
    """Folders in a copy that the agent can't fully read or change, such as the data of a database in a container.
    Git doesn't mention what is in them. It would delete everything else first, and then fail at them."""
    found = []
    for folder, folders, names in os.walk(path):
        for name in list(folders):
            place = os.path.join(folder, name)
            if os.path.islink(place):
                continue
            try:
                about = os.lstat(place)
                shut = not os.access(place, os.R_OK | os.X_OK)
                fixed = not os.access(place, os.W_OK) or about.st_mode & stat.S_ISVTX and about.st_uid != os.geteuid()
                if shut or fixed and os.listdir(place):
                    found.append({"name": os.path.relpath(place, path) + "/", "own": about.st_uid == os.geteuid()})
                    folders.remove(name)
            except OSError:
                pass  # deleted meanwhile
    return sorted(found, key=lambda folder: folder["name"])


def bytes_of(files):
    total = 0
    for file in files:
        try:
            total += os.lstat(file).st_size
        except OSError:
            pass  # deleted meanwhile
    return total


def same(one, other):
    try:
        if os.path.islink(one) or os.path.islink(other):
            return os.readlink(one) == os.readlink(other)
        return filecmp.cmp(one, other, shallow=False)
    except OSError:
        return False


def details(copy):
    """How large a copy is, when it was last used, and which files would be lost with it. Git deletes ignored
    files such as .env without a word. Files that are the same in the project aren't lost."""
    path, project, lost, changed = copy["path"], copy["project"], [], []
    for entry in (git(path, "status", "--porcelain", "--ignored", "-z", "--no-renames") or "").split("\0"):
        name = entry[3:]
        if entry.startswith("!! "):
            files = [file for file in files_in(os.path.join(path, name)) if not same(file, os.path.join(project, os.path.relpath(file, path)))]
            if files:
                lost.append({"name": name, "files": len(files), "size": bytes_of(files)})
        elif name:
            changed.append(os.path.join(path, name))
    own = (git(path, "rev-parse", "--absolute-git-dir") or "").strip()
    times = []
    for file in [*changed, *(os.path.join(own, part) for part in ("HEAD", "index", "logs/HEAD"))]:
        try:
            times.append(os.lstat(file).st_mtime)
        except OSError:
            pass
    copy.update(size=bytes_of(files_in(path)), used=max(times, default=0), lost=lost, closed=closed(path))


def look(copies, projects, database, busy_threads, email, measure):
    found, busy = [], in_use(database, busy_threads)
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
            if measure:
                details(copy)
            found.append(copy)
        # Branches without a working copy count when their last commit is from the krabice's agent.
        listing = git(project, "for-each-ref", "--no-merged=HEAD", "--format=%(committeremail) %(refname:short)", "refs/heads")
        for line in (listing or "").splitlines():
            committer, _, branch = line.partition(" ")
            if committer == f"<{email}>" and branch not in with_copy:
                found.append(describe(project, f"refs/heads/{branch}", branch))
    return found


def main(request):
    found = look(request["copies"], request["projects"], request["database"], request["busy_threads"], request["email"], request["measure"])
    removed = []
    for copy in found:
        # `remove` has the files that the owner agreed to lose. A new one since then keeps the copy.
        agreed = request["remove"].get(copy["path"])
        if (agreed is not None and copy["merged"] and not copy["unsaved"] and not copy["busy"] and not copy["closed"]
                and all(file["name"] in agreed for file in copy["lost"])):
            # Without --force, Git itself refuses when there are uncommitted changes. The branch stays.
            if git(copy["project"], "worktree", "remove", copy["path"]) is not None:
                removed.append(copy)
            else:
                copy["broken"] = git(copy["path"], "rev-parse", "--git-dir") is None  # Git deletes its own notes first
    return {"removed": removed, "left": [copy for copy in found if copy not in removed]}


print(json.dumps(main(json.loads(sys.argv[1]))))
