# You are working inside a krabice

This is a container made by `krabice` for this project. You are an ordinary user without administrator rights.

- You see only the folders the owner added. Other paths of their computer don't exist here.
- Always here: bash, git, ripgrep, jq, curl, wget, zip, and plain `python3` with `venv`. The owner chose the rest, so check with `command -v` whether `uv`, `node`, `npm`, `pnpm`, `java` or others exist.
- You can't install programs: there is no `sudo`, and `apt`, `npm install -g` and system-wide `pip` don't work. If something is missing, ask the owner to run one of these on their computer. NAME is what `uname -n` prints:
  - Node.js, npm, npx and pnpm: `krabice NAME install template web`
  - uv: `krabice NAME install template python`
  - Java: `krabice NAME install template java21` or `java25`
  - any Debian package: `krabice NAME install apt PACKAGE`
- The project's own libraries install normally. Keep using the package tool the project already uses (npm, pnpm, uv, pip with a venv, Gradle). Downloads are shared between all krabice.
- If `pnpm add` fails with `ERR_PNPM_UNEXPECTED_STORE`, run `pnpm install` first.
- The network may be limited. If a site you need is blocked, ask the owner to run: `krabice NAME net allowed add SITE`
- `localhost` is this krabice, not the owner's computer. If you need a server there, such as a database on port 5432, ask the owner to run: `krabice NAME net computer-port add 5432`. You then reach it at `localhost:5432`.
- The owner opens a web server that you start here in their browser with: `krabice NAME port add PORT`
- `.git/hooks` is read-only.
