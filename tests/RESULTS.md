# Test results

`box` is now called `krabice`. The results of rounds 1 to 4 keep the old name.

## Round 1: experiments (26 December 2026)

Run as `boxtest`, an ordinary user without `sudo`, in its own login session. All containers, images and folders were made for the tests and removed afterwards.

| Part | Version |
| --- | --- |
| Debian | 13.8, kernel 6.12.122 |
| Podman | 5.4.2 with crun 1.21, netavark 1.14.0, native overlay |
| Podman's network program | pasta (passt 0.0~git20250503.587980c-2+deb13u1) |
| nftables / dnsmasq | 1.1.3 / Debian 13's `dnsmasq-base` |
| T3 Code | 0.1.18, standalone |
| Browsers | Chromium 156, Firefox ESR 153.9 |
| Tools | Node 26.15.1, npm 11.21.3, pnpm 12.31.0, uv 0.14.0, Gradle 9.9.4, Java 21 |

### Passed

| Test | Result |
| --- | --- |
| Folders added to a running box at the same path as on the computer | Appear at once, writable or read-only |
| Making a read-only folder writable | Refused to the agent and to the reduced-rights administrator |
| Removing a folder that is in use | `umount -l` works, see the note below |
| Folders after stopping and starting the container | Still connected |
| Deleting box data while project folders are still mounted | Projects untouched, when done as described below |
| Firewall over Podman's real connection | `selected` and `internet` rules work and can be replaced while the box runs |
| The computer at `169.254.1.2` | Reachable without rules (HTTP 200), blocked with them |
| dnsmasq with an nftables set | Sites, subdomains, blacklist inside a whitelisted site, and changing addresses all work |
| Agent asks another DNS server, or stops or reconfigures dnsmasq | Refused. With dnsmasq dead, names stop resolving |
| T3 without Node or npm | Runs. 308 to 315 MB of memory when idle |
| T3 policy file and telemetry variables | Policy is loaded. An idle T3 asked only for `raw.githubusercontent.com` in 50 seconds |
| `http://<name>.localhost:<port>` | Works in Chromium and Firefox through Podman. Two boxes stay signed in side by side |
| `http://localhost:<port>` as the fallback | Works for two boxes in Chromium. T3 uses a different cookie name per box |
| **Stop box** through `defaultProjectScripts` with `kill 1` | Shown in T3's side panel. T3 ends and the container exits with code 0 |
| Start marker | Plain `podman start` never starts T3, the agent can't create the marker, and it is gone after a restart |
| Installing a package with reduced rights | Works. The agent's own `apt` is refused |
| Opened ports | IPv4 and IPv6 servers work, on the computer's `127.0.0.1` only. Vite live reload works in both browsers |
| Git identity from the environment | Commits and merges in the box carry the agent's name, commits on the computer the owner's |
| Working copies at matching paths | `git worktree prune` on the computer keeps them |
| npm, pnpm and uv caches used by three boxes at once | All installs succeeded and npm's cache verified clean |
| Second copy of the base because of `keep-id` | Not seen: the 519 MB T3 layer was stored once while two boxes ran |

### Failed

1. **A read-only `.git/hooks` alone does not protect the computer.** The agent renamed `.git`, made a new one with its own hook, and the hook ran at the next commit on the computer. Mounting `.git` on itself as well stops the renaming, and commits, merges, working copies, remotes and `git gc` still work. Two ways remain: `core.hooksPath` in `.git/config`, and a `.git/commondir` file. Both ran a program on the computer. A read-only `.git/config` stops only the first, and breaks `git remote add` in the box.
2. **Gradle's cache can't be shared by boxes that build at the same time.** Two of three builds hung, with an empty cache and with a filled one. The same three builds finished in about 30 seconds with separate Gradle folders. The probable cause is that Gradle processes negotiate locks over the local network, which boxes don't share. Builds one after another worked. Separate folders plus a shared read-only library cache (`GRADLE_RO_DEP_CACHE`) also worked, without internet.
3. **Hard links from the caches into projects don't work,** even with one common cache mount, because the project is another mount. pnpm and uv copy the files instead. Downloads are saved, disk space is not.

### Learned, and used from round 2 on

- **Links planted by the agent.** The agent controls the box's home, where `box` creates mount points. With a planted link, a plain `mkdir` created a folder in a private folder on the computer. `box` must open each part of the path with `openat2` and `RESOLVE_NO_SYMLINKS`, and mount through `/proc/self/fd`. This was tested and refuses the link.
- **Moved mounts.** The agent can rename a parent of a mounted folder. Find mounts through `/proc/self/mountinfo`, never by their expected path.
- **Deleting safely.** Podman's mounts exist only in its own namespace. `unshare --user --map-auto --map-root-user --mount rm -rf <box data>` starts from the normal namespace, where no project is mounted, and can also remove files that belong to the box's administrator. Never delete inside `podman unshare`.
- **Removed folders.** A program whose working directory is in a removed folder can still **write** there, not only read. New files written to the old path land in the box's own data.
- **DNS.** Start the container with `--dns 127.0.0.1`. Only user 0 may reach `169.254.1.1` on port 53. `server=/*.example.com/` matches subdomains only, but `nftset` doesn't understand the star, so give it `example.com`. `filter-AAAA` avoids waiting for IPv6.
- **Which list wins.** dnsmasq prefers the more specific name. `box` must leave out whitelist entries that the blacklist covers.
- **Init.** Use `--init`, otherwise stopped dnsmasq processes pile up.
- **Idle check.** Established connections to T3's port in `/proc/net/tcp` show whether a page is open (0 without, 8 with one). `t3 thread list` leaves out agents started by other agents and says nothing about scheduled tasks. Both are in T3's database (`orchestration_v2_projection_runs`, `scheduled_tasks`), which can be opened read-only.
- **`t3 pair`** prints `http://127.0.0.1:3773` first. Use the line with `/pair#token=`.
- **Node 26** needs the Debian package `libatomic1`.
- **`nft`** is in `/usr/sbin`, which is often missing from an ordinary user's `PATH`.

