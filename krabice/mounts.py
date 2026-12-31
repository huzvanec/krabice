"""Connect folders and single files to a krabice, also while it runs.

This file runs on its own inside `podman unshare`, because Podman's mounts exist only there.
A krabice has two hubs: its home, and a folder for tools that it sees as /opt/krabice. A hub is mounted on
itself and shared, so anything mounted below it appears in the running container.

The agent controls the hub's contents. It can plant symbolic links and rename folders, so paths
are opened step by step without following links, and mounts are found in the kernel's own list.
"""

import ctypes
import errno
import json
import os
import re
import stat
import sys

AT_EMPTY_PATH = 0x1000
AT_RECURSIVE = 0x8000
MS_BIND, MS_SHARED = 0x1000, 1 << 20
MNT_DETACH = 2
OPEN_TREE_CLONE = 1
MOVE_FROM_FD, MOVE_TO_FD = 0x04, 0x40
ATTR_RDONLY, ATTR_NOSUID, ATTR_NODEV = 1, 2, 4
NO_MAGICLINKS, NO_SYMLINKS, BENEATH = 0x02, 0x04, 0x08
SYS_OPEN_TREE, SYS_MOVE_MOUNT, SYS_OPENAT2, SYS_MOUNT_SETATTR = 428, 429, 437, 442

done: list[str] = []  # what to show to the owner

libc = ctypes.CDLL(None, use_errno=True)
libc.syscall.restype = ctypes.c_long


def call(result):
    if result < 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))
    return result


def syscall(number, *arguments):
    return call(libc.syscall(ctypes.c_long(number), *arguments))


def open_path(start: int, path: str, resolve: int, kind: int = os.O_DIRECTORY) -> int:
    """Open a folder, or anything if `kind` is 0, refusing any symbolic link on the way."""
    how = (ctypes.c_uint64 * 3)(os.O_PATH | kind | os.O_CLOEXEC, 0, resolve)
    return syscall(SYS_OPENAT2, start, path.encode(), ctypes.byref(how), ctypes.c_size_t(24))


def open_source(path: str, file: bool = False) -> int:
    """A folder, or with `file` an ordinary file. Never the other one, because somebody may have swapped them."""
    source = open_path(-1, path, NO_SYMLINKS | NO_MAGICLINKS, 0 if file else os.O_DIRECTORY)
    if file and not stat.S_ISREG(os.fstat(source).st_mode):
        os.close(source)
        raise OSError(errno.EINVAL, "it isn't an ordinary file")
    return source


def open_inside(hub: str, relative: str, create: bool) -> int:
    """Open a folder below the hub, creating missing parts."""
    current = open_source(hub)
    for part in relative.split("/"):
        try:
            following = open_path(current, part, NO_SYMLINKS | BENEATH)
        except FileNotFoundError:
            if not create:
                raise
            os.mkdir(part, 0o755, dir_fd=current)
            following = open_path(current, part, NO_SYMLINKS | BENEATH)
        os.close(current)
        current = following
    return current


def open_file_inside(hub: str, relative: str) -> int:
    """Open a file below the hub, where another file can be mounted. A missing one is created, empty."""
    folder, name = os.path.split(relative)
    parent = open_inside(hub, folder, create=True)
    try:
        try:
            os.close(os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_CLOEXEC, 0o644, dir_fd=parent))
        except FileExistsError:
            pass
        return open_path(parent, name, NO_SYMLINKS | BENEATH, 0)
    finally:
        os.close(parent)


def mounted(below: str, process: int | str = "self") -> list[dict]:
    """All mounts at or below a folder, in the order they were made, as this or another process sees them.
    `root` is what is mounted there, as a path in the file system of `device`."""
    found = []
    with open(f"/proc/{process}/mountinfo") as file:
        for line in file:
            fields = line.split()
            root, point = (re.sub(r"\\(\d{3})", lambda code: chr(int(code[1], 8)), field) for field in fields[3:5])
            if point == below or below == "/" or point.startswith(below + "/"):
                found.append({"path": point, "readonly": "ro" in fields[5].split(","), "device": fields[2], "root": root})
    return found


def sources(below: str, process: int) -> list[dict]:
    """What another process has mounted at or below a folder: each with its path on the computer, its target and its access."""
    found, here = [], mounted("/")
    for mount in mounted(below, process):
        root = mount["root"].removesuffix("//deleted")  # the kernel adds it when the file was replaced, such as by an update
        paths = [os.path.normpath(os.path.join(place["path"], os.path.relpath(root, place["root"]))) for place in here
                 if place["device"] == mount["device"] and os.path.commonpath([root, place["root"]]) == place["root"]]
        if paths:
            found.append({"path": next(filter(os.path.exists, paths), paths[0]), "target": mount["path"], "readonly": mount["readonly"]})
    return found


def unmount(path: str) -> None:
    place = open_path(-1, path, NO_SYMLINKS | NO_MAGICLINKS, 0)
    try:
        call(libc.umount2(f"/proc/self/fd/{place}".encode(), MNT_DETACH))
        done.append(f"unmount {path}")
    finally:
        os.close(place)


