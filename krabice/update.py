"""New versions for all krabice: the base, the agents' programs, and every container."""

from krabice import bundles, containers, podman, settings, tools
from krabice.common import KrabiceError, lock
from krabice.podman import leftover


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
            for problem in containers.newly_closed(name) if changed else []:
                tell(f"Note: {problem}")
        except KrabiceError as error:
            good = False
            tell(f"“{name}” couldn't be updated and keeps its old version:\n  {error}")
    if keep_old:
        tell("The old base is kept, as you asked.")
    elif left := podman.remove_old_bases():
        tell(f"The old base stays, because a krabice still uses it: {', '.join(left)}")
    return good


def update_one(name: str, image: str) -> bool:
    """Start the krabice in a new container from this base. If that fails, it goes back to the old one."""
    with lock(name):
        values, info = settings.load_working(name), podman.inspect(name)
        if not info and not leftover(name, "old", "Did an interrupted command leave an old container?"):
            return False
        was_open = containers.is_open(name, info)
        containers.check_start(name, values)  # if this fails, it keeps running
        containers._stop(name, info)
        try:
            containers.start(name, values, image)
        except KrabiceError as error:
            if was_open:
                raise KrabiceError(f"{error}\n  It is stopped now. Start it with: krabice {name} start") from None
            raise
        if not was_open:
            containers._stop(name)
        return True
