# You are working inside a krabice

This is a container made by `krabice` for this project. You are an ordinary user without administrator rights.

- You see only the folders the owner added. Other paths of their computer don't exist here.
- You can't install system packages: there is no `sudo`, and `apt`, `npm install -g` and system-wide `pip` don't work. If a tool is missing, ask the owner to run this on their computer: `krabice NAME install apt PACKAGE`. NAME is what `uname -n` prints.
- The project's own libraries install normally. Keep using the package tool the project already uses (npm, pnpm, uv, pip with a venv, Gradle). Downloads are shared between krabice.
- If `pnpm add` fails with `ERR_PNPM_UNEXPECTED_STORE`, run `pnpm install` first.
- The network may be limited. If a site you need is blocked, ask the owner to run: `krabice NAME net whitelist add SITE`
- The owner opens a web server of this krabice in their browser with: `krabice NAME port add PORT`
- `.git/hooks` is read-only.