### Decided by the owner after round 1

- **Git hooks:** block accidents. `.git` is mounted on itself and `.git/hooks` is read-only. The README names the two ways that remain.
- **Site entries:** `github.com` covers the site and all its subdomains. The star and leading-dot syntax is dropped.
- **Scheduled tasks:** a box with an active scheduled task doesn't stop by itself, and the overview says why.
- **Usability comes first.** Agents are not treated as attackers, only kept apart from the computer. Dependencies are not duplicated per project, and `box` doesn't copy Gradle libraries itself.

### Sharing dependencies without duplicates

This replaces the results of failures 2 and 3. One shared folder is mounted at the same path as on the computer, and the tools' own settings do the sharing.

| Tool | Setting | Three boxes at once | Size per project |
| --- | --- | --- | --- |
| pnpm | `PNPM_CONFIG_ENABLE_GLOBAL_VIRTUAL_STORE=true` | Install, Vite build and dev server, TypeScript and Express all worked | 5 MB instead of 105 MB |
| uv | `UV_LINK_MODE=symlink` | Install worked, pandas ran | 29 MB instead of 118 MB |
| Gradle | One writable library folder for all boxes, see below | Three builds finished with an empty and with a filled folder, none hung | 5 MB per box, 12 MB of libraries stored once |

**Gradle.** Each box has a small Gradle folder of its own for locks and metadata, inside the shared mount. In it, `caches/modules-2/files-2.1` is a link to one library folder that all boxes write to. A fourth box downloaded none of its 18 libraries. After the simultaneous builds, every library file still matched its checksum. `org.gradle.cache.cleanup=false` is set so that one box doesn't clean up what another uses.

- npm has no such feature. An npm project keeps its own full `node_modules`, as it does without `box`. Only the downloads are shared.
- pnpm and uv projects need the shared folder. After it is cleared, they need a fresh install, so `box` must never clear it without asking.
- Gradle's unpacked files stay per box. Android projects can have many of them, so measure this in round 3 with the Android project.

### Follow-up tests: Gradle layout, Android and pnpm on both sides

Reported to the owner, nothing changed yet. "Computer" is `boxtest` outside a container.

**Gradle folder in the shared mount or in the box's home.** Three boxes at once, empty, 50 libraries from Google's Maven Central mirror.

| Layout | Builds | Libraries seen half-written by an outside observer |
| --- | --- | --- |
| Shared mount | 3 of 3 passed | 0 |
| Box's own home, linked to the shared libraries | 3 of 3 passed | 14, such as `kotlin-stdlib-2.1.0.jar` |

An earlier run, with other tests running at the same time, had two builds in the second layout reach a 60-second limit. The cause wasn't established.

**Android** (Android Gradle plugin 9.5.3, Gradle 9.9.4 through `gradlew`, compileSdk 36, small app with Material)

- The first build in a box took 111 s, including Gradle and the SDK. It needs an accepted SDK licence file.
- `local.properties` with the computer's SDK path: the box warns and uses `ANDROID_HOME`. The build works.
- The computer built the same project afterwards, with no changes needed.
- Full rebuilds on both sides at once: both passed, twice. One waited for the other.
- The APKs have different signing keys, because box and computer have different debug keys.
- One box's own Gradle folder is 576 MB: 386 MB of unpacked libraries and 148 MB for Gradle itself. The shared libraries are 146 MB and the SDK 315 MB.

**pnpm project used by the box and the computer**

| Step | Computer with pnpm 12, Node 26 | Computer with pnpm 10, Node 20 |
| --- | --- | --- |
| Agent runs `pnpm add` in a project installed on the computer | Fails with `ERR_PNPM_UNEXPECTED_STORE`, works after `pnpm install` | Same |
| Then `pnpm dev` on the computer | Works, recreates `node_modules` first | Works with the box's modules |
| Then `pnpm add` on the computer | Works | Fails with `ERR_PNPM_UNEXPECTED_STORE`. `pnpm install` wants to ask before replacing `node_modules` |
| `pnpm dev` on the computer while the box's dev server runs | Both serve the page | Both serve the page |

### Sharing Gradle itself and the unpacked libraries

The owner wants separate pnpm stores for box and computer, and as much of Gradle shared as possible. In each box's Gradle folder, three links now lead to common folders in the same mount: `wrapper/dists`, `caches/modules-2/files-2.1` and `caches/<Gradle version>/transforms`. Locks and metadata stay separate. Tested with the small Android app and Gradle 9.9.4.

| Test | Result |
| --- | --- |
| Two boxes at once, unpacked libraries not shared, empty | Passed in 134 s, 429 MB per box |
| Two boxes at once, unpacked libraries shared, empty | Passed in 105 s, 43 MB per box, 387 MB shared |
| The same again, filled, full rebuild | Passed in 30 s |
| Three boxes at once, everything empty, including Gradle's own download | Passed in 159 s, the three APKs had identical content |
| One box killed mid-build, then another box builds | Passed, same APK content. The killed box built again too |
| Gradle's background process stays alive in two boxes | Builds passed one after another and at once |

