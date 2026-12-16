#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
BUILD_ENTRYPOINT="$REPO_ROOT/scripts/build.sh"
AUTO_ENTRYPOINT="$REPO_ROOT/scripts/runners/auto.sh"
IMAGE_BUILDER="$REPO_ROOT/build/build_image.sh"
GUITARIX_PACKAGE_BUILDER="$REPO_ROOT/build/scripts/build_guitarix_package.sh"
GUITARIX_SOURCE_VERIFIER="$REPO_ROOT/build/scripts/verify_guitarix_source.sh"
SOURCE_LOCK="$REPO_ROOT/build/config/source-lock.env"

bash -n "$BUILD_ENTRYPOINT"
bash -n "$AUTO_ENTRYPOINT"
WORK_DIR="$(mktemp -d /tmp/artemis-build-entrypoint-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT
mkdir -p "$WORK_DIR/bin"
cat > "$WORK_DIR/bin/id" <<'EOF'
#!/usr/bin/env sh
[ "${1:-}" = "-u" ] && { printf '0\n'; exit 0; }
exec /usr/bin/id "$@"
EOF
chmod +x "$WORK_DIR/bin/id"
if PATH="$WORK_DIR/bin:$PATH" "$BUILD_ENTRYPOINT" > "$WORK_DIR/root.log" 2>&1; then
  printf 'build.sh unexpectedly allowed whole-script root execution\n' >&2
  exit 1
fi
grep -qF 'do not run scripts/build.sh with sudo or as root' "$WORK_DIR/root.log"
grep -qF 'exec "$SCRIPTS_DIR/build.sh"' "$AUTO_ENTRYPOINT"
grep -qF -- '--use-prebuilt-plugins' "$AUTO_ENTRYPOINT"
grep -qF 'exec "$SCRIPTS_DIR/utilities/copy.sh"' "$AUTO_ENTRYPOINT"
test ! -e "$REPO_ROOT/recorder8"
test ! -e "$REPO_ROOT/sequencer8"
if grep -qF 'scripts/build.sh' "$REPO_ROOT/main.sh"; then
  printf 'main.sh must not expose the build entrypoint\n' >&2
  exit 1
fi
test -x "$REPO_ROOT/build/scripts/verify_source_lock.sh"
grep -qF 'build/scripts/verify_source_lock.sh' "$BUILD_ENTRYPOINT"
grep -qF 'verify_gitlink src/guitarix "$ARTEMIS_LOCK_GUITARIX_COMMIT"' \
  "$REPO_ROOT/build/scripts/verify_source_lock.sh"
grep -qF 'submodule status --recursive -- "$nested_path"' \
  "$REPO_ROOT/build/scripts/verify_source_lock.sh"
if grep -qF 'verify_submodule src/guitarix' \
  "$REPO_ROOT/build/scripts/verify_source_lock.sh"; then
  printf 'source lock verification must permit a dematerialized Guitarix checkout\n' >&2
  exit 1
fi
grep -qF 'build/scripts/ensure_juce.sh' "$BUILD_ENTRYPOINT"
grep -qF 'build/scripts/ensure_cpp_httplib.sh' "$BUILD_ENTRYPOINT"
grep -qF 'build/scripts/build_groovebox_audio.sh' "$BUILD_ENTRYPOINT"
grep -qF 'PLUGIN_BUILD_ARGS+=(--use-prebuilt-plugins)' "$BUILD_ENTRYPOINT"
grep -qF 'build/work/groovebox-audio/artifacts/arm64' "$BUILD_ENTRYPOINT"
grep -qF 'ARTEMIS_GROOVEBOX_AUDIO_ARTIFACTS="$GROOVEBOX_AUDIO_ARTIFACTS"' "$BUILD_ENTRYPOINT"
grep -qF 'build/scripts/build_juce_services.sh' "$BUILD_ENTRYPOINT"
grep -qF 'build/work/juce-services/artifacts/arm64' "$BUILD_ENTRYPOINT"
grep -qF 'ARTEMIS_JUCE_SERVICE_ARTIFACTS="$JUCE_SERVICE_ARTIFACTS"' "$BUILD_ENTRYPOINT"
python3 - "$BUILD_ENTRYPOINT" <<'PY'
from pathlib import Path
import sys
script = Path(sys.argv[1]).read_text()
assert 'set -euo pipefail' in script
PY
grep -qF 'ARTEMIS_GUITARIX_COMMIT="$ARTEMIS_LOCK_GUITARIX_COMMIT"' "$BUILD_ENTRYPOINT"
grep -qF 'ARTEMIS_GUITARIX_PACKAGE_REVISION="$ARTEMIS_LOCK_GUITARIX_PACKAGE_REVISION"' "$BUILD_ENTRYPOINT"
grep -qF 'ARTEMIS_GUITARIX_BUILD_PROFILE="$ARTEMIS_LOCK_GUITARIX_BUILD_PROFILE"' "$BUILD_ENTRYPOINT"
grep -qF 'ARTEMIS_GUITARIX_SOURCE_INTEGRATION="$ARTEMIS_LOCK_GUITARIX_SOURCE_INTEGRATION"' "$BUILD_ENTRYPOINT"
grep -qF 'ARTEMIS_GUITARIX_BUILD_JOBS="${ARTEMIS_GUITARIX_BUILD_JOBS:-8}"' "$BUILD_ENTRYPOINT"
grep -qF 'ARTEMIS_SURGE_COMMIT="$ARTEMIS_LOCK_SURGE_COMMIT"' "$BUILD_ENTRYPOINT"
grep -qF 'ARTEMIS_JACK_PROFILE="$ARTEMIS_LOCK_JACK_PROFILE"' "$BUILD_ENTRYPOINT"
grep -qF 'ARTEMIS_NAM_COMPUTE_PROFILE="$ARTEMIS_LOCK_NAM_COMPUTE_PROFILE"' "$BUILD_ENTRYPOINT"
if grep -qE 'github-ssh-key|GITHUB_SSH_KEY' "$BUILD_ENTRYPOINT"; then
  printf 'build entrypoint must not pass GitHub SSH credentials\n' >&2
  exit 1
