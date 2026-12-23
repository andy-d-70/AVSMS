#!/usr/bin/env bash
# Install or update AV Switch Management System on Debian or Ubuntu. Ends with a running,
# checked web server, or with an error. Safe to run again: an existing config,
# user file and database are kept. An update starts with an encrypted backup; no backup,
# no update.
#   sudo ./install.sh [options]
#   --systemd | --pm2    how to run it (asked on a first install)
#   --user NAME          run as an existing user instead of creating
#                        the user and group "switchoverview"
#   --non-interactive    ask nothing
#   --setup WHAT         ask again: web, snmp, discovery, proxy (outbound), ldap, sso, logs, backup
#   --version TAG        switch to this newer release, then install it
#   --restore FILE       put an encrypted backup back (the replaced files are kept); on a new
#                        server: install and restore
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
MIN_PASSWORD=14
UNIT=switch-overview
BACKUP_UNIT=switch-overview-backup
BACKUP_DIR=$APP_DIR/backups
BACKUP_PASSWORD=$ETC_DIR/backup_password

die() { echo "ERROR: $*" >&2; exit 1; }
step() { echo; echo "==> $*"; }

tmp_config=
restore_work=     # an unpacked backup holds every secret: never left behind
trap '[[ -z $tmp_config ]] || rm -f "$tmp_config"; [[ -z $restore_work ]] || rm -rf -- "$restore_work"' EXIT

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
        IFS= read -r -s -p "$2 (hidden): " answer || die "no input"
        echo
    done
    printf -v "$1" '%s' "$answer"
}
no_yes() {   # no_yes "question" - default no
    local answer
    read -r -p "$1 [y/N]: " answer || die "no input"
    [[ $answer == [Yy]* ]]
}
# a new web password, typed twice. Existing passwords are never checked or changed.
ask_password() {
    local first again
    echo "The password needs at least $MIN_PASSWORD characters."
    while true; do
        ask_secret first "Password"
        if ((${#first} < MIN_PASSWORD)); then
            echo "too short: at least $MIN_PASSWORD characters"
        elif (($(printf '%s' "$first" | wc -c) > 72)); then
            echo "too long: at most 72 bytes"
        else
            ask_secret again "Password again"
            [[ $first == "$again" ]] && break
            echo "the two differ"
        fi
    done
    printf -v "$1" '%s' "$first"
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
# A slow step: after a few seconds show that it is still going. The command itself stays
# in the foreground, so Ctrl-C works as usual.
busy() {
    local rc=0 ticker=
    if [[ -t 1 ]]; then
        (t=0
         while sleep 1 && kill -0 $$ 2>/dev/null; do
             t=$((t + 1))
             ((t < 3)) || printf '\r  still working ... %ss ' "$t"
         done) &
        ticker=$!
    fi
    "$@" || rc=$?
    if [[ -n $ticker ]]; then
        kill "$ticker" 2>/dev/null || true
        wait "$ticker" 2>/dev/null || true
        printf '\r\033[K'
    fi
    return "$rc"
}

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

usage="usage: sudo ./install.sh [--systemd|--pm2] [--user NAME] [--setup web|snmp|discovery|proxy|ldap|sso|logs|backup] [--version TAG] [--non-interactive] | --restore FILE | --uninstall [--purge]"
uninstall=0
purge=0
mode=
want_user=
interactive=1
setup=
want_version=
restore=
args=("$@")
[[ -t 0 ]] || interactive=0
while (($#)); do
    case $1 in
        --systemd) mode=systemd ;;
        --pm2) mode=pm2 ;;
        --user) [[ -n ${2-} ]] || die "$usage"; want_user=$2; shift ;;
        --non-interactive) interactive=0 ;;
        --setup) [[ ${2-} == @(web|snmp|discovery|proxy|ldap|sso|logs|backup) ]] || die "$usage"; setup=$2; shift ;;
        --restore) [[ -n ${2-} ]] || die "$usage"
                   restore=${SO_RESTORE:-$(realpath -e -- "$2")} || die "no such file: $2"; shift ;;
        --version) [[ ${2-} =~ ^v[0-9][A-Za-z0-9._-]*$ ]] || die "$usage"; want_version=$2; shift ;;
        --uninstall) uninstall=1 ;;
        --purge) purge=1 ;;
        *) die "$usage" ;;
    esac
    shift
done
((uninstall || !purge)) || die "$usage"
[[ -z $restore ]] || ((!uninstall)) || die "$usage"
export SO_RESTORE=$restore     # the script runs itself again from $APP_DIR: a relative path would break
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

# optional features are asked about once; this remembers which
ASKED=$ETC_DIR/.asked
asked() { grep -qsxF "$1" "$ASKED"; }
remember() { asked "$1" || echo "$1" >>"$ASKED"; }

ask_optional() {   # ask_optional VAR "question" "value if the answer is empty"
    local answer=
    read -r -p "$2${3:+ [$3]}: " answer || die "no input"
    printf -v "$1" '%s' "${answer:-${3-}}"
}

# --- outbound proxy ----------------------------------------------------------
# For servers that reach the internet only through an HTTP proxy. Kept in a file of its
# own (root only, it may hold a password): used by this script for packages and releases,
# and given to the app by systemd (pm2 takes it from this script).
PROXY_ENV=$ETC_DIR/proxy.env

load_proxy() {
    local key value
    [[ -r $PROXY_ENV ]] || return 0
    while IFS='=' read -r key value; do
        case $key in
            http_proxy | https_proxy | no_proxy) export "$key=$value" "${key^^}=$value" ;;
        esac
    done <"$PROXY_ENV"
}

