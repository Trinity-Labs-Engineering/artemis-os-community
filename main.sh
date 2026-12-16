#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPTS_DIR="$SCRIPT_DIR/scripts"
SRC_DIR="$SCRIPT_DIR/src"

HOUSTON_RUNNER="$SRC_DIR/houston/main.sh"
LAUNCHPAD_RUNNER="$SRC_DIR/launchpad/main.sh"
ARTEMIS_FW_RUNNER="$SRC_DIR/artemis-fw/main.sh"
GROOVEBOX_RUNNER="$SRC_DIR/groovebox/main.sh"

usage() {
  cat <<'EOF'
Usage: ./main.sh <command> [args...]
       ./main.sh -h <houston-command> [args...]
       ./main.sh -l <launchpad-command> [args...]
       ./main.sh -f <artemis-fw-tool> [args...]
       ./main.sh -g <groovebox-command> [args...]

Artemis OS commands:
  bootstrap  Initialise submodules and source tree (scripts/bootstrap.sh)
  build      Build all Artemis OS components (scripts/runners/build-all.sh)
  auto       Developer bundle tool. -b builds an image, -s downloads from a
             build server, and -c copies to mounted USB update media.
             -b accepts --sd-production and --use-prebuilt-plugins.
  source     Write DOCS/FINGERPRINT.tsv with repository names, branches and
             seven-character revisions for comparing checkouts offline.
  plugin     Build and stage ARM64 services. Select tuner, meter, recorder,
             sequencer, spectrum or compressor (default: all).
             -i installs dependencies. -s USER@HOST syncs the target sysroot.
  test       -a runs all registered suites, MODULE runs one, -L [MODULE]
             lists suites and requirements. qc [options] runs per-pedal QC.
  ui         Preview a React UI on a desktop using Gamescope and Chromium.
             Select --launchpad, --houston or --groovebox.
  update     Fast-forward installed top-level modules, or one matching MODULE.
             --locked pulls the parent checkout and restores its pinned sources.

Run ./main.sh COMMAND --help for options, requirements and environment settings.

Repository pass-throughs:
  -h         Run src/houston/main.sh
  -l         Run src/launchpad/main.sh
  -f         Run src/artemis-fw/main.sh
  -g         Run src/groovebox/main.sh

EOF

  runner_help "Houston" "$HOUSTON_RUNNER"
  runner_help "Launchpad" "$LAUNCHPAD_RUNNER"
  runner_help "Artemis FW" "$ARTEMIS_FW_RUNNER"
  runner_help "Groovebox" "$GROOVEBOX_RUNNER"
}

runner_help() {
  local name="$1"
  local runner="$2"
  local output

  printf '%s commands:\n' "$name"

  if [[ ! -f "$runner" ]]; then
    printf '  unavailable (%s not found)\n\n' "$runner"
    return 0
  fi

  if output="$("$runner" --help 2>&1)"; then
    printf '%s\n' "$output" | sed 's/^/  /'
  else
    output="$("$runner" 2>&1 || true)"
    printf '%s\n' "$output" | sed 's/^/  /'
  fi
  printf '\n'
}

require_runner() {
  local runner="$1"
  local label="$2"

  if [[ ! -f "$runner" ]]; then
    printf '%s runner not found: %s\n' "$label" "$runner" >&2
    exit 1
  fi
}

if [[ $# -lt 1 ]]; then
  usage
  exit 1
fi

command_name="$1"
shift

case "$command_name" in
  bootstrap)
    exec "$SCRIPTS_DIR/bootstrap.sh" "$@"
    ;;
  build)
    exec "$SCRIPTS_DIR/runners/build-all.sh" "$@"
    ;;
  source)
    exec python3 "$SCRIPTS_DIR/runners/source.py" "$@"
    ;;
  auto|plugin|test|ui|update)
    exec "$SCRIPTS_DIR/runners/$command_name.sh" "$@"
    ;;
  -h)
    require_runner "$HOUSTON_RUNNER" "Houston"
    exec "$HOUSTON_RUNNER" "$@"
    ;;
  -l)
    require_runner "$LAUNCHPAD_RUNNER" "Launchpad"
    exec "$LAUNCHPAD_RUNNER" "$@"
    ;;
  -f)
    require_runner "$ARTEMIS_FW_RUNNER" "Artemis FW"
    exec "$ARTEMIS_FW_RUNNER" "$@"
    ;;
  -g)
    require_runner "$GROOVEBOX_RUNNER" "Groovebox"
    exec "$GROOVEBOX_RUNNER" "$@"
    ;;
  help|--help)
    usage
    ;;
  *)
    printf 'Unknown command: %s\n\n' "$command_name" >&2
    usage >&2
    exit 1
    ;;
esac
