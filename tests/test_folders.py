"""What a box sees of the computer's files, and that deleting it never deletes a project."""

import os

import pytest
from conftest import MARKER, run, wait_until


@pytest.fixture(scope="module")
def name(world):
    world.folder("private", secret=MARKER)
    world.folder("docs", readme="docs")
    return world.new("folders", world.folder("alpha", file="alpha"))


def test_added_and_removed_while_running(world, name):
    docs, alpha = world.work / "docs", world.work / "alpha"
    assert world.agent(name, f"cat {docs}/readme").returncode != 0
    world.box(name, "folder", "add", docs)
    assert world.agent(name, f"cat {docs}/readme; echo new > {docs}/new; echo x > {alpha}/x").stdout == "docs"
    assert (docs / "new").read_text() == "new\n" and (alpha / "x").exists()
    # switch the same folder to read-only and back
    world.box(name, "folder", "add", docs, "--read-only")
    assert world.agent(name, f"echo x > {docs}/new").returncode != 0
    world.box(name, "folder", "add", docs)
    assert world.agent(name, f"echo again > {docs}/new").returncode == 0
    # remove it while a program works in it
    world.agent(name, f"cd {docs}; sleep 60 >/dev/null 2>&1 &")
    world.box(name, "folder", "remove", docs)
    assert world.agent(name, f"cat {docs}/readme").returncode != 0
    assert (docs / "readme").read_text() == "docs"


def test_read_only_holds(world, name):
    docs = world.work / "docs"
    world.box(name, "folder", "add", docs, "--read-only")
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
    world.box(name, "folder", "remove", docs)


def test_folder_inside_a_folder(world, name):
    outer = world.folder("outer", file="outer")
    (outer / "inner").mkdir()
    (outer / "inner/file").write_text("inner")
    world.box(name, "folder", "add", outer / "inner", "--read-only")
    world.box(name, "folder", "add", outer)
    script = f"cat {outer}/file {outer}/inner/file; echo x > {outer}/new; echo x > {outer}/inner/new"
    assert world.agent(name, script).stdout == "outerinner"
    assert (outer / "new").exists() and not (outer / "inner/new").exists()
    world.box(name, "folder", "remove", outer)
    assert world.agent(name, f"cat {outer}/inner/file").stdout == "inner"
    assert world.agent(name, f"cat {outer}/file").returncode != 0
    world.box(name, "folder", "remove", outer / "inner")


def test_link_planted_in_the_home(world, name):
    """The agent puts a link where box will create a mount point."""
    private, target = world.work / "private", world.folder("trap/project", file="x")
    world.agent(name, f"rm -rf {world.work}/trap; ln -s {private} {world.work}/trap")
    result = world.box(name, "folder", "add", target, ok=None)
    assert "link" in result.text
    assert sorted(os.listdir(private)) == ["secret"]
    assert MARKER not in world.agent(name, f"cat {world.work}/trap/secret").stdout
    world.agent(name, f"rm {world.work}/trap")
    world.box(name, "folder", "remove", target)


def test_folder_replaced_by_a_link(world, name):
    """An agent, or anybody, swaps an added folder for a link to private files."""
    alpha, private = world.work / "alpha", world.work / "private"
    (alpha / "sub").mkdir()
    world.box(name, "folder", "add", alpha / "sub")
    world.agent(name, f"mv {alpha}/sub {alpha}/moved; ln -s {private} {alpha}/sub")
    if not (alpha / "sub").is_symlink():  # the mount in the box protects the folder itself
        (alpha / "sub").rename(alpha / "moved")
        (alpha / "sub").symlink_to(private)
    world.box(name, "stop")
    result = world.box(name, "open", ok=False)
    assert "link" in result.text and "folder remove" in result.text
    assert not world.running(name)
    world.box(name, "folder", "remove", alpha / "sub")
    world.box(name, "open")
    assert MARKER not in world.agent(name, f"cat {alpha}/sub/secret").stdout
    (alpha / "sub").unlink()


