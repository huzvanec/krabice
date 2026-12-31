# Folders and backups

A krabice sees only the folders you add, at the same path as on your computer, and a few that `krabice` adds by itself. `krabice website folder` lists them all.

```
krabice website folder add ~/code/docs --read-only
krabice website folder remove ~/code/docs
```

- Folders that usually hold logins, such as `~/.ssh` or `~/.claude`, are refused.
- If you remove a folder or make it read-only, programs that already use it keep their access until you restart the krabice.
- Folders outside your home always need a restart.
- Don't add the same Git project to several krabice. Git can then disconnect the [worktrees](agents.md#several-agents-at-once) of the others. Use a clone for each.

## Git backups

```
krabice website backup on
krabice website backup            # list them
krabice website backup keep 10    # for each project. Otherwise 5
git clone <file> restored         # get one back
```

At every start, before the agents do anything, this saves the commits of the writable Git projects to `~/.local/share/krabice/backups/`, which no krabice can see.

**Files you haven't committed aren't included.** The backups are on the same disk, so keep using `git push`.

To turn backups on for all new krabice, write `backup = true` into `~/.config/krabice/config.toml`.

T3's conversations and settings are saved there too, before a krabice gets a new base, for example with `krabice update`. The last two are kept. `krabice website delete` deletes these, but not the Git backups.

## Shared downloads

All krabice share their downloads in `~/.local/share/krabice/shared/cache`, so a library isn't downloaded for each one. Only Yarn and Deno keep theirs in each krabice.

- pnpm and uv also store the libraries only once, and so does Playwright with its browsers.
- All krabice can read each other's Gradle folder. Don't put passwords into a `gradle.properties` there.
- If pnpm complains after you used a project both in a krabice and on your computer, run `pnpm install`.
- `krabice` never clears this folder. If you delete it, install your projects' libraries again.
