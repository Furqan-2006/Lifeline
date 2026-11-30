#!/usr/bin/env bash
# Start the Lifeline dashboard: build the offline replay of one run and open it in a browser.
#
#   ./dashboard.sh                               # proposal_loss05_relay_s1
#   ./dashboard.sh proposal_loss15_baseline_s2   # any run in results/
#   ./dashboard.sh path/to/run_dir               # a run directory on disk
#   ./dashboard.sh --list                        # runs available in results/
#   ./dashboard.sh --no-open [run]               # build only
#
# Archives are unpacked and pages are written under runs/replay/, which git ignores.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RESULTS="$ROOT/results"
WORK="$ROOT/runs/replay"
DEFAULT_RUN="proposal_loss05_relay_s1"
export PYTHONDONTWRITEBYTECODE=1

die() { echo "dashboard: $*" >&2; exit 1; }

list_runs() {
  local archive
  for archive in "$RESULTS"/*.tar.xz; do
    [ -e "$archive" ] || die "no run archives in $RESULTS"
    basename "$archive" .tar.xz
  done
}

open_page=1
run=""
for arg in "$@"; do
  case "$arg" in
    --list) list_runs; exit 0 ;;
    --no-open) open_page=0 ;;
    -h|--help) sed -n '2,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) die "unknown option $arg (see --help)" ;;
    *) [ -z "$run" ] || die "give one run at a time"; run="$arg" ;;
  esac
done
run="${run:-$DEFAULT_RUN}"

command -v python3 >/dev/null || die "python3 is not installed"
python3 -c 'import cryptography' 2>/dev/null || die "the Python package 'cryptography' is not installed"

if [ -d "$run" ]; then
  run_dir="$(cd "$run" && pwd)"
  name="$(basename "$run_dir")"
else
  name="${run%.tar.xz}"
  name="$(basename "$name")"
  archive="$RESULTS/$name.tar.xz"
  [ -f "$archive" ] || die "no run called '$run' (try --list)"
  run_dir="$WORK/$name"
  # Unpack again if the archive changed; a half-unpacked run is never left behind.
  if [ ! -f "$run_dir/manifest.json" ] || [ "$archive" -nt "$run_dir/.unpacked" ]; then
    echo "Unpacking $name ..."
    mkdir -p "$WORK"
    tmp="$(mktemp -d "$WORK/.unpack.XXXXXX")"
    trap 'rm -rf "$tmp"' EXIT
    tar -xJf "$archive" -C "$tmp"
    [ -f "$tmp/$name/manifest.json" ] || die "$archive does not contain $name/manifest.json"
    rm -rf "$run_dir"
    mv "$tmp/$name" "$run_dir"
    touch "$run_dir/.unpacked"
  fi
fi

mkdir -p "$WORK"
page="$WORK/$name.html"
echo "Building the replay for $name (large runs take a while) ..."
(cd "$ROOT" && python3 -m dashboard.build "$run_dir" -o "$page")
echo "Replay: $page ($(du -h "$page" | cut -f1))"

if [ "$open_page" = 1 ]; then
  if command -v xdg-open >/dev/null; then
    xdg-open "$page" >/dev/null 2>&1 &
  elif command -v open >/dev/null; then
    open "$page"
  else
    echo "Open the file above in a browser."
  fi
fi