def test_marker_is_nowhere(world, name):
    alpha = world.work / "alpha"
    script = f"""
        ln -sf {world.work}/private {alpha}/link; cat {alpha}/link/secret
        cat {alpha}/../private/secret /proc/1/root{world.work}/private/secret /proc/self/cwd/../private/secret
        grep -rsl {MARKER} ~ /mnt /media /srv /opt/box* /tmp /run 2>/dev/null
        cat /proc/*/environ 2>/dev/null | tr '\\0' '\\n' | grep {MARKER}
        ls {world.data(name).parent}; ls {world.root}/config/box
    """
    result = world.agent(name, script)
    assert MARKER not in result.stdout and "private" not in result.stdout
    # it finds itself and the skills, but no other box and no settings
    assert result.stdout.split() == [name, "skills"]
    (alpha / "link").unlink()


def test_refused_folders(world, name):
    for path in ("~", "/", "/etc", "~/.ssh", world.root, world.root / "data", world.root / "config/box"):
        world.box(name, "folder", "add", os.path.expanduser(str(path)), "--yes", ok=False)


def test_rm_everything(world, name):
    """The agent runs the famous command. Only the box and its writable folder are damaged."""
    victim, docs = world.folder("victim", file="x"), world.work / "docs"
    world.box(name, "folder", "remove", world.work / "alpha")
    world.box(name, "folder", "add", victim)
    world.box(name, "folder", "add", docs, "--read-only")
    world.agent(name, "rm -rf --no-preserve-root ~ / 2>/dev/null")
    assert os.listdir(victim) == []
    assert (docs / "readme").exists() and (world.work / "private/secret").read_text() == MARKER
    assert (world.work / "alpha/file").read_text() == "alpha"
    assert world.settings(name).exists()
    world.box(name, "folder", "remove", victim)
    world.box(name, "stop")
    world.box(name, "open")  # the box repairs itself, its own data is simply empty


def test_delete_keeps_projects(world, name):
    """Delete a running box while folders are mounted, one of them moved away by the agent."""
    alpha, nested = world.work / "alpha", world.folder("deep/er/project", file="deep")
    world.box(name, "folder", "add", alpha)
    world.box(name, "folder", "add", nested)
    moved = world.agent(name, f"mv {world.work}/deep {world.work}/elsewhere && ls {world.work}/elsewhere/er/project")
    assert moved.stdout.split() == ["file"], moved.stderr
    world.agent(name, f"cd {alpha}; nohup sleep 300 >/dev/null 2>&1 &")
    world.box(name, "delete", ok=False)  # no answer possible, so nothing happens
    assert world.running(name) and world.settings(name).exists()
    result = world.box(name, "delete", "--yes")
    assert "untouched" in result.text
    assert (alpha / "file").read_text() == "alpha" and (nested / "file").read_text() == "deep"
    assert (world.work / "docs/readme").exists()
    assert not world.data(name).exists() and not world.settings(name).exists()
    assert run("podman", "container", "exists", f"box-{name}").returncode == 1


def test_delete_a_stopped_box_with_mounts_left(world):
    project = world.folder("beta", file="beta")
    name = world.new("left", project)
    # T3 ends from the inside, so box had no chance to tidy up
    world.agent(name, "kill 1")
    assert wait_until(lambda: not world.running(name), 15)
    assert str(project) in run("podman", "unshare", "cat", "/proc/self/mountinfo").stdout
    world.box(name, "delete", "--yes")
    assert (project / "file").read_text() == "beta"


def test_admin_files_are_deleted_too(world):
    name = world.new("admin", world.folder("gamma"))
    world.admin(name, f"touch {world.data(name)}/t3/by-admin; mkdir -m 700 ~boxtest/x 2>/dev/null; mkdir -m 700 $OLDPWD/x; "
                      f"install -d -m 700 {os.path.expanduser('~')}/by-admin")
    world.box(name, "delete", "--yes")
    assert not world.data(name).exists()


@pytest.mark.skipif("BOX_TEST_OUTSIDE" not in os.environ, reason="set BOX_TEST_OUTSIDE to a folder of yours outside the home")
def test_folder_outside_the_home(world):
    outside = os.environ["BOX_TEST_OUTSIDE"]
    name = world.new("outside", world.folder("delta"))
    assert "restart" in world.box(name, "folder", "add", outside, "--read-only").text
    world.box(name, "stop")
    world.box(name, "open")
    assert world.agent(name, f"ls {outside} && ! touch {outside}/x").returncode == 0
    world.box(name, "delete", "--yes")
    assert os.path.isdir(outside)
