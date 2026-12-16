# Vendored CS530x codec sources

These unmodified files come from `torvalds/linux` commit
`0e35b9b6ec0ffcc5e23cbdec09f5c622ad532b53`:

- `sound/soc/codecs/cs530x.c`
- `sound/soc/codecs/cs530x.h`
- `sound/soc/codecs/cs530x-i2c.c`
- `LICENSES/preferred/GPL-2.0` (stored here as `LICENSE`)

Upstream tree:
<https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/tree/sound/soc/codecs?id=0e35b9b6ec0ffcc5e23cbdec09f5c622ad532b53>

The files were retrieved from the kernel.org Google mirror at
<https://kernel.googlesource.com/pub/scm/linux/kernel/git/torvalds/linux/+/0e35b9b6ec0ffcc5e23cbdec09f5c622ad532b53/>,
using the file URLs with `?format=TEXT` and base64 decoding. The three source
files' Git blob hashes were verified against that commit's codec tree.
Copyright notices and SPDX identifiers are preserved.

`build/scripts/install_audio_codec.sh` verifies `SHA256SUMS` before copying
these files into the image. The default CS4282P build needs no network access
for these sources. Missing or damaged vendored files stop installation instead
of falling back to a download. Explicitly selecting a different
`ARTEMIS_CS4282P_CODEC_REF` retains the upstream download path.

The installer applies `cs530x-volume-controls.patch` and kernel API
compatibility edits only to the image's working copy. Each installation starts
from pristine sources so a failed build can be retried without applying patches
twice. Keep this directory unmodified when changing Artemis patches.

When updating the upstream pin, replace all three source files and the license
from the same commit, regenerate `SHA256SUMS`, update the pins in
`install_audio_codec.sh` and `build/build_image.sh`, update this provenance, and
run `build/tests/test_install_audio_codec.sh`.