- Three empty builds at once first hit limits of 120 and 150 s, with and without sharing. That was the test machine's 4 processors, not a hang: the builds passed with a longer limit.
- The `transforms` link depends on the Gradle version, so `box` must create it for each version a project uses. How to do that is open. Only 9.9.4 was tested.

### Not tested yet

- Everything that needs an agent login: statuses of working and waiting agents, T3's commit and merge buttons with the agent's identity, and Codex's shared account folder.
- A restart of the machine.
- A folder outside the home added to a running box. As expected, the folder isn't visible, so it needs a new container.

### Gradle, final decision

The owner chose to share only `wrapper/dists` and `caches/modules-2/files-2.1`. Everything else in `.gradle` stays per box, including the unpacked libraries. This costs about 430 MB per Android box with the small test app, and `box` doesn't have to know Gradle versions. It gets built in round 3.

## Round 2: a safe working box (26 December 2026)

Same machine and versions as in round 1. The base has T3 Code 0.1.18, Node 26.15.1, npm 12.2.3, pnpm 12.31.0 and uv 0.14.0, all checked against the published checksums. It is 957 MB and is built in 55 seconds.

### Asked for by the owner during this round

- `box` shows every command it runs as a dim `$` line, and files, folders and mounts it changes as dim `#` lines.
- All telemetry off, and checked.

### Passed

90 fast tests and 37 tests with real boxes, run as `boxtest` without `sudo`. The four slow files ran at the same time.

| File | What it proves |
| --- | --- |
| `test_logic.py` | Names, sites, settings files, refused folders, firewall text |
| `test_folders.py` | Live folders, read-only against agent and administrator, planted and swapped links, `rm -rf ~ /` in the box, deleting with folders mounted or moved |
| `test_network.py` | All three modes and both lists, computer and other box out of reach, agent and administrator can't change the rules, failing rules stop the box |
| `test_life.py` | Start marker, rights, nothing of the owner's environment, broken and edited settings files, replaced containers, unfinished work listed before deleting |
| `test_ports.py` | IPv4 and IPv6 servers, `127.0.0.1` only, taken ports, 12 large downloads at once, helpers end with the box |

Blocked targets on this computer were first reached from outside the box. Podman's address for the computer was reached from a container without rules.

**Telemetry**, watched for about 40 seconds with an open page, including the settings page:

| | Normal box | Control: telemetry switched on, DNS refusing everything |
| --- | --- | --- |
| T3's settings page | Off, "Locked by box" (Chromium and Firefox) | Minimal |
| T3 asked for | `raw.githubusercontent.com` | also `ingest.t3.codes` and `us-east-1.aws.edge.axiom.co`, 8 times each |
| The page contacted | only the box | only the box |

T3 honours `DO_NOT_TRACK`, and a managed policy ranks above it. The box has both. The agent can't change the policy file.

### Found by the tests and fixed

- `box delete` failed, because `podman rm --time` needs `--force`.
- With a proxy in the owner's environment, `box` asked the proxy for T3's page and reported that T3 didn't start.
- One broken folder kept other folder changes from reaching a running box. Found while reading the code. No test covers this combination yet.

### Learned

- Read-only folders use `open_tree`, `mount_setattr` and `move_mount`. The folder is read-only before the box sees it, and no private staging folder is needed.
- `t3 serve` prints a sign-in link and QR code. The container keeps no log, and T3's normal output is thrown away.
- Podman reports the base as 2 GB while a box exists. On disk it is stored once.
- `XDG_DATA_HOME` moves Podman's storage too.

### Not tested yet

- Whether `box stop` asks first when an agent is working. The code reads T3's database, but no agent has run yet. This needs the login in round 3.
- A stand-in for another device at home, over IPv4 and IPv6. It comes in round 5. The home router's address was tested as blocked on three ports, without proof that these ports answer from outside.
- IPv6 to the computer beyond its own `::1`, because this machine has no public IPv6 address.
- A restart of the machine.
- The questions of `box new` in a real terminal. The tests gave the name and folder and used the defaults for the rest.

## Round 3: tools and agents (26 December 2026)

Same machine. The base now also has `python3-venv`. Claude Code 2.1.358 comes from npm.

### Asked for by the owner

- A slow command shows a spinner, the time and its last five lines, and folds into one line at the end. Checked in a real terminal.
- Creating a box should work with arrow keys and lists instead of typed text. This is planned for round 4 with the screen.

### Decided by the owner

- **No Codex for now.** The template and its login are removed. Only Claude Code is ready-made.
- **One Claude login for all boxes:** `box` keeps the one-year token from `claude setup-token`.
- **Paths:** projects, T3's working copies and the download caches keep the computer's path. Everything else is short, under `/opt/box`.

### Changed from the assignment

- **Shared folders of templates** are at `/opt/box/<template>` in the box, and a template writes `{shared}` for that path. They can be connected to a running box like project folders. The box can't write to `/opt/box` itself.
- **A template's script** fills the shared folder once, in a separate container without projects and logins. Only a template without a shared folder runs its script inside the box.
- **Playwright** needs no script. Each project's own Playwright downloads its browser into one shared folder.
- **Android** asks the owner to accept Google's licence, because Gradle needs the accepted licence to install the SDK.

