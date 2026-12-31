# Your own bundles, agents and skills

| | Where | Examples |
| --- | --- | --- |
| Bundles | `~/.config/krabice/bundles/<name>/bundle.toml` | [krabice/bundles](../krabice/bundles) |
| Agents | `~/.config/krabice/agents/<name>/agent.toml` | [krabice/agents](../krabice/agents) |
| Skills | `~/.config/krabice/skills/<name>/SKILL.md` | |

In the installed package, the examples are in `/usr/share/krabice/krabice/`. A bundle or agent of yours with the same name replaces the ready-made one.

Claude Code finds your skills in every krabice, and agents can't change them.

## What a bundle can do

The quickest way is to copy a similar one. Some settings that aren't obvious:

- `sites`: the sites it needs, for krabice with `internet` off.
- `about`: tells agents how to use it, as a short Markdown list. See `podman`.
- `{shared}`: a folder for all krabice, which they see as `/opt/krabice/<name>`.
- Its own source of Debian packages: see `java21`.
- `mount_nvidia_driver = true`: the folder has the libraries of the computer's NVIDIA driver and `nvidia-smi`, read-only. Set `LD_LIBRARY_PATH = "{shared}"` under `[env]`. It can't have a `shared` folder too.

An installer that writes its version to `$SHARED/.version` gets it back as `$INSTALLED` at the next update. It can end with `exit 10` if there is nothing newer.

## Loosen restrictions

Some software doesn't work with the usual restrictions. A bundle can loosen them for the krabice that use it. `krabice` asks you first, and all other krabice stay as strict as before.

```toml
[container]
allow_setuid_programs = true
```

| Rule | What it changes |
| --- | --- |
| `allow_setuid_programs` | Programs such as `newuidmap` can have more rights than the agent that starts them. It leaves out `no-new-privileges` and allows `SETUID` and `SETGID`, but only to such programs. Debian's own, such as `su`, have no such rights in a krabice, but a script can turn one on again with `chmod u+s` |
| `allow_chroot_and_sethostname` | The kernel no longer refuses these two system calls to everyone. It still checks the rights of the caller |
| `unmask_proc_and_sys` | `/proc` and `/sys` are shown without Podman's masks |
| `add_tun_device` | Adds `/dev/net/tun`, for programs that make a network of their own |
| `add_nvidia_devices` | Adds `/dev/nvidiactl`, `/dev/nvidia-uvm` and `/dev/nvidia0` for each NVIDIA card |
| `allow_systemd` | Runs systemd for the agent's own services, without more rights than the agent has. The agent can divide the krabice's limits among its programs, but not raise them. Needs the packages `systemd` and `dbus-user-session` |
