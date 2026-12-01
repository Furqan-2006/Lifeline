#!/usr/bin/env bash
# Install everything Lifeline needs, skipping whatever is already present.
#
#   ./install.sh                  # Python venv + packages + Mininet-WiFi (emulation), then run the tests
#   ./install.sh --core-only      # Python venv + packages only: no root, no Mininet-WiFi
#   ./install.sh --dry-run        # show what would be done, change nothing
#   ./install.sh --yes            # do not ask before the steps that need root
#
# Options:
#   --venv DIR              virtual environment location (default: ./venv)
#   --mininet-wifi-dir DIR  where Mininet-WiFi is cloned if it is missing (default: ~/mininet-wifi)
#   --no-test               skip the test run at the end
#   -h, --help              this text
#
# Run it as your normal user. It calls sudo only for the steps that need root: apt packages and the
# Mininet-WiFi installer. The venv is created with --system-site-packages so that the Mininet-WiFi
# Python modules (installed system-wide by its own installer) are visible inside it.
#
# What counts as "present":
#   Python >= 3.11 (tomllib), venv + pip modules, the packages in requirements.txt,
#   git, iw, the mac80211_hwsim kernel module, Mininet-WiFi (mn_wifi, mininet) and wmediumd.
#
# Exit status: 0 everything requested is ready; 2 bad usage; 3 the core is ready but emulation is not.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$ROOT/venv"
MNWIFI_DIR=""
CORE_ONLY=0
ASSUME_YES=0
DRY_RUN=0
RUN_TESTS=1
export PYTHONDONTWRITEBYTECODE=1

# ---------------------------------------------------------------------------------------------
# small helpers

if [ -t 1 ]; then B=$'\033[1m'; Y=$'\033[33m'; R=$'\033[31m'; G=$'\033[32m'; N=$'\033[0m'; else B=""; Y=""; R=""; G=""; N=""; fi
step() { printf '\n%s== %s%s\n' "$B" "$*" "$N"; }
ok()   { printf '  %s[ok]%s %s\n' "$G" "$N" "$*"; }
note() { printf '  %s\n' "$*"; }
warn() { printf '  %s[!]%s %s\n' "$Y" "$N" "$*" >&2; }
die()  { printf '%sinstall.sh: %s%s\n' "$R" "$*" "$N" >&2; exit 1; }
usage() { awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --core-only) CORE_ONLY=1 ;;
    -y|--yes) ASSUME_YES=1 ;;
    --dry-run) DRY_RUN=1 ;;
    --no-test) RUN_TESTS=0 ;;
    --venv) [ $# -ge 2 ] || die "--venv needs a directory"; VENV="$2"; shift ;;
    --mininet-wifi-dir) [ $# -ge 2 ] || die "--mininet-wifi-dir needs a directory"; MNWIFI_DIR="$2"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "install.sh: unknown option $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done

# Running under sudo would leave a root-owned venv in the checkout, so user-level steps drop back
# to the invoking user.
REAL_USER=""
if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != root ]; then REAL_USER="$SUDO_USER"; fi
if [ -n "$REAL_USER" ]; then
  USER_HOME="$(getent passwd "$REAL_USER" | cut -d: -f6)"
else
  USER_HOME="$HOME"
fi
[ -n "$MNWIFI_DIR" ] || MNWIFI_DIR="$USER_HOME/mininet-wifi"

run() { printf '  + %s\n' "$*"; [ "$DRY_RUN" = 1 ] || "$@"; }
run_user() { if [ -n "$REAL_USER" ]; then run sudo -u "$REAL_USER" -H "$@"; else run "$@"; fi; }
run_root() {
  if [ "$(id -u)" = 0 ]; then run "$@"
  elif command -v sudo >/dev/null 2>&1; then run sudo "$@"
  else die "root is needed for: $*  (install sudo, or run this script as root)"; fi
}

confirm() {
  [ "$DRY_RUN" = 1 ] && return 0
  [ "$ASSUME_YES" = 1 ] && return 0
  [ -t 0 ] || die "$1 needs root. Re-run with --yes to allow it, or with --core-only to skip it."
  local reply
  read -r -p "  $1 Continue? [y/N] " reply
  case "$reply" in y|Y|yes|YES) return 0 ;; *) die "stopped at your request." ;; esac
}

