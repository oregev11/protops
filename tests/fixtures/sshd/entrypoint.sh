#!/bin/sh
# Creates the `lab` user with $AUTHORIZED_KEY, in the group of the mounted Docker socket, with
# $LAB_ENV as its ~/.protops.env (unless LAB_ENV is empty: a box without one), then runs sshd.
set -e
gid=$(stat -c %g /var/run/docker.sock)
getent group "$gid" >/dev/null || addgroup -g "$gid" dockerhost
group=$(getent group "$gid" | cut -d: -f1)
adduser -D -s /bin/sh lab && passwd -u lab >/dev/null 2>&1 || true
addgroup lab "$group"
mkdir -p /home/lab/.ssh && echo "$AUTHORIZED_KEY" > /home/lab/.ssh/authorized_keys
[ -n "$LAB_ENV" ] && printf '%s\n' "$LAB_ENV" > /home/lab/.protops.env
chown -R lab /home/lab && chmod 700 /home/lab/.ssh && chmod 600 /home/lab/.ssh/authorized_keys
exec /usr/sbin/sshd -D -e
