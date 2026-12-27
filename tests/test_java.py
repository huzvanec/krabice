"""Java 21 and 25, alone and together, and what Android makes of it."""

import subprocess
import sys

import pytest
from conftest import SOURCE

CASES = {"old": ["java21"], "new": ["java25"], "both": ["java21", "java25"], "android": ["java21", "java25", "android"]}


@pytest.fixture(scope="module")
def names(world):
    """All four are installed at the same time."""
    names = {case: world.new(case, world.folder(case), opened=False) for case in CASES}
    for case, name in names.items():
        path = world.settings(name)
        path.write_text(path.read_text().replace("bundles = []", f"bundles = {CASES[case]}"))
    world.krabice(names["old"], "bundle", "install", "android", ok=False)  # the licence has to be accepted
    world.krabice(names["old"], "bundle", "install", "android", "--yes")
    world.krabice(names["old"], "bundle", "remove", "android")
    running = [subprocess.Popen([sys.executable, "-B", SOURCE / "bin/krabice", name, "open"], env=world.env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT) for name in names.values()]
    for process in running:
        output = process.communicate(timeout=200)[0]
        assert process.returncode == 0 and "couldn't" not in output, output[-1500:].replace("token=", "")
    return names


@pytest.mark.parametrize("case, version", [("old", 21), ("new", 25), ("both", 25), ("android", 21)])
def test_java(world, names, case, version):
    result = world.agent(names[case], ". /run/krabice/env; java -version; ls -d /usr/lib/jvm/temurin-*; echo home=$JAVA_HOME")
    assert f'openjdk version "{version}.' in result.stderr, result.stderr
    assert f"Temurin-{version}." in result.stderr, result.stderr
    assert [f"temurin-{number}-" in result.stdout for number in (21, 25)] == [
        f"java{number}" in CASES[case] for number in (21, 25)]
    assert ("home=/usr/lib/jvm/temurin-21" in result.stdout) == (case == "android")
