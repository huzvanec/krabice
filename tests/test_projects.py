"""Git protection and backups, and downloads shared by several krabice."""

import re

import pytest
from conftest import MARKER, run

IDENTITY = ("export GIT_AUTHOR_NAME=a GIT_AUTHOR_EMAIL=a@x.invalid GIT_COMMITTER_NAME=a GIT_COMMITTER_EMAIL=a@x.invalid\n")


def repository(path):
    run("git", "init", "-q", "-b", "main", path)
    run("git", "-C", path, "config", "user.name", "Owner")
    run("git", "-C", path, "config", "user.email", "owner@x.invalid")
    (path / "file").write_text("one")
    run("git", "-C", path, "add", "file")
    assert run("git", "-C", path, "commit", "-qm", "one").returncode == 0


@pytest.fixture(scope="module")
def name(world):
    project = world.folder("alpha")
    repository(project)
    (project / "nested").mkdir()
    repository(project / "nested")
    name = world.new("git", project)
    for tool in ("web", "python"):  # into a running one
        world.krabice(name, "bundle", "install", tool)
    return name


def test_no_hook_reaches_the_computer(world, name):
    project, bait = world.work / "alpha", world.root / "ran-on-the-computer"
    for place in (project, project / "nested"):
        hook = f"printf '#!/bin/sh\\ntouch {bait}\\n'"
        world.agent(name, f"""
            cd {place}; {hook} > .git/hooks/post-commit; chmod +x .git/hooks/post-commit
            mv .git/hooks .git/old; rm -rf .git/hooks; mv .git .moved && cp -r .moved .git && {hook} > .git/hooks/post-commit
            chmod +x .git/hooks/post-commit; ln -sfn /tmp .git/hooks""")
        (place / "file").write_text("two")
        assert run("git", "-C", place, "commit", "-qam", "two").returncode == 0
    assert not bait.exists()


def test_git_still_works(world, name):
    project = world.work / "alpha"
    result = world.agent(name, IDENTITY + f"""
        set -e; cd {project}; git switch -qc agent; echo 3 > file; git commit -qam three; git switch -q main
        git merge -q --no-edit agent; git remote add origin https://example.com/x.git; git remote remove origin
        git worktree add -q {world.data(name)}/t3/worktrees/w; git worktree remove {world.data(name)}/t3/worktrees/w
        git stash list; git gc -q; git log --format=%an -1""")
    assert result.stdout == "a\n", result.stderr
    assert run("git", "-C", project, "log", "--format=%an").stdout.split() == ["a", "Owner", "Owner"]
    assert run("git", "-C", project, "status", "--porcelain", "-uno").returncode == 0


def test_backup(world, name):
    backups = world.root / "data/krabice/backups" / name
    assert not backups.exists() and "are off" in world.krabice(name, "backup").text  # nobody asked for them
    world.krabice(name, "backup", "on")
    before = set(backups.glob("*.bundle"))
    assert len(before) == 2  # made at once: the project and the one inside
    world.agent(name, f"cd {world.work}/alpha; git commit -q --allow-empty -m four; cd nested && git commit -q --allow-empty -m more")
    world.krabice(name, "stop")
    world.krabice(name, "open")
    after = set(backups.glob("*.bundle"))
    assert len(after - before) == 2
    world.krabice(name, "stop")
    world.krabice(name, "open")
    assert set(backups.glob("*.bundle")) == after  # nothing changed, nothing saved
    newest = max(p for p in after if p.name.startswith("alpha-"))
    restored = world.root / "restored"
    assert run("git", "clone", "-q", newest, restored).returncode == 0
    assert run("git", "-C", restored, "log", "--format=%s").stdout.split() == ["four", "three", "two", "one"]
    assert run("git", "-C", restored, "branch", "-r").stdout.count("agent") == 1
    assert world.agent(name, f"ls {backups}; ls {backups.parent}").stdout == ""
    assert not list(backups.glob("*.part"))
    shown = world.krabice(name, "backup").text
    assert "are on, the last 5" in shown and shown.count(".bundle") == len(after) and "work/alpha\n" in shown
    world.krabice(name, "backup", "keep", "1", ok=False)  # asks first, because it deletes some
    assert set(backups.glob("*.bundle")) == after
    world.krabice(name, "backup", "keep", "1", "--yes")
    left = set(backups.glob("*.bundle"))
    assert len(left) == 2 and newest in left and "the last 1 of" in world.krabice(name, "backup").text


