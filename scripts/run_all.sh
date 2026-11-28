#!/usr/bin/env bash
# Run every remaining experiment: WP14 evaluation (18 runs), then WP15 security (9 runs).
#
#   bash scripts/run_all.sh --list      # show what is done and what is left (no sudo)
#   sudo systemd-inhibit --what=idle:sleep:handle-lid-switch bash scripts/run_all.sh 2>&1 | tee ~/lifeline-runs.log
#
# Resumable: a run that finished cleanly with the current code is skipped, so after an
# interruption just start the script again.
#
# Two checkouts next to this one are used (override with the variables):
#   EVAL_DIR  frozen evaluation code, at tag eval-freeze   (default ../Lifeline)
#   SEC_DIR   branch with the WP15 attack options          (default ../Lifeline-security)
# Results are written to runs/ inside each of them.
set -u
export PYTHONDONTWRITEBYTECODE=1

HERE="$(cd "$(dirname "$0")/.." && pwd)"
EVAL_DIR="${EVAL_DIR:-$HERE/../Lifeline}"
SEC_DIR="${SEC_DIR:-$HERE/../Lifeline-security}"
LIST=0
case "${1:-}" in
  --list) LIST=1 ;;
  "") ;;
  *) echo "usage: $0 [--list]"; exit 2 ;;
esac

g() { local dir="$1"; shift; git -c safe.directory='*' -C "$dir" "$@"; }
die() { echo "STOP: $*"; exit 1; }

for dir in "$EVAL_DIR" "$SEC_DIR"; do
  [ -d "$dir/emulation" ] || die "no checkout at $dir"
  [ -z "$(g "$dir" status --porcelain)" ] || die "uncommitted changes in $dir"
done
[ "$(g "$EVAL_DIR" rev-parse HEAD)" = "$(g "$EVAL_DIR" rev-parse 'eval-freeze^{commit}')" ] \
  || die "$EVAL_DIR is not at tag eval-freeze"
[ -f "$SEC_DIR/emulation/security_runs.py" ] || die "$SEC_DIR has no emulation/security_runs.py"

if [ "$LIST" = 0 ]; then
  [ "$(id -u)" = 0 ] || die "Mininet-WiFi needs root: run with sudo (or use --list)"
  ! pgrep -f '[-]m emulation\.(scenario_runner|security_runs|demo)' >/dev/null \
    || die "another emulation run is active"
fi

# done_already CHECKOUT RUN_NAME: finished, no failed nodes, clean, and made with the same code.
done_already() {
  local fields commit
  fields="$(python3 - "$1/runs/$2/manifest.json" <<'PY' 2>/dev/null
import json, sys
m = json.load(open(sys.argv[1]))
if m.get("finished_utc") and m.get("nodes_with_errors") == [] and m["git"]["dirty"] is False:
    print(m["git"]["commit"])
PY
)"
  commit="${fields:-}"
  [ -n "$commit" ] && g "$1" diff --quiet "$commit" HEAD -- lifeline emulation 2>/dev/null
}

total=0; skipped=0; failed=()

# run CHECKOUT RUN_NAME COMMAND...
run() {
  local dir="$1" name="$2"; shift 2
  total=$((total + 1))
  if done_already "$dir" "$name"; then
    skipped=$((skipped + 1))
    [ "$LIST" = 1 ] && echo "done     $name"
    return
  fi
  if [ "$LIST" = 1 ]; then echo "TO RUN   $name"; return; fi
  echo "=== $(date +%T) $name"
  mn -c >/dev/null 2>&1
  (cd "$dir" && "$@" --force) || failed+=("$name")
  [ -n "${SUDO_USER:-}" ] && chown -R "$SUDO_USER" "$dir/runs" 2>/dev/null
}

for loss in 5 10 15; do
  for seed in 1 2 3; do
    for variant in relay baseline; do
      run "$EVAL_DIR" "$(printf 'proposal_loss%02d_%s_s%d' "$loss" "$variant" "$seed")" \
        python3 -m emulation.scenario_runner "emulation/scenarios/loss$loss.toml" \
        --variant "$variant" --seed "$seed"
    done
  done
done

for seed in 1 2 3; do
  for attack in drop flood flood-nolimit; do
    run "$SEC_DIR" "proposal_loss10_${attack}_relay_s$seed" \
      python3 -m emulation.security_runs "$attack" --seed "$seed"
  done
done

echo
if [ "$LIST" = 1 ]; then
  left=$((total - skipped))
  echo "$skipped of $total done, $left left (about $((left * 16 / 60)) h $((left * 16 % 60)) min)"
  exit 0
fi
echo "=== $(date +%T) finished: $total runs, $skipped already done, ${#failed[@]} failed"
[ "${#failed[@]}" = 0 ] || { printf 'FAILED %s\n' "${failed[@]}"; exit 1; }
