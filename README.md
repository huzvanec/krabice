# krabice

A krabice is a closed container on your computer in which AI agents work on one project, without permission prompts and without reaching your other files.

The program `krabice` makes and runs them. In each one runs [T3 Code](https://github.com/pingdotgg/t3code), a page in your browser where you talk to the agents. Podman does the separating.

**Not finished yet.** Everything below works. A security round and packages for Debian come next.

## Start

You need Debian 13 or newer with Podman, `uidmap`, `nftables` and `passt`.

```
bin/krabice             # the screen. The first time, it welcomes you and helps with the first krabice
bin/krabice new         # asks about a new krabice. Enter accepts each suggestion
bin/krabice setup       # checks this computer and shows your sign-ins, whenever you want
bin/krabice help        # all commands. "krabice help net" or "krabice net --help" explains one
```

Everything on the screen is also a command, such as `krabice website open` for a krabice called `website`. `krabice website` opens its page. The keys are at the bottom of the screen: Q closes a page, Esc goes one step back, and L shows everything that `krabice` ran.

For completion with the Tab key, add this line to `~/.bashrc`, with the path to your `krabice`:

```
source <(krabice completion bash)
```

## You see what it does

`krabice` shows everything it does on your computer, in dim lines:

```
# Is website running?
$ podman container inspect krabice-website
# Save the settings of website
> write ~/.config/krabice/krabice/website.toml
```

`#` says why, `$` is a command, and `>` is a file or folder that it writes or deletes. These are the only places it writes to:

| Where | What |
| --- | --- |
| `~/.config/krabice/` | Settings, one file per krabice, and your own tools and agents. You can edit them |
| `~/.local/share/krabice/` | The data of each krabice, such as conversations, and shared downloads |
| `/run/user/<your ID>/krabice/` | Notes about running krabice, gone after a restart |
| Podman's own storage | The base for all krabice, stored once |

The dim lines go to the error output, so `2>/dev/null` hides them.

## Stopping

A krabice stops by itself after an hour without use. Change that with `krabice website idle 3h`, `1h30m` or `never`. The shortest time is 5 minutes. It counts as used while an agent works or waits for your answer, T3 is open in a browser, something is connected to an opened port, or T3 has an active scheduled task. If you leave T3 open in a tab, the krabice keeps running.

T3 also has a button **Stop krabice**, among the project's scripts. It stops the krabice at once, even while an agent works.

## Files

A krabice sees only the folders you add. They have the same path as on your computer. Add one with `krabice website folder add ~/code/docs --read-only`. Deleting a krabice never touches your project folders.

## Network

Three ticks say what a krabice can reach:

| | At first | What |
| --- | --- | --- |
| `internet` | on | All public addresses |
| `computer` | off | Servers on your own computer |
| `home` | off | Your router, printer and other devices |

```
krabice website net home on                       # turn a tick on or off
krabice website net allowed add 192.168.1.20      # always reachable, whatever the ticks say
krabice website net blocked add example.com       # never reachable. This wins over everything
krabice website net computer-port add 5432        # a database that listens only on your computer's 127.0.0.1
```

- `github.com` in a list covers the site and all its subdomains.
- Blocking a name isn't watertight, because a program that already knows the address can still use it. Blocking an address or a range is.
- With all three ticks off, only the allowed list stays open, and what the chosen agents and tools need. The screen shows those sites with the reason.
- IPv6 is always closed.

## Ports

If a web server runs in a krabice, open its port to see it in your browser:

```
krabice website port add 5173                     # at http://localhost:5173, on your computer only
krabice website port add 5173 --as 8080           # with another number
krabice website port add 5173 --network           # also for your phone, until the krabice stops
```

With `--network`, everyone in your network can open it. Some features of a phone, such as its camera, need https and don't work this way. T3's own page is never open to the network.

For each open port runs a small helper, which ends with the krabice. See them all with `systemctl --user list-units 'krabice-*'`.

## Agents and tools

```
krabice website agent add claude
krabice website install template latex
krabice website install apt gnuplot
```

**Agents** need a sign-in. You sign in once for all krabice, with A on the first screen or with `krabice agents sign-in claude`. Each krabice has its own list of the agents it may use.

**Tools** come as templates: `python` and `web` (Node.js, npm and pnpm), which are ticked at first, and `java21`, `java25`, `android`, `latex` (small, from Debian), `latex-texlive` (your own TeX Live, read-only), `office` and `playwright`. Android always uses Java 21.

### Your own ones

| | Your own | Examples that come with krabice |
| --- | --- | --- |
| Tools | `~/.config/krabice/templates/<name>/template.toml` | `krabice/templates/` |
| Agents | `~/.config/krabice/agents/<name>/agent.toml` | `krabice/agents/` |

The questions and lists mark them with "added by you". One with the same name as a ready-made one replaces it. `{shared}` in such a file is a folder for all krabice, which a krabice sees as `/opt/krabice/<name>`. Files in `~/.config/krabice/skills/` are readable in every krabice as skills for Claude Code.

### Shared downloads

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

## The sign-in for Claude Code

- It is a token that Claude Code makes for this purpose and that is valid for one year. `krabice` stores it in `~/.local/share/krabice/logins/claude/token`. Only your user can read the file, but it isn't encrypted. Claude Code itself does the same on Linux.
- Only krabice that may use Claude Code get the token. The agent in such a krabice can read it, and could send it anywhere its network allows. Turning `internet` off limits that.
- A krabice takes over a new sign-in at its next open.
- The token never appears in the commands `krabice` shows, in settings files, or in what `podman inspect` prints.
- You can sign in to other agents in T3, under **Settings → Providers**, once per krabice.

## Committing and merging

Agents commit as `<krabice> agent`, and so does T3's **Commit** button. T3 hides that button at first: turn on **Git actions** in **Settings → Appearance → Thread details**. Without a message of yours, T3 lets the agent's model write one.

T3 can only merge pull requests on a host such as GitHub. To merge a branch locally, run `git merge <branch>` in T3's terminal, which merges as the agent, or on your computer, which merges as you. The screen of a running krabice lists the branches that aren't merged yet, with the command for each.

`krabice website clean` deletes the project copies that T3 made for conversations and whose work is merged. The branches, the commits and the conversations stay. It never deletes a copy with changes that aren't committed. If a copy has files that Git ignores, such as `.env`, you see them first and decide.

## Good to know

- An agent can change or delete everything in its writable folders. Keep a copy of your work elsewhere, for example with `git push`.
- `.git/hooks` is read-only in a krabice, so an agent can't leave a script there that runs on your computer. Two ways remain: `core.hooksPath` and similar settings in `.git/config`, and a `.git/commondir` file. Projects deeper than two levels inside an added folder aren't protected.
- T3's telemetry is off and locked, and its settings switch off Claude Code's usage reports. T3 still fetches a public file from `raw.githubusercontent.com`.

## Tests

```
python3 -m pytest tests/test_logic.py      # fast
python3 -m pytest tests                    # starts real krabice, takes about 15 minutes
```

Run them as an ordinary user. They make their own folder in your home and remove it again.
