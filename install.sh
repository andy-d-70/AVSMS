#!/usr/bin/env bash
# Install or update Switch Overview on Debian or Ubuntu. Safe to run again:
# an existing config, user file and database are kept.
#   sudo ./install.sh         run with systemd (default)
#   sudo ./install.sh --pm2   run with pm2 (pm2 must be installed system-wide)
set -euo pipefail
umask 022   # the service user must be able to read the app and venv

APP_DIR=/opt/switch-overview
ETC_DIR=/etc/switch-overview
STATE_DIR=/var/lib/switch-overview
CONFIG=$ETC_DIR/config.yaml
SVC_USER=switchoverview
UNIT=switch-overview

die() { echo "ERROR: $*" >&2; exit 1; }
step() { echo; echo "==> $*"; }

# pm2 always runs as the service user, with its own home directory
as_pm2() { runuser -u "$SVC_USER" -- env HOME="$STATE_DIR" PM2_HOME="$STATE_DIR/.pm2" pm2 "$@"; }
check_config() {
    runuser -u "$SVC_USER" -- venv/bin/python -m switch_overview --config "$CONFIG" check-config \
        || die "config check failed; not restarted"
}

case "$#:${1-}" in
    0:) mode=systemd ;;
    1:--pm2) mode=pm2 ;;
    *) die "usage: sudo ./install.sh [--pm2]" ;;
esac
[[ $EUID -eq 0 ]] || die "run with sudo: sudo ./install.sh"
src=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
[[ $src == "$APP_DIR" ]] || die "the repo must be cloned to $APP_DIR (found: $src)"
command -v apt-get >/dev/null || die "apt-get not found (Ubuntu/Debian only)"
cd "$APP_DIR"

# never let systemd and pm2 both start the app
if [[ $mode == pm2 ]]; then
    command -v pm2 >/dev/null || die "pm2 not found, see INSTALL.md"
    if systemctl is-enabled --quiet "$UNIT" 2>/dev/null || systemctl is-active --quiet "$UNIT"; then
        die "systemd service is in use; first: sudo systemctl disable --now $UNIT"
    fi
elif [[ -e /etc/systemd/system/pm2-$SVC_USER.service ]]; then
    die "this server uses pm2; run: sudo ./install.sh --pm2"
fi

step "System packages"
apt-get update -q
apt-get install -y -q python3-venv apache2-utils openssl

step "Service user and directories"
if ! id -u "$SVC_USER" >/dev/null 2>&1; then
    useradd --system --user-group --home-dir "$STATE_DIR" --shell /usr/sbin/nologin "$SVC_USER"
fi
install -d -m 750 -o root -g "$SVC_USER" "$ETC_DIR"
install -d -m 700 -o "$SVC_USER" -g "$SVC_USER" "$STATE_DIR"

step "Python environment"
[[ -x venv/bin/python ]] || python3 -m venv venv
venv/bin/pip install --disable-pip-version-check -q -r requirements.txt
runuser -u "$SVC_USER" -- venv/bin/python -c 'import switch_overview' \
    || die "user $SVC_USER cannot load the app; check permissions of $APP_DIR"

step "Configuration"
if [[ -e $CONFIG ]]; then
    echo "keeping existing $CONFIG"
else
    install -m 640 -o root -g "$SVC_USER" config.example.yaml "$CONFIG"
    echo "created $CONFIG from the example"
fi

run="cd $APP_DIR && sudo -u $SVC_USER venv/bin/python -m switch_overview --config $CONFIG"
next_steps() {
    cat <<EOF

Installed. The app is NOT running yet. Next:

  1. Edit sites, switches, SNMP and web.allowed_clients (empty = nobody):
       sudo nano $CONFIG
  2. Create a web user (use -c only if the file does not exist yet):
       sudo htpasswd -B -C 12 -c $ETC_DIR/htpasswd USERNAME
       sudo chown root:$SVC_USER $ETC_DIR/htpasswd
       sudo chmod 640 $ETC_DIR/htpasswd
  3. Check and test:
       $run check-config
       $run poll
  4. Start: $1
EOF
}

if [[ $mode == pm2 ]]; then
    step "pm2"
    pid=$(as_pm2 pid "$UNIT" | tail -n 1)
    if [[ $pid =~ ^[1-9][0-9]*$ ]]; then
        check_config
        as_pm2 restart "$UNIT"
        echo
        echo "Updated and restarted. Verify with pm2 status (INSTALL.md)."
    else
        next_steps "see INSTALL.md, section 4 (pm2)"
    fi
    exit 0
fi

step "Service"
install -m 644 "deploy/$UNIT.service" "/etc/systemd/system/$UNIT.service"
systemctl daemon-reload
systemctl enable "$UNIT"

if systemctl is-active --quiet "$UNIT"; then
    check_config
    systemctl restart "$UNIT"
    sleep 3
    systemctl is-active --quiet "$UNIT" || die "service did not start: journalctl -u $UNIT"
    echo
    echo "Updated and restarted."
else
    next_steps "sudo systemctl start $UNIT"
fi
