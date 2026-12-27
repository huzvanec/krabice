# krabice

`krabice` gives each project its own locked-down Podman container with [T3 Code](https://github.com/pingdotgg/t3code) inside. AI agents can work there without permission prompts, and without reaching your other files.

**Not finished yet.** Everything below works. A security round and packages for Debian come next.

## Start

You need Debian 13 or newer with Podman, `uidmap`, `nftables` and `passt`.

```
bin/krabice setup       # checks this computer, signs in to Claude Code
bin/krabice new         # asks about the new krabice, Enter accepts each suggestion
bin/krabice             # the screen with all krabice
bin/krabice help        # all commands
```

Everything on the screen is also a command, such as `krabice touchpad open`. `krabice touchpad` opens the screen of one krabice. Press L there to see every command that `krabice` ran.

## Stopping

A krabice stops by itself after an hour without use. Change that with `krabice touchpad idle 3h`, or `never`. It counts as used while an agent works or waits for your answer, T3 is open in a browser, something is connected to an opened port, or T3 has an active scheduled task. If you leave T3 open in a tab, the krabice keeps running.

T3 also has a button **Stop krabice**, among the project's scripts. It stops the krabice at once, even while an agent works.

## You see what it does

`krabice` prints every command it runs on your computer as a dim line that starts with `$`. Dim lines that start with `#` are files and folders it changes. These are the only places it writes to:

| Where | What |
| --- | --- |
| `~/.config/krabice/` | Settings, one file per krabice. You can edit them |
| `~/.local/share/krabice/` | The data of each krabice, such as conversations |
| `/run/user/<your ID>/krabice/` | Notes about running krabice, gone after a restart |
| Podman's own storage | The base for all krabice, about 1 GB, stored once |

The dim lines go to the error output, so `2>/dev/null` hides them.

## What a krabice can reach

- **Files:** only the folders you add. They have the same path as on your computer. Add one with `krabice touchpad folder add ~/code/docs --read-only`.
- **Network:** `internet` (the default) is the public internet, but not your computer or other devices at home. `selected` is only the sites on the whitelist. `everything` has no limits except the blacklist.
- `github.com` in a list covers the site and all its subdomains. The blacklist always wins. It blocks names, so a program that already knows an address can still use it.
- **Web servers in the krabice:** `krabice touchpad port add 5173` opens one at `http://localhost:5173`, on your computer only.

Deleting a krabice never touches your project folders.

## Tools

```
krabice touchpad install template latex
krabice touchpad install apt gnuplot
```

Ready-made templates: `python`, `web`, `java21`, `java25`, `android`, `latex` (small, from Debian), `latex-texlive` (your own TeX Live, read-only), `office` and `playwright`.

Your own templates go into `~/.config/krabice/templates/<name>/template.toml`. Use the ones in `krabice/templates/` as examples. An agent is described in the same way, but in `~/.config/krabice/agents/<name>/agent.toml`, as in `krabice/agents/`. `{shared}` in a template is its folder for all krabice, which a krabice sees as `/opt/krabice/<name>`. Files in `~/.config/krabice/skills/` are readable in every krabice as skills for Claude Code.

**Downloads are shared** by all krabice, in `~/.local/share/krabice/shared/cache`:

- pnpm and uv store a library once and link it into each project. npm and pip share only the download.
- Each krabice has its own Gradle folder. Gradle itself and the downloaded libraries are links to shared folders. All krabice can read these Gradle folders, so don't put passwords into a `gradle.properties` there.
- `krabice` never clears this folder by itself. If you delete it, run your projects' normal install command again.
- A pnpm project used in a krabice and on your computer switches between two stores. If pnpm complains, run `pnpm install`.

## Backups

At each open, `krabice` saves the commits of your writable Git projects to `~/.local/share/krabice/backups/<krabice>/`, which no krabice can see. It keeps the last five, and skips it when nothing changed. **Files you haven't committed aren't included.** To restore, run `git clone <file>.bundle restored`.

Before `krabice update`, and when a newer `krabice` replaces a container, it also saves T3's conversations and settings there, as `t3-<time>.tar.gz`. It keeps the last two.

## Updating

`krabice update` builds a new base with Debian's current packages, installs the newest Claude Code, and gives every krabice a new container. Running krabice restart. If T3 doesn't start in a new container, that krabice goes back to its old one. T3 itself gets newer only with a newer `krabice`.

## Signing in

`krabice setup` signs in to Claude Code once for all krabice. Run it again to switch to another account; each krabice takes it over at its next open. You can sign in to other agents in T3, under **Settings → Providers**, once per krabice.

- The login is a token that Claude Code makes for this purpose and that is valid for one year. `krabice` stores it in `~/.local/share/krabice/logins/claude/token`. Only your user can read the file, but it isn't encrypted. Claude Code itself does the same on Linux.
- Only krabice with the template `claude` get the token. The agent in such a krabice can read it, and could send it anywhere its network allows. The network mode `selected` limits that.
- The token never appears in the commands `krabice` shows, in settings files, or in what `podman inspect` prints.

## Committing and merging

Agents commit as `<krabice> agent`, and so does T3's **Commit** button. T3 hides that button at first: turn on **Git actions** in **Settings → Appearance → Thread details**. Without a message of yours, T3 lets the agent's model write one.

T3 can only merge pull requests on a host such as GitHub. To merge a branch locally, run `git merge <branch>` in T3's terminal, which merges as the agent, or on your computer, which merges as you. The screen of a running krabice lists the branches that aren't merged yet, with the command for each.

`krabice touchpad clean` removes working copies that are merged. It never removes one with changes that aren't committed, and the branches stay.

## Good to know

- An agent can change or delete everything in its writable folders. Keep a copy of your work elsewhere, for example with `git push`.
- `.git/hooks` is read-only in a krabice, so an agent can't leave a script there that runs on your computer. Two ways remain: `core.hooksPath` and similar settings in `.git/config`, and a `.git/commondir` file. Projects deeper than two levels inside an added folder aren't protected.
- T3's telemetry is off and locked, and the template for Claude Code switches off its usage reports. T3 still fetches a public file from `raw.githubusercontent.com`.

## Tests

```
python3 -m pytest tests/test_logic.py      # fast
python3 -m pytest tests                    # starts real krabice, takes a few minutes
```

Run them as an ordinary user. They make their own folder in your home and remove it again.