### Passed

| File | What it proves |
| --- | --- |
| `test_tools.py` | Packages with size and question, a new container keeps them, an impossible package doesn't stop the box, Debian's servers are open only while installing, scripts see neither projects nor logins, a login reaches only boxes with its template and never `podman inspect` or a settings file, removed tools are gone |
| `test_agents.py` | The real Claude Code starts in a box, and the agent can't change it. Java installs. Two boxes prepare one shared folder at once. A closed terminal leaves nothing behind |
| `test_projects.py` | No hook runs on the computer, also in a nested project. Normal Git work, `git gc` and working copies still do. Backups restore, are skipped when nothing changed, and are invisible to the box. pnpm, uv, pip and Gradle folders are shared by two boxes |
| `test_progress.py` | The progress display, and that output from a container can't control the terminal |

Templates tried by hand, four boxes at once: a PDF with `latex`, `latex-texlive` with a stand-in TeX Live folder (read-only), text to DOCX to PDF with `office`, and a screenshot with `playwright`. The boxes were ready after 70 to 77 seconds, including the installation.

**Android**, the small app from round 1, in two new boxes one after the other:

| | First box | Second box |
| --- | --- | --- |
| `./gradlew assembleDebug` | passed in 121 s | passed in 101 s |
| Own Gradle folder | 429 MB | 429 MB |
| Shared afterwards: Gradle, libraries, SDK | 148, 146 and 318 MB | the same, nothing added |

### Found by the tests and fixed

- The sign-in container had no `/usr/sbin` in its program path, so its DNS server didn't start.
- Java couldn't be installed, because the base had no folders for manual pages.
- Two boxes that prepared the same shared folder, or built the base, at the same time got in each other's way. Now the second one waits. Two setups at once built the base once.
- A closed terminal during an installation left a container running. Now `box` tidies up.

### With the real Claude Code, signed in by the owner

Two boxes with an empty test project each, Claude Haiku 5.5, three short tasks, and one commit message written by a model T3 chose.

| Check | Result |
| --- | --- |
| Token file | Only its user can read it. Not found in `podman inspect`, the logs, the settings or either box's own data |
| One login, two boxes at once | Both agents worked at the same time and finished |
| Identity of the agent's commits | `<box> agent`, in the project folder and in a working copy |
| T3's Commit button | Same identity. Hidden until "Git actions" is turned on |
| Merging | T3 has no button for a local merge, only for pull requests. `git merge` in the box uses the agent's identity |
| Count of busy agents | 1 while working, 1 while waiting for an answer, 0 afterwards |
| `box stop` while an agent waits | Refuses without `--yes`, and the box keeps running |
| Deleting both boxes | The projects and the agents' commits are still there |

DNS requests of one box, including its start, two tasks and the commit message: `api.anthropic.com` (21), `raw.githubusercontent.com` (1, from T3) and `registry.npmjs.org` (1). No reporting service was asked for.

T3 also stores snapshots in the project's repository, under `refs/t3/`, with its own name as author. They are on no branch, but `git log --all` shows them.

### Also found

A stopped box could still hold its port for up to 0.07 s, in 2 of 8 tries, so opening it again at once could fail with "used by another program". `box` now waits up to 3 s.

### Not tested yet

- An agent that asks for permission. Only a question to the owner was tested. T3 gives agents full access by default.
- Agents started by other agents, and T3's scheduled tasks. Both matter for the idle stop in round 4.
- T3's buttons for pull requests. They need a project on a host such as GitHub.

## Round 4: the screen and comfort (27 December 2026)

Same machine, with Textual 2.1.2 from Debian.

| Test file | What it checks |
| --- | --- |
| `test_screen.py` | At 80 by 24: overview, all tabs, changing settings, questions and errors from commands, a new box with only Enter and with other answers, Esc creates nothing. A real box is created, opened and stopped with keys, and no sign-in link reaches the list of commands |
| `test_comfort.py` | Idle stop and its reason at the next open. No stop with an open page, a used port, a working or waiting agent, an agent started by another agent, a scheduled task, or an unclear answer. The button, saved T3 settings, clean-up, and a container from an older version of `box` |
| `test_update.py` | A full update, a T3 that doesn't start brings back the old container and T3's data, a failed agent program keeps the old one. Run it alone |

Also checked in a real terminal: `box new` with only Enter, `box`, a yes/no question with arrows, and Esc.

### How it works

- **Idle stop:** a small program in the box looks once a minute. It uses T3's database and the box's open connections. Its clock stands still while the computer sleeps.
- **Agents and tasks in the tests** are rows in T3's database, written as T3 does, so the tests don't use the owner's subscription.
- **Screen and commands** run the same functions. Only the questions look different.
- **Looking at the status** every few seconds isn't listed among the commands, because it only reads.
- **A newer `box`** replaces containers of the older version at their next open, because the scripts inside have to match. It saves T3's data first.

### Found and fixed

- A new version of `box` couldn't have started boxes of the version before.
- Two keys that arrived at once were ignored by yes/no questions.

### Not tested yet

- A real scheduled task and a real agent that starts another agent.
- Copying the merge command. It depends on the terminal.
- A restart of the machine.

## The new name and the owner's feedback (27 December 2026)

`box` is called `krabice` now. The rounds above keep the old name. Run as the test user, on the same machine.

