# Everyday use

After a krabice's name, a verb does something and a noun shows something: `krabice website port` lists the open ports, `krabice website port add 5173` opens one. `krabice help port` explains a command.

On the screen, the keys are at the bottom. Q closes a page, Esc goes one step back, and L shows everything that `krabice` ran.

## Start and stop

| Command | What it does |
| --- | --- |
| `krabice website open` | Starts it if needed and opens T3 in your browser |
| `krabice website open --sign-in` | Prints a sign-in link for another browser. It works once, within 5 minutes |
| `krabice website start` | Starts it without the browser |
| `krabice website stop` | Stops it. T3's button **Stop krabice** does the same, even while an agent works |
| `krabice website restart` | Ends everything that runs in it and starts it again |

If you gave a krabice a name that later became a command, use two dashes: `krabice -- website open`.

**Stopping by itself.** A krabice stops after an hour without use. Change that with `krabice website idle 3h` or `never`. The minimum is 5 minutes. It counts as used while:

- an agent works, or waits for you or for its own background work
- T3 is open in a browser, even in a forgotten tab
- something is connected to an open port
- T3 has an active scheduled task

Servers, containers and calculations that only run in the background don't count.

**Memory.** Each krabice may use up to three quarters of your computer's memory, at most 8 GB. Change that with `krabice website memory 4g` or `unlimited`. At the limit, a program inside is ended, usually the largest. Several large krabice together can still fill the memory.

**Time zone.** A krabice uses your computer's. If it changes, restart the krabice.

## New containers

Updates and some changes, such as removing a package, need a new container. `krabice` tells you before. Files in your folders and in the krabice's home stay, and so do conversations and installed packages. **What you changed yourself in the root shell (`krabice website shell`) is lost.**

If T3 doesn't start in the new container, the krabice goes back to the old one.

## Update

`krabice update` gets the newest Debian packages, T3, Claude Code and other tools, and gives every krabice a new container. Running ones stop for a moment. If `krabice` can't work with the newest T3, your krabice keep the one they have.

To update `krabice` itself, install the new package. `krabice --version` shows which one you have. Running krabice continue, and get a new container at their next start if they need one. If one no longer starts, install the previous version again.

## What it does on your computer

`krabice` shows every command it runs and every file it writes or deletes:

```
# Check if “website” is running
$ podman container inspect krabice-website
# Save the settings of “website”
> write ~/.config/krabice/krabice/website.toml
```

`2>/dev/null` hides these lines. It writes only here:

| Where | What |
| --- | --- |
| `~/.config/krabice/` | Settings, and your own bundles, agents and skills. You can edit them |
| `~/.local/share/krabice/` | Data of each krabice, sign-ins, backups and shared downloads |
| `/run/user/<your ID>/krabice/` | Notes about running krabice |
| Podman's storage | The containers and their base. Other containers and images are never touched |

After a crash, the next command tidies up.

## Remove

`krabice website delete` deletes a krabice with its conversations, but never your project folders.

`sudo apt remove krabice` removes only the program. Your krabice work again after a new installation. To delete everything:

1. Run `krabice <name> delete` for each krabice.
2. Remove the base that `podman images localhost/krabice` shows, with `podman rmi`.
3. Remove the package.
4. Delete `~/.config/krabice` and `~/.local/share/krabice`. This includes your backups.
