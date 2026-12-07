#!/usr/bin/env bash
# Install or update Switch Overview on Debian or Ubuntu. Ends with a running,
# checked web server, or with an error. Safe to run again: an existing config,
# user file and database are kept.
#   sudo ./install.sh [options]
#   --systemd | --pm2    how to run it (asked on a first install)
#   --user NAME          run as an existing user instead of creating
#                        the user and group "switchoverview"
#   --non-interactive    ask nothing
#   --setup sso|logs     ask about single sign-on / log retention again
#   --version TAG        switch to this newer release, then install it
#   --uninstall          remove the service; asks before deleting anything else
#   --uninstall --purge  remove service, config, users, data, account and app
set -euo pipefail
umask 022   # the service user must be able to read the app and venv

APP_DIR=/opt/switch-overview
ETC_DIR=/etc/switch-overview
STATE_DIR=/var/lib/switch-overview
CONFIG=$ETC_DIR/config.yaml
USERS=$ETC_DIR/htpasswd
LOG_DIR=/var/log/switch-overview
INSTALL_LOG=/var/log/switch-overview-install.log
LOGROTATE=/etc/logrotate.d/switch-overview
DEFAULT_USER=switchoverview
UNIT=switch-overview

die() { echo "ERROR: $*" >&2; exit 1; }
step() { echo; echo "==> $*"; }

tmp_config=
trap '[[ -z $tmp_config ]] || rm -f "$tmp_config"' EXIT

# ask VAR "question" [default] - repeats until there is an answer
ask() {
    local answer=
    while [[ -z $answer ]]; do
        read -r -p "$2${3:+ [$3]}: " answer || die "no input"
        answer=${answer:-${3-}}
    done
    printf -v "$1" '%s' "$answer"
}
ask_secret() {
    local answer=
    while [[ -z $answer ]]; do
        read -r -s -p "$2 (hidden): " answer || die "no input"
        echo
    done
    printf -v "$1" '%s' "$answer"
}
no_yes() {   # no_yes "question" - default no
    local answer
    read -r -p "$1 [y/N]: " answer || die "no input"
    [[ $answer == [Yy]* ]]
}
yes_no() {   # yes_no "question" - default yes
    local answer
    read -r -p "$1 [Y/n]: " answer || die "no input"
    [[ -z $answer || $answer == [Yy]* ]]
}
confirm_delete() {   # default no; --purge means yes, without a terminal means no
    local answer
    ((purge)) && return 0
    ((interactive)) || return 1
    read -r -p "$1 [y/N]: " answer || return 1
    [[ $answer == [Yy]* ]]
}

helper() { venv/bin/python -I deploy/setup_helper.py "$@"; }

is_running() {
    if [[ $mode == systemd ]]; then
        systemctl is-active --quiet "$UNIT"
    else
        command -v pm2 >/dev/null && [[ $(as_pm2 pid "$UNIT" | tail -n 1) =~ ^[1-9][0-9]*$ ]]
    fi
}

# the config check failed: say whether an earlier version is still serving
config_failed() {
    is_running || die "NOT RUNNING: fix $CONFIG, then run install.sh again"
    die "NOT UPDATED: the service was not restarted and is still running. Fix $CONFIG and run
       install.sh again soon: with this config it cannot start again (e.g. after a reboot)."
}

# offer to add missing [ ] around list settings; keeps a backup of the config
repair_config() {
    local backup
    ((interactive)) || return 1
    tmp_config=$(mktemp "$ETC_DIR/.config.XXXXXX")
    echo
    echo "Some settings are lists and need square brackets, also for a single entry."
    helper brackets "$CONFIG" "$tmp_config" || return 1
    yes_no "Repair $CONFIG like this?" || return 1
    backup=$CONFIG.bak-$(date +%Y%m%d-%H%M%S)
    cp -p -- "$CONFIG" "$backup"
    cat -- "$tmp_config" >"$CONFIG"      # keeps owner and permissions
    rm -f -- "$tmp_config"
    tmp_config=
    echo "repaired; the old file is $backup"
}
as_user() { runuser -u "$SVC_USER" -- "$@"; }
app() { (umask 077; as_user venv/bin/python -m switch_overview --config "$1" "${@:2}"); }
# pm2 always runs as the service user, with its own home directory
as_pm2() { as_user env HOME="$STATE_DIR" PM2_HOME="$STATE_DIR/.pm2" pm2 "$@"; }