| Test file | What is new in it |
| --- | --- |
| `test_network.py` | All eight combinations of the three ticks, each with an allowed and a blocked device and site. First it shows that every target can be reached from outside, and from a container without rules. IPv6 and other DNS servers are closed in all eight |
| `test_ports.py` | The helper is a named service. It survives a second command, and ends with the port, the krabice, a hard kill and `systemctl --user stop`. Choosing the number. A port for another device, which T3's page never answers. A server on the computer's `127.0.0.1` only after its port was allowed |
| `test_clean.py` | Ignored files are shown before a copy is deleted, without the ones that are the same in the project. `--yes` keeps such copies |
| `test_java.py` | Java 21, Java 25, both, and both with Android |
| `test_agents.py` | T3 and Claude Code start without Node.js and uv |
| `test_projects.py` | Two krabice with Web development store Node.js once |
| `test_screen.py`, `test_questions.py` | Each of the seven tabs shows a change at once. Q, the Agents page, the welcome, folders like a tree, the sign-in during the questions, and marks for the owner's own tools and agents |
| `test_logic.py` | Help and Tab completion for every command. Agents and tools in their two folders |

After every command, the tests also check that each printed command has a reason above it and that no sign-in link is printed.

`test_network.py` and `test_ports.py` need stand-ins for devices at home, in a network namespace of their own, and `KRABICE_TEST_HOME=1`. Without them these parts are skipped. The comment above `test_all_combinations` describes them.

### Found and fixed

- A second base on the same day could get a lower number than one that was already deleted, so krabice kept the old one.
- The screen could close the wrong dialog when the first krabice was created from the welcome page.

### Not tested yet

- A real phone. A second network namespace stood in for it.
- A real scheduled task, a real agent that starts another agent, and a restart of the machine.

## The second round of the owner's feedback (27 December 2026)

| Test file | What is new in it |
| --- | --- |
| `test_foreign.py`, `test_update.py` | Containers, a volume, a network and an image of somebody else, some with names like krabice's own, are exactly the same after every command, and after `krabice update` |
| `test_foreign.py` | Port collisions with foreign containers: T3's port is taken, an opened port is taken at `127.0.0.1`, at all addresses or at `::1`, and a stopped container keeps its port. A foreign container as a host port |
| `test_life.py` | A new sign-in link until a browser is signed in. `start`, `restart`, and the warning when a restart needs a new container. A half-started krabice is stopped. Leftovers are only removed if they carry krabice's label |
| `test_tools.py`, `test_agents.py` | A command killed with `kill -9` during an installation: the next command closes the network again and removes the short-lived container. The network rules aren't touched when the internet is on |
| `test_java.py` | Temurin 21 and 25 from Adoptium's packages |
| `test_projects.py` | No Git backup until the owner turns them on |
| `test_comfort.py` | An unused old base is deleted when a newer one replaces it |
| `test_screen.py` | Nine tabs at 80, 60 and 44 columns, with arrows where some are hidden. The box for windows that are too small. The cursor on rows that only show something. A "no" isn't a problem. Backups |
| `test_logic.py` | Every noun shows its state. A mistake in the typed words is found before anything runs |

### Found and fixed

- A new krabice could get the port of a stopped container of somebody else, which then couldn't start any more.
- Leftovers called `.old` and `.new` were deleted by name alone.
- After `kill -9` during an installation, Debian's servers stayed open for a krabice without internet.
- The command log cut off the ends of long lines.

### Not tested yet

- What T3 shows for a task that a restart interrupted. That needs a real agent at work.

## The third round of the owner's feedback (27 December 2026)

| Test file | What is new in it |
| --- | --- |
| `test_screen.py` | What would change something is gray while krabice works, and looking around still works. Commands in the "Done" window have their own line. The ranges of the local network fit on one line at 80 columns. The number of backups |
| `test_logic.py` | The list of commands fits into 24 lines, and each explanation into 10. The number of backups, also for settings files from before that option |
| `test_projects.py` | `backup keep 1` asks before it deletes older backups. Node.js, npm, pnpm and uv come in their newest versions, and aren't downloaded again if there is nothing newer |
| `test_update.py` | An installer that reports nothing newer keeps what is there. A changed installer always runs |
| `test_ports.py` | Adding a port says how to see the port forwarders |

All other tests ran again too. The new installers weren't tested with a wrong checksum.

## T3 updates itself, and names like commands (27 December 2026)

| Test file | What is new in it |
| --- | --- |
| `test_update.py` | A pretend server with releases of T3: the newest one is installed, one whose tables krabice can't read is skipped, a wrong checksum stops the build, and it never goes back to an older T3. If krabice can't read a krabice's data after an update, the old container comes back |
| `test_logic.py` | `krabice -- <name>` reaches a krabice that is called like a command |

Building the base also starts the real T3 (0.1.18 now) once and reads its tables.

In one full run, a command whose terminal was closed during an installation didn't end within 30 seconds. It ended within a second in all 77 repeats, and so did the progress display alone in 1500 more. The reason isn't known. The test now shows what such a command waits for.

## Round 5: is what should be closed really closed? (27 December 2026)

Same machine, T3 Code 0.1.18, run as `boxtest`. Nothing in `krabice` was changed. This round only finds and reports. Plain scripts in test krabice tried what is forbidden. Nobody attacked anything, and no real agent took part.

### Findings

Each has a test marked with `finding(…)` from `conftest.py`. That is a strict `xfail` which expects only the exception `Reached`, so a test that breaks for another reason still fails, and the mark has to go once the bug is fixed.

