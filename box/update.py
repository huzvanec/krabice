"""New versions for all boxes: the base, the agents' programs, and every container."""

from box import boxes, podman, settings, templates, tools
from box.common import BoxError, box_data, lock
from box.podman import container, run


def programs() -> list[templates.Template]:
    """Agent programs and other shared tools that box itself installed."""
    found = [templates.load(key) for key in templates.keys()]
    return [template for template in found if template.shared == "read" and template.script and template.shared_folder.exists()]


def update(tell, keep_old: bool = False) -> bool:
    """Update everything. A box where it fails keeps its old container. Returns whether all went well."""
    base = podman.new_base()
    for template in programs():
        tools.renew(template)
        tell(f"{template.name} is up to date.")
    good = True
    for name in settings.names():
        try:
            changed = update_box(name, base)
            tell(f"{name} is updated." if changed else f"{name} was never opened. It starts with the new version.")
        except BoxError as error:
            good = False
            tell(f"{name} couldn't be updated and keeps its old version:\n  {error}")
    if keep_old:
        tell("The old base is kept, as you asked.")
    elif left := podman.remove_old_bases():
        tell(f"The old base stays, because a box still uses it: {', '.join(left)}")
    return good


def update_box(name: str, image: str) -> bool:
    """Replace the container, and check that T3 starts in the new one. Otherwise go back to the old one."""
    with lock(name):
        values, before = settings.load_working(name), podman.inspect(name)
        if not before:
            return False
        was_open, notes, old = boxes.is_open(name, before), boxes.state(name), f"{name}.old"
        boxes._stop(name)
        if run("podman", "container", "exists", container(old)).returncode == 0:  # an update was interrupted
            run("podman", "rm", "--force", "--time", "0", container(old), check="An old container couldn't be removed.")
        saved = tools.back_up_t3(name, boxes.t3_data(name))
        for template in tools.chosen(values):
            tools.fill(template)
        boxes.mount(name, [])
        boxes.ensure_container(name, values, image)
        try:
            boxes.start(name, values)
        except BaseException:
            run("podman", "rm", "--force", "--time", "0", container(name))
            run("podman", "rename", container(old), container(name), check="The old container couldn't be renamed back.")
            tools.restore_t3(saved, boxes.t3_data(name))
            boxes.write_file(box_data(name) / "state.json", boxes.json.dumps(notes))
            raise
        run("podman", "rm", container(old), check="The old container couldn't be removed.")
        if not was_open:
            boxes._stop(name)
        return True
