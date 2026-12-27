# box

`box` gives each project its own locked-down Podman container with [T3 Code](https://github.com/pingdotgg/t3code) inside. AI agents can work there without permission prompts, and without reaching your other files.

**Not finished yet.** Everything below works. A security round and packages for Debian come next.

## Start

You need Debian 13 or newer with Podman, `uidmap`, `nftables` and `passt`.

```
bin/box setup       # checks this computer, signs in to Claude Code
bin/box new         # asks about the new box, Enter accepts each suggestion
bin/box             # the screen with all boxes
bin/box help        # all commands
```

Everything on the screen is also a command, such as `box touchpad open`. `box touchpad` opens the screen of one box. Press L there to see every command that `box` ran.

## Stopping

A box stops by itself after an hour without use. Change that with `box touchpad idle 3h`, or `never`. It counts as used while an agent works or waits for your answer, T3 is open in a browser, something is connected to an opened port, or T3 has an active scheduled task. If you leave T3 open in a tab, the box keeps running.

T3 also has a button **Stop box**, among the project's scripts. It stops the box at once, even while an agent works.

## You see what it does

`box` prints every command it runs on your computer as a dim line that starts with `$`. Dim lines that start with `#` are files and folders it changes. These are the only places it writes to:

| Where | What |
| --- | --- |
| `~/.config/box/` | Settings, one file per box. You can edit them |
| `~/.local/share/box/` | The boxes' own data, such as conversations |
| `/run/user/<your ID>/box/` | Notes about running boxes, gone after a restart |
| Podman's own storage | The base for all boxes, about 1 GB, stored once |

The dim lines go to the error output, so `2>/dev/null` hides them.

## What a box can reach

- **Files:** only the folders you add. They have the same path as on your computer. Add one with `box touchpad folder add ~/code/docs --read-only`.
- **Network:** `internet` (the default) is the public internet, but not your computer or other devices at home. `selected` is only the sites on the whitelist. `everything` has no limits except the blacklist.
- `github.com` in a list covers the site and all its subdomains. The blacklist always wins. It blocks names, so a program that already knows an address can still use it.
- **Web servers in the box:** `box touchpad port add 5173` opens one at `http://localhost:5173`, on your computer only.

Deleting a box never touches your project folders.

## Tools

```
box touchpad install template latex
box touchpad install apt gnuplot
```

Ready-made templates: `claude`, `java`, `android`, `latex` (small, from Debian), `latex-texlive` (your own TeX Live, read-only), `office` and `playwright`.

Your own templates go into `~/.config/box/templates/<name>/template.toml`. Use the ones in `box/templates/` as examples. `{shared}` in a template is its folder for all boxes, which a box sees as `/opt/box/<name>`. Files in `~/.config/box/skills/` are readable in every box as skills for Claude Code.

**Downloads are shared** by all boxes, in `~/.local/share/box/shared/cache`:

- pnpm and uv store a library once and link it into each project. npm and pip share only the download.
- Each box has its own Gradle folder. Gradle itself and the downloaded libraries are links to shared folders. All boxes can read these Gradle folders, so don't put passwords into a `gradle.properties` there.
- `box` never clears this folder by itself. If you delete it, run your projects' normal install command again.
- A pnpm project used in a box and on your computer switches between two stores. If pnpm complains, run `pnpm install`.

## Backups

At each open, `box` saves the commits of your writable Git projects to `~/.local/share/box/backups/<box>/`, which no box can see. It keeps the last five, and skips it when nothing changed. **Files you haven't committed aren't included.** To restore, run `git clone <file>.bundle restored`.

Before `box update`, and when a newer `box` replaces a container, it also saves T3's conversations and settings there, as `t3-<time>.tar.gz`. It keeps the last two.

## Updating

`box update` builds a new base with Debian's current packages, installs the newest Claude Code, and gives every box a new container. Running boxes restart. If T3 doesn't start in a new container, that box goes back to its old one. T3 itself gets newer only with a newer `box`.

## Signing in

`box setup` signs in to Claude Code once for all boxes. Run it again to switch to another account; each box takes it over at its next open. You can sign in to other agents in T3, under **Settings → Providers**, once per box.

- The login is a token that Claude Code makes for this purpose and that is valid for one year. `box` stores it in `~/.local/share/box/logins/claude/token`. Only your user can read the file, but it isn't encrypted. Claude Code itself does the same on Linux.
- Only boxes with the template `claude` get the token. The agent in such a box can read it, and could send it anywhere its network allows. The network mode `selected` limits that.
- The token never appears in the commands `box` shows, in settings files, or in what `podman inspect` prints.

## Committing and merging

Agents commit as `<box> agent`, and so does T3's **Commit** button. T3 hides that button at first: turn on **Git actions** in **Settings → Appearance → Thread details**. Without a message of yours, T3 lets the agent's model write one.

T3 can only merge pull requests on a host such as GitHub. To merge a branch locally, run `git merge <branch>` in T3's terminal, which merges as the agent, or on your computer, which merges as you. The screen of a running box lists the branches that aren't merged yet, with the command for each.

`box touchpad clean` removes working copies that are merged. It never removes one with changes that aren't committed, and the branches stay.

## Good to know

- An agent can change or delete everything in its writable folders. Keep a copy of your work elsewhere, for example with `git push`.
- `.git/hooks` is read-only in a box, so an agent can't leave a script there that runs on your computer. Two ways remain: `core.hooksPath` and similar settings in `.git/config`, and a `.git/commondir` file. Projects deeper than two levels inside an added folder aren't protected.
- T3's telemetry is off and locked, and the template for Claude Code switches off its usage reports. T3 still fetches a public file from `raw.githubusercontent.com`.

## Tests

```
python3 -m pytest tests/test_logic.py      # fast
python3 -m pytest tests                    # starts real boxes, takes a few minutes
```

Run them as an ordinary user. They make their own folder in your home and remove it again.