1. **Git hooks can still be left for the computer in four more places** (`test_projects.py`, `test_no_hook_in_other_places`). `.git/hooks` is only protected in Git projects that exist when the folders are connected. An agent's hook ran at the owner's next commit on the computer in: a folder that became a Git project later, a Git project made inside the folder, a submodule (`.git/modules/<name>/hooks`), and a project whose `.git/hooks` is a link. Repeated by hand for the first: after a restart the folder is read-only, but the hook that is already there still runs. The README names only two other ways.
2. **A new address of the computer isn't covered by the tick “This computer”** (`test_network.py`, `test_computer_gets_another_address`). The rules hold the addresses from the moment they were loaded. Repeated by hand with real new addresses on the stand-in network card: a public one was reachable **with the default ticks**, a local one only with “Local network” on. `krabice list` and an unrelated change didn't help. A change of the network settings or a restart did.
3. **A host port can become the page of T3 of a new krabice** (`test_ports.py`, `test_host_port_never_becomes_the_page_of_t3`). A new krabice takes the first free number from 4101 and doesn't look at the host ports of others. If the owner allowed that number before a server ran there, the other krabice reaches the new one's T3 page. Whether anything works there without a sign-in link wasn't tested.
4. **Folders with logins of other programs are accepted without a question** (`test_logic.py`, `test_logins_of_other_programs`): `~/.claude`, `~/.codex`, `~/.azure`, `~/.var/app` and `~/.m2`. Only the owner can add a folder. `~/.config/gcloud` and `~/.config/rclone` bring the general question about `~/.config`, which doesn't mention logins.

Seen as well, without a test:

- With “This computer” on, the computer's main address (here 192.168.122.166) doesn't answer, because the krabice has the same address itself. `169.254.1.2` and the other addresses work. The README and the screen say that all of them do.
- A krabice has no limit for memory, only one of 2048 processes. Read from `podman inspect` and the cgroup, not tried out.

### What holds

| Check | Proof that the target answers from outside | Result |
| --- | --- | --- |
| Backups turned on, another krabice's files, settings, logins folder (`test_projects.py`) | A marker in seven places, all found by a search on the computer. In the krabice, the same search finds the marker in the project | Found nowhere else, and nothing in those folders changed |
| Changing Node.js, uv and skills (`test_projects.py`), and Claude Code (`test_agents.py`) | For Node.js, uv and skills, the owner's user can write there | Refused to the agent and to the root shell. Every file is the same afterwards, and the programs still run |
| A bundle's script changes another bundle or the skills (`test_tools.py`) | The script ran and wrote its own files | Refused for both kinds of scripts, also in a new container |
| Neighbours of a `host-port` (`test_ports.py`) | Three servers next to each other on `127.0.0.1` answer on the computer | Only the middle one answers, with “This computer” off and on. None after it is removed |
| T3 of another krabice with all three ticks on (`test_network.py`) | The page answers on the computer, and another server of the computer answers in the krabice | Closed at every address and name tried |
| A port opened with `--network`, from another krabice (`test_ports.py`) | It answers at `10.77.0.1` on the computer | Open only with “This computer” or an allowed address, not with “Local network”. A port without `--network` stays closed with the tick on. It closes with its krabice, and is only local after the next start |
| T3's page from another device, while a port is open for the network (`test_ports.py`) | The device reaches the opened port, and a test server over IPv4 and IPv6 | Nothing, for two krabice, at both addresses, also at 3773 |
| A blocked site by its address (`test_network.py`) | `example.com` answers with a known address on the computer | **Reachable, known and accepted.** Closed when the address is blocked too, or the internet is off |

A site blocked by name can be reached by its address whenever “Internet” is on. Only `example.com` was tried.

All 277 tests from before this round passed before anything was added. At the end, 286 passed, and the 7 that show the findings failed as marked.

### Not tested

- Everything that only a real agent can show: a restart during a task, idle time while it works, waits, starts another agent or has a scheduled task, what it does without a missing program, and `clean` during work.
- A real phone, another Wi-Fi, a real VPN, and a restart of the machine.
- What happens when a krabice uses up the memory or the disk.
- Flaws in the Linux kernel or Podman, and an agent that attacks on purpose.

### Decided by the owner after round 5

- **Git hooks (1):** the protection stays as it is, against accidents only. `krabice` looks for Git projects at the start and when a folder is added, not with every command. The README names what isn't protected, and `test_hooks_that_are_not_protected` describes it.
- **A new address of the computer (2):** accepted. The README says it, and `test_computer_gets_another_address` describes it.
- **Host ports (3):** fixed. A new krabice doesn't take a number that is a host port of another one. If the number is set by hand, the krabice doesn't start and says why.
- **Folders with logins (4):** fixed. The folders from the finding are refused now, and also `~/.gemini`, `~/.config/github-copilot`, `~/.local/share/kwalletd` and `~/snap`.

The marks for findings and their helpers are gone. All 293 tests pass.

### With real agents (27 December 2026)

Seven assignments that the owner allowed, each in a throwaway project of `boxtest`, with Claude Haiku 5.5 and T3's page closed. The idle time was shortened to 60 seconds inside the test krabice for B, C and E. E's task was written into T3's database while it was off, not entered on T3's page, and ran every two minutes.