usage="usage: sudo ./install.sh [--systemd|--pm2] [--user NAME] [--setup sso|logs] [--version TAG] [--non-interactive] | --uninstall [--purge]"
uninstall=0
purge=0
mode=
want_user=
interactive=1
setup=
want_version=
args=("$@")
[[ -t 0 ]] || interactive=0
while (($#)); do
    case $1 in
        --systemd) mode=systemd ;;
        --pm2) mode=pm2 ;;
        --user) [[ -n ${2-} ]] || die "$usage"; want_user=$2; shift ;;
        --non-interactive) interactive=0 ;;
        --setup) [[ ${2-} == @(sso|logs) ]] || die "$usage"; setup=$2; shift ;;
        --version) [[ ${2-} =~ ^v[0-9][A-Za-z0-9._-]*$ ]] || die "$usage"; want_version=$2; shift ;;
        --uninstall) uninstall=1 ;;
        --purge) purge=1 ;;
        *) die "$usage" ;;
    esac
    shift
done
((uninstall || !purge)) || die "$usage"
[[ $EUID -eq 0 ]] || die "run with sudo: sudo ./install.sh"
src=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
[[ $src == "$APP_DIR" ]] || die "the repo must be cloned to $APP_DIR (found: $src)"
command -v apt-get >/dev/null || die "apt-get not found (Debian/Ubuntu only)"
cd "$APP_DIR"

# --- log of this run ---------------------------------------------------------
# Everything shown is also kept, readable by root only. Typed passwords and secrets are
# never shown, so they are not in it.
if [[ -z ${SO_LOGGING-} ]]; then
    (umask 077; : >>"$INSTALL_LOG") && chmod 600 "$INSTALL_LOG" || die "cannot write $INSTALL_LOG"
    echo "--- $(date '+%F %T') install.sh ${args[*]-}" >>"$INSTALL_LOG"
    set +e
    SO_LOGGING=1 bash "$APP_DIR/install.sh" ${args[@]+"${args[@]}"} 2>&1 | tee -ia "$INSTALL_LOG"
    exit "${PIPESTATUS[0]}"
fi

# --- newer release -----------------------------------------------------------
# Offers the releases (git tags) that are newer than the installed code, and restarts
# this script from the chosen one. Only forward, never to unreleased commits.
repo() { GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND='ssh -o BatchMode=yes' git -C "$APP_DIR" "$@"; }
keep_code() {   # asked for one release: anything else is an error
    [[ -z $want_version ]] || die "$want_version not installed: $1"
    echo "$1; continuing with the installed code"
}

