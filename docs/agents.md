# Agents

```
krabice agents sign-in claude       # once for all krabice
krabice website agent add claude    # let this krabice use it
```

Each krabice has its own list of agents. A running one takes over a new sign-in after a restart. You can sign in to other agents in T3, under **Settings → Providers**, once per krabice.

[Security](security.md#the-sign-in-for-claude-code) says how the sign-in is stored.

## Commits and merging

Agents commit as `<krabice> agent`, and so does T3's **Commit** button. To see that button, turn on **Git actions** in **Settings → Appearance → Thread details**.

T3 can merge only pull requests, for example on GitHub. To merge a branch locally, run `git merge <branch>` in T3's terminal or on your computer. The screen of a running krabice lists the branches that aren't merged yet.

## Several agents at once

Conversations in the same folder share its files and branch, so agents can overwrite each other's changes. Give each its own copy, a Git worktree: before the first message, change **Current checkout** to **New worktree** and pick a base branch. **Default workspace** in T3's settings makes this the default.

- Changes that aren't committed are missing in a new worktree, and so are files that Git ignores, such as `.env` and `node_modules`.
- New worktrees start from your local branch. If you merge on GitHub, pull first.
- If new worktrees fail, turn off **Start from remote** in T3's settings. It needs access to the remote.
- All agents share the krabice's memory and ports, so two web servers need different ports.

`krabice website clean` deletes the worktrees whose work is merged. Branches, commits and conversations stay. It never deletes changes that aren't committed, and asks before it deletes ignored files such as `.env`.
