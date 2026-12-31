# Security

A krabice is a Podman container without administrator rights. An agent in it reaches only the [folders](folders.md) you added and the [network](network.md) you allowed. This page says what that doesn't cover.

## Your project

An agent can change or delete everything in its writable folders, and send it anywhere its network allows. Code it wrote can also do harm later, when you run it outside the krabice.

## Git hooks

`.git/hooks` is read-only in a krabice, so that an agent doesn't leave a script by accident that later runs on your computer. **This is no barrier against an agent that wants to.** Not protected are:

- hooks that were there before
- Git projects made after the krabice started or the folder was added, and those deeper than two levels in an added folder
- submodules, and a `.git/hooks` that is a link
- `core.hooksPath` and similar settings in `.git/config`, and a `.git/commondir` file
- outside your home, projects whose path has a comma, a colon or a quotation mark. `krabice` warns about it

## The sign-in for Claude Code

- It is a token that is valid for one year. It is in `~/.local/share/krabice/logins/claude/token`, which only your user can read. It isn't encrypted, just as with Claude Code itself on Linux.
- Only krabice that may use Claude Code get it. An agent there can read it, and send it anywhere its network allows.
- It never appears in the commands that `krabice` shows, in settings, or in `podman inspect`.

## Bundles that loosen restrictions

`podman` and `nvidia` make a krabice less protected against vulnerabilities in the kernel or in NVIDIA's driver. `krabice` asks before. [This table](own-bundles.md#loosen-restrictions) says what each rule changes.

## What is sent to others

- T3's telemetry and Claude Code's usage reports are off. T3 still fetches a public file from `raw.githubusercontent.com`.
- Claude Code's artifacts are off. Claude could publish these pages on claude.ai without asking. Turning `internet` off wouldn't prevent it, because Claude Code needs `claude.ai`. Like the hooks, this is no barrier against an agent that wants to.
