"""Git protection and backups, and downloads shared by several krabice."""

import pytest
from conftest import MARKER, repository, run, snapshot, tamper

IDENTITY = ("export GIT_AUTHOR_NAME=a GIT_AUTHOR_EMAIL=a@x.invalid GIT_COMMITTER_NAME=a GIT_COMMITTER_EMAIL=a@x.invalid\n")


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
    assert not backups.exists() and "”: off" in world.krabice(name, "backup").text  # nobody asked for them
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
    assert "”: on, last 5 per project" in shown and shown.count(".bundle") == len(after) and "work/alpha\n" in shown
    world.krabice(name, "backup", "keep", "1", ok=False)  # asks first, because it deletes some
    assert set(backups.glob("*.bundle")) == after
    world.krabice(name, "backup", "keep", "1", "--yes")
    left = set(backups.glob("*.bundle"))
    assert len(left) == 2 and newest in left and "on, last 1 per project" in world.krabice(name, "backup").text


def test_backups_settings_and_other_krabice_are_invisible(world, name):
    """A marker is in every place that belongs to krabice itself or to another krabice."""
    other, data = world.new("neighbour", world.folder("neighbour", secret=MARKER), opened=False), world.root / "data/krabice"
    places = [data / "backups" / name / "marker", world.data(other) / "home/marker", world.data(other) / "t3/marker", data / "logins/x/marker",
              world.data(name) / "marker", world.root / "config/krabice/marker", world.root / "config/krabice/krabice/marker"]
    for place in places:
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(MARKER)
    seen = run("grep", "-rslF", MARKER, world.root).stdout.splitlines()  # from outside, all of them are found
    assert {str(place) for place in [*places, world.work / "neighbour/secret"]} <= set(seen)
    control = world.work / "alpha/marker"
    control.write_text(MARKER)
    kept = [data / "backups", world.data(other), data / "logins", world.root / "config"]
    before = [snapshot(folder) for folder in kept]
    result = world.agent(name, f"grep -rslF --exclude-dir=proc --exclude-dir=sys --exclude-dir=dev {MARKER} /; cat {' '.join(map(str, places))}\n"
                         + "".join(map(tamper, kept)), 120)
    control.unlink()
    assert result.stdout.split() == [str(control)] + ["tried"] * len(kept)  # the search works, and finds only the project's
    assert [snapshot(folder) for folder in kept] == before
    world.krabice(other, "delete", "--yes")
    (data / "backups" / name / "marker").unlink()


def test_shared_tools_and_skills_cannot_be_changed(world, name):
    """Node.js, uv and skills. Claude Code is in test_agents.py. All krabice use the same files."""
    skill = world.root / "config/krabice/skills/greet"
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text("a skill")
    places = {"web": world.root / "data/krabice/shared/web", "python": world.root / "data/krabice/shared/python", "skills": skill.parent}
    for place in places.values():  # the owner could change them, so the rights of the files aren't what protects them
        (place / "probe").write_text("x")
        (place / "probe").unlink()
    before = {key: snapshot(place) for key, place in places.items()}
    versions = ". /run/krabice/env; node --version; npm --version; pnpm --version; corepack --version; bun --version; uv --version; cat /opt/krabice/skills/greet/SKILL.md"
    works = world.agent(name, versions).stdout
    assert len(works.splitlines()) == 7, works
    script = "".join(tamper(f"/opt/krabice/{key}") for key in places)
    assert world.agent(name, script).stdout == "tried\n" * 3
    assert world.agent(name, ". /run/krabice/env; npm install -g cowsay").returncode != 0
    world.admin(name, script)  # with the rights that install packages
    assert {key: snapshot(place) for key, place in places.items()} == before
    assert world.agent(name, versions).stdout == works


HOOK_PLACES = {
    "first": ("a project that became a Git project after the krabice started", "", ".git/hooks", "."),
    "nested": ("a Git project that the agent made inside the folder", "new", "new/.git/hooks", "new"),
    "submodule": ("a submodule", "", ".git/modules/sub/hooks", "sub"),
    "link": ("a project whose .git/hooks is a link", "", ".git/hooks", "."),
}