urlencode() {
    local LC_ALL=C text=$1 out='' c i code
    for ((i = 0; i < ${#text}; i++)); do
        c=${text:i:1}
        if [[ $c == [A-Za-z0-9._~-] ]]; then
            out+=$c
        else
            printf -v code '%d' "'$c"
            printf -v c '%%%02X' $((code & 255))
            out+=$c
        fi
    done
    printf '%s' "$out"
}

setup_proxy() {
    local url='' current shown user='' password='' direct=''
    current=$(sed -n 's/^https_proxy=//p' "$PROXY_ENV" 2>/dev/null) || current=
    shown=$current
    [[ $current != *@* ]] || shown="http://***@${current##*@}"       # never print a password
    if [[ $setup != proxy ]]; then
        if [[ -n $current ]] || asked proxy; then return 0; fi
        step "Internet access"
        echo "Packages, new releases, single sign-on and Microsoft 365 mail need the internet."
        if ! no_yes "Does this server reach the internet through an HTTP proxy?"; then
            install -d -m 750 "$ETC_DIR"
            remember proxy
            return 0
        fi
    else
        step "Outbound proxy"
        echo "current: ${shown:-none}"
    fi
    while true; do
        ask_optional url "Proxy, e.g. http://proxy.example.org:3128${current:+ (empty = keep, none = remove)}" \
            "$([[ -n $current ]] || printf '%s' "${https_proxy-}")"
        if [[ -z $url && -n $current ]]; then return 0; fi
        [[ $url == none ]] && break
        [[ $url =~ ^http://([A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\]):[0-9]{1,5}/?$ ]] && break
        echo "as http://host:port (user and password are asked next)"
    done
    install -d -m 750 "$ETC_DIR"
    if [[ $url == none ]]; then
        rm -f -- "$PROXY_ENV"
        unset http_proxy https_proxy no_proxy HTTP_PROXY HTTPS_PROXY NO_PROXY
    else
        url=${url%/}
        ask_optional user "Proxy user (empty = no login)" ""
        if [[ -n $user ]]; then
            ask_secret password "Proxy password"
            url="http://$(urlencode "$user"):$(urlencode "$password")@${url#http://}"
        fi
        ask_optional direct "Hosts to reach directly, e.g. an internal sign-on server (empty = none)" ""
        direct="localhost,127.0.0.1,::1,$(hostname)${direct:+,${direct//[[:space:]]/,}}"
        (umask 077
         printf 'http_proxy=%s\nhttps_proxy=%s\nno_proxy=%s\n' "$url" "$url" "$direct" >"$PROXY_ENV")
        chmod 600 "$PROXY_ENV"
        echo "written: $PROXY_ENV"
    fi
    remember proxy
}

if ((!uninstall)); then
    # also after switching to a newer release: it is asked only once, but not twice for
    # --setup proxy
    if ((interactive)) && ! { [[ -n ${SO_UPDATED-} && $setup == proxy ]]; }; then
        load_proxy
        setup_proxy
    elif [[ $setup == proxy ]] && ((!interactive)); then
        die "--setup needs a terminal"
    fi
    load_proxy
fi

# --- backup before anything changes ------------------------------------------
# Every run on an existing install starts with an encrypted backup of the database, config,
# OTP key and web users, into $BACKUP_DIR. No backup: nothing is changed.
backup_py() { venv/bin/python -m switch_overview.backup "$@"; }

# set_backup_password FILE GROUP - asks twice, checks the policy, writes FILE (root:GROUP 640)
set_backup_password() {
    local first again tmp
    echo "Backups are encrypted with this password. Keep it somewhere safe, away from this"
    echo "server: without it no backup can be opened, by anybody."
    while true; do
        ask_secret first "Backup password (at least 14 characters)"
        printf '%s' "$first" | backup_py check-password || continue
        ask_secret again "Backup password again"
        [[ $first == "$again" ]] && break
        echo "the two differ"
    done
    tmp=$(mktemp "$(dirname -- "$1")/.backup_password.XXXXXX")
    printf '%s\n' "$first" >"$tmp"
    first= again=
    chown "root:$2" "$tmp"
    chmod 640 "$tmp"
    mv -f -- "$tmp" "$1"
    echo "saved in $1"
}

backup_password_file() {
    local file
    file=$(helper get "$CONFIG" backup.password_file 2>/dev/null) || file=
    echo "${file:-$BACKUP_PASSWORD}"
}

pre_backup() {
    local owner group pwfile not_changed="NOT CHANGED"
    [[ -f $CONFIG && -f $STATE_DIR/data.db && -x venv/bin/python ]] || return 0   # nothing to keep yet
    if [[ ! -f switch_overview/backup.py ]]; then
        echo "(the installed version cannot make backups; the new installer makes one before it changes anything)"
        return 0
    fi
    step "Backup before changing anything"
    if [[ -n ${SO_UPDATED-} ]]; then      # an older installer has fetched this version already
        not_changed="NOT CHANGED (only the code in $APP_DIR is new; service, venv, config and data are as before)"
    fi
    owner=$(stat -c %U "$STATE_DIR")
    group=$(stat -c %G "$STATE_DIR")
    [[ $owner != root && $owner != UNKNOWN ]] || die "cannot tell the service user from $STATE_DIR"
    pwfile=$(backup_password_file)
    if [[ ! -s $pwfile ]]; then
        ((interactive)) || die "$not_changed: no backup password in $pwfile. Run: sudo $APP_DIR/install.sh --setup backup"
        echo "Every update now starts with an encrypted backup, which needs a password."
        set_backup_password "$pwfile" "$group"
    fi
    install -d -m 700 -o "$owner" -g "$group" "$BACKUP_DIR"
    if ! (umask 077; runuser -u "$owner" -- venv/bin/python -m switch_overview.backup run \
            --config "$CONFIG" --pre-upgrade-dir "$BACKUP_DIR"); then
        die "$not_changed: the backup failed (see above). Fix it and run install.sh again."
    fi
    export SO_BACKUP_DONE=1
}

# --- permissions -------------------------------------------------------------
# Warns, changes nothing. Runs before anything below sets an owner or mode, which would hide it.
perm_warnings=0
# perm PATH OWNER GROUP MODE - MODE is the most that is expected; the group counts if it has rights
perm() {
    local mode owner group
    [[ -e $1 || -L $1 ]] || return 0
    # a link where the service account writes: never suggest chown or chmod, they would follow it
    if [[ -L $1 && $2 != root ]]; then
        printf 'WARNING: %q is a link, which the app never makes: check where it points.\n' "$1"
        perm_warnings=$((perm_warnings + 1))
        return 0
    fi
    read -r mode owner group < <(stat -L -c '%a %U %G' -- "$1") || return 0
    if [[ $owner == "$2" ]] && (((8#$mode & ~8#$4) == 0)) \
            && { (((8#$mode & 8#070) == 0)) || [[ $group == "$3" || $group == root ]]; }; then
        return 0
    fi
    echo "WARNING: $1 is $owner:$group $mode, expected $2:$3 $4 or tighter."
    printf '         Fix: sudo chown %s:%s %q && sudo chmod %s %q\n' "$2" "$3" "$1" "$4" "$1"
    perm_warnings=$((perm_warnings + 1))
}

# perm_tree LABEL FIX DIR FIND-ARGS... - warns about what find lists (at most 5 shown), changes nothing
perm_tree() {
    local label=$1 fix=$2 dir=$3 found
    shift 3
    [[ -d $dir ]] || return 0
    found=$(find "$dir" "$@" -print 2>/dev/null | head -n 6) || true
    [[ -n $found ]] || return 0
    echo "WARNING: $label:"
    sed -e '6s/.*/  ... and more/' -e '1,5s/^/  /' <<<"$found"
    echo "         Fix: $fix"
    perm_warnings=$((perm_warnings + 1))
}

check_permissions() {
    local user group file key
    [[ -d $ETC_DIR || -d $STATE_DIR ]] || return 0      # first installation
    user=$want_user
    [[ -n $user || ! -d $STATE_DIR ]] || user=$(stat -c %U "$STATE_DIR")
    [[ -n $user && $user != root && $user != UNKNOWN ]] || user=$DEFAULT_USER
    group=$(id -gn "$user" 2>/dev/null) || group=$user
    step "Permissions of the files with secrets"
    perm "$ETC_DIR" root "$group" 750
    perm "$CONFIG" root "$group" 640
    perm "$USERS" root "$group" 640
    perm "$BACKUP_PASSWORD" root "$group" 640
    perm "$ETC_DIR/backup_ssh_key" "$user" "$group" 600
    perm "$ETC_DIR/backup_smb_credentials" "$user" "$group" 600
    perm "$ETC_DIR/backup_known_hosts" root "$group" 644
    perm "$ETC_DIR/proxy.env" root root 600
    key=$(helper get "$CONFIG" web.tls.key 2>/dev/null) || key=
    [[ $key != "$ETC_DIR"/* ]] || perm "$key" root "$group" 640      # a key elsewhere has its own rules
    perm "$STATE_DIR" "$user" "$group" 700
    for file in "$STATE_DIR"/{data.db,data.db-wal,data.db-shm,otp.key}; do      # only names the app makes
        perm "$file" "$user" "$group" 600
    done
    perm "$BACKUP_DIR" "$user" "$group" 700
    for file in "$BACKUP_DIR"/*.enc; do
        [[ ${file##*/} =~ ^backup-[0-9]{8}-[0-9]{6}(-pre-upgrade)?\.tar\.gz\.enc$ ]] || continue
        perm "$file" "$user" "$group" 600
    done
    # the whole installation: nobody but root may change what runs, nothing of the data may be open to others
    perm_tree "program files that the service account or others could change (they run with its rights)" \
        "sudo chown -R root:root $APP_DIR && sudo chmod -R go-w $APP_DIR   (not $BACKUP_DIR)" \
        "$APP_DIR" -path "$BACKUP_DIR" -prune -o ! -type l '(' ! -user root -o -perm /022 ')'
    perm_tree "files in $STATE_DIR that others can read or change, or that belong to another account" \
        "sudo chown -R $user:$group $STATE_DIR && sudo chmod -R go-rwx $STATE_DIR" \
        "$STATE_DIR" ! -type l ! -name cert.pem '(' ! -user "$user" -o -perm /077 ')'
    perm_tree "files in $BACKUP_DIR that others can read or change, or that belong to another account" \
        "sudo chown -R $user:$group $BACKUP_DIR && sudo chmod -R go-rwx $BACKUP_DIR" \
        "$BACKUP_DIR" ! -type l '(' ! -user "$user" -o -perm /077 ')'
    perm_tree "files in $ETC_DIR that others can read or change (only the SSH host list may be world-readable)" \
        "sudo chmod o-rwx <file>" \
        "$ETC_DIR" ! -type l ! -name backup_known_hosts ! -name '*.pub' ! -name .asked -perm /007
    perm_tree "files in $ETC_DIR that the service account or others could replace" \
        "sudo chown root:$group <file>   (the SSH key and SMB credentials belong to $user)" \
        "$ETC_DIR" ! -type l ! -user root ! -name backup_ssh_key ! -name backup_ssh_key.pub ! -name backup_smb_credentials
    local unit
    for unit in "/etc/systemd/system/$UNIT.service" "/etc/systemd/system/$BACKUP_UNIT.service" \
            "/etc/systemd/system/$BACKUP_UNIT.timer" "/etc/systemd/system/$BACKUP_UNIT.path" "$LOGROTATE"; do
        perm "$unit" root root 644
    done
    perm "$INSTALL_LOG" root root 600
    ((perm_warnings)) || echo "as expected"
}

if ((!uninstall)) && [[ -z ${SO_PERM_WARNINGS-} ]]; then      # once, also when this script runs itself again
    check_permissions
    export SO_PERM_WARNINGS=$perm_warnings
fi

# --- newer release -----------------------------------------------------------
# Offers the releases (git tags) that are newer than the installed code, and restarts
# this script from the chosen one. Only forward, never to unreleased commits.
repo() { GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND='ssh -o BatchMode=yes' git -C "$APP_DIR" "$@"; }
keep_code() {   # asked for one release: anything else is an error
    [[ -z $want_version ]] || die "$want_version not installed: $1"
    echo "$1; continuing with the installed code"
}

# stable = a tag without -alpha/-beta/-rc; the sort key puts every pre-release before its stable release
is_stable() { [[ $1 != *-* ]]; }
sort_key() { if is_stable "$1"; then echo "$1-zz"; else echo "$1"; fi; }
is_newer() {    # is_newer NEW OLD: NEW is a later release than OLD
    [[ $1 != "$2" && $(printf '%s\n%s\n' "$(sort_key "$2")" "$(sort_key "$1")" | sort -V | tail -n 1) == "$(sort_key "$1")" ]]
}
installed_tag() {   # the code says which release it is; else the tag at HEAD, else the nearest one
    local v
    v=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$APP_DIR/switch_overview/__init__.py" 2>/dev/null | head -n 1)
    if [[ -n $v ]]; then echo "v$v"; return; fi
    v=$(repo tag --points-at HEAD --list 'v[0-9]*' | tail -n 1)
    [[ -n $v ]] || v=$(repo describe --tags --abbrev=0 HEAD 2>/dev/null || true)
    echo "$v"
}

# The project moved: an installation that still asks the old address is pointed to the new one.
moved_repo() {
    local url new
    url=$(repo config --get remote.origin.url 2>/dev/null) || return 0
    [[ $url =~ ^(https://github\.com/|git@github\.com:)andy-d-70/(netgear-avline-visualizer|AVSMS)(\.git)?/?$ ]] || return 0
    new="${BASH_REMATCH[1]}andy-d-70/av-switch-management.git"
    if repo remote set-url origin "$new"; then echo "The project moved: releases now come from $new"
    else echo "warning: could not set the new address; run  sudo git -C $APP_DIR remote set-url origin $new"; fi
}

offer_release() {
    local tags=() all=() tag here choice n default=0 note label unpushed newest_stable= dev=0 ref name
    ((interactive)) || [[ -n $want_version ]] || return 0
    step "Releases"
    if ! command -v git >/dev/null || ! repo rev-parse --verify --quiet HEAD >/dev/null; then
        keep_code "cannot read $APP_DIR with git"
        return 0
    fi
    # commits that are on no server: counted before the fetch, which can replace what the server has
    unpushed=$(repo log --branches --not --remotes --oneline 2>/dev/null | wc -l)
    moved_repo
    if ! GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND='ssh -o BatchMode=yes' \
        timeout 60 git -C "$APP_DIR" fetch --quiet --force --tags origin; then
        keep_code "cannot get the release list"
        return 0
    fi
    here=$(installed_tag)
    while read -r tag; do
        all+=("$tag")
        [[ -z $newest_stable ]] && is_stable "$tag" && newest_stable=$tag
        if [[ -z $here ]] || is_newer "$tag" "$here"; then tags+=("$tag"); fi
    done < <(repo tag --list 'v[0-9]*' | while read -r t; do echo "$(sort_key "$t") $t"; done | sort -V -r | cut -d' ' -f2)
    # commits on the server's main branch after the installed code: the development version, never a release
    [[ -n $want_version ]] || dev=$(repo rev-list --count HEAD..refs/remotes/origin/main 2>/dev/null || echo 0)

    if [[ -n $want_version ]]; then
        if [[ $want_version == "$here" ]]; then
            echo "$want_version is installed already"
            return 0
        fi
        [[ " ${tags[*]-} " == *" $want_version "* ]] \
            || die "$want_version: no such release, or not newer than the installed ${here:-code}"
    elif ((!${#tags[@]} && !dev)); then
        echo "installed: ${here:-unknown} - there is nothing newer"
        # a first installation goes on: there is nothing installed to leave as it is
        if [[ ! -e $CONFIG ]] || cmp -s "$CONFIG" "$APP_DIR/config.example.yaml"; then return 0; fi
        ask choice "Run the installation checks anyway (y/N)" "n"
        [[ $choice =~ ^[yYjJ] ]] || { echo "Stopped, nothing was changed."; exit 0; }
        return 0
    fi

    if [[ -n $(repo status --porcelain --untracked-files=no) ]]; then
        keep_code "files in $APP_DIR were changed by hand (see: git -C $APP_DIR status)"
        return 0
    fi
    tag=$want_version
    if [[ -z $tag ]]; then
        # the recommendation: the newest stable release if it is newer; with no stable release at all, the newest
        # pre-release; otherwise staying where you are. The development version is never the recommendation
        if [[ -n $newest_stable ]] && is_newer "$newest_stable" "${here:-v0}"; then
            for n in "${!tags[@]}"; do [[ ${tags[n]} == "$newest_stable" ]] && default=$((n + 1)); done
        elif [[ -z $newest_stable ]] && ((${#tags[@]})); then
            default=1
        fi
        echo "installed: ${here:-unknown}"
        if [[ -z $newest_stable ]]; then echo "newest stable release: none yet (every release so far is a pre-release)"
        else echo "newest stable release: $newest_stable"; fi
        ((!${#tags[@]})) || echo "newer releases (notes: on the project's GitHub page):"
        for n in "${!tags[@]}"; do
            label=$(is_stable "${tags[n]}" && echo "stable" || echo "pre-release")
            note=$(repo log -1 --format=%s "refs/tags/${tags[n]}" 2>/dev/null | cut -c1-60)
            echo "  $((n + 1))) ${tags[n]}   $label${note:+ - $note}$(((n + 1 == default)) && echo "   <- recommended")"
        done
        ((!dev)) || echo "  d) development version: $dev newer commit(s) on the main branch - not a release, may be unfinished"
        echo "  0) stay on the installed one$( ((default == 0)) && echo "   <- recommended")"
        echo "  q) quit, change nothing (0 still runs the installation checks)"
        while true; do
            ask choice "Install which one" "$default"
            [[ $choice =~ ^(0|[1-9][0-9]?)$ ]] && ((choice <= ${#tags[@]})) && break
            ((dev)) && [[ $choice =~ ^[dD]$ ]] && break
            [[ $choice =~ ^[qQ]$ ]] && break
        done
        [[ ! $choice =~ ^[qQ]$ ]] || { echo "Stopped, nothing was changed."; exit 0; }
        [[ $choice != 0 ]] || return 0
        if [[ $choice =~ ^[dD]$ ]]; then tag=main; else tag=${tags[choice - 1]}; fi
    fi
    if [[ $tag == main ]]; then ref=refs/remotes/origin/main; name="the development version (main)"
    else ref=refs/tags/$tag; name=$tag; fi
    if repo merge-base --is-ancestor HEAD "$ref"; then
        if ! repo merge --ff-only --quiet "$ref"; then
            keep_code "could not switch to $name"
            return 0
        fi
    else        # the project's history was rewritten: the installed code is not an ancestor of the release
        ((unpushed == 0)) || { keep_code "$APP_DIR has commits that are not on the server, so it is not reset to $name"; return 0; }
        if [[ -n $want_version ]] && ((!interactive)); then
            die "$tag is on rewritten history: run  sudo git -C $APP_DIR reset --hard $tag  and start the installer again"
        fi
        echo "The project's history was rewritten: $here is not an ancestor of $name."
        echo "The installed files will be replaced by $name (data, settings and backups are not touched)."
        ask choice "Continue" "y"
        [[ $choice =~ ^[yYjJ] ]] || { keep_code "not switched to $name"; return 0; }
        if ! repo reset --hard --quiet "$ref"; then
            keep_code "could not switch to $name"
            return 0
        fi
    fi
    echo "switched to $name; starting its installer"
    SO_UPDATED=1 exec bash "$APP_DIR/install.sh" ${args[@]+"${args[@]}"}
}

((uninstall)) || [[ -n ${SO_UPDATED-} ]] || offer_release

# --- service account ---------------------------------------------------------

# the backup comes after the release check: nothing is written when you only look for news
((uninstall)) || [[ -n ${SO_BACKUP_DONE-} ]] || pre_backup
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
    if [[ -e /etc/systemd/system/$BACKUP_UNIT.timer ]]; then
        systemctl disable --now "$BACKUP_UNIT.timer" "$BACKUP_UNIT.path" 2>/dev/null || true
        rm -f "/etc/systemd/system/$BACKUP_UNIT.timer" "/etc/systemd/system/$BACKUP_UNIT.path" \
            "/etc/systemd/system/$BACKUP_UNIT.service"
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
            echo "kept: $APP_DIR has local changes, backups (backups/) or files that are not on the git server"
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

# --- restore ------------------------------------------------------------------
# Puts an encrypted backup back. It is opened and fully checked first (password from the
# password file, or asked). On an installed server the current files are kept next to the new
# ones (*.pre-restore-TIME); on a new one it replaces the setup questions.
restore_ts=

installed() { [[ -x venv/bin/python && -e $CONFIG ]] && ! cmp -s "$CONFIG" config.example.yaml; }

# open_backup_file FILE CONFIG [extract options] - checked and unpacked into $restore_work/out/files
open_backup_file() {
    local file=$1 config=$2
    shift 2
    # not below the service user's own folders: it could swap entries for links while root copies
    restore_work=$(mktemp -d "$ETC_DIR/.restore.XXXXXX")
    # a copy: the service user often cannot read where the file was put (a home directory). Only
    # a backup is handed over: a link in the upload folder must not show it another file
    if ! cp -- "$file" "$restore_work/backup.enc" || [[ $(head -c 8 "$restore_work/backup.enc" | tr -d '\0') != SOBACKUP ]]; then
        die "NOT RESTORED: $file is not a backup of this program; nothing was changed"
    fi
    mkdir "$restore_work/out"
    chown "$SVC_USER:$SVC_GROUP" "$restore_work/out"
    chgrp "$SVC_GROUP" "$restore_work" "$restore_work/backup.enc"
    chmod 750 "$restore_work"
    chmod 640 "$restore_work/backup.enc"
    if ! app "$config" --log-level error backup extract "$@" "$restore_work/backup.enc" "$restore_work/out/files"; then
        die "NOT RESTORED: the backup cannot be opened (see above); nothing was changed"
    fi
    chown -R root:root "$restore_work"       # from here on only root can change what is copied
    [[ -z $(find "$restore_work" -type l) ]] || die "NOT RESTORED: a link in the unpacked backup; nothing was changed"
}

# place_backup DATABASE - puts the unpacked files where the app reads them
place_backup() {
    local db=$1 htp
    restore_ts=$(date +%Y%m%d-%H%M%S)
    keep_old() { if [[ -e $1 ]]; then mv -f -- "$1" "$1.pre-restore-$restore_ts"; fi; }
    keep_old "$db"; keep_old "$db-wal"; keep_old "$db-shm"       # an old WAL would spoil the restored file
    install -m 600 -o "$SVC_USER" -g "$SVC_GROUP" "$restore_work/out/files/data.db" "$db"
    if [[ -f $restore_work/out/files/otp.key ]]; then
        keep_old "$(dirname -- "$db")/otp.key"
        install -m 600 -o "$SVC_USER" -g "$SVC_GROUP" "$restore_work/out/files/otp.key" "$(dirname -- "$db")/otp.key"
    fi
    if [[ -f $restore_work/out/files/config.yaml ]]; then
        [[ ! -e $CONFIG ]] || cp -p -- "$CONFIG" "$CONFIG.pre-restore-$restore_ts"
        install -m 640 -o root -g "$SVC_GROUP" "$restore_work/out/files/config.yaml" "$CONFIG"
    fi
    if [[ -f $restore_work/out/files/htpasswd ]]; then
        htp=$(helper get "$CONFIG" auth.htpasswd); htp=${htp:-$USERS}
        [[ ! -e $htp ]] || cp -p -- "$htp" "$htp.pre-restore-$restore_ts"
        install -m 640 -o root -g "$SVC_GROUP" "$restore_work/out/files/htpasswd" "$htp"
    fi
    rm -rf -- "$restore_work"
}

# delete_upload FILE DATABASE - a file uploaded in the web page has done its job; others stay
delete_upload() {
    local folder
    folder=$(realpath -m -- "$(dirname -- "$2")/uploads")
    [[ $(dirname -- "$1") == "$folder" ]] || return 0
    as_user rm -f -- "$1" && echo "The uploaded file was deleted from the server." \
        || echo "WARNING: the uploaded file could not be deleted: $1"
}

restore_backup() {       # on an installed server
    local file=$1 db
    ((interactive)) || die "--restore needs a terminal"
    step "Restore $file"
    open_backup_file "$file" "$CONFIG"
    echo "This replaces the database, config, OTP key and htpasswd file with those of the backup."
    echo "The current files stay next to them as *.pre-restore-<time>."
    if ! no_yes "Restore now? The service is stopped meanwhile."; then
        rm -rf -- "$restore_work"
        echo "not restored"
        exit 0
    fi
    if [[ $mode == systemd ]]; then systemctl stop "$UNIT" || true; else as_pm2 stop "$UNIT" >/dev/null 2>&1 || true; fi
    db=$(helper get "$CONFIG" database); db=${db:-$STATE_DIR/data.db}
    place_backup "$db"
    app "$CONFIG" check-config >/dev/null || echo "WARNING: the restored config does not pass the check (see above)"
    if [[ $mode == systemd ]]; then
        busy systemctl start "$UNIT" || die "RESTORED, but the service does not start: journalctl -u $UNIT"
    else
        busy as_pm2 restart "$UNIT" || die "RESTORED, but the app does not start: pm2 logs $UNIT"
    fi
    echo
    echo "RESTORED from $(basename -- "$file"). Old files: *.pre-restore-$restore_ts"
    delete_upload "$file" "$db"
    echo "Sessions in the restored database may still be valid; users log in again if not."
}

restore_new() {          # during a first installation: the backup answers the setup questions
    local file=$1 db=$STATE_DIR/data.db theirs pwfile
    step "Restore $file"
    open_backup_file "$file" "$APP_DIR/config.example.yaml" --ask
    if [[ -f $restore_work/out/files/config.yaml ]]; then
        theirs=$(helper get "$restore_work/out/files/config.yaml" database)
        if [[ -n $theirs && $theirs != "$db" ]]; then
            rm -rf -- "$restore_work"
            die "NOT RESTORED: the backup keeps its database in $theirs. Install without a restore, set the same 'database' in $CONFIG, then: sudo $APP_DIR/install.sh --restore FILE"
        fi
    fi
    place_backup "$db"
    echo "RESTORED from $(basename -- "$file")."
    echo "Not in a backup: your own TLS certificate, SSH key and SMB credentials for backups,"
    echo "firewall rules. A new server name or address may need: sudo ./install.sh --setup web"
    remember web
    remember discovery
    pwfile=$(backup_password_file)
    if [[ ! -s $pwfile ]]; then
        step "Backup password of this server"
        set_backup_password "$pwfile" "$SVC_GROUP"
    fi
}

if [[ -n $restore ]]; then
    ((interactive)) || die "--restore needs a terminal"
    if installed; then
        restore_backup "$restore"; exit 0
    fi
fi

# --- software ----------------------------------------------------------------
step "System packages"
apt-get update -q
apt-get install -y -q python3 python3-venv apache2-utils openssl logrotate ieee-data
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
busy venv/bin/pip install --disable-pip-version-check -q -r requirements.txt
as_user venv/bin/python -c 'import switch_overview' \
    || die "user $SVC_USER cannot load the app; check permissions of $APP_DIR"

# --- configuration -----------------------------------------------------------
# optional features are asked about once; this remembers which
# sets version, community or v3_user, auth, auth_key, priv, priv_key of the caller
ask_snmp() {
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
}

first_switch() {
    local site= name= host= networks= version community= v3_user= auth= auth_key= priv= priv_key=
    local proxy=0 proxies= way hostnames= clients cidr ip= net= title= minutes= cert= key=
    ask title "Name shown at the top of the web page" "AV Switch Management System"
    echo
    echo "Switches."
    if yes_no "Enter a first switch now (n = add all switches later in the web page)?"; then
        ask site "Site name" "Main site"
        ask name "Switch name" "Switch 1"
        ask host "Switch management IP or host name"
    fi
    echo "SNMP read access of your switches."
    ask_snmp
    while true; do
        ask minutes "Read the switches every how many minutes" 15
        [[ $minutes =~ ^[1-9][0-9]{0,2}$ ]] && break
    done

    echo
    echo "Finding switches: the web page can follow neighbours and scan networks. It sends these"
    echo "SNMP credentials, but only inside the networks given here, e.g. 192.0.2.0/24."
    if [[ -n $host ]]; then
        ask_optional networks "Networks your switches are in, for discovery and scans (empty = off)"
    else
        ask networks "Networks your switches are in, for discovery and scans"
    fi

    echo
    echo "How do users reach the web page?"
    echo "  1) directly, built-in HTTPS on port 8443"
    echo "  2) through a reverse proxy on this server"
    echo "  3) through a reverse proxy on another host"
    echo "  4) directly, built-in HTTPS with your own certificate"
    while true; do
        ask way "Choose 1, 2, 3 or 4" 1
        [[ $way == [1234] ]] && break
    done
    if [[ $way == 2 ]]; then
        proxy=1
    else
        cidr=$(ip -o -4 addr show scope global 2>/dev/null | awk '{print $4; exit}') || cidr=
        if [[ -n $cidr ]]; then
            ip=${cidr%/*}
            net=$(helper network "$cidr")
        fi
        if [[ $way == 4 ]]; then
            echo "PEM files, readable by the user $SVC_USER; the certificate with its full chain."
            while true; do
                ask cert "Certificate file"
                ask key "Key file"
                as_user test -r "$cert" && as_user test -r "$key" && break
                echo "the user $SVC_USER cannot read both files"
            done
        else
            ask hostnames "Names/IPs of this server for the certificate" "$(hostname)${ip:+ $ip}"
        fi
        [[ $way != 3 ]] || ask proxies "IP address of the proxy"
    fi
    echo "Which clients may open the web page? Your users' IPs or networks, e.g. 192.0.2.0/24"
    ask clients "Allowed clients" "$net"

    SO_TITLE=$title SO_POLL_MINUTES=$minutes SO_CERT=$cert SO_KEY=$key \
    SO_SITE=$site SO_SWITCH_NAME=$name SO_SWITCH_HOST=$host SO_NETWORKS=$networks SO_SNMP_VERSION=$version \
    SO_COMMUNITY=$community SO_V3_USER=$v3_user SO_V3_AUTH_PROTO=${auth:-none} \
    SO_V3_AUTH_KEY=$auth_key SO_V3_PRIV_PROTO=${priv:-none} SO_V3_PRIV_KEY=$priv_key \
    SO_PROXY=$proxy SO_PROXIES=$proxies SO_HOSTNAMES=$hostnames SO_CLIENTS=$clients \
    SO_DATABASE=$STATE_DIR/data.db SO_HTPASSWD=$USERS \
        helper write "$tmp_config"
}

step "Configuration"
new_config() { [[ ! -e $CONFIG ]] || cmp -s "$CONFIG" config.example.yaml; }
if [[ -z $restore ]] && ((interactive)) && new_config && no_yes "Restore from a backup of an earlier installation?"; then
    while true; do
        ask restore "Backup file, with its path"
        restore=$(realpath -e -- "$restore" 2>/dev/null) && [[ -f $restore ]] && break
        echo "no such file (copy it to this server first, e.g. with scp)"
        restore=
    done
fi
if [[ -n $restore ]]; then
    new_config || die "NOT RESTORED: $CONFIG is there already; install first, then: sudo $APP_DIR/install.sh --restore FILE"
    restore_new "$restore"
fi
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
    remember web
    remember discovery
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
    ask_password web_pass
    (umask 027; printf '%s' "$web_pass" | htpasswd -i -B -C 12 -c "$USERS" "$web_user") \
        || die "NOT RUNNING: no web user created"
    web_pass=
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
# One question per feature, asked once, also after an update that brought it; what is set
# already is not asked. A new feature gets a setup_NAME function and a line below.
# --setup NAME asks again.

# writes what the SO_* variables say into the config (checked first, old file kept). ADOPT names
# the settings to take over into the web UI's, only when the file really changed: an answer left
# as it was must not overwrite what was changed in the browser since
apply_change() {
    local backup
    tmp_config=$(mktemp "$ETC_DIR/.config.XXXXXX")
    chgrp "$SVC_GROUP" "$tmp_config"
    chmod 640 "$tmp_config"
    if ! helper change "$CONFIG" "$tmp_config" || ! app "$tmp_config" check-config >/dev/null; then
        rm -f -- "$tmp_config"
        tmp_config=
        return 1
    fi
    if cmp -s "$CONFIG" "$tmp_config"; then
        echo "nothing changed"
    else
        backup=$CONFIG.bak-$(date +%Y%m%d-%H%M%S)
        cp -p -- "$CONFIG" "$backup"
        cat -- "$tmp_config" >"$CONFIG"      # keeps owner and permissions
        echo "changed $CONFIG; the old file is $backup"
        # shellcheck disable=SC2086  # a list of keys
        [[ -z ${ADOPT-} ]] || adopt $ADOPT
    fi
    rm -f -- "$tmp_config"
    tmp_config=
}

# once the web UI holds the settings, config.yaml does not count for them any more: take over
# what was just answered here (before the first start of such a version there is nothing to do)
adopt() {
    app "$CONFIG" settings import "$@" >/dev/null || echo "WARNING: not taken over into the web UI's settings (see above)"
}

setup_web() {
    local proxies clients names new_clients new_proxies new_names=
    proxies=$(helper get "$CONFIG" web.trusted_proxies)
    if [[ $setup != web ]]; then
        if [[ -n $proxies ]] || ((loopback)); then
            remember web
            return
        fi
        step "Reverse proxy (optional)"
        if no_yes "Do users reach this app through a reverse proxy on another host?"; then
            while true; do
                ask new_proxies "IP address of that proxy"
                SO_PROXIES=$new_proxies apply_change && break
            done
            echo "web.allowed_clients must list your users' addresses, not the proxy's."
        fi
        remember web
        return
    fi
    step "Web access"
    clients=$(helper get "$CONFIG" web.allowed_clients)
    names=$(helper get "$CONFIG" web.tls.hostnames)
    while true; do
        ask new_clients "Allowed clients (your users' IPs or networks)" "$clients"
        ask_optional new_proxies "IP of a reverse proxy on another host (none = no proxy)" "${proxies:-none}"
        if [[ $(helper get "$CONFIG" web.tls.mode) == self-signed ]]; then
            ask new_names "Names/IPs in the certificate" "${names:-$(hostname)}"
        fi
        # only what differs is written
        [[ $new_clients != "$clients" ]] || new_clients=
        [[ $new_proxies != "${proxies:-none}" ]] || new_proxies=
        [[ $new_names != "$names" ]] || new_names=
        if [[ -z $new_clients$new_proxies$new_names ]]; then
            echo "nothing changed"
            break
        fi
        SO_CLIENTS=$new_clients SO_PROXIES=$new_proxies SO_HOSTNAMES=$new_names apply_change && break
        yes_no "Enter them again?" || break
    done
    remember web
}

setup_discovery() {
    local current networks empty="no discovery"
    current=$(helper get "$CONFIG" discovery.networks)
    if [[ $setup != discovery && -n $current ]]; then
        remember discovery
        return
    fi
    step "Discovery of switches (optional)"
    echo "The web page finds switches (neighbours, network scan) and sends them your SNMP"
    echo "credentials, but only inside the networks given here, e.g. 192.0.2.0/24."
    while true; do
        [[ -z $current ]] || empty=keep
        ask_optional networks "Networks your switches are in (empty = $empty)" "$current"
        [[ -n $networks && $networks != "$current" ]] || break
        SO_NETWORKS=$networks ADOPT=discovery apply_change && break
    done
    remember discovery
}

setup_snmp() {
    local version community= v3_user= auth= auth_key= priv= priv_key=
    step "Default SNMP settings"
    echo "Used by every switch without settings of its own, and when you add or scan switches."
    while true; do
        ask_snmp
        SO_SNMP_VERSION=$version SO_COMMUNITY=$community SO_V3_USER=$v3_user \
        SO_V3_AUTH_PROTO=${auth:-none} SO_V3_AUTH_KEY=$auth_key \
        SO_V3_PRIV_PROTO=${priv:-none} SO_V3_PRIV_KEY=$priv_key ADOPT=snmp_defaults apply_change && break
        yes_no "Enter them again?" || break
    done
}

setup_ldap() {
    local url ca='' way bind_dn='' bind_password='' base='' template='' group=''
    if [[ $setup != ldap ]]; then
        if [[ -n $(helper get "$CONFIG" auth.ldap.url) ]]; then
            remember ldap
            return
        fi
        step "LDAP / Active Directory (optional)"
        if ! no_yes "Should users also log in with their LDAP / Active Directory account?"; then
            remember ldap
            return
        fi
    else
        step "LDAP / Active Directory"
        echo "This replaces the auth.ldap settings."
    fi
    while true; do
        ca='' bind_dn='' bind_password='' base='' template='' group=''
        ask url "LDAP server, e.g. ldaps://dc1.example.org (ldap:// uses STARTTLS)"
        ask_optional ca "CA certificate file, if this system does not trust the server's (empty = none)" ""
        echo "  1) find users with a service account (usual for Active Directory)"
        echo "  2) log in directly with a name pattern"
        while true; do
            ask way "Choose 1 or 2" 1
            [[ $way == [12] ]] && break
        done
        if [[ $way == 1 ]]; then
            ask bind_dn "DN of the service account"
            ask_secret bind_password "Its password"
            ask base "Where users are searched (DN)"
        else
            ask template "Name pattern, e.g. {username}@example.org"
        fi
        ask_optional group "Only members of this group may log in (DN, empty = every user)" ""
        [[ -z $group || -n $base ]] || ask base "Where users are searched (DN), needed for the group"
        if SO_LDAP_URL=$url SO_LDAP_CA=$ca SO_LDAP_BIND_DN=$bind_dn SO_LDAP_BIND_PASSWORD=$bind_password \
            SO_LDAP_BASE=$base SO_LDAP_TEMPLATE=$template SO_LDAP_GROUP=$group ADOPT=auth.ldap apply_change; then
            echo "Try a login in the web page; assign rights there under Users."
            break
        fi
        yes_no "Enter the LDAP settings again?" || break
    done
    remember ldap
}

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
    adopt auth.oidc
    remember sso
    echo "added to $CONFIG; the old file is $backup"
    echo "Register exactly this redirect URI at the provider: ${base%/}/api/sso/callback"
}

# --- scheduled backups -------------------------------------------------------
# Encrypted backups by a systemd timer, to one or more destinations. The password and the keys
# for the destinations are files in $ETC_DIR; config.yaml holds no secret.
backup_dest_local() {   # local or nfs: a folder on this server or a mounted NFS share
    local kind=$1 path fstype
    while true; do
        if [[ $kind == local ]]; then
            ask path "Folder for the backups" "$BACKUP_DIR"
        else
            ask path "Folder on the mounted NFS share (mount it first, e.g. in /etc/fstab)"
        fi
        [[ $path == /* && $path != *..* ]] && break
        echo "an absolute path, please"
    done
    if [[ $kind == nfs ]]; then
        fstype=$(findmnt -n -o FSTYPE -T "$path" 2>/dev/null) || fstype=
        if [[ $fstype != nfs* ]]; then
            echo "WARNING: $path is not on an NFS mount now (found: ${fstype:-nothing}); backups to it fail"
            echo "         until it is mounted, so the local disk is never filled by mistake."
        fi
    fi
    if [[ -d $path ]]; then
        runuser -u "$SVC_USER" -- test -w "$path" || echo "WARNING: user $SVC_USER cannot write to $path"
    elif [[ $kind == local ]]; then
        install -d -m 700 -o "$SVC_USER" -g "$SVC_GROUP" "$path"
    fi
    dest_json=$(SO_D_TYPE=$kind SO_D_PATH=$path helper backup_dest)
}

backup_dest_scp() {
    local host port user path key=$ETC_DIR/backup_ssh_key known=$ETC_DIR/backup_known_hosts scan
    ask host "SSH server (name or IP)"
    ask port "SSH port" 22
    ask user "User on that server"
    ask path "Folder there (relative to the user's home, or absolute)" switch-overview-backups
    if [[ ! -s $key ]]; then
        if yes_no "Create a new SSH key for the backups (ed25519, without passphrase, only for this)?"; then
            ssh-keygen -q -t ed25519 -N "" -C "switch-overview-backup@$(hostname)" -f "$key" || die "ssh-keygen failed"
            chown "$SVC_USER:$SVC_GROUP" "$key" "$key.pub"
            chmod 600 "$key"
            chmod 644 "$key.pub"
        else
            echo "Then put a private key for user $SVC_USER at $key (mode 600) before the first backup."
        fi
    fi
    if [[ -s $key.pub ]]; then
        echo "Add this line to ~/.ssh/authorized_keys of $user on $host:"
        echo
        cat -- "$key.pub"
        echo
    fi
    scan=$(mktemp)
    if ssh-keyscan -p "$port" -T 10 -- "$host" 2>/dev/null >"$scan" && [[ -s $scan ]]; then
        echo "The server $host presents these host keys:"
        ssh-keygen -l -f "$scan" || true
        if no_yes "Are these the keys of $host (compare them on the server: ssh-keygen -lf /etc/ssh/ssh_host_*.pub)?"; then
            touch "$known"
            grep -vF -- "$(cut -d' ' -f1 "$scan" | head -n 1) " "$known" >"$known.new" || true
            cat -- "$scan" >>"$known.new"
            mv -f -- "$known.new" "$known"
            chmod 644 "$known"
        else
            echo "not trusted: add the server's key to $known yourself before the first backup"
        fi
    else
        echo "WARNING: $host:$port did not answer; add its host key to $known before the first backup"
    fi
    rm -f -- "$scan"
    dest_json=$(SO_D_TYPE=scp SO_D_HOST=$host SO_D_PORT=$port SO_D_USER=$user SO_D_PATH=$path SO_D_KEY=$key \
        SO_D_KNOWN_HOSTS=$known helper backup_dest)
}

backup_dest_smb() {
    local share path user pass domain cred=$ETC_DIR/backup_smb_credentials tmp
    command -v smbclient >/dev/null || echo "NOTE: smbclient is not installed; install it before the first backup: apt-get install smbclient"
    while true; do
        ask share "Share, as //server/share"
        [[ $share =~ ^//[A-Za-z0-9.:-]+/[A-Za-z0-9._\$\ -]+$ ]] && break
        echo "like //fileserver/backups"
    done
    ask path "Folder in the share" switch-overview
    ask user "User for the share"
    ask_optional domain "Domain or workgroup (empty = none)" ""
    ask_secret pass "Password for the share"
    tmp=$(mktemp "$ETC_DIR/.smbcred.XXXXXX")
    { printf 'username=%s\npassword=%s\n' "$user" "$pass"; [[ -z $domain ]] || printf 'domain=%s\n' "$domain"; } >"$tmp"
    pass=
    chown "$SVC_USER:$SVC_GROUP" "$tmp"
    chmod 600 "$tmp"
    mv -f -- "$tmp" "$cred"
    echo "credentials saved in $cred"
    dest_json=$(SO_D_TYPE=smb SO_D_SHARE=$share SO_D_PATH=$path SO_D_CRED=$cred helper backup_dest)
}

setup_backup() {
    local pwfile when keep schedule choice adds= keep_dests=0 current
    if [[ $setup != backup ]]; then
        step "Scheduled backups (optional)"
        echo "Encrypted backups of the database, config and users, e.g. every night, to a folder,"
        echo "an NFS share, an SSH server (scp) or an SMB share."
        if ! yes_no "Set up scheduled backups now?"; then
            echo "skipped; later: sudo $APP_DIR/install.sh --setup backup"
            remember backup
            return
        fi
    else
        step "Scheduled backups"
    fi
    pwfile=$(backup_password_file)
    if [[ ! -s $pwfile ]]; then
        set_backup_password "$pwfile" "$SVC_GROUP"
    elif no_yes "Change the backup password? (older backups keep the old one)"; then
        set_backup_password "$pwfile" "$SVC_GROUP"
    fi
    while true; do
        ask when "Time of the daily backup, HH:MM (off = none)" 02:00
        [[ $when == off || $when =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] && break
    done
    schedule=off
    [[ $when == off ]] || schedule="*-*-* $when:00"
    while true; do
        ask keep "Backups to keep per destination" 7
        [[ $keep =~ ^[1-9][0-9]{0,2}$ ]] && ((keep <= 365)) && break
    done
    current=$(helper backup_list "$CONFIG")
    if [[ -n $current ]]; then
        echo "Destinations now:"
        echo "$current"
        yes_no "Keep them?" && keep_dests=1
    fi
    while true; do
        echo "Add a destination:"
        echo "  1) folder on this server   2) NFS share (mounted)   3) SSH server (scp)   4) SMB share"
        echo "  0) no more"
        ask choice "Choose" 0
        dest_json=
        case $choice in
            1) backup_dest_local local ;;
            2) backup_dest_local nfs ;;
            3) backup_dest_scp ;;
            4) backup_dest_smb ;;
            0) break ;;
            *) continue ;;
        esac
        [[ -z $dest_json ]] || adds+=$dest_json$'\n'
    done
    if [[ $schedule != off && -z $adds && $keep_dests == 0 ]]; then
        echo "no destination: scheduled backups stay off"
        schedule=off
    fi
    SO_BACKUP=$(SO_BK_SCHEDULE=$schedule SO_BK_KEEP=$keep SO_BK_KEEP_DESTS=$keep_dests SO_BK_ADD=$adds \
        helper backup_section "$CONFIG") || die "cannot build the backup settings"
    SO_BACKUP=$SO_BACKUP ADOPT="backup.schedule backup.keep backup.destinations" apply_change \
        || echo "WARNING: backup settings not saved (see above)"
    remember backup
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
    if [[ -z $setup ]]; then
        asked web || setup_web
        asked discovery || setup_discovery
        asked ldap || setup_ldap
        asked sso || setup_sso
        asked backup || setup_backup
    elif [[ $setup != @(logs|proxy) ]]; then     # those two are handled where they are needed
        "setup_$setup"
    fi
elif [[ -n $setup ]]; then
    die "--setup needs a terminal"
fi
settings=$(helper web "$CONFIG")       # the questions above may have changed them
read -r scheme probe_host port loopback has_clients <<<"$settings"

# --- start and verify --------------------------------------------------------
running=0
is_running && running=1

if ((!running)); then
    helper portfree "$probe_host" "$port" || die "NOT RUNNING: port $port is already in use"
    step "Switch test"
    busy app "$CONFIG" poll || echo "WARNING: not every switch answered; check IP and SNMP settings. Installing anyway."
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
    ((!running)) || echo "Stopping the running version, then starting the new one."
    busy systemctl restart "$UNIT" || failed "systemd could not start the service"
else
    # always started anew: "pm2 restart" would keep the start options of the old version
    as_pm2 delete "$UNIT" >/dev/null 2>&1 || true
    busy as_pm2 start deploy/ecosystem.config.js || failed "pm2 could not start the app"
    as_pm2 save
    if [[ $current != pm2 ]]; then
        pm2 startup systemd -u "$SVC_USER" --hp "$STATE_DIR"
        # hand over to the boot service now, which also proves that it works
        as_pm2 kill
        busy systemctl restart "pm2-$SVC_USER" || failed "the pm2 boot service did not start"
    fi
fi

step "Check"
busy helper probe "$scheme" "$probe_host" "$port" || failed "the web server does not answer"
sleep 3   # catch a crash right after start
if [[ $mode == systemd ]]; then
    systemctl is-active --quiet "$UNIT" || failed "the service stopped again"
else
    [[ $(as_pm2 pid "$UNIT" | tail -n 1) =~ ^[1-9][0-9]*$ ]] || failed "the app stopped again"
fi

# --- backup timer ------------------------------------------------------------
# A systemd timer, also for pm2 installs: the backup runs as its own sandboxed one-shot service.
install_backup_timer() {
    local schedule database unit=/etc/systemd/system/$BACKUP_UNIT
    schedule=$(app "$CONFIG" backup schedule) || { echo "WARNING: cannot read the backup schedule"; schedule='?'; }
    step "Scheduled backups"
    sed -e "s/^User=.*/User=$SVC_USER/" -e "s/^Group=.*/Group=$SVC_GROUP/" "deploy/$BACKUP_UNIT.service" >"$unit.service"
    cp "deploy/$BACKUP_UNIT.timer" "$unit.timer"
    database=$(helper get "$CONFIG" database 2>/dev/null) || database=
    database=${database:-$STATE_DIR/data.db}      # the request file lies next to the database
    sed -e "s|^PathExists=.*|PathExists=${database%/*}/backup.request|" "deploy/$BACKUP_UNIT.path" >"$unit.path"
    chmod 644 "$unit.service" "$unit.timer" "$unit.path"
    # the default folder for "folder on this server"
    install -d -m 700 -o "$SVC_USER" -g "$SVC_GROUP" "$BACKUP_DIR"
    systemctl daemon-reload
    systemctl enable --quiet "$BACKUP_UNIT.timer" "$BACKUP_UNIT.path"
    systemctl restart "$BACKUP_UNIT.timer" "$BACKUP_UNIT.path"
    echo "backups: $schedule (changed in the web UI; the timer checks every 15 minutes)"
    if [[ $setup == backup && $schedule != off ]] && ((interactive)) && yes_no "Make a backup now, as a test of every destination?"; then
        if busy app "$CONFIG" backup run; then
            echo "test backup: OK"
        else
            echo "WARNING: the test backup failed (see above); fix it and try: sudo ./install.sh --setup backup"
        fi
    fi
}
install_backup_timer

if ((!loopback)) && command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then
    if ((interactive)) && yes_no "The firewall (ufw) is active. Allow TCP $port?"; then
        ufw allow "$port/tcp"
    else
        echo "Firewall: allow clients with: sudo ufw allow $port/tcp"
    fi
fi

# SNMP traps (optional, switched on in the web page): they arrive on UDP 162, which the firewall offer above does not cover.
# Asked once; opened only for the network that is named here.
if ((interactive)) && ! asked traps && command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then
    step "SNMP traps (optional)"
    ask_optional trap_net "Network of the switches that may send traps, e.g. 192.0.2.0/24 (empty = do not open UDP 162)" ""
    if [[ -n $trap_net ]]; then
        ufw allow from "$trap_net" to any port 162 proto udp || echo "WARNING: the firewall rule was not added."
    else
        echo "Firewall: for SNMP traps later: sudo ufw allow from <switch network> to any port 162 proto udp"
    fi
    [[ $mode != pm2 ]] || echo "Note: with pm2 the app may not open port 162; see INSTALL.md, SNMP traps."
    remember traps
fi

echo
echo "RUNNING ($mode, user $SVC_USER)."
if ((loopback)); then
    echo "Listening on $probe_host:$port - point your reverse proxy there (INSTALL.md)."
else
    echo "Open: $scheme://$(hostname -I 2>/dev/null | awk '{print $1}'):$port"
fi
((${SO_PERM_WARNINGS:-0} == 0)) || echo "WARNING: ${SO_PERM_WARNINGS} permission warning(s) at the start of this run (see above or the log)."
((has_clients)) || echo "WARNING: web.allowed_clients is empty, so NOBODY can open the page. Edit $CONFIG."
echo "Config: $CONFIG (how the app is reached; all other settings are on the Settings page)"
echo "Logs:   $LOG_DIR/app.log (app), $INSTALL_LOG (installer)"
echo "In the web page, as administrator: add switches (Autodiscover), users and roles, VLAN colours;"
echo "mail for password reset is on the Settings page."
