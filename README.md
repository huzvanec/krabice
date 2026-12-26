# box

`box` gives each project its own locked-down Podman container with [T3 Code](https://github.com/pingdotgg/t3code) inside. AI agents can work there without permission prompts, and without reaching your other files.

**Not finished yet.** Creating, opening, stopping and deleting boxes works, and so do folders, ports and network rules. Installing agents and tools, the screen, idle stop and updates come next.

## Start

You need Debian 13 or newer with Podman, `uidmap`, `nftables` and `passt`.

```
bin/box setup                      # checks this computer and prepares the first box
bin/box new touchpad ~/code/touchpad
bin/box touchpad open              # opens T3 in your browser
bin/box help                       # all commands
```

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

## Good to know

- An agent can change or delete everything in its writable folders. Keep a copy of your work elsewhere, for example with `git push`.
- An agent can change a project's Git settings and hooks, and those can run programs when you use Git in that project on your computer.
- T3's telemetry is off and locked. T3 still fetches a public file from `raw.githubusercontent.com`.

## Tests

```
python3 -m pytest tests/test_logic.py      # fast
python3 -m pytest tests                    # starts real boxes, takes a few minutes
```

Run them as an ordinary user. They make their own folder in your home and remove it again.
