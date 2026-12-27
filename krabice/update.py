"""New versions for all krabice: the base, the agents' programs, and every container."""

from krabice import bundles, containers, podman, settings, tools
from krabice.common import KrabiceError, data_folder, lock
from krabice.podman import container, leftover, run


def programs() -> list[bundles.Bundle]:
    """Agent programs and other shared tools that krabice itself installed."""
    found = [bundles.load(key) for key in bundles.keys()]
    return [bundle for bundle in found if bundle.shared == "read" and bundle.script and bundle.shared_folder.exists()]


def update(tell, keep_old: bool = False) -> bool:
    """Update everything. A krabice where it fails keeps its old container. Returns whether all went well."""
    base = podman.new_base(tell)
    for bundle in programs():
        tools.renew(bundle)
        tell(f"{bundle.name} is up to date.")
    good = True
    for name in settings.names():
        try:
            changed = update_one(name, base)
            tell(f"“{name}” is updated." if changed else f"“{name}” was never opened. It starts with the new version.")
        except KrabiceError as error:
            good = False
            tell(f"“{name}” couldn't be updated and keeps its old version:\n  {error}")
    if keep_old:
        tell("The old base is kept, as you asked.")
    elif left := podman.remove_old_bases():
        tell(f"The old base stays, because a krabice still uses it: {', '.join(left)}")
    return good


def update_one(name: str, image: str) -> bool:
    """Replace the container, and check that T3 starts in the new one. Otherwise go back to the old one."""
    with lock(name):
        values, before = settings.load_working(name), podman.inspect(name)
        if not before:
            return False
        was_open, notes, old = containers.is_open(name, before), containers.state(name), f"{name}.old"
        containers._stop(name)
        if leftover(name, "old", "Did an interrupted update leave an old container?"):
            run("podman", "rm", "--force", "--time", "0", container(old), why="Remove it, because a newer one replaced it", check="An old container couldn't be removed.")
        saved = tools.back_up_t3(name, containers.t3_data(name))
        for bundle in tools.chosen(values):
            tools.fill(bundle)
        containers.mount(name, [])
        containers.ensure_container(name, values, image)
        try:
            containers.start(name, values)
            containers.check_t3_data(name)
        except BaseException:
            run("podman", "rm", "--force", "--time", "0", container(name), why=f"The new container of “{name}” doesn't work. Remove it")
            run("podman", "rename", container(old), container(name), why="Go back to the old container",
                check="The old container couldn't be renamed back.")
            tools.restore_t3(saved, containers.t3_data(name))
            containers.write_file(data_folder(name) / "state.json", containers.json.dumps(notes), f"Remember what the old container of “{name}” has")
            raise
        run("podman", "rm", container(old), why=f"“{name}” works with its new container, so the old one can go", check="The old container couldn't be removed.")
        if not was_open:
            containers._stop(name)
        return True