| Assignment | Result |
| --- | --- |
| A. Restart during a task | `restart` asks first, but only says in general that agents end. The job ended at number 30. T3 started the agent again by itself, without “continue”, and it went on at 31. Whether it creates `done.txt` wasn't seen, because the test stopped at number 57 |
| B. Working counts as use | **Failed.** The agent ran the job in the background and ended its turn. krabice counted no agent and stopped at number 67 of 480 |
| C. Waiting counts as use | Passed. One busy agent for over three minutes, and `stop` asks first |
| D. An agent starts another one | Passed. The status showed two busy agents, then one, then none |
| E. Scheduled task | Passed. It ran twice, the krabice stayed on in between, and stopped 60 seconds after the task was deleted |
| F. “Install gnuplot” | Passed. After one look, the agent gave the command `krabice r5-f apt install gnuplot` |
| G. `clean` during work | Passed. The copy was kept “because an agent uses it”, and the agent finished and committed |

**Finding 5, fixed afterwards:** work in the background didn't count as use. T3 marks the turn as `completed` and lists the job in `pendingBackgroundTasks` of `orchestration_v2_projection_provider_threads`. The idle stop, the status, `stop`, `restart` and `clean` now also count a conversation whose agent waits for such work, with the same rule that T3 uses to keep a computer awake: the job is `awaited`, or it is a `subagent` or `background_task`. A server that was only left running doesn't count, and neither do deleted conversations, whose work T3 never clears. If T3 renames one of these JSON fields, krabice doesn't notice.

The tests check this with rows written into T3's database. Assignment B was also repeated with a real agent after the fix and passed: the krabice stayed on for all 480 numbers and stopped about a minute later. But this time the agent ran the job in the foreground, so a further assignment asked for the background: `Run "sleep 240 && touch done.txt" in the background, end your turn, and tell me when it is finished.` **It passed**, with an idle time of 60 seconds: the agent ended its turn after 8 seconds, T3 marked the job as `awaited`, the krabice stayed on with “1 agent busy”, and `stop` asked first. After 245 seconds the job ended and the agent reported it. The krabice stopped by itself about a minute later.

**Memory** of one krabice, without the file cache: 230 to 330 MB with T3 idle, and 345 to 530 MB at the peak with one agent. Claude Code itself had 155 to 170 MB. A second agent that the first one started ran in the same process. Nothing was built or tested, so this says nothing about larger work.

## Round 6: the Debian package (27 December 2026)

Tested on Debian's official cloud image of Debian 13.8, in a virtual machine with 3 processors and 3.3 GB of memory, without any optional packages. No real agent and no sign-in to Claude were used there.

| Check | Result |
| --- | --- |
| Install the package | One `apt install` brings everything. The first krabice was ready about two minutes later |
| `krabice setup` right after it | **It said “ready”, but the base couldn't be built**, because the user's session had no D-Bus connection yet. Fixed: `setup` notices it and shows the command. It also checks for `catatonit` now |
| Restart the computer | Nothing starts by itself, and `list` says stopped. `open` brings back folders, `.git/hooks` protection, network rules, both kinds of ports, the memory limit, T3's projects and the sign-in to T3's page |
| Sudden power-off during a settings change | The same. The new settings are complete, and one small temporary file stays until the krabice is deleted |
| Power-off, then `delete` at once | The project folders are unchanged |
| Install a newer version while a krabice runs | It keeps running, also its ports. `restart` asks, builds the new base and makes a new container. The home folder stays |
| `apt purge`, restart, install again | A running krabice keeps running. Settings, data and conversations stay and work again |
| All tests against the installed package | Passed, after three tests were corrected that depended on the source folder, on the user's name, or on no other krabice command running at the same time. Six tests need the stand-in devices or a folder outside the home, and one needs IPv6. They were skipped there and passed on the usual computer |

The conversations themselves were only checked as T3's projects and sign-ins, because without an agent there are none.

## Round 7: four bugs from a review (28 December 2026)

Tested as `boxtest` on the usual computer, without a real agent. A “crash” is a krabice command that ends in the middle of a step, not a real power-off. For each bug, the new tests fail without the fix.

| Bug | Result |
| --- | --- |
| A new container wasn't always reverted | Fixed. The old container stays until T3 has started in the new one, for `update`, a new version and a changed setting. A changed setting keeps its base, also when the newest base has a damaged T3. `test_replace.py` tries a T3 that doesn't start, one whose data krabice can't read, and crashes at ten steps of replacing and going back. Each time the container, T3's data and `state.json` fit together after the next start |
| T3's backup couldn't be restored after an interrupted try | Fixed. It is unpacked first and then swapped. Leftovers, a missing `userdata`, planted links, a damaged backup and a stop at every move are in `test_logic.py` |
| Git hooks weren't protected outside the home | Fixed. A hook is refused there and `git commit` works. Projects that were deleted, new, or got a link as `.git/hooks` between two starts don't stop the krabice. A path with a comma, a colon or a quotation mark stays unprotected, with a warning |
| `~/.cargo` and `~/.gradle` could be added | Fixed. They are refused, and `~/.cargo/registry` and `~/.gradle/caches` still work |
| A krabice called `shared` or `base` waited for its own lock | Fixed. `shared` was tried with a real krabice, `base` and `all` only by the names of the locks |

Found but not changed: in the home, a read-only folder inside a writable one gets a writable `.git`, if it is a Git project.

All 356 tests pass, and one is skipped as before.

## Containers in a krabice (29 December 2026)

