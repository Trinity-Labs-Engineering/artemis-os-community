#!/usr/bin/env bash
# Device-only sparse artwork checkout. The build/design PC keeps the full tree.

configure_device_assets() {
  local assets="$1"
  if [[ -n "$(git -C "$assets" status --porcelain --untracked-files=normal)" ]]; then
    printf 'Keeping modified artwork checkout intact: %s\n' "$assets" >&2
    return 0
  fi

  # Runtime imports use the exported artwork and controls, not design-reference
  # photos. Keep Markdown even inside reference directories for device bring-up.
  # Sparse checkout leaves all excluded files recoverable in Git.
  git -C "$assets" sparse-checkout set --no-cone --stdin <<'PATTERNS'
/*
!/**/reference/**
!/Amp Reference/**
**/*.md
PATTERNS
}
