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

# Debian's helpers run as root and would need far more rights. This way each has only the one it needs.
chmod u-s /usr/bin/newuidmap /usr/bin/newgidmap
setcap cap_setuid=ep /usr/bin/newuidmap
setcap cap_setgid=ep /usr/bin/newgidmap

# D-Bus brings a program that starts services of the whole system as root. There are none here.
chmod u-s /usr/lib/dbus-1.0/dbus-daemon-launch-helper

# systemd's journal doesn't run here.
cat > /etc/containers/containers.conf <<'EOF'
[containers]
log_driver = "k8s-file"

[engine]
cgroup_manager = "systemd"
events_logger = "file"
EOF
mkdir -p /etc/containers/registries.conf.d
echo 'unqualified-search-registries = ["docker.io"]' > /etc/containers/registries.conf.d/krabice.conf

cat > /usr/local/bin/podman <<'EOF'
#!/bin/sh
export BUILDAH_ISOLATION="${BUILDAH_ISOLATION:-chroot}"
exec /usr/bin/podman "$@"
EOF
chmod 755 /usr/local/bin/podman

about=/etc/krabice/about.md
grep -qF 'You can run containers here' $about || cat >> $about <<'EOF'
- You can run containers here with `podman`, `podman build` and `podman-compose`. There is no `docker`.
  - All containers together can't use more than the memory limit above. A smaller limit for one container works, for example with `--memory`.
  - The steps of `podman build` share this network, so ports that are used here are taken there too, such as T3's 3773.
  - systemd runs here for your own services only: use `systemctl --user` and `systemd-run --user`. There is no journal, and plain `systemctl` doesn't work.
  - If a container left files in a project that you can't delete, use `podman unshare rm -r FILE`.
  - Images come from Docker Hub. If another registry is blocked, ask the owner to allow it, as for any site.
  - Images and volumes fill the owner's disk. Remove what you don't need any more.
EOF