def identity(path: str, file: bool):
    opened = open_source(path, file)
    try:
        status = os.fstat(opened)
        return status.st_dev, status.st_ino
    finally:
        os.close(opened)


def connect(hub: str, relative: str, source: str, readonly: bool, file: bool) -> None:
    origin = open_source(source, file)
    target = open_file_inside(hub, relative) if file else open_inside(hub, relative, create=True)
    tree = syscall(SYS_OPEN_TREE, origin, b"", OPEN_TREE_CLONE | AT_EMPTY_PATH | AT_RECURSIVE | os.O_CLOEXEC)
    # Set the rights before the krabice can see it, so there is no writable moment.
    rights = ATTR_NOSUID | ATTR_NODEV | (ATTR_RDONLY if readonly else 0)
    attributes = (ctypes.c_uint64 * 4)(rights, 0, 0, 0)
    syscall(SYS_MOUNT_SETATTR, tree, b"", AT_EMPTY_PATH | AT_RECURSIVE, ctypes.byref(attributes), ctypes.c_size_t(32))
    syscall(SYS_MOVE_MOUNT, tree, b"", target, b"", MOVE_FROM_FD | MOVE_TO_FD)
    done.append(f"mount {source} at {hub}/{relative} ({'read-only' if readonly else 'writable'})")
    for descriptor in (origin, target, tree):
        os.close(descriptor)


def explain(error: OSError, path: str) -> str:
    if error.errno == errno.ELOOP:
        return f"{path} is now a symbolic link or lies behind one, so it wasn't connected."
    if error.errno == errno.ENOENT:
        return f"{path} doesn't exist any more."
    return f"{path} couldn't be connected: {error.strerror}."


def apply(hub: str, seen_as: str, folders: list[dict], own: list[str] = (), keep: list[str] = ()) -> list[str]:
    """Make the mounts below the hub match the wanted folders. Returns the problems.

    The krabice sees the hub as `seen_as`, and each folder at its `target`. One with `file` is a single file.
    What is mounted at a target in `keep` stays as it is.
    """
    if not any(mount["path"] == hub for mount in mounted(hub)):
        call(libc.mount(hub.encode(), hub.encode(), None, MS_BIND, None))
        call(libc.mount(None, hub.encode(), None, MS_SHARED, None))
        done.append(f"mount {hub} on itself, so folders can be added while the krabice runs")
    for path in own:  # folders the container itself needs to find in the home
        os.close(open_inside(hub, os.path.relpath(path, seen_as), create=True))

    problems, wanted = [], {}
    for folder in folders:
        file = folder.get("file", False)
        try:
            wanted[hub + "/" + os.path.relpath(folder["target"], seen_as)] = (
                identity(folder["path"], file), folder["readonly"], folder["path"], file)
        except OSError as error:
            problems.append(explain(error, folder["path"]))

    # Remove what is wrong, and everything inside it, and what lies on top of a folder to be added.
    present = [mount for mount in mounted(hub) if mount["path"] != hub]
    tops = {mount["path"]: mount for mount in present if mount["path"] in wanted}
    kept = {hub + "/" + os.path.relpath(target, seen_as) for target in keep} - set(wanted)
    correct = {mount["path"] for mount in present if mount["path"] in kept}
    for path, (what, readonly, _, file) in wanted.items():
        mount = tops.get(path)
        try:
            if mount and mount["readonly"] == readonly and identity(path, file) == what:
                correct.add(path)
        except OSError:
            pass

    def inside(path, others):
        return any(path.startswith(other + "/") for other in others)

    bad = {m["path"] for m in present if m["path"] not in correct and not inside(m["path"], correct)}
    bad |= {path for path in wanted if path not in correct}
    correct = {path for path in correct if not inside(path, bad)}
    for mount in reversed(present):
        path = mount["path"]
        if path in bad or inside(path, bad):
            try:
                unmount(path)
            except OSError:
                pass  # it went away together with its parent
    left = [m["path"] for m in mounted(hub) if m["path"] in bad and m["path"] != hub]
    problems += [f"{path} couldn't be disconnected." for path in left]

    for path, (_, readonly, source, file) in sorted(wanted.items(), key=lambda item: item[0].split("/")):
        if path not in correct and path not in left:
            try:
                connect(hub, os.path.relpath(path, hub), source, readonly, file)
            except OSError as error:
                problems.append(explain(error, source))
    return problems


def clear(folder: str) -> list[str]:
    """Remove every mount at or below a folder. Returns what is left."""
    for _ in range(3):
        for mount in reversed(mounted(folder)):
            try:
                unmount(mount["path"])
            except OSError:
                pass
    return [mount["path"] for mount in mounted(folder)]


if __name__ == "__main__":
    request = json.load(sys.stdin)
    if "clear" in request:
        problems = clear(request["clear"])
    else:
        problems = [problem for hub in request["hubs"] for problem in apply(**hub)]
    json.dump({"problems": problems, "done": done}, sys.stdout)
