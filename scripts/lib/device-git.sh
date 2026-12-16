#!/usr/bin/env bash

# Keep legacy pins readable without changing global Git settings. Restrict
# rewrites to our organisation so forks and third-party remotes stay intact.
artemis_git_transport() {
  local https=https://github.com/Trinity-Labs-Engineering/
  local ssh=git@github.com:Trinity-Labs-Engineering/
  case "${ARTEMIS_GIT_TRANSPORT:-https}" in
    https) artemis_git_from=$ssh; artemis_git_to=$https ;;
    ssh) artemis_git_from=$https; artemis_git_to=$ssh ;;
    *) echo 'ARTEMIS_GIT_TRANSPORT must be https or ssh' >&2; return 2 ;;
  esac
}

artemis_submodule_git() {
  artemis_git_transport || return
  git -c "url.$artemis_git_to.insteadOf=$artemis_git_from" "$@"
}

configure_device_git() {
  local repository="$1" url refspec
  artemis_git_transport || return
  url="$(git -C "$repository" config --get remote.origin.url)"
  if [[ "$url" == "$artemis_git_from"* ]]; then
    git -C "$repository" remote set-url origin "$artemis_git_to${url#"$artemis_git_from"}"
  fi

  refspec='+refs/heads/*:refs/remotes/origin/*'
  if [[ "$(git -C "$repository" config --get-all remote.origin.fetch || true)" != "$refspec" ]]; then
    # --depth implies a single-branch clone. Restore branch discovery while
    # keeping each fetched branch shallow and avoiding historical blob data.
    git -C "$repository" config --replace-all remote.origin.fetch "$refspec"
    git -c fetch.recurseSubmodules=false -C "$repository" \
      fetch --depth=1 --filter=blob:none --no-tags origin
  fi
}

# Prod to Dev installs only the runtime tree. Check each declared destination
# before contacting it, including nested projects with different local names.
require_community_source() {
  local path="$1" url="$2" project
  case "$path" in
    .) project=Trinity-Labs-Engineering/artemis-os-community ;;
    src/artemis-fw) project=Trinity-Labs-Engineering/artemis-fw-runtime-community ;;
    src/launchpad/appman/nnn) project=Trinity-Labs-Engineering/nnn ;;
    src/midi-library) project=Morningstar-Engineering/openmidi ;;
    *) project="Trinity-Labs-Engineering/${path##*/}-community" ;;
  esac
  if [[ "$url" != "https://github.com/$project.git" && "$url" != "git@github.com:$project.git" ]]; then
    printf 'Unexpected Prod to Dev repository for %s. Expected %s.\n' "$path" "$project" >&2
    return 1
  fi
}