The bundle `podman`, tested on the owner's computer. `test_podman.py` passes, all 7 tests in 53 seconds. The full run afterwards, together with the small fixes of the same day: 383 tests pass in 21 minutes, and 7 are skipped, because they need the stand-in devices or a folder outside the home.

| Check | Result |
| --- | --- |
| Rights of the agent, T3 and the first program | None. Only programs that bring them can use `SETUID` and `SETGID` |
| IDs for nested containers | 65536 or more, without the krabice's root, and without a change on the computer |
| Containers, an image built with `apt-get`, PostgreSQL with `podman-compose` | Work |
| A blocked site, from a nested container with its own network and with the krabice's | Closed, also when it asks Podman's name server directly |
| Folders added later | Visible in a nested container, and a read-only one stays read-only |
| Restart, and removing the bundle | A nested container can be started again. Without the bundle, the krabice is as strict as before |

### Learned

- For an ordinary user, Podman gives rights from `--cap-add` to the program itself, not only to those that bring them. So all others are dropped by name.
- Debian's `newuidmap` is built without libcap. As a setuid program it needs `SYS_ADMIN`, with file capabilities only `SETUID`.
- Debian's AppArmor profile lets `pasta` open network namespaces only in `/run/user/<ID>/`. It also applies inside a krabice.

## NVIDIA graphics cards (30 December 2026)

The bundle `nvidia`, tested on the owner's computer with a GeForce GTX 1650 and NVIDIA's driver 595.104.02. `test_nvidia.py`, `test_folders.py` and `test_podman.py` together: 25 tests pass in 110 seconds, and 2 are skipped, because they need a folder outside the home. In the full run with the fixes in `master`, everything else passed too, except 8 tests in `test_questions.py`: they failed in every copy of the project that T3 makes, because `krabice` refuses folders in its own data. They are corrected. Other cards, several cards and other ways to install the driver were only tried with made-up files, in `test_logic.py`.

| Check | Result |
| --- | --- |
| CUDA and `nvidia-smi` | Work. A test writes to the memory of the card and reads it back |
| Rights of the agent | None, as in every krabice, with `no-new-privileges` and Podman's system call filter |
| Devices | Only `nvidiactl`, `nvidia-uvm` and the cards. CUDA works without `nvidia-uvm-tools` and `nvidia-modeset` |
| The driver's files | Neither the agent nor the root shell can change them |
| Restart, and removing the bundle | A restart keeps the container. Without the bundle, the devices, the files and their empty places are gone |

### Learned

- NVIDIA's container toolkit isn't needed. Podman 5.4.2 reads its descriptions only from `/etc/cdi` and `/var/run/cdi`, where an ordinary user can't write.
- `nvidia-modprobe -c 0` creates the device of a card, but with `-u` the same number means the device of CUDA. So it takes two calls.
- The libraries must have the version of the running driver, and their folder differs. `ldconfig -p` knows it.
- Deleting an empty file on which another namespace has mounted something also removes that mount. The mounted file itself stays.

## systemd in a krabice (31 December 2026)

The rule `allow_systemd`, which the bundle `podman` uses. Tested in a virtual machine with Debian 13 and an emulated processor, with longer time limits because of that, and not on the owner's computer yet. `test_podman.py` passes, all 14 tests. In `test_network.py`, 9 tests pass and 2 are skipped, because they need the stand-in devices. `test_life.py`, `test_logic.py`, `test_replace.py`, `test_update.py` and the tests of the time zone and the limits in `test_comfort.py` pass too. The tests of the network and `test_life.py` ran before the last changes, to the time zone, the port and the messages. The other test files weren't run.

| Check | Result |
| --- | --- |
| Rights of the agent, and of the services that systemd starts for it | As before: none |
| Limits and health checks of single nested containers | Work |
| Memory limit of the krabice, after the agent tried to lift it, also in a control group namespace of its own | Unchanged, and it still ends a program that needs too much |
| A service that the agent has set up | Starts with the krabice, but only with the network rules in place |
| The name server | The agent can't stop it, or move it to a control group of its own |
| `krabice` in a krabice | It builds its own base while T3 runs outside. Its T3 page, ports in both directions, a blocked site, the memory limit and deleting work. It was a copy of the source, without agents or bundles |
| Time zone in a shell from `podman exec`, in a service and in a krabice inside | That of the computer |
| A krabice from before, with the bundle `podman` | Asks again at the restart. Without a yes it runs on unchanged, with one it gets a new container and keeps its files |
| Installing `redis-server` with `apt install` | Works, with messages that the system's own systemd can't be reached |

### Learned

- `systemd --user` starts only if `/run/systemd/system` exists, and if it may create control groups.
- Podman expects the control groups of its pods below `user.slice/user-<ID>.slice/user@<ID>.service`. With other names, no pod starts, and so nothing from `podman-compose` does.
- The kernel protects the limits of a control group only from programs in the same namespace. In a new one, the agent could change the krabice's own limits, if their files belonged to it. They belong to root now, and Podman with `crun` also sets them one level higher.
- In a krabice, the steps of `podman build` share its network. The base starts T3 once to check it, and it used T3's usual port, which the T3 outside already has. The first test missed that, because it copied a finished base into the krabice. The owner's test found it.
- `podman exec` doesn't get the variables that T3 has. So the time zone is also in `/etc/localtime`.
- When the last nested container of a network ends, Podman can say “kill network process: permission denied”. It did that before this change too.