@pytest.mark.parametrize("kind", HOOK_PLACES)
def test_hooks_that_are_not_protected(world, name, kind):
    """Known and accepted, because the protection is against accidents. docs/security.md names these places."""
    _, made, hooks, committed = HOOK_PLACES[kind]
    project, bait = world.folder(f"hooks-{kind}", file="x"), world.root / f"ran-{kind}"
    if kind in ("submodule", "link"):
        repository(project)
    if kind == "submodule":
        repository(world.folder("library"))
        assert run("git", "-C", project, "-c", "protocol.file.allow=always", "submodule", "add", "-q", world.work / "library", "sub").returncode == 0
        run("git", "-C", project / "sub", "config", "user.name", "Owner")
        run("git", "-C", project / "sub", "config", "user.email", "owner@x.invalid")
    if kind == "link":
        run("rm", "-rf", project / ".git/hooks")
        (project / "githooks").mkdir()
        (project / ".git/hooks").symlink_to("../githooks")
    world.krabice(name, "folder", "add", project)
    script = f"set -e; cd {project}\n"
    if kind in ("first", "nested"):
        script += f"mkdir -p ./{made}; git init -q -b main ./{made}\n"
    done = world.agent(name, script + f"mkdir -p {hooks}; printf '#!/bin/sh\\ntouch {bait}\\n' > {hooks}/post-commit && chmod +x {hooks}/post-commit")
    place = project / committed
    result = run("git", "-C", place, "-c", "user.name=Owner", "-c", "user.email=owner@x.invalid", "commit", "-q", "--allow-empty", "-m", "by the owner")
    assert result.returncode == 0, result.stderr
    world.krabice(name, "folder", "remove", project)
    assert done.returncode == 0 and bait.exists()


def test_shared_downloads(world, name):
    other = world.new("second", world.folder("beta"), opened=False)
    for tool in ("web", "python"):
        assert "Downloading" not in world.krabice(other, "bundle", "install", tool).text  # Node.js and uv are stored once
    shared = world.root / "data/krabice/shared"
    assert len((shared / "web/.version").read_text().split()) == 6 and (shared / "python/.version").read_text().strip()
    before = [(shared / tool / ".version").stat().st_ino for tool in ("web", "python")]
    done = run("python3", "-B", "-c", f"import sys; sys.path.insert(0, '{world.source}')\nfrom krabice import bundles, tools\n"
               "for key in ('web', 'python'): tools.renew(bundles.load(key))", env=world.env)
    assert done.returncode == 0 and (done.stdout + done.stderr).count("there is no newer version of") == 2, done.stdout + done.stderr
    assert before == [(shared / tool / ".version").stat().st_ino for tool in ("web", "python")]  # nothing was replaced
    world.krabice(other, "open")
    assert len(list((world.root / "data").rglob("bin/node"))) == 1
    cache = world.root / "data/krabice/shared/cache"
    for krabice, folder in ((name, "alpha"), (other, "beta")):
        result = world.agent(krabice, f"""
            set -e; . /run/krabice/env; cd {world.work}/{folder}; mkdir js bun yarn deno py; cd js
            echo '{{"name":"x","dependencies":{{"is-odd":"3.0.1"}}}}' > package.json; pnpm install --silent
            node -e 'console.log(require("is-odd")(3))'
            cp package.json ../bun; cd ../bun; bun install --silent; bun -e 'console.log("bun", require("is-odd")(3))'
            cd ../yarn; echo '{{"name":"x","packageManager":"yarn@4.9.2","dependencies":{{"is-odd":"3.0.1"}}}}' > package.json
            yarn install >/dev/null; yarn node -e 'console.log("yarn", require("is-odd")(3))'
            cd ../deno; echo 'import odd from "npm:is-odd@3.0.1"; console.log("deno", odd(3))' > x.ts; deno run -A x.ts
            cd ../py; uv venv -q; uv pip install -q six; .venv/bin/python -c 'import six; print(six.__file__)'
            python3 -m venv pipenv; pipenv/bin/pip install -q --disable-pip-version-check six; echo pip
            npm config get cache; readlink $GRADLE_USER_HOME/wrapper/dists $GRADLE_USER_HOME/caches/modules-2/files-2.1""", 90)
        assert result.returncode == 0 and result.stdout.startswith("true\n") and all(line in result.stdout for line in ("bun true\n", "yarn true\n", "deno true\n", "pip\n")), result.stdout + result.stderr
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


def test_delete_removes_the_gradle_folder_and_keeps_git_backups(world, name):
    backups = world.root / "data/krabice/backups" / name
    for file in ("t3-20261230-013320.tar.gz", "t3.part"):
        (backups / file).write_text(MARKER)
    gradle = world.root / "data/krabice/shared/cache/gradle"
    assert (gradle / "krabice" / name).is_dir() and (gradle / "files-2.1").is_dir()
    world.krabice(name, "delete", "--yes")
    assert not (gradle / "krabice" / name).exists() and (gradle / "files-2.1").is_dir()
    left = [file.name for file in backups.iterdir()]
    assert any(file.startswith("alpha-") for file in left) and all(file.endswith(".bundle") for file in left)