def test_shared_downloads(world, name):
    other = world.new("second", world.folder("beta"), opened=False)
    for tool in ("web", "python"):
        assert "Downloading" not in world.krabice(other, "bundle", "install", tool).text  # Node.js and uv are stored once
    shared = world.root / "data/krabice/shared"
    assert len((shared / "web/.version").read_text().split()) == 3 and (shared / "python/.version").read_text().strip()
    before = [(shared / tool / ".version").stat().st_ino for tool in ("web", "python")]
    done = run("python3", "-B", "-c", f"import sys; sys.path.insert(0, '{world.source}')\nfrom krabice import bundles, tools\n"
               "for key in ('web', 'python'): tools.renew(bundles.load(key))", env=world.env)
    assert done.returncode == 0 and (done.stdout + done.stderr).count("There is no newer version of") == 2, done.stdout + done.stderr
    assert before == [(shared / tool / ".version").stat().st_ino for tool in ("web", "python")]  # nothing was replaced
    world.krabice(other, "open")
    assert len(list((world.root / "data").rglob("bin/node"))) == 1
    cache = world.root / "data/krabice/shared/cache"
    for krabice, folder in ((name, "alpha"), (other, "beta")):
        result = world.agent(krabice, f"""
            set -e; . /run/krabice/env; cd {world.work}/{folder}; mkdir js py; cd js
            echo '{{"name":"x","dependencies":{{"is-odd":"3.0.1"}}}}' > package.json; pnpm install --silent
            node -e 'console.log(require("is-odd")(3))'
            cd ../py; uv venv -q; uv pip install -q six; .venv/bin/python -c 'import six; print(six.__file__)'
            python3 -m venv pipenv; pipenv/bin/pip install -q --disable-pip-version-check six; echo pip
            npm config get cache; readlink $GRADLE_USER_HOME/wrapper/dists $GRADLE_USER_HOME/caches/modules-2/files-2.1""", 90)
        assert result.returncode == 0 and result.stdout.startswith("true\n") and "pip\n" in result.stdout, result.stderr
        assert str(cache / "npm") in result.stdout and "../../../dists" in result.stdout
    link = (world.work / "beta/py/.venv").glob("lib/*/site-packages/six.py")
    assert next(link).resolve().is_relative_to(cache)  # stored once, only linked
    # Deleting a krabice removes its Gradle folder, but never follows a planted link
    private = world.folder("private")
    (private / other).mkdir()
    (private / other / "secret").write_text(MARKER)
    world.agent(other, f"cd {cache}/gradle && mv krabice old && ln -s {private} krabice")
    world.krabice(other, "delete", "--yes")
    assert (private / other / "secret").read_text() == MARKER
    world.agent(name, f"cd {cache}/gradle && rm krabice && mv old krabice")


def test_delete_removes_the_gradle_folder_and_keeps_backups(world, name):
    gradle = world.root / "data/krabice/shared/cache/gradle"
    assert (gradle / "krabice" / name).is_dir() and (gradle / "files-2.1").is_dir()
    world.krabice(name, "delete", "--yes")
    assert not (gradle / "krabice" / name).exists() and (gradle / "files-2.1").is_dir()
    assert re.search("alpha-", " ".join(p.name for p in (world.root / "data/krabice/backups" / name).iterdir()))
