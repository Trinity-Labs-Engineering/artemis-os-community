# Sourced by the two ARM64 audio builders.
audio_manifest() {
  local staging="$1" build="$2" executable key compiler
  for executable in "$staging"/bin/*; do
    key="${executable##*/}"
    printf '%s_sha256=%s\n' "${key//-/_}" "$(sha256sum "$executable" | cut -d' ' -f1)"
  done
  if [ "$ARTIFACT_SOURCE" = build ]; then
    compiler=$(sed -n 's/^CMAKE_CXX_COMPILER:FILEPATH=//p' "$build/CMakeCache.txt")
    printf 'juce_path=src/juce\nrecipe=%s\ncompiler=%s\n' "${0##*/}" "$("$compiler" -dumpmachine)-$("$compiler" -dumpfullversion)"
    sed -n 's/^CMAKE_CXX_FLAGS_RELEASE:STRING=\(.*\)$/release_flags="\1"/p' "$build/CMakeCache.txt"
  fi
}