offer_release() {
    local tags=() tag here at changes choice n
    ((interactive)) || [[ -n $want_version ]] || return 0
    step "Releases"
    if ! command -v git >/dev/null || ! repo rev-parse --verify --quiet HEAD >/dev/null; then
        keep_code "cannot read $APP_DIR with git"
        return 0
    fi
    if ! GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND='ssh -o BatchMode=yes' \
        timeout 60 git -C "$APP_DIR" fetch --quiet --tags origin; then
        keep_code "cannot get the release list"
        return 0
    fi
    here=$(repo describe --tags --always HEAD)
    at=$'\n'$(repo tag --points-at HEAD)$'\n'
    while read -r tag; do
        [[ $at == *$'\n'"$tag"$'\n'* ]] || tags+=("$tag")
    done < <(repo tag --list 'v[0-9]*' --contains HEAD --sort=-v:refname --sort=-creatordate)

    if [[ -n $want_version ]]; then
        if [[ $at == *$'\n'"$want_version"$'\n'* ]]; then
            echo "$want_version is installed already"
            return 0
        fi
        [[ " ${tags[*]-} " == *" $want_version "* ]] \
            || die "$want_version: no such release, or not newer than the installed $here"
    elif ((!${#tags[@]})); then
        echo "installed: $here - there is no newer release"
        return 0
    fi

    changes=$(repo status --porcelain --untracked-files=no)
    if [[ -n $changes ]]; then
        keep_code "files in $APP_DIR were changed by hand (see: git -C $APP_DIR status)"
        return 0
    fi
    tag=$want_version
    if [[ -z $tag ]]; then
        echo "installed: $here"
        echo "newer releases (notes: on the project's GitHub page):"
        for n in "${!tags[@]}"; do echo "  $((n + 1))) ${tags[n]}"; done
        echo "  0) stay on the installed one"
        while true; do
            ask choice "Install which one" 1
            [[ $choice =~ ^(0|[1-9][0-9]?)$ ]] && ((choice <= ${#tags[@]})) && break
        done
        ((choice)) || return 0
        tag=${tags[choice - 1]}
    fi
    if ! repo merge --ff-only --quiet "refs/tags/$tag"; then
        keep_code "could not switch to $tag"
        return 0
    fi
    echo "switched to $tag; starting its installer"
    SO_UPDATED=1 exec bash "$APP_DIR/install.sh" ${args[@]+"${args[@]}"}
}

((uninstall)) || [[ -n ${SO_UPDATED-} ]] || offer_release

# --- service account ---------------------------------------------------------
# the owner of the data directory is the user of an earlier install
prev_user=
if [[ -d $STATE_DIR ]]; then
    prev_user=$(stat -c %U "$STATE_DIR")
    [[ $prev_user == root || $prev_user == UNKNOWN ]] && prev_user=
fi
SVC_USER=${want_user:-${prev_user:-$DEFAULT_USER}}
[[ -z $prev_user || $prev_user == "$SVC_USER" ]] \
    || die "already installed for user $prev_user; see INSTALL.md, 'Service account'"
[[ $SVC_USER =~ ^[A-Za-z_][A-Za-z0-9_.-]*$ ]] || die "unsupported user name: $SVC_USER"
if id -u "$SVC_USER" >/dev/null 2>&1; then
    [[ $(id -u "$SVC_USER") -ne 0 ]] || die "the service must not run as root"
    SVC_GROUP=$(id -gn "$SVC_USER")
    [[ $SVC_GROUP =~ ^[A-Za-z_][A-Za-z0-9_.-]*$ ]] || die "unsupported group name: $SVC_GROUP"
else
    [[ $SVC_USER == "$DEFAULT_USER" ]] || die "user $SVC_USER does not exist"
    SVC_GROUP=$DEFAULT_USER
fi
echo "The app will run as user '$SVC_USER', group '$SVC_GROUP'."
if [[ $SVC_USER != "$DEFAULT_USER" ]]; then
    echo "WARNING: this existing account, and its group, can read the SNMP credentials."
    echo "         A compromised app would have all rights of this account."
fi

# --- uninstall ---------------------------------------------------------------
# true if the app folder holds nothing but a clean, pushed clone (plus venv)
only_a_clone() {
    local changes unpushed
    changes=$(git -C "$APP_DIR" status --porcelain --ignored 2>/dev/null) || return 1
    unpushed=$(git -C "$APP_DIR" log --branches --not --remotes --oneline 2>/dev/null) || return 1
    changes=$(grep -vE '^!! (venv/|(.*/)?__pycache__/)$' <<<"$changes" || true)
    [[ -z $changes && -z $unpushed ]]
}

remove_all() {
    local pm2_unit=/etc/systemd/system/pm2-$SVC_USER.service
    step "Stop and remove the service"
    if command -v pm2 >/dev/null && [[ -d $STATE_DIR/.pm2 ]] && id -u "$SVC_USER" >/dev/null 2>&1; then
        as_pm2 delete "$UNIT" >/dev/null 2>&1 || true
        as_pm2 kill >/dev/null 2>&1 || true
    fi
    if grep -qsF "$STATE_DIR/.pm2" "$pm2_unit"; then
        systemctl disable --now "pm2-$SVC_USER" || true
        rm -f "$pm2_unit"
    fi
    if [[ -e /etc/systemd/system/$UNIT.service ]]; then
        systemctl disable --now "$UNIT" || die "could not stop $UNIT; nothing deleted"
        rm -f "/etc/systemd/system/$UNIT.service"
    fi
    systemctl daemon-reload
    systemctl reset-failed "$UNIT" >/dev/null 2>&1 || true
    rm -f -- "$LOGROTATE"

    local data_gone=0
    if confirm_delete "Delete config, web users, database, certificate and logs ($ETC_DIR, $STATE_DIR, $LOG_DIR)?"; then
        rm -rf -- "$ETC_DIR" "$STATE_DIR" "$LOG_DIR" "$INSTALL_LOG"*
        data_gone=1
        echo "deleted"
    else
        echo "kept: $ETC_DIR, $STATE_DIR and the logs"
    fi

    # only the account this script creates, and only when its files are gone
    if ((data_gone)) && [[ $SVC_USER == "$DEFAULT_USER" ]] && id -u "$SVC_USER" >/dev/null 2>&1 \
        && confirm_delete "Delete the system user and group '$SVC_USER'?"; then
        userdel "$SVC_USER"
        if getent group "$SVC_USER" >/dev/null; then groupdel "$SVC_USER"; fi
        echo "deleted"
    fi

    local app_gone=0
    if confirm_delete "Delete the app folder $APP_DIR?"; then
        if only_a_clone; then
            cd /
            rm -rf -- "$APP_DIR"
            app_gone=1
            echo "deleted"
        else
            echo "kept: $APP_DIR has local changes or files that are not on the git server"
        fi
    fi

    echo
    echo "UNINSTALLED. Not touched: installed packages (and pm2), firewall rules."
    ((app_gone)) || echo "The app folder is still there: $APP_DIR"
}

if ((uninstall)); then
    remove_all; exit 0   # one line: the script file may just have been deleted
fi

# --- systemd or pm2 ----------------------------------------------------------
pm2_unit=/etc/systemd/system/pm2-$SVC_USER.service
current=
if grep -qsF "$STATE_DIR/.pm2" "$pm2_unit"; then
    current=pm2
elif systemctl is-enabled --quiet "$UNIT" 2>/dev/null || systemctl is-active --quiet "$UNIT"; then
    current=systemd
fi
if [[ -z $mode ]]; then
    mode=$current
    if [[ -z $mode ]]; then
        mode=systemd
        if ((interactive)); then
            echo
            echo "How should the app be started?"
            echo "  1) systemd  built into the system, sandboxed (recommended)"
            echo "  2) pm2      needs Node.js"
            ask choice "Choose 1 or 2" 1
            [[ $choice == 1 || $choice == 2 ]] || die "invalid choice: $choice"
            [[ $choice == 1 ]] || mode=pm2
        fi
    fi
fi
[[ -z $current || $current == "$mode" ]] \
    || die "already running with $current; remove that first (INSTALL.md)"
if [[ $mode == pm2 && -e $pm2_unit && $current != pm2 ]]; then
    die "user $SVC_USER already has its own pm2 startup; use another user"
fi

# --- software ----------------------------------------------------------------
step "System packages"
apt-get update -q
apt-get install -y -q python3 python3-venv apache2-utils openssl logrotate
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
    || die "Python 3.11 or newer is required, found: $(python3 --version)"

if [[ $mode == pm2 ]] && ! command -v pm2 >/dev/null; then
    ((interactive)) || die "pm2 not found, see INSTALL.md"
    echo "pm2 is not installed. Installing it runs third-party code from npm as root."
    if yes_no "Install nodejs, npm and pm2 now?"; then
        apt-get install -y -q nodejs npm
        npm install -g pm2
        command -v pm2 >/dev/null || die "pm2 installation failed"
    elif yes_no "Use systemd instead?"; then
        mode=systemd
    else
        die "pm2 is missing"
    fi
fi

step "Service user and directories"
if ! id -u "$SVC_USER" >/dev/null 2>&1; then
    echo "creating system user and group '$SVC_USER'"
    useradd --system --user-group --home-dir "$STATE_DIR" --shell /usr/sbin/nologin "$SVC_USER"
fi
install -d -m 750 -o root -g "$SVC_GROUP" "$ETC_DIR"
install -d -m 700 -o "$SVC_USER" -g "$SVC_GROUP" "$STATE_DIR"
install -d -m 750 -o "$SVC_USER" -g "$SVC_GROUP" "$LOG_DIR"

step "Python environment"
[[ -x venv/bin/python ]] || python3 -m venv venv
venv/bin/pip install --disable-pip-version-check -q -r requirements.txt
as_user venv/bin/python -c 'import switch_overview' \
    || die "user $SVC_USER cannot load the app; check permissions of $APP_DIR"

# --- configuration -----------------------------------------------------------
first_switch() {
    local site name host version community= v3_user= auth= auth_key= priv= priv_key=
    local proxy=0 hostnames= clients cidr ip= net=
    echo "First switch (add more later in $CONFIG)."
    ask site "Site name" "Main site"
    ask name "Switch name" "Switch 1"
    ask host "Switch management IP or host name"
    ask version "SNMP version, 2c or 3" 2c
    if [[ $version == 3 ]]; then
        ask v3_user "SNMPv3 user"
        ask auth "Auth protocol (none, SHA, SHA256, SHA512, ...)" SHA
        if [[ ${auth,,} != none ]]; then
            ask_secret auth_key "Auth key, 8+ characters"
            ask priv "Privacy protocol (none, AES, AES256, ...)" AES
            [[ ${priv,,} == none ]] || ask_secret priv_key "Privacy key, 8+ characters"
        fi
    else
        version=2c
        ask_secret community "SNMP read-only community"
    fi

    echo
    echo "Web access."
    if yes_no "Built-in HTTPS on port 8443 (n = behind a reverse proxy on this server)?"; then
        cidr=$(ip -o -4 addr show scope global 2>/dev/null | awk '{print $4; exit}') || cidr=
        if [[ -n $cidr ]]; then
            ip=${cidr%/*}
            net=$(helper network "$cidr")
        fi
        ask hostnames "Names/IPs of this server for the certificate" "$(hostname)${ip:+ $ip}"
    else
        proxy=1
    fi
    echo "Which clients may open the web page? IPs or networks, e.g. 192.0.2.0/24"
    ask clients "Allowed clients" "$net"

    SO_SITE=$site SO_SWITCH_NAME=$name SO_SWITCH_HOST=$host SO_SNMP_VERSION=$version \
    SO_COMMUNITY=$community SO_V3_USER=$v3_user SO_V3_AUTH_PROTO=${auth:-none} \
    SO_V3_AUTH_KEY=$auth_key SO_V3_PRIV_PROTO=${priv:-none} SO_V3_PRIV_KEY=$priv_key \
    SO_PROXY=$proxy SO_HOSTNAMES=$hostnames SO_CLIENTS=$clients \
    SO_DATABASE=$STATE_DIR/data.db SO_HTPASSWD=$USERS \
        helper write "$tmp_config"
}

step "Configuration"
if [[ -e $CONFIG ]] && ! cmp -s "$CONFIG" config.example.yaml; then
    echo "keeping existing $CONFIG"
else
    ((interactive)) || die "NOT RUNNING: no configuration yet. Run without --non-interactive, or write $CONFIG first"
    while true; do
        tmp_config=$(mktemp "$ETC_DIR/.config.XXXXXX")
        chgrp "$SVC_GROUP" "$tmp_config"
        chmod 640 "$tmp_config"
        first_switch
        app "$tmp_config" check-config && break
        rm -f "$tmp_config"
        yes_no "The settings are not valid (see above). Enter them again?" || die "NOT RUNNING: no valid configuration"
    done
    mv "$tmp_config" "$CONFIG"
    tmp_config=
    echo "written: $CONFIG"
fi
as_user test -r "$CONFIG" || die "user $SVC_USER cannot read $CONFIG; run: sudo chgrp $SVC_GROUP $CONFIG"
if ! app "$CONFIG" check-config; then
    { repair_config && app "$CONFIG" check-config; } || config_failed
fi
settings=$(helper web "$CONFIG")
read -r scheme probe_host port loopback has_clients <<<"$settings"

step "Web user"
if [[ -s $USERS ]]; then
    echo "keeping existing $USERS"
elif ((interactive)); then
    echo "Create the first user for the web login."
    while true; do
        ask web_user "User name"
        [[ $web_user =~ ^[A-Za-z0-9_][A-Za-z0-9._@-]{0,63}$ ]] && break
        echo "use letters, digits and . _ @ -"
    done
    for attempt in 1 2 3; do
        (umask 027; htpasswd -B -C 12 -c "$USERS" "$web_user") && break
        [[ $attempt -lt 3 ]] || die "NOT RUNNING: no web user created"
    done
else
    echo "WARNING: no local web user; login only works if LDAP is configured"
fi
if [[ -e $USERS ]]; then
    chown "root:$SVC_GROUP" "$USERS"
    chmod 640 "$USERS"
fi

# --- administrator -------------------------------------------------------------
if ((interactive)) && ! grep -qE '^admins:' "$CONFIG"; then
    step "Administrator"
    echo "An administrator may manage web users, add switches, import colors and arrange sites."
    first_user=$(head -n 1 "$USERS" 2>/dev/null | cut -d: -f1) || first_user=
    read -r -p "Web user who is administrator (empty = none)${first_user:+ [$first_user]}: " admin_user || admin_user=
    admin_user=${admin_user:-$first_user}
    if [[ $admin_user =~ ^[A-Za-z0-9_][A-Za-z0-9._@-]{0,63}$ ]]; then
        printf '\n# may do everything in the web UI\nadmins: ["%s"]\n' "$admin_user" >>"$CONFIG"
        app "$CONFIG" check-config >/dev/null || die "NOT RUNNING: check the 'admins' line in $CONFIG"
        echo "added to $CONFIG: admins: [\"$admin_user\"]"
    elif [[ -n $admin_user ]]; then
        echo "WARNING: not a valid user name; no administrator set"
    fi
fi

# --- optional features -------------------------------------------------------
# One question per feature, asked once, also after an update that brought it. A new
# feature gets a setup_NAME function and a line below. --setup NAME asks again.
ASKED=$ETC_DIR/.asked
asked() { grep -qsxF "$1" "$ASKED"; }
remember() { asked "$1" || echo "$1" >>"$ASKED"; }

setup_sso() {
    local issuer client_id secret base admin_group backup
    if helper has_sso "$CONFIG"; then
        [[ $setup != sso ]] || echo "Single sign-on is set up already: change auth.oidc in $CONFIG."
        remember sso
        return
    fi
    step "Single sign-on (optional)"
    if ! no_yes "Set up sign-in with Microsoft Entra ID or another OpenID Connect provider?"; then
        remember sso
        echo "skipped; later: sudo $APP_DIR/install.sh --setup sso"
        return
    fi
    echo "Register an application at the provider first (Entra ID: docs/ENTRA-ID.md)."
    while true; do
        ask issuer "Entra tenant ID, or the issuer URL"
        ask client_id "Application (client) ID"
        ask_secret secret "Client secret (the value, not its ID)"
        local suffix=":$port"
        ((!loopback)) || suffix=            # behind a reverse proxy
        ask base "Address users type to open this app" "https://$(hostname -f 2>/dev/null || hostname)$suffix"
        read -r -p "ID of the group whose members are administrators (empty = none): " admin_group || admin_group=
        tmp_config=$(mktemp "$ETC_DIR/.config.XXXXXX")
        chgrp "$SVC_GROUP" "$tmp_config"
        chmod 640 "$tmp_config"
        if SO_SSO_ISSUER=$issuer SO_SSO_CLIENT_ID=$client_id SO_SSO_SECRET=$secret SO_SSO_BASE=$base \
            SO_SSO_ADMIN_GROUP=$admin_group helper sso "$CONFIG" "$tmp_config" \
            && app "$tmp_config" check-config >/dev/null; then
            if helper sso_check "$tmp_config" || yes_no "Keep these settings anyway?"; then
                break
            fi
        fi
        rm -f "$tmp_config"
        tmp_config=
        yes_no "Enter the single sign-on settings again?" || { echo "not set up"; return; }
    done
    backup=$CONFIG.bak-$(date +%Y%m%d-%H%M%S)
    cp -p -- "$CONFIG" "$backup"
    cat -- "$tmp_config" >"$CONFIG"      # keeps owner and permissions
    rm -f -- "$tmp_config"
    tmp_config=
    remember sso
    echo "added to $CONFIG; the old file is $backup"
    echo "Register exactly this redirect URI at the provider: ${base%/}/api/sso/callback"
}

# log rotation: written once (edits stay), again with --setup logs
setup_logs() {
    local days
    days=$(awk '$1 == "rotate" { print $2; exit }' "$LOGROTATE" 2>/dev/null) || days=
    days=${days:-14}
    if ((interactive)); then
        step "Log files"
        echo "The app logs to $LOG_DIR/app.log; a new file is started every day."
        while true; do
            ask days "How many days of logs to keep" "$days"
            [[ $days =~ ^[1-9][0-9]{0,2}$ ]] && break
            days=14
        done
    fi
    cat >"$LOGROTATE" <<EOF
# Written by install.sh; change it here or with: install.sh --setup logs
$LOG_DIR/app.log {
    su $SVC_USER $SVC_GROUP
    daily
    rotate $days
    compress
    delaycompress
    missingok
    notifempty
    create 0600 $SVC_USER $SVC_GROUP
}

$INSTALL_LOG {
    monthly
    rotate 6
    compress
    missingok
    notifempty
    create 0600 root root
}
EOF
    chmod 644 "$LOGROTATE"
    echo "log rotation: $LOGROTATE (keeps $days days)"
}
if [[ $setup == logs || ! -e $LOGROTATE ]]; then
    setup_logs
fi

if ((interactive)); then
    if [[ $setup == sso ]] || { [[ -z $setup ]] && ! asked sso; }; then setup_sso; fi
elif [[ -n $setup ]]; then
    die "--setup needs a terminal"
fi

# --- start and verify --------------------------------------------------------
running=0
is_running && running=1

if ((!running)); then
    helper portfree "$probe_host" "$port" || die "NOT RUNNING: port $port is already in use"
    step "Switch test"
    app "$CONFIG" poll || echo "WARNING: not every switch answered; check IP and SNMP settings. Installing anyway."
fi

failed() {
    echo
    if [[ $mode == systemd ]]; then
        journalctl -u "$UNIT" -n 30 --no-pager || true
    else
        as_pm2 logs "$UNIT" --nostream --lines 30 || true
    fi
    die "NOT RUNNING: $*"
}

step "Start with $mode"
if [[ $mode == systemd ]]; then
    unit_file=/etc/systemd/system/$UNIT.service
    sed -e "s/^User=.*/User=$SVC_USER/" -e "s/^Group=.*/Group=$SVC_GROUP/" "deploy/$UNIT.service" >"$unit_file"
    chmod 644 "$unit_file"
    systemctl daemon-reload
    systemctl enable "$UNIT"
    systemctl restart "$UNIT" || failed "systemd could not start the service"
else
    # always started anew: "pm2 restart" would keep the start options of the old version
    as_pm2 delete "$UNIT" >/dev/null 2>&1 || true
    as_pm2 start deploy/ecosystem.config.js || failed "pm2 could not start the app"
    as_pm2 save
    if [[ $current != pm2 ]]; then
        pm2 startup systemd -u "$SVC_USER" --hp "$STATE_DIR"
        # hand over to the boot service now, which also proves that it works
        as_pm2 kill
        systemctl restart "pm2-$SVC_USER" || failed "the pm2 boot service did not start"
    fi
fi

step "Check"
helper probe "$scheme" "$probe_host" "$port" || failed "the web server does not answer"
sleep 3   # catch a crash right after start
if [[ $mode == systemd ]]; then
    systemctl is-active --quiet "$UNIT" || failed "the service stopped again"
else
    [[ $(as_pm2 pid "$UNIT" | tail -n 1) =~ ^[1-9][0-9]*$ ]] || failed "the app stopped again"
fi

if ((!loopback)) && command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then
    if ((interactive)) && yes_no "The firewall (ufw) is active. Allow TCP $port?"; then
        ufw allow "$port/tcp"
    else
        echo "Firewall: allow clients with: sudo ufw allow $port/tcp"
    fi
fi

echo
echo "RUNNING ($mode, user $SVC_USER)."
if ((loopback)); then
    echo "Listening on $probe_host:$port - point your reverse proxy there (INSTALL.md)."
else
    echo "Open: $scheme://$(hostname -I 2>/dev/null | awk '{print $1}'):$port"
fi
((has_clients)) || echo "WARNING: web.allowed_clients is empty, so NOBODY can open the page. Edit $CONFIG."
echo "Config: $CONFIG (more switches, VLAN colors)"
echo "Logs:   $LOG_DIR/app.log (app), $INSTALL_LOG (installer)"