HAVE_APT=0; command -v apt-get >/dev/null 2>&1 && HAVE_APT=1
APT_UPDATED=0
apt_install() {
  [ "$HAVE_APT" = 1 ] || die "no apt-get on this system: install by hand: $*"
  if [ "$APT_UPDATED" = 0 ]; then run_root apt-get update; APT_UPDATED=1; fi
  run_root env DEBIAN_FRONTEND=noninteractive apt-get install -y "$@"
}

py_ok() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; }

find_python() {
  local c p
  for c in "${PYTHON:-}" python3.14 python3.13 python3.12 python3.11 python3; do
    [ -n "$c" ] || continue
    p="$(command -v "$c" 2>/dev/null)" || continue
    if py_ok "$p"; then printf '%s\n' "$p"; return 0; fi
  done
  return 1
}

# ---------------------------------------------------------------------------------------------
echo "Lifeline installer"
if [ "$DRY_RUN" = 1 ]; then echo "(dry run: nothing is changed; commands are only printed)"; fi

OS="$(uname -s)"
if [ "$OS" != Linux ] && [ "$CORE_ONLY" = 0 ]; then
  warn "$OS detected: Mininet-WiFi runs on Linux only, so this is a --core-only install."
  CORE_ONLY=1
fi

# The venv's own python must not hide the system interpreter that the Mininet-WiFi installer targets.
if [ -n "${VIRTUAL_ENV:-}" ]; then
  PATH="$(printf '%s' "$PATH" | tr ':' '\n' | { grep -vxF "$VIRTUAL_ENV/bin" || true; } | paste -sd: -)"
  export PATH
fi

# ---- 1. Python 3.11+ --------------------------------------------------------------------------
step "Python 3.11 or newer"
if PY="$(find_python)"; then
  ok "$PY ($("$PY" -c 'import platform; print(platform.python_version())'))"
else
  note "no python3 >= 3.11 found"
  if [ "$HAVE_APT" = 1 ]; then
    confirm "Installing python3 with apt needs root."
    apt_install python3
    if [ "$DRY_RUN" = 1 ]; then PY=python3; else PY="$(find_python)" || die "apt installed python3, but it is older than 3.11. Install Python 3.11+ (for example from python.org or pyenv) and run again with PYTHON=/path/to/python3 ./install.sh"; fi
  else
    die "install Python 3.11 or newer and run again (PYTHON=/path/to/python3 ./install.sh)"
  fi
fi

if "$PY" -c 'import venv, ensurepip' >/dev/null 2>&1; then
  ok "venv and pip modules available"
else
  note "the venv/pip modules are missing"
  confirm "Installing python3-venv and python3-pip with apt needs root."
  apt_install python3-venv python3-pip
fi

# ---- 2. virtual environment and Python packages ----------------------------------------------
step "Virtual environment ($VENV)"
VPY="$VENV/bin/python"
if [ -x "$VPY" ] && py_ok "$VPY"; then
  ok "already exists"
else
  if [ -e "$VENV" ] && [ ! -f "$VENV/pyvenv.cfg" ] && [ -n "$(ls -A "$VENV" 2>/dev/null)" ]; then
    die "$VENV exists and is not a virtual environment; choose another place with --venv"
  fi
  clear_flag=""; [ -f "$VENV/pyvenv.cfg" ] && clear_flag="--clear"
  # shellcheck disable=SC2086  # clear_flag is deliberately empty or one flag
  run_user "$PY" -m venv --system-site-packages $clear_flag "$VENV"
fi

step "Python packages (requirements.txt)"
run_user "$VPY" -m pip install --disable-pip-version-check -q -r "$ROOT/requirements.txt"
if [ "$DRY_RUN" = 0 ]; then
  for m in cryptography matplotlib pytest; do
    "$VPY" -c "import $m" 2>/dev/null || die "package '$m' still cannot be imported from $VENV"
  done
  ok "cryptography, matplotlib and pytest import from the venv"
fi

