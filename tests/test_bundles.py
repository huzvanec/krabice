"""Bundles that are only installed and used, without anything special. Downloads about 1 GB."""

import pytest


@pytest.fixture(scope="module")
def name(world):
    name = world.new("bundles", world.folder("bundles"), opened=False)
    for key in ("build-tools", "ocr", "documents", "playwright"):
        world.krabice(name, "bundle", "install", key, "--yes", timeout=600)  # large downloads
    world.krabice(name, "open")
    return name


def works(world, name, script):
    result = world.agent(name, f"set -e; . /run/krabice/env; mkdir -p /tmp/try; cd /tmp/try\n{script}")
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_small_tools_are_always_there(world, name):
    assert works(world, name, "touch found.txt; fdfind found; echo 'a: 5' | yq .a; shellcheck --version | head -1") == \
        "found.txt\n5\nShellCheck - shell script analysis tool\n"


def test_build_tools(world, name):
    assert works(world, name, """
        echo '#include <iostream>\nint main() { std::cout << "compiled\\n"; }' > main.cpp
        printf 'cmake_minimum_required(VERSION 3.20)\nproject(x CXX)\nadd_executable(x main.cpp)\n' > CMakeLists.txt
        cmake -B build >/dev/null; make -C build >/dev/null; build/x; pkg-config --version >/dev/null""") == "compiled\n"


def test_ocr_and_conversion(world, name):
    text = works(world, name, """
        magick -size 900x120 xc:white -font Liberation-Sans -pointsize 48 -annotate +20+75 'Příliš žluťoučký kůň' text.png
        tesseract text.png - -l ces --psm 6 2>/dev/null; tesseract --list-langs
        echo '# Title' | pandoc -o a.docx; pandoc -t plain a.docx
        echo 'digraph { a -> b }' | dot -Tsvg > a.svg; rsvg-convert a.svg -o b.png
        magick b.png b.pdf; gs -q -sDEVICE=png16m -o c.png b.pdf; ffmpeg -loglevel error -y -i c.png c.jpg; file c.jpg""")
    assert "žluťoučký" in text and "\neng\n" in text and "Title" in text and "JPEG image" in text


def test_fonts_as_wide_as_those_of_office(world, name):
    assert works(world, name, "fc-match -f '%{family}\\n' Calibri; fc-match -f '%{family}\\n' Cambria") == "Carlito\nCaladea\n"


def test_playwright_cli(world, name):
    text = works(world, name, """
        test "$PLAYWRIGHT_BROWSERS_PATH" != /opt/krabice/playwright/browsers; test -s /opt/krabice/playwright/skill/SKILL.md
        echo '<title>Works</title><h1>Hello</h1>' > index.html; python3 -m http.server 8123 >/dev/null 2>&1 & server=$!
        sleep 1; playwright-cli open http://localhost:8123; playwright-cli screenshot; playwright-cli close; kill $server
        ls /tmp/playwright-cli; ls -a""")
    assert "Page Title: Works" in text and ".png" in text and ".playwright-cli" not in text
    assert world.agent(name, "touch /opt/krabice/playwright/bin/x").returncode != 0
