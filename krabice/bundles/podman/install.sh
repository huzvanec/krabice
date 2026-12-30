# Lets the agent start containers of its own. Runs as root in the krabice, once for each new container.
set -e
user=$(stat -c %u /proc/1)
group=$(stat -c %g /proc/1)
name=$(getent passwd "$user" | cut -d: -f1)

# All IDs that exist in the krabice for nested containers, except the agent's own, which Podman adds itself, and
# except 0: the krabice's root may ask Podman's name server directly, so it could reach blocked sites.
ranges() {
  awk -v name="$name" -v own="$2" '
    function give(from, to) { if (from <= to) print name ":" from ":" to - from + 1 }
    {
      from = $1 > 0 ? $1 : 1
      to = $1 + $3 - 1
      if (own < from || own > to) give(from, to)
      else { give(from, own - 1); give(own + 1, to) }
    }' "$1"
}
ranges /proc/self/uid_map "$user" > /etc/subuid
ranges /proc/self/gid_map "$group" > /etc/subgid

# Without this bundle, su, mount and similar programs can't get root's rights. It should stay that way. Debian's two
# helpers for nested containers would need far more rights as root. This way each has only the one it needs.
find /usr -xdev -type f -perm /6000 -exec chmod ug-s {} +
setcap cap_setuid=ep /usr/bin/newuidmap
setcap cap_setgid=ep /usr/bin/newgidmap

# There is no systemd here, and the control groups are read-only.
cat > /etc/containers/containers.conf <<'EOF'
[containers]
cgroups = "disabled"
log_driver = "k8s-file"

[engine]
cgroup_manager = "cgroupfs"
events_logger = "file"
EOF
mkdir -p /etc/containers/registries.conf.d
echo 'unqualified-search-registries = ["docker.io"]' > /etc/containers/registries.conf.d/krabice.conf

# Podman notes there what runs. The notes must be gone after a restart, and /run/user is empty then.
cat > /usr/local/bin/podman <<'EOF'
#!/bin/sh
if [ -z "$XDG_RUNTIME_DIR" ]; then
  export XDG_RUNTIME_DIR="/run/user/$(id -u)"
  mkdir -p -m 700 "$XDG_RUNTIME_DIR"
fi
export BUILDAH_ISOLATION="${BUILDAH_ISOLATION:-chroot}"
exec /usr/bin/podman "$@"
EOF
chmod 755 /usr/local/bin/podman

about=/etc/krabice/about.md
grep -qF 'You can run containers here' $about || cat >> $about <<'EOF'
- You can run containers here with `podman`, `podman build` and `podman-compose`. There is no `docker`.
  - Limits for one container, such as `--memory`, don't work, and health checks don't run by themselves. Run one with `podman healthcheck run NAME`.
  - If a container left files in a project that you can't delete, use `podman unshare rm -r FILE`.
  - Images come from Docker Hub. If another registry is blocked, ask the owner to allow it, as for any site.
  - Images and volumes fill the owner's disk. Remove what you don't need any more.
EOF
