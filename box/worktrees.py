"""List T3's working copies with unsaved or unmerged work. Runs inside the box, never on the
computer, because Git settings in a project can start programs."""

import json
import os
import subprocess
import sys


def git(folder, *command):
    result = subprocess.run(["git", "-C", folder, *command], capture_output=True, text=True, timeout=60)
    return result.stdout if result.returncode == 0 else None


def main(copies, projects):
    found = []
    for project in projects:
        listing = git(project, "worktree", "list", "--porcelain") or ""
        for block in listing.strip().split("\n\n"):
            fields = dict(line.partition(" ")[::2] for line in block.splitlines())
            path = fields.get("worktree", "")
            if not path.startswith(copies + "/") or not os.path.isdir(path):
                continue
            state = git(path, "status", "--porcelain")
            merged = git(project, "merge-base", "--is-ancestor", fields.get("HEAD", ""), "HEAD") is not None
            if state or state is None or not merged:
                found.append({
                    "path": path, "project": project, "unsaved": state is None or bool(state), "merged": merged,
                    "branch": fields.get("branch", "").removeprefix("refs/heads/") or "no branch",
                })
    return found


print(json.dumps(main(sys.argv[1], sys.argv[2:])))
