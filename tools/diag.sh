#!/usr/bin/env bash
# Interactive: read-only facts (LLDP numbering, spanning tree, IGMP) from chosen switches into one file
# that is safe to pass on (numbers only: no addresses, names or MACs).
#   sudo tools/diag.sh            (CONFIG=/path/config.yaml and APP_USER=name override the defaults)
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="${CONFIG:-/etc/switch-overview/config.yaml}"
APP_USER="${APP_USER:-switchoverview}"
PY="$HERE/venv/bin/python"
[[ -x $PY ]] || { echo "No $PY: run this from the installed folder (install.sh made it)." >&2; exit 1; }
[[ -r $CONFIG ]] || { echo "Cannot read $CONFIG (run with sudo, or set CONFIG=...)." >&2; exit 1; }

so() {
  if [[ $(id -un) == "$APP_USER" ]]; then (cd "$HERE" && "$PY" -m switch_overview --config "$CONFIG" "$@")
  else (cd "$HERE" && sudo -u "$APP_USER" "$PY" -m switch_overview --config "$CONFIG" "$@"); fi
}

LISTING="$(so switches 2>&1 | grep -Ev "^[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9:,]+ ")"
mapfile -t ROWS < <(grep -P '\t' <<<"$LISTING")
if ((${#ROWS[@]} == 0)); then
  echo "No switches found (config: $CONFIG, includes the ones added in the web UI)." >&2
  [[ -n $LISTING ]] && echo "The program said: $LISTING" >&2
  exit 1
fi
IDS=()
echo "Switches:"
for i in "${!ROWS[@]}"; do
  IFS=$'\t' read -r id site name host <<<"${ROWS[$i]}"
  IDS+=("$id")
  printf '  %2d) %-28s %-20s %s\n' "$((i + 1))" "$name" "$site" "$host"
done
echo
read -r -p "Which? numbers separated by space or comma, a = all, q = quit: " ANSWER
[[ $ANSWER =~ ^[qQ]$ || -z $ANSWER ]] && exit 0
PICK=()
if [[ $ANSWER =~ ^[aA]$ ]]; then
  PICK=("${!IDS[@]}")
else
  for n in ${ANSWER//,/ }; do
    [[ $n =~ ^[0-9]+$ ]] && ((n >= 1 && n <= ${#IDS[@]})) || { echo "Not a switch number: $n" >&2; exit 1; }
    PICK+=("$((n - 1))")
  done
fi
read -r -p "Also the standard spanning tree (port roles, path cost, edge ports) and IGMP tables? [Y/n]: " EXT
EXTRA=(--extended); [[ $EXT =~ ^[nN] ]] && EXTRA=()
read -r -p "Also an overview of the NETGEAR private tree (counts per branch, no values; finds where IGMP lives; slower)? [y/N]: " TREE
[[ $TREE =~ ^[yY] ]] && EXTRA+=(--tree)

OUT="$(umask 077; mktemp "/tmp/switch-diag-$(date +%Y%m%d-%H%M)-XXXX.txt")"
{
  echo "switch-overview diag, $(date +%Y-%m-%d), options: ${EXTRA[*]:-none}"
  n=0
  for i in "${PICK[@]}"; do
    n=$((n + 1)); echo; echo "=== switch $n of ${#PICK[@]} ==="
    so diag "${IDS[$i]}" "${EXTRA[@]}" 2>&1 | grep -Ev "^[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9:,]+ "      # log lines are not part of it
  done
} >"$OUT"

# nothing private may be in it: addresses, MACs; the names of the chosen switches
LEAK=0
grep -Eq '([0-9]{1,3}\.){3}[0-9]{1,3}|([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}' "$OUT" && LEAK=1
for i in "${PICK[@]}"; do
  IFS=$'\t' read -r id site name host <<<"${ROWS[$i]}"
  for word in "$name" "$host"; do [[ -n $word ]] && grep -Fqi -- "$word" "$OUT" && LEAK=1; done
done
echo
if ((LEAK)); then echo "WARNING: $OUT may contain an address or a name. Read it before you pass it on."
else echo "Checked: no addresses, MACs or switch names in the file."; fi
echo "File: $OUT ($(wc -l <"$OUT") lines). Show it with:  cat $OUT"
grep -c FAIL "$OUT" | grep -qx 0 || echo "Some switches did not answer (FAIL lines): check the community, the address and the firewall."