# ---- 3. emulation: Mininet-WiFi ---------------------------------------------------------------
EMU="skipped (--core-only)"
EMU_READY=1
if [ "$CORE_ONLY" = 0 ]; then
  step "Emulation (Mininet-WiFi, wmediumd, mac80211_hwsim)"
  EMU=""

  have_mininet() { [ -x "$VPY" ] && "$VPY" -c 'import mn_wifi, mininet' >/dev/null 2>&1 && command -v wmediumd >/dev/null 2>&1; }
  have_hwsim() {
    [ -d /sys/module/mac80211_hwsim ] \
      || find "/lib/modules/$(uname -r)" -name 'mac80211_hwsim.ko*' 2>/dev/null | grep -q .
  }

  if grep -qi microsoft /proc/version 2>/dev/null; then
    EMU="NOT READY: WSL2 has no mac80211_hwsim module. Use a native Linux install or a full VM."
  fi

  # base tools
  if [ -z "$EMU" ]; then
    missing=""
    command -v git >/dev/null 2>&1 || missing="$missing git"
    command -v iw  >/dev/null 2>&1 || missing="$missing iw"
    if [ -n "$missing" ]; then
      note "missing:$missing"
      confirm "Installing$missing with apt needs root."
      # shellcheck disable=SC2086  # a word list on purpose
      apt_install $missing
    else
      ok "git and iw present"
    fi
  fi

  # kernel module for the virtual radios
  if [ -z "$EMU" ]; then
    if have_hwsim; then
      ok "mac80211_hwsim kernel module available"
    else
      note "mac80211_hwsim is not available for kernel $(uname -r)"
      if [ "$HAVE_APT" = 1 ] && [ -r /etc/os-release ] && grep -qi ubuntu /etc/os-release; then
        confirm "Installing linux-modules-extra-$(uname -r) with apt needs root."
        apt_install "linux-modules-extra-$(uname -r)" || true
      fi
      if [ "$DRY_RUN" = 0 ] && ! have_hwsim; then
        EMU="NOT READY: the mac80211_hwsim kernel module is not available (container, or a kernel built without it)."
      fi
    fi
  fi

  # Mininet-WiFi itself
  if [ -z "$EMU" ]; then
    if have_mininet; then
      ok "Mininet-WiFi and wmediumd already installed"
    else
      note "Mininet-WiFi or wmediumd is missing (source install, takes several minutes)"
      if [ -e "$MNWIFI_DIR" ] && [ ! -f "$MNWIFI_DIR/util/install.sh" ]; then
        die "$MNWIFI_DIR exists but is not a Mininet-WiFi checkout; choose another place with --mininet-wifi-dir"
      fi
      confirm "Building Mininet-WiFi from source (apt packages and a system-wide install) needs root."
      [ -f "$MNWIFI_DIR/util/install.sh" ] || run_user git clone --depth 1 https://github.com/intrig-unicamp/mininet-wifi "$MNWIFI_DIR"
      if ! ( { [ "$DRY_RUN" = 1 ] || cd "$MNWIFI_DIR"; } && run_root env "PYTHON=$PY" bash util/install.sh -Wlnfv ); then
        EMU="NOT READY: the Mininet-WiFi installer failed. Read its output above, fix that, and run ./install.sh again."
      elif [ "$DRY_RUN" = 0 ] && ! have_mininet; then
        EMU="NOT READY: Mininet-WiFi installed but 'import mn_wifi, mininet' or wmediumd still fails from $VENV."
      else
        [ "$DRY_RUN" = 1 ] || ok "Mininet-WiFi installed"
      fi
    fi
  fi

  if [ -z "$EMU" ]; then EMU="ready"; else EMU_READY=0; warn "$EMU"; fi
fi

# ---- 4. check ----------------------------------------------------------------------------------
if [ "$RUN_TESTS" = 1 ] && [ "$DRY_RUN" = 0 ]; then
  step "Test suite"
  if ( cd "$ROOT" && run_user "$VPY" -m pytest -q -p no:cacheprovider tests ); then
    ok "tests pass"
  else
    die "the tests failed; the install is not healthy"
  fi
fi

step "Summary"
if [ "$DRY_RUN" = 1 ]; then echo "  Dry run finished: nothing was changed."; exit 0; fi
note "Core (tests, analysis, dashboard):  ready, venv at $VENV"
note "Emulation (Mininet-WiFi):           $EMU"
echo
note "Next:   source ${VENV#"$ROOT"/}/bin/activate        # once per shell"
note "        see README.md for the run commands"
[ "$EMU_READY" = 1 ] || exit 3
