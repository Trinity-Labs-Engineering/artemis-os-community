#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
INIT="$REPO_ROOT/src/groovebox/bin/init.sh"
WORK_DIR="$(mktemp -d /tmp/artemis-groovebox-init-test.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT
STUB_DIR="$WORK_DIR/bin"
mkdir -p "$STUB_DIR"

fail() {
  printf 'groovebox init test failed: %s\n' "$*" >&2
  exit 1
}

cat > "$STUB_DIR/apt-cache" <<'EOF_APT_CACHE'
#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
  policy)
    printf 'nodejs:\n  Installed: (none)\n  Candidate: 20.20.2-test\n'
    ;;
  show)
    printf 'Package: nodejs\nVersion: 20.20.2-test\n'
    if [ "${ARTEMIS_TEST_NODEJS_CONFLICTS_NPM:-0}" = 1 ]; then
      printf 'Provides: npm\nConflicts: nodejs-doc, npm\n'
    fi
    ;;
  *) exit 2 ;;
esac
EOF_APT_CACHE
cat > "$STUB_DIR/uname" <<'EOF_UNAME'
#!/usr/bin/env sh
printf 'x86_64\n'
EOF_UNAME
chmod +x "$STUB_DIR/apt-cache" "$STUB_DIR/uname"

OS_RELEASE="$WORK_DIR/os-release"
cat > "$OS_RELEASE" <<'EOF_OS_RELEASE'
ID=debian
ID_LIKE=debian
PRETTY_NAME="Test Debian"
EOF_OS_RELEASE

PATH="$STUB_DIR:$PATH" ARTEMIS_TEST_NODEJS_CONFLICTS_NPM=1 \
  ARTEMIS_OS_RELEASE_FILE="$OS_RELEASE" \
  "$INIT" --dry-run > "$WORK_DIR/conflicting.log"
install_line="$(grep -m1 '^Installing:' "$WORK_DIR/conflicting.log")"
if printf '%s\n' "$install_line" | tr ' ' '\n' | grep -qxF npm; then
  fail "dry run requested separate npm with a conflicting nodejs candidate"
fi
grep -qF 'selected nodejs package includes npm' "$WORK_DIR/conflicting.log" ||
  fail "dry run did not explain why separate npm was omitted"

PATH="$STUB_DIR:$PATH" ARTEMIS_TEST_NODEJS_CONFLICTS_NPM=0 \
  ARTEMIS_OS_RELEASE_FILE="$OS_RELEASE" \
  "$INIT" --dry-run > "$WORK_DIR/debian.log"
install_line="$(grep -m1 '^Installing:' "$WORK_DIR/debian.log")"
printf '%s\n' "$install_line" | tr ' ' '\n' | grep -qxF npm ||
  fail "dry run omitted Debian's separate npm package"

printf 'Groovebox init Node.js/npm package-selection tests passed\n'
