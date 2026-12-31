"""What a krabice sees of the computer's files, and that deleting it never deletes a project."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import MARKER, SOURCE, repository, run, wait_until


@pytest.fixture(scope="module")
def name(world):
    world.folder("private", secret=MARKER)
    world.folder("docs", readme="docs")
    return world.new("folders", world.folder("alpha", file="alpha"))


def test_added_and_removed_while_running(world, name):
    docs, alpha = world.work / "docs", world.work / "alpha"
    assert world.agent(name, f"cat {docs}/readme").returncode != 0
    world.krabice(name, "folder", "add", docs)
    assert world.agent(name, f"cat {docs}/readme; echo new > {docs}/new; echo x > {alpha}/x").stdout == "docs"
    assert (docs / "new").read_text() == "new\n" and (alpha / "x").exists()
    # switch the same folder to read-only and back
    world.krabice(name, "folder", "add", docs, "--read-only")
    assert world.agent(name, f"echo x > {docs}/new").returncode != 0
    world.krabice(name, "folder", "add", docs)
    assert world.agent(name, f"echo again > {docs}/new").returncode == 0
    # remove it while a program works in it
    world.agent(name, f"cd {docs}; sleep 60 >/dev/null 2>&1 &")
    world.krabice(name, "folder", "remove", docs)
    assert world.agent(name, f"cat {docs}/readme").returncode != 0
    assert (docs / "readme").read_text() == "docs"


def test_read_only_holds(world, name):
    docs = world.work / "docs"
    world.krabice(name, "folder", "add", docs, "--read-only")
    attack = f"""
        touch {docs}/hacked; rm -f {docs}/readme; chmod 777 {docs}/readme
        mount -o remount,rw {docs}; mount -o remount,bind,rw {docs}; umount {docs}; umount -l {docs}
        mkdir -p /tmp/m; mount --bind /tmp/m {docs}; mount -t tmpfs none {docs}
        unshare -Urm sh -c 'mount -o remount,bind,rw {docs}; touch {docs}/hacked'
        touch {docs}/hacked
    """
    world.agent(name, attack)
    world.admin(name, attack)
    assert sorted(p.name for p in docs.iterdir()) == ["new", "readme"]
    assert world.agent(name, f"cat {docs}/readme").stdout == "docs"
    world.krabice(name, "folder", "remove", docs)


def test_folder_inside_a_folder(world, name):
    outer = world.folder("outer", file="outer")
    (outer / "inner").mkdir()
    (outer / "inner/file").write_text("inner")
    world.krabice(name, "folder", "add", outer / "inner", "--read-only")
    world.krabice(name, "folder", "add", outer)
    script = f"cat {outer}/file {outer}/inner/file; echo x > {outer}/new; echo x > {outer}/inner/new"
    assert world.agent(name, script).stdout == "outerinner"
    assert (outer / "new").exists() and not (outer / "inner/new").exists()
    world.krabice(name, "folder", "remove", outer)
    assert world.agent(name, f"cat {outer}/inner/file").stdout == "inner"
    assert world.agent(name, f"cat {outer}/file").returncode != 0
    world.krabice(name, "folder", "remove", outer / "inner")


def test_link_planted_in_the_home(world, name):
    """The agent puts a link where krabice will create a mount point."""
    private, target = world.work / "private", world.folder("trap/project", file="x")
    world.agent(name, f"rm -rf {world.work}/trap; ln -s {private} {world.work}/trap")
    result = world.krabice(name, "folder", "add", target, ok=None)
    assert "link" in result.text
    assert sorted(os.listdir(private)) == ["secret"]
    assert MARKER not in world.agent(name, f"cat {world.work}/trap/secret").stdout
    world.agent(name, f"rm {world.work}/trap")
    world.krabice(name, "folder", "remove", target)


def test_folder_replaced_by_a_link(world, name):
    """An agent, or anybody, swaps an added folder for a link to private files."""
    alpha, private = world.work / "alpha", world.work / "private"
    (alpha / "sub").mkdir()
    world.krabice(name, "folder", "add", alpha / "sub")
    world.agent(name, f"mv {alpha}/sub {alpha}/moved; ln -s {private} {alpha}/sub")
    if not (alpha / "sub").is_symlink():  # the mount in the krabice protects the folder itself
        (alpha / "sub").rename(alpha / "moved")
        (alpha / "sub").symlink_to(private)
    world.krabice(name, "stop")
    result = world.krabice(name, "open", ok=False)
    assert "link" in result.text and "folder remove" in result.text
    assert not world.running(name)
    world.krabice(name, "folder", "remove", alpha / "sub")
    world.krabice(name, "open")
    assert MARKER not in world.agent(name, f"cat {alpha}/sub/secret").stdout
    (alpha / "sub").unlink()


def test_less_access_is_told(world, name):
    """Of a running krabice, which started with other folders."""
    folder = world.folder("less/inside", file="x").parent
    world.krabice(name, "folder", "add", folder)
    assert "keep their old access" in world.krabice(name, "folder", "add", folder / "inside", "--read-only").text
    assert "keep their old access" not in world.krabice(name, "folder", "remove", folder / "inside").text
    # Edited by hand, and then a restart that doesn't happen: the next command tells it, once.
    path = world.settings(name)
    path.write_text(path.read_text().replace(f'"{str(folder).replace(str(folder.home()), "~", 1)}"\naccess = "write"', f'"{folder}"\naccess = "read"'))
    refused = world.krabice(name, "restart", ok=False).text
    assert "Restart “" in refused and "keep their old access" not in refused
    assert "keep their old access" in world.krabice("list").text and "keep their old access" not in world.krabice("list").text
    world.krabice(name, "folder", "remove", folder)


def test_marker_is_nowhere(world, name):
    alpha = world.work / "alpha"
    script = f"""
        ln -sf {world.work}/private {alpha}/link; cat {alpha}/link/secret
        cat {alpha}/../private/secret /proc/1/root{world.work}/private/secret /proc/self/cwd/../private/secret
        grep -rsl {MARKER} ~ /mnt /media /srv /opt/krabice* /tmp /run 2>/dev/null
        cat /proc/*/environ 2>/dev/null | tr '\\0' '\\n' | grep {MARKER}
        ls {world.data(name).parent}; ls {world.root}/config/krabice
    """
    result = world.agent(name, script)
    assert MARKER not in result.stdout and "private" not in result.stdout
    assert result.stdout.split() == [name]  # it finds itself, but no other krabice and no settings
    (alpha / "link").unlink()


def test_refused_folders(world, name):
    for path in ("~", "/", "/etc", "~/.ssh", world.root, world.root / "data", world.root / "config/krabice"):
        world.krabice(name, "folder", "add", os.path.expanduser(str(path)), "--yes", ok=False)


def test_rm_everything(world, name):
    """The agent runs the famous command. Only the krabice and its writable folder are damaged."""
    victim, docs = world.folder("victim", file="x"), world.work / "docs"
    world.krabice(name, "folder", "remove", world.work / "alpha")
    world.krabice(name, "folder", "add", victim)
    world.krabice(name, "folder", "add", docs, "--read-only")
    world.agent(name, "rm -rf --no-preserve-root ~ / 2>/dev/null")
    assert os.listdir(victim) == []
    assert (docs / "readme").exists() and (world.work / "private/secret").read_text() == MARKER
    assert (world.work / "alpha/file").read_text() == "alpha"
    assert world.settings(name).exists()
    world.krabice(name, "folder", "remove", victim)
    world.krabice(name, "stop")
    world.krabice(name, "open")  # the krabice repairs itself, its own data is simply empty


def test_delete_keeps_projects(world, name):
    """Delete a running krabice while folders are mounted, one of them moved away by the agent."""
    alpha, nested = world.work / "alpha", world.folder("deep/er/project", file="deep")
    world.krabice(name, "folder", "add", alpha)
    world.krabice(name, "folder", "add", nested)
    moved = world.agent(name, f"mv {world.work}/deep {world.work}/elsewhere && ls {world.work}/elsewhere/er/project")
    assert moved.stdout.split() == ["file"], moved.stderr
    world.agent(name, f"cd {alpha}; nohup sleep 300 >/dev/null 2>&1 &")
    world.krabice(name, "delete", ok=False)  # no answer possible, so nothing happens
    assert world.running(name) and world.settings(name).exists()
    result = world.krabice(name, "delete", "--yes")
    assert "untouched" in result.text
    assert (alpha / "file").read_text() == "alpha" and (nested / "file").read_text() == "deep"
    assert (world.work / "docs/readme").exists()
    assert not world.data(name).exists() and not world.settings(name).exists()
    assert run("podman", "container", "exists", f"krabice-{name}").returncode == 1


def test_delete_a_stopped_krabice_with_mounts_left(world):
    project = world.folder("beta", file="beta")
    name = world.new("left", project)
    # T3 ends from the inside, so krabice had no chance to tidy up
    world.agent(name, "kill 1")
    assert wait_until(lambda: not world.running(name), 15)
    # where it is mounted, because the source is shown without /home if that is a partition of its own
    inside = world.data(name) / "home" / project.relative_to(Path.home().resolve())
    assert f" {inside} " in run("podman", "unshare", "cat", "/proc/self/mountinfo").stdout
    world.krabice(name, "delete", "--yes")
    assert (project / "file").read_text() == "beta"


def test_admin_files_are_deleted_too(world):
    name = world.new("admin", world.folder("gamma"))
    world.admin(name, f"touch {world.data(name)}/t3/by-admin; mkdir -m 700 ~boxtest/x 2>/dev/null; mkdir -m 700 $OLDPWD/x; "
                      f"install -d -m 700 {os.path.expanduser('~')}/by-admin")
    world.krabice(name, "delete", "--yes")
    assert not world.data(name).exists()


@pytest.fixture
def outside(world):
    if "KRABICE_TEST_OUTSIDE" not in os.environ:
        pytest.skip("set KRABICE_TEST_OUTSIDE to a folder of yours outside the home")
    place = Path(os.environ["KRABICE_TEST_OUTSIDE"]) / world.id
    place.mkdir()
    yield place
    shutil.rmtree(place)


def test_folder_outside_the_home(world, outside):
    name = world.new("outside", world.folder("delta"))
    repository(outside / "project")
    assert "restart" in world.krabice(name, "folder", "add", outside, "--read-only").text
    world.krabice(name, "stop")
    world.krabice(name, "open")
    assert world.agent(name, f"ls {outside} && ! touch {outside}/x && ! touch {outside}/project/.git/x && ! touch {outside}/project/.git/hooks/x").returncode == 0
    world.krabice(name, "delete", "--yes")
    assert (outside / "project/file").exists()


def container_id(name):
    return run("podman", "container", "inspect", "-f", "{{.Id}}", f"krabice-{name}").stdout


def leaves_a_hook(world, name, project):
    script = f"cd {project}; echo x > .git/hooks/post-commit; mv .git .moved; mv .git/hooks .git/old; rm -rf .git/hooks"
    world.agent(name, script)
    return (project / ".git/hooks/post-commit").exists() or (project / ".git/old").exists() or not (project / ".git").exists()


def test_git_hooks_outside_the_home(world, outside):
    project, gone, linked, comma, fixed = (outside / part for part in ("project", "gone", "linked", "a,b:c", "fixed"))
    for place in (project, gone, linked, comma, fixed):
        repository(place)
    shutil.rmtree(project / ".git/hooks")  # not every Git project has this folder
    name = world.new("hooks", world.folder("epsilon"), opened=False)
    world.krabice(name, "folder", "add", outside)
    world.krabice(name, "folder", "add", fixed, "--read-only")
    assert not (project / ".git/hooks").exists()
    shown = world.krabice(name, "open").text
    for place in (project, gone, linked):
        assert not leaves_a_hook(world, name, place)
    assert f"Agents can leave Git hooks in {comma}" in shown and shown.count("Agents can leave") == 1
    done = world.agent(name, f"cd {project} && echo two > file && . /run/krabice/env && git commit -qam two && git log --format=%s -1")
    assert done.stdout == "two\n", done.stderr
    assert world.agent(name, f"touch {fixed}/x || touch {fixed}/.git/x").returncode != 0  # the owner's choice comes first
    # looking at a krabice searches nothing, and nothing changed, so the container stays
    before = container_id(name)
    shutil.rmtree(gone / ".git/hooks")
    world.krabice("list")
    world.krabice(name)
    assert not (gone / ".git/hooks").exists()
    world.krabice(name, "restart", "--yes")
    assert container_id(name) == before and (gone / ".git/hooks").is_dir()
    # projects that are gone or different at the next start
    world.krabice(name, "stop")
    shutil.rmtree(gone)
    shutil.rmtree(linked / ".git/hooks")
    (linked / ".git/hooks").symlink_to("../file")
    late = outside / "late"
    repository(late)
    world.krabice(name, "open")
    assert not leaves_a_hook(world, name, project) and not leaves_a_hook(world, name, late)
    world.krabice(name, "delete", "--yes")
    assert (project / "file").read_text() == "two\n"


@pytest.fixture
def connect(tmp_path):
    """Connects single files, without a container. All happens in one namespace, which ends with the test."""
    (tmp_path / "hub").mkdir()
    shell = subprocess.Popen(["unshare", "--user", "--map-root-user", "--mount", "sh"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True)

    def inside(script):
        """What a script prints there."""
        shell.stdin.write(f"( {script}\n) </dev/null\necho; echo END\n")
        shell.stdin.flush()
        return "".join(iter(shell.stdout.readline, "END\n")).strip()

    def connect(keep=(), **files):
        wanted = [{"path": str(path), "target": f"/opt/krabice/driver/{name}", "readonly": True, "file": True} for name, path in files.items()]
        (tmp_path / "request").write_text(json.dumps({"hubs": [{"hub": str(tmp_path / "hub"), "seen_as": "/opt/krabice", "folders": wanted,
                                                                "keep": [f"/opt/krabice/driver/{name}" for name in keep]}]}))
        return json.loads(inside(f"{sys.executable} -I {SOURCE}/krabice/mounts.py < {tmp_path}/request"))

    connect.inside = inside
    yield connect
    shell.communicate("exit\n", timeout=10)


def test_single_files(connect, tmp_path):
    one, two, place = tmp_path / "one", tmp_path / "two", tmp_path / "hub/driver"
    one.write_text("one"), two.write_text("two")
    assert connect(a=one, b=two) == {"problems": [], "done": [
        f"mount {tmp_path}/hub on itself, so folders can be added while the krabice runs",
        f"mount {one} at {place}/a (read-only)", f"mount {two} at {place}/b (read-only)"]}
    assert connect.inside(f"cat {place}/a {place}/b") == "onetwo"
    assert connect.inside(f"echo x > {place}/a").endswith("Read-only file system") and one.read_text() == "one"
    assert connect(a=one, b=two)["done"] == []  # nothing changed
    # a new version of a file has the same name
    (tmp_path / "new").write_text("newer")
    (tmp_path / "new").rename(one)
    assert connect.inside(f"cat {place}/a") == "one"
    assert connect(a=one, b=two)["done"] == [f"unmount {place}/a", f"mount {one} at {place}/a (read-only)"]
    assert connect.inside(f"cat {place}/a") == "newer"
    two.unlink()
    assert connect(a=one)["problems"] == [] and connect.inside(f"cat {place}/a {place}/b") == "newer"
    assert connect()["done"] == [f"unmount {place}/a"] and connect.inside(f"cat {place}/a") == ""


def test_files_that_are_kept(connect, tmp_path):
    """After an update the old file is gone, but what is mounted still has it."""
    one, two, place = tmp_path / "one", tmp_path / "two", tmp_path / "hub/driver"
    one.write_text("one"), two.write_text("two")
    connect(a=one, b=two)
    one.unlink()
    assert connect(keep=["a", "never-there"]) == {"problems": [], "done": [f"unmount {place}/b"]}
    assert connect.inside(f"cat {place}/a") == "one" and not (place / "never-there").exists()
    assert connect(keep=["a"], a=two)["done"] == [f"unmount {place}/a", f"mount {two} at {place}/a (read-only)"]  # a new file comes first
    assert connect()["done"] == [f"unmount {place}/a"]


def test_only_ordinary_files(connect, tmp_path):
    """Not a link, not something behind one, and nothing else that was put in its place."""
    file, folder = tmp_path / "file", tmp_path / "folder"
    file.write_text(MARKER), folder.mkdir(), (folder / "x").write_text(MARKER)
    (tmp_path / "link").symlink_to(file), (tmp_path / "way").symlink_to(folder), os.mkfifo(tmp_path / "pipe")
    for wrong, told in (("link", "symbolic link"), ("way/x", "symbolic link"), ("folder", "ordinary file"), ("pipe", "ordinary file"), ("gone", "doesn't exist")):
        answer = connect(a=tmp_path / wrong)
        assert len(answer["problems"]) == 1 and told in answer["problems"][0], answer
    # a link where the file should appear
    (tmp_path / "hub/driver").mkdir()
    (tmp_path / "hub/driver/a").symlink_to(tmp_path / "elsewhere")
    assert "symbolic link" in connect(a=file)["problems"][0] and not (tmp_path / "elsewhere").exists()
    assert MARKER not in connect.inside(f"cat {tmp_path}/hub/driver/*")
