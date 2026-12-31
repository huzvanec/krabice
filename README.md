# krabice

A krabice is a closed container on your computer in which AI agents work on one project, without permission prompts and without reaching your other files.

The program `krabice` makes and runs them. In each one runs [T3 Code](https://github.com/pingdotgg/t3code), a page in your browser where you talk to the agents. Podman does the separating.

## Install

You need Debian 13 on a 64-bit Intel or AMD processor, and about 4 GB of disk space.

```
sudo apt install ./krabice_0.3.0_amd64.deb
```

This also installs Podman and the few other programs that `krabice` needs. If Tab doesn't complete commands yet, open a new terminal. Never run `krabice` itself with `sudo`.

- **A new version** installs the same way. A running krabice keeps running, and gets a new container at its next start if the new version needs one.
- **To remove it**, run `sudo apt remove krabice`. Only the program goes. Your krabice and their data stay, and work again after a new installation. If you want to delete everything, do this first: `krabice <name> delete` for each krabice, and `podman rmi` for the base, which `podman images localhost/krabice` shows. Then delete the folders listed below.

To build the package from the source, run `sudo apt install debhelper dh-python` and `./build-deb`. Without installing, `bin/krabice` runs from the source folder.

## Start

```
krabice             # the screen. The first time, it welcomes you and helps with the first krabice
krabice new         # asks about a new krabice. Enter accepts each suggestion
krabice setup       # checks this computer and shows your sign-ins, whenever you want
krabice help        # all commands. "krabice help net" or "krabice net --help" explains one
```

Everything on the screen is also a command, such as `krabice website open` for a krabice called `website`. `krabice website` opens its page. The keys are at the bottom of the screen: Q closes a page, Esc goes one step back, and L shows everything that `krabice` ran.

After the name, a verb does something and a noun shows something. `krabice website port` lists the opened ports, `krabice website port add 5173` opens one.

## You see what it does

`krabice` shows everything it does on your computer, in muted colours:

```
# Check if “website” is running
$ podman container inspect krabice-website
# Save the settings of “website”
> write ~/.config/krabice/krabice/website.toml
```

`#` (gray) says what it does, `$` (blue) is a command, and `>` is a file or folder that it writes (green) or deletes (red). These are the only places it writes to:

| Where | What |
| --- | --- |
| `~/.config/krabice/` | Settings, one file per krabice, and your own bundles, agents and skills. You can edit them |
| `~/.local/share/krabice/` | The data of each krabice, such as conversations, and shared downloads |
| `/run/user/<your ID>/krabice/` | Notes about running krabice, gone when they stop |
| Podman's own storage | The base for all krabice, stored once |

These lines go to the error output, so `2>/dev/null` hides them.

The containers themselves are in Podman's storage in your home, `~/.local/share/containers/storage`. `krabice` never touches containers, volumes, networks or images that it didn't make.

After a crash or a killed command, the next command tidies up what was left behind, and says so.

## Starting and stopping

`krabice website open` starts the krabice if needed and shows T3 in your browser. `start` does the same without the browser.

To use T3 in another browser, profile or private window, run `krabice website open --sign-in`. It opens nothing, and prints a sign-in link that works once, within 5 minutes.

A krabice stops by itself after an hour without use. Change that with `krabice website idle 3h`, `1h30m` or `never`. The shortest time is 5 minutes. It counts as used while an agent works, or waits for your answer or for its own work in the background, T3 is open in a browser, something is connected to an opened port, or T3 has an active scheduled task. If you leave T3 open in a tab, the krabice keeps running. A server that an agent only left running in the background doesn't count.

A krabice may use up to three quarters of this computer's memory, in whole GB, but at least 1 GB and at most 8 GB. Change that with `krabice website memory 4g`, `1500m` or `unlimited`. At the limit, a program in the krabice is ended, usually the one that uses the most memory, and your computer keeps working. The limit is for each krabice, so several large ones together can still fill the memory.

A krabice can't be called like a command, such as `list`. If a later version has a new command with the name of one of your krabice, two dashes reach it: `krabice -- website open`.

`restart` stops and starts it. Everything that runs in it ends, but files and conversations stay. Some changes, such as a removed package, need a new container. Then `restart` makes one, and tells you before. **What you changed yourself in the root shell (`krabice website shell`) is lost with a new container**, except in the home folder. `krabice update` always makes new containers.

A krabice uses your computer's time zone. If that changes while it runs, for example when you travel, `krabice` tells you, and the new one applies after a restart. T3's scheduled tasks and new commits follow it too. Containers that agents start with other tools usually stay at UTC.

T3 also has a button **Stop krabice**, among the project's scripts. It stops the krabice at once, even while an agent works.

## Files

A krabice sees only the folders you add, and some that `krabice` mounts by itself, such as the shared downloads. `krabice website folder` lists them all. Yours have the same path as on your computer. Add one with `krabice website folder add ~/code/docs --read-only`. Folders that usually hold logins, such as `~/.ssh` or `~/.claude`, are refused. Deleting a krabice never touches your project folders.

If you remove a folder or make it read-only while the krabice runs, programs and containers that already use it keep their old access until they end. `krabice website restart` ends them all. Folders outside your home always change with a restart only.

## Network

Three ticks say what a krabice can reach:

| | At first | What |
| --- | --- | --- |
| `internet` | on | All other IPv4 addresses |
| `computer` | off | This computer, at `169.254.1.2` |
| `local` | off | Local network: `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16` and `100.64.0.0/10`, which some VPNs use |

```
krabice website net local on                      # turn a tick on or off
krabice website net allowed add claude            # all sites that an agent or a bundle needs
krabice website net allowed add 192.168.1.20      # always reachable, whatever the ticks say
krabice website net blocked add example.com       # never reachable. This wins over everything
```

- `github.com` in a list covers the site and all its subdomains.
- Names aren't watertight. A program that knows the IP address of a blocked site can still use it. Allowing a site opens its IP addresses on almost all ports, and other sites at the same IP address, which is common with large providers such as Cloudflare. Blocking an IP address or a range is watertight.
- With `internet` off, only the allowed list can be reached. Claude Code doesn't answer until you allow its sites, and bundles need theirs to download something.
- `169.254.1.2` is Podman's fixed address for this computer, the same in every krabice. The computer's usual address doesn't work there, because the krabice has the same one itself.
- IPv6 is always closed.
- Changes also apply to connections that are already open, except to a site that you block by its name while `internet` is on. Those end with a restart. Connections to sites that stay allowed continue. Only if you block or unblock a part of an allowed site, such as `api.github.com` of `github.com`, programs may have to connect to that site again.
- If this computer gets another address while a krabice runs, for example in another Wi-Fi, `computer` covers it only after a restart or a change of the network settings. Until then, `local` decides.

## Ports

If a web server runs in a krabice, open its port to see it in your browser:

```
krabice website port add 5173                     # at http://localhost:5173, on your computer only
krabice website port add 5173 --as 8080           # with another number
krabice website port add 5173 --network           # also for your phone, until the krabice stops
```

With `--network`, everyone in your network can open it. Some features of a phone, such as its camera, need https and don't work this way. T3's own page is never open to the network.

The other direction is a host port. Many databases listen only on `127.0.0.1` of your computer, where no krabice can reach them. This gives a krabice access to one port, and programs inside then use `localhost:5432`:

```
krabice website host-port add 5432
```

A port forwarder runs for each port, and ends with the krabice. See them all with `systemctl --user list-units 'krabice-*'`.

## Agents and software

```
krabice website agent add claude
krabice website bundle install latex
krabice website apt install gnuplot figlet
```

**Agents** need a sign-in. You sign in once for all krabice, with A on the first screen or with `krabice agents sign-in claude`. Each krabice has its own list of the agents it may use.

**Bundles** are sets of software that belong together. `krabice website bundle` shows them all:

| Bundle | Contents |
| --- | --- |
| `python`, ticked at first | uv. Plain Python is always there |
| `web` | Webdev: Node.js with npm, npx and pnpm, and Yarn, Bun and Deno. Yarn comes with Corepack, which downloads the version that a project asks for |
| `build-tools` | the compilers `gcc` and `g++`, `make`, `cmake` and `pkg-config`, for libraries and programs that have to be compiled |
| `java21`, `java25` | `temurin-21-jdk` or `temurin-25-jdk`, from Adoptium's own Debian packages |
| `android` | `temurin-21-jdk`, and a folder for the Android SDK that all krabice share. Gradle downloads the SDK at the first build |
| `latex` | `texlive-latex-extra`, which includes the usual LaTeX packages, `texlive-pictures`, fonts and `latexmk` |
| `latex-host` | your own TeX Live, mounted read-only |
| `documents` | LibreOffice for the command line, `poppler-utils`, `qpdf`, and fonts as wide as those of Microsoft Office, so pages break at the same places |
| `ocr` | Tesseract, which reads text in pictures, in English and Czech, and Pandoc, ImageMagick, Ghostscript, FFmpeg, `rsvg-convert` and Graphviz. For other languages, install packages such as `tesseract-ocr-deu` |
| `podman` | `podman` and `podman-compose`, so agents can start containers of their own. It loosens the restrictions, see below |
| `nvidia` | your NVIDIA graphics card, for programs that use CUDA. It loosens the restrictions, see below |
| `playwright` | Playwright CLI with its own Chromium, so agents can use a browser, and the libraries and fonts that Chromium needs. A project's own Playwright downloads its browsers once for all krabice |

**Debian packages** come with `apt install`, one or several at once. They stay in the list, so a new container gets them again.

### Your own ones

| | Your own | Examples that come with krabice |
| --- | --- | --- |
| Bundles | `~/.config/krabice/bundles/<name>/bundle.toml` | `krabice/bundles/` |
| Agents | `~/.config/krabice/agents/<name>/agent.toml` | `krabice/agents/` |

The questions and lists mark them with "added by you". One with the same name as a ready-made one replaces it. List the sites it needs under `sites`. `{shared}` in such a file is a folder for all krabice, which a krabice sees as `/opt/krabice/<name>`. A bundle can also bring its own source of Debian packages, as `java21` does. An installer that writes its version to `$SHARED/.version` gets it back as `$INSTALLED` at the next update, and can end with `exit 10` if there is nothing newer.

With `about`, a bundle tells agents how to use it. `krabice` adds this text to its own instructions for agents at every start, as `podman` shows. Write a short Markdown list.

With `mount_nvidia_driver = true`, a bundle's folder has the libraries of this computer's NVIDIA driver for computing, and `nvidia-smi`, all read-only. `krabice` looks for them at every start, so they always belong to the running driver. Programs find them with `LD_LIBRARY_PATH = "{shared}"` under `[env]`. Such a bundle can't have a `shared` folder too.

A bundle that doesn't work with the usual restrictions can loosen some of them. `krabice` then asks you, and the krabice gets a new container at its next start. All other krabice stay as strict as before. These six rules exist, and all are off unless the bundle turns them on:

```toml
[container]
allow_setuid_programs = true
allow_chroot_and_sethostname = true
unmask_proc_and_sys = true
add_tun_device = true
add_nvidia_devices = true
allow_systemd = true
```

| Rule | What it changes in the krabice's container |
| --- | --- |
| `allow_setuid_programs` | Programs can have more rights than the agent that starts them, such as `newuidmap`. It leaves out `no-new-privileges` and allows `SETUID` and `SETGID`, but only to such programs. Debian's own, such as `su`, have no such rights in a krabice. A script can turn one on again with `chmod u+s` |
| `allow_chroot_and_sethostname` | The kernel no longer refuses these two system calls to everyone. It still checks the rights of the caller |
| `unmask_proc_and_sys` | `/proc` and `/sys` are shown without Podman's masks |
| `add_tun_device` | `/dev/net/tun` is there, for programs that make a network of their own |
| `add_nvidia_devices` | `/dev/nvidiactl`, `/dev/nvidia-uvm` and `/dev/nvidia0` for each NVIDIA graphics card are there, for programs that compute on it |
| `allow_systemd` | systemd runs for the agent's own services, with `systemctl --user` and D-Bus, and without more rights than the agent has. For that, the agent may divide the krabice's memory, processor time and processes among its programs, but can't raise the krabice's limits. The bundle needs the packages `systemd` and `dbus-user-session` |

**Skills** for all krabice go to `~/.config/krabice/skills/<name>/SKILL.md`. Claude Code finds them in every krabice, and agents can't change them.

### Containers in a krabice

After `krabice website bundle install podman` and a restart, agents can use `podman`, `podman build` and `podman-compose`. The krabice remains safe, but it's less protected against kernel vulnerabilities. The network rules apply to its containers too.

- Images and volumes are in the krabice's home, on your disk. They stay when you remove the bundle. To delete them, run `podman system prune --all --volumes` in T3's terminal before that.
- All containers share the memory limit of the krabice. Single ones can get a smaller limit, for example with `--memory`.
- systemd runs for the agent's own services, so automatic health checks and `systemctl --user` work. A service that an agent has set up starts with the krabice.
- Images come from Docker Hub. With `internet` off, allow it with `krabice website net allowed add podman`, and other registries by their names.
- A container alone doesn't count as use, so the krabice can stop while one runs. Containers don't start again by themselves.
- A container can leave files in your project that belong to another user. Delete them with `podman unshare rm -r <file>`, in T3's terminal or on your computer.
- `krabice` itself also works there, for example to develop and test it. Install what it needs with `krabice website apt install python3-rich python3-textual python3-tomlkit`. The krabice inside needs a base of its own, which takes about 800 MB.

### NVIDIA graphics cards

After `krabice website bundle install nvidia` and a restart, programs in the krabice can compute on your graphics card with CUDA, for example PyTorch. The krabice remains safe, but it's less protected against vulnerabilities in NVIDIA's driver, so keep the driver up to date.

- Your computer needs a working driver from NVIDIA with its library for CUDA, and the program `nvidia-modprobe`, which usually comes with it. The driver `nouveau` isn't enough. `krabice` says what is missing.
- The krabice uses the driver's files from your computer, read-only. After an update of the driver, restart the computer. No krabice needs a new container for that.
- The driver decides which versions of CUDA work. PyTorch brings its own CUDA. The compiler `nvcc` isn't included.
- It is for computing and for encoding video. OpenGL and Vulkan don't work, and neither do cards from AMD and Intel.
- The memory limit of the krabice doesn't cover the memory of the graphics card. Your desktop and all krabice share that.
- A long calculation that you start yourself in T3's terminal doesn't count as use. Set `krabice website idle never` for that.

### Shared downloads

**Downloads are shared** by all krabice, in `~/.local/share/krabice/shared/cache`:

- pnpm and uv store a library once and link it into each project. npm, Bun and pip share only the download. Playwright's browsers are there once too. Yarn and Deno keep theirs in each krabice.
- Each krabice has its own Gradle folder. Gradle itself and the downloaded libraries are links to shared folders. All krabice can read these Gradle folders, so don't put passwords into a `gradle.properties` there.
- `krabice` never clears this folder by itself. If you delete it, run your projects' normal install command again.
- A pnpm project used in a krabice and on your computer switches between two stores. If pnpm complains, run `pnpm install`.

## Backups

Git backups are off at first. After `krabice website backup on`, `krabice` saves the commits of the writable Git projects at every start, before the agents do anything. They go to `~/.local/share/krabice/backups/<krabice>/`, which no krabice can see. It keeps the last five for each project, or the number you set with `krabice website backup keep 10`, and skips it when nothing changed. **Files you haven't committed aren't included**, and it is the same disk, so it doesn't replace `git push`. For all new krabice, write `backup = true` into `~/.config/krabice/config.toml`.

`krabice website backup` lists them. To get one back, run `git clone <file> restored`.

Before `krabice update`, and when a krabice gets another base for another reason, it also saves T3's conversations and settings there, as `t3-<time>.tar.gz`. It keeps the last two.

`krabice website delete` deletes these saved conversations too. The Git backups stay.

## Updating

`krabice update` builds a new base with Debian's current packages, installs the newest Claude Code, Node.js (with long-term support), npm, pnpm, Corepack, Bun, Deno and uv, and recreates every krabice with them. Those that run stop for a moment. What is already the newest version isn't downloaded again. T3 is updated too. `krabice` reads a few tables of T3's database, for example to see whether an agent is working, so it starts every new T3 once and checks that this still works. If not, your krabice keep the T3 they have, and the update says so.

Whenever a krabice gets a new container, `krabice` keeps the old one until T3 has started in the new one. If that fails, the krabice goes back to its old container, and T3's conversations and settings go back too if the base was a new one. After a crash in between, the next start finishes this. This applies to `krabice update`, to a changed setting, and to a newer version of `krabice`. In the last case the new version can't use the old container, so it tries again at every start. The krabice works again after you install the previous version of `krabice`.

A changed setting keeps the base that the krabice has. Only `krabice update`, or a newer version of `krabice` that needs one, gives it another base and with it another T3.

## The sign-in for Claude Code

- It is a token that Claude Code makes for this purpose and that is valid for one year. `krabice` stores it in `~/.local/share/krabice/logins/claude/token`. Only your user can read the file, but it isn't encrypted. Claude Code itself does the same on Linux.
- Only krabice that may use Claude Code get the token. The agent in such a krabice can read it, and could send it anywhere its network allows. Turning `internet` off limits that.
- A running krabice takes over a new sign-in after a restart.
- The token never appears in the commands `krabice` shows, in settings files, or in what `podman inspect` prints.
- You can sign in to other agents in T3, under **Settings → Providers**, once per krabice.

## Committing and merging

Agents commit as `<krabice> agent`, and so does T3's **Commit** button. T3 hides that button at first: turn on **Git actions** in **Settings → Appearance → Thread details**. Without a message of yours, T3 lets the agent's model write one.

T3 can only merge pull requests on a host such as GitHub. To merge a branch locally, run `git merge <branch>` in T3's terminal, which merges as the agent, or on your computer, which merges as you. The screen of a running krabice lists the branches that aren't merged yet, with the command for each.

`krabice website clean` deletes the project copies that T3 made for conversations and whose work is merged. The branches, the commits and the conversations stay. It never deletes a copy with changes that aren't committed. If a copy has files that Git ignores, such as `.env`, you see them first and decide. It keeps a copy with folders that the agent can't fully read or change, such as the data of a database in a container.

### Several agents at once

Conversations in the same project folder share its files and its current branch, so agents that work at the same time can overwrite or commit each other's changes. Give each its own copy of the project, a Git worktree: in a new conversation, change **Current checkout** to **New worktree** before the first message, and pick a base branch. To make this the default, change **Default workspace** in T3's settings.

- New worktrees start from the local branch, so commits that aren't pushed are included. If you merge on GitHub, pull first. Changes that aren't committed are never included.
- **Start from remote** only works if the krabice can access the remote, such as GitHub. It can still be on in krabice made before it was off by default. Turn it off in T3's settings if new worktrees fail.
- Files that Git ignores, such as `.env` and `node_modules`, are missing in a new worktree.
- All agents of a krabice share its memory limit and its ports, so two web servers need different ports.
- Don't add the same Git project to several krabice. None sees the worktrees of the others, so Git can take them for deleted and disconnect them. Give each krabice its own clone.

## Good to know

- An agent can change or delete everything in its writable folders. Keep a copy of your work elsewhere, for example with `git push`.
- `.git/hooks` is read-only in a krabice, so an agent doesn't leave a script there by accident that runs on your computer. It is no barrier against an agent that wants to. `krabice` looks for Git projects when it starts a krabice and when you add a folder. A hook that is there already stays and still runs. Not protected are:
  - Git projects made after that, and those deeper than two levels inside an added folder. Outside your home, a project that is new since the last start is protected after the next one, which makes a new container
  - outside your home, a project whose path has a comma, a colon or a quotation mark. `krabice` warns about it
  - submodules, and a `.git/hooks` that is a link
  - `core.hooksPath` and similar settings in `.git/config`, and a `.git/commondir` file
- T3's telemetry is off and locked, and its settings switch off Claude Code's usage reports. T3 still fetches a public file from `raw.githubusercontent.com`.
- Claude Code's artifacts are off in every krabice. These are pages that Claude can publish on claude.ai without being asked. Turning `internet` off doesn't prevent that if Claude Code's sites are allowed, because `claude.ai` is one of them. Claude can still write HTML files. This is no barrier against an agent that wants to send your data somewhere.
- New krabice also turn off T3's request for a star on GitHub, because it would appear in each one. If you like T3 Code, [give it a star](https://github.com/pingdotgg/t3code).

## Tests

```
python3 -m pytest tests/test_logic.py      # fast
python3 -m pytest tests                    # starts real krabice, takes about 20 minutes
```

Run them as an ordinary user. The project has to be in your home. The tests keep their files in its folder `.tests` and remove them again. They share Podman's storage with your own krabice, but don't change or delete what is there already. One new base can stay.

To test an installed package instead of the source, set `KRABICE_TEST_SOURCE=/usr/share/krabice` and copy `tests` and `pyproject.toml` to a folder of their own.

## License

Copyright (C) 2026 Jeme Studios

krabice is free software. You can redistribute it and change it under the terms of the GNU General Public License, version 3 or any later version (`GPL-3.0-or-later`). It comes without any warranty. The full text is in `LICENSE`.

T3 Code, the agents and the other tools that krabice downloads have their own licenses.
