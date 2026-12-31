# Gives a krabice systemd for the agent's own services, for the rule “allow_systemd”. Runs in the krabice at every start,
# just before T3: first with “groups” as root, then with “start” as the agent, who has no more rights with it than before.
set -e
cd /sys/fs/cgroup
user=$(stat -c %u /proc/1)
# The places are those of an ordinary computer, because Podman expects the groups of its pods there.
session=user.slice/user-$user.slice/user@$user.service

case $1 in
groups)
  # The agent may divide the krabice's memory, processor time and processes among its programs. The limits of the whole
  # krabice stay out of its reach, and so does what root runs, such as the name server.
  group=$(stat -c %g /proc/1)
  mkdir -p root user.slice/krabice "$session"
  every=$(sed 's/[^ ]*/+&/g' cgroup.controllers)
  for try in 1 2 3 4 5 6 7 8 9 10; do
    # Only a group without programs of its own can be divided. Some end or start meanwhile.
    for process in $(cat cgroup.procs); do
      place=user.slice/krabice
      [ "$(stat -c %u "/proc/$process" 2>/dev/null)" != 0 ] || place=root
      { echo "$process" > $place/cgroup.procs; } 2>/dev/null || true
    done
    { echo "$every" > cgroup.subtree_control; } 2>/dev/null && break
    [ $try != 10 ] || { echo "The control groups can't be divided." >&2; exit 1; }
    sleep 0.1
  done
  echo "$every" > user.slice/cgroup.subtree_control
  echo "$every" > "${session%/*}/cgroup.subtree_control"
  find . -maxdepth 1 -type f -exec chown 0:0 {} +  # Podman gives some of them to the agent's user
  for place in user.slice user.slice/krabice "${session%/*}" "$session"; do
    chown "$user:$group" "$place" "$place/cgroup.procs" "$place/cgroup.threads" "$place/cgroup.subtree_control"
  done
  mkdir -p /run/systemd/system  # systemd looks for it before it starts
  ;;
start)
  command -v /usr/lib/systemd/systemd >/dev/null || { echo "The Debian packages systemd and dbus-user-session are missing." >&2; exit 1; }
  mkdir -p -m 700 "$XDG_RUNTIME_DIR"
  echo $$ > "$session/cgroup.procs"
  cd
  setsid -f /usr/lib/systemd/systemd --user </dev/null >/dev/null 2>/tmp/systemd-errors.log
  tries=0
  until [ -S "$XDG_RUNTIME_DIR/bus" ]; do
    [ $tries -lt 300 ] || { cat /tmp/systemd-errors.log >&2; echo "It didn't answer within 30 seconds." >&2; exit 1; }
    tries=$((tries + 1))
    sleep 0.1
  done
  ;;
esac