fi
grep -qF 'SURGE_PACKAGE="build/cache/surge/artemis-surge-xt_' "$BUILD_ENTRYPOINT"
grep -qF -- '--data-size 8G' "$BUILD_ENTRYPOINT"
grep -qF -- '--usb-transfer-size 4G' "$BUILD_ENTRYPOINT"
grep -qF 'ARTEMIS_SURGE_MAX_INSTALLED_SIZE_MIB=600' "$BUILD_ENTRYPOINT"
grep -qF 'ARTEMIS_SURGE_OPTIONAL=0' "$BUILD_ENTRYPOINT"
grep -qF 'ARTEMIS_SURGE_BUILD_JOBS="${ARTEMIS_SURGE_BUILD_JOBS:-8}"' "$BUILD_ENTRYPOINT"
grep -qF 'excluded Guitarix/SurgeXT source:' \
  "$REPO_ROOT/build/scripts/report_groovebox_payload_size.sh"
grep -qF 'excluded nested Git metadata reclaimed:' \
  "$REPO_ROOT/build/scripts/report_groovebox_payload_size.sh"
grep -qF '"guitarix": "src/guitarix"' \
  "$REPO_ROOT/build/scripts/generate_release_manifest.py"
grep -qF -- '--build-guitarix-from-source' "$BUILD_ENTRYPOINT"
grep -qF 'verify_guitarix_source.sh' "$IMAGE_BUILDER"
grep -qF 'verify_guitarix_source.sh' "$REPO_ROOT/build/scripts/verify_source_lock.sh"
grep -qF 'verify_guitarix_source.sh' "$GUITARIX_PACKAGE_BUILDER"
test -x "$GUITARIX_SOURCE_VERIFIER"
test ! -e "$REPO_ROOT/build/patches/guitarix/0001-nam-a2-mirror-current-block-only.patch"
if grep -Eq 'git[^[:cntrl:]]+apply' "$GUITARIX_PACKAGE_BUILDER"; then
  printf 'Guitarix package builder must consume source-native integration without applying a patch\n' >&2
  exit 1
fi
grep -qF 'SURGE_BUILD_ARGS=(--surge-package "$SURGE_PACKAGE")' "$BUILD_ENTRYPOINT"
grep -qF 'SURGE_BUILD_ARGS=(--build-surge-from-source)' "$BUILD_ENTRYPOINT"
grep -qF '"${SURGE_BUILD_ARGS[@]}"' "$BUILD_ENTRYPOINT"
if grep -qF 'ARTEMIS_GUITARIX_SOURCE=' "$BUILD_ENTRYPOINT"; then
  printf 'build.sh must not require or bundle the Guitarix source checkout\n' >&2
  exit 1
fi
if grep -qF 'ARTEMIS_SURGE_SOURCE=' "$BUILD_ENTRYPOINT"; then
  printf 'build.sh must not require or bundle the Surge XT source checkout\n' >&2
  exit 1
fi

# shellcheck source=build/config/source-lock.env
. "$SOURCE_LOCK"
test "$ARTEMIS_LOCK_GUITARIX_PACKAGE_REVISION" = 12
test "$ARTEMIS_LOCK_GUITARIX_BUILD_PROFILE" = artemis-cm5-cortex-a76
test "$ARTEMIS_LOCK_GUITARIX_SOURCE_INTEGRATION" = nam-a2-runtime-v1
test "$ARTEMIS_LOCK_JACK_PROFILE" = 32/2
test "$ARTEMIS_LOCK_NAM_COMPUTE_PROFILE" = a2-full
test "$(git -C "$REPO_ROOT" rev-parse HEAD:src/guitarix)" = "$ARTEMIS_LOCK_GUITARIX_COMMIT"
test -z "$(git -C "$REPO_ROOT" ls-tree HEAD src/btmidi)"
! grep -q BTMIDI "$REPO_ROOT/build/scripts/verify_source_lock.sh"
test "$(git -C "$REPO_ROOT" rev-parse HEAD:src/houston)" = "$ARTEMIS_LOCK_HOUSTON_COMMIT"
test "$(git -C "$REPO_ROOT" rev-parse HEAD:src/groovebox)" = "$ARTEMIS_LOCK_GROOVEBOX_COMMIT"
test "$(git -C "$REPO_ROOT" rev-parse HEAD:src/juce)" = "$ARTEMIS_LOCK_JUCE_COMMIT"
test "$(git -C "$REPO_ROOT" rev-parse HEAD:src/onscreen-keyboard)" = "$ARTEMIS_LOCK_ONSCREEN_KEYBOARD_COMMIT"
test "$(git -C "$REPO_ROOT/src/groovebox" rev-parse "$ARTEMIS_LOCK_GROOVEBOX_COMMIT:third_party/surge-xt")" = "$ARTEMIS_LOCK_SURGE_COMMIT"
printf 'build entrypoint contract tests passed\n'
