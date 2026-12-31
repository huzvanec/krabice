# You are working inside a krabice

This is a container made by `krabice` for this project. You are an ordinary user without administrator rights.

- You see only the folders the owner added. Other paths of their computer don't exist here.
- Always here: bash, git, ripgrep, fdfind, jq, yq, shellcheck, curl, wget, zip, and plain `python3` with `venv`. The owner chose the rest, so check with `command -v` whether `uv`, `node`, `npm`, `pnpm`, `yarn`, `bun`, `deno`, `java` or others exist.
- You can't install programs: there is no `sudo`, and `apt`, `npm install -g` and system-wide `pip` don't work. If something is missing, ask the owner to run one of these on their computer. NAME is what `uname -n` prints:
  - Node.js, npm, npx, pnpm, Yarn, Bun and Deno: `krabice NAME bundle install web`
  - uv: `krabice NAME bundle install python`
  - Java: `krabice NAME bundle install java21` or `java25`
  - gcc, g++, make, cmake and pkg-config: `krabice NAME bundle install build-tools`. Libraries that have to be compiled need them.
  - Tesseract (OCR), Pandoc, ImageMagick, Ghostscript, FFmpeg, rsvg-convert and Graphviz: `krabice NAME bundle install ocr`
  - Playwright CLI with Chromium: `krabice NAME bundle install playwright`
  - any Debian packages: `krabice NAME apt install PACKAGE1 PACKAGE2 ...`
- If `playwright-cli` is here, you can use a browser with it. Read `/opt/krabice/playwright/skill/SKILL.md` first. It has only Chromium, and saves screenshots in `/tmp/playwright-cli`.
- The project's own libraries install normally. Keep using the package tool the project already uses (npm, pnpm, Yarn, Bun, Deno, uv, pip with a venv, Gradle). Most downloads are shared between all krabice.
- If `pnpm add` fails with `ERR_PNPM_UNEXPECTED_STORE`, run `pnpm install` first.
- The network may be limited. If a site you need is blocked, ask the owner to run: `krabice NAME net allowed add SITE`
- `localhost` is this krabice, not the owner's computer. If you need a server there, such as a database on port 5432, ask the owner to run: `krabice NAME host-port add 5432`. You then reach it at `localhost:5432`.
- The owner opens a web server that you start here in their browser with: `krabice NAME port add PORT`
- The memory is limited. If a program ends with “Killed” or exit code 137, it probably needed too much. Use fewer parallel jobs, or ask the owner to raise the limit, for example with: `krabice NAME memory 6g`
- `.git/hooks` is read-only.
- Other agents may be working in this folder too. If the user wants you to change something, you are not in a worktree and `git status` shows changes you didn't make, stop immediately and ask the user whether to continue in a new worktree, without those changes. If yes, call the tool `t3_worktree_handoff` with `startFromOrigin: false`. If no, leave those changes alone, commit only your own files, and don't switch branches or stash.
- If you ask the user to run a command in your worktree, include the full `cd /full/path/to/worktree`.
