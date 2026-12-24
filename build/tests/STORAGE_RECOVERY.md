# SD Card Recovery Candidate Handoff

Build from the patched 1.1.3 tree. Keep the failed field card offline and
unmodified. Use disposable images and cards for all tests. Keep the candidate
private until the device tests pass.

## Field Evidence

The 1.1.2 SD production card has 61,132,800 sectors (29.2 GiB). Both roots
reported clean and both pinned initramfs files were identical. The early
scripts matched the pre-fix source at `57b35ce`. The 8,751,415,296-byte p7
already filled the available space and its record said `complete`. Four ext4
errors, `needs_recovery` and `orphan_present` remained. Orphan block 9294
had inode 262493 but lacked 262194. The copy in journal transaction 278
had both and passed CRC32C. The first error and inode 262194 deletion time
were both epoch + 8 s. This supports a recovery ordering problem. It cannot
establish the exact sequence or rule out a media fault.

The card's e2fsck 1.47.2 repaired a disposable p7 copy with `-p` at
epoch + 8 s (exit 1). A full `-fn` then returned 0. The state file was
unchanged. No field data is required for the regression below.

The synthetic test rejected the actual 1.1.2 initramfs at the initial
probe. It passed with the patched script and the same packaged checker.
The local focused suite passed 21 tests and skipped five requiring root.
Two additional build wrapper tests require a checkout under `/home/ubuntu`.
The release manifest test expects a page title missing from the existing
notes. All three errors reproduced on the unmodified base. Rerun
`build.tests.test_build_profiles` and `build.tests.test_build_id` on the builder
and inspect the generated notes and manifest before promotion.

## Builder Checks

If using the standalone patch, start from a clean checkout of `57b35ce`
with its pinned submodules. Apply with `git apply --index artemis-storage-1.1.3.patch`
from the repository root. Skip this step if the fix is already present.
Run on an ARM64 builder with loop devices, private
mount namespaces, ext4 and exFAT support. Record the exact tree, submodule
revisions, build ID, profile and SHA-256 of every candidate artifact.

```sh
git diff --cached --check
git write-tree
sudo python3 -B -m unittest -v build.tests.test_storage build.tests.test_image_partitions
build/tests/storage_recovery.sh
scripts/artemis-build-trixie --sd-production
```

Require the privileged tests to run without skips. Use the configured signing
environment. Keep the fresh image, verified full boot A/B RAUC bundle and
matching release manifest together. Rebuild the standard profile with
`scripts/artemis-build-trixie` and repeat. Repacking an old image would
retain the affected initramfs.

For **each** boot slot extract the pinned initrd with `unmkinitramfs` into
a fresh directory. Set `RD` to the extracted root containing `usr` (usually
`main`) and `P7` to a regular-file copy of the fresh image's 8 GiB p7.

```sh
cmp build/storage/storage.py "$RD/usr/local/lib/artemis/storage.py"
cmp build/storage/local-premount "$RD/scripts/local-premount/artemis-storage"
build/tests/storage_recovery.sh "$RD"
build/tests/storage_early_clock.sh "$RD" "$P7"
```

Compare the installed storage.py and provision.py against source on both
roots. Verify /data has fsck pass 2. The synthetic test commits a good
orphan block, damages the home copy, exercises the no-mount decision and
runs the checker on a regular file. It does not boot the kernel or systemd.

## Device Checks

1. Flash fresh 32, 64 and 128 GB cards. Test an unset clock and a valid
   clock. On growth boots require successful offline e2fsck before the
   eligibility probe, then one expansion to the MiB-aligned end. Verify
   partition starts, slot hashes before first boot, PARTUUIDs, ext4 size,
   USB size and serial, and the transition to `complete`. Reboot twice.
   Test a cut after partition growth but before ext4 growth, and another
   after resize before USB publication. Each must resume without reformatting
   a published transfer image.
2. Install the signed trial on provisioned 1.1.2 and legacy media with
   spare space and custom USB sizes. Test both slots, confirmation and
   rollback. Preserve the partition map, filesystem identities, transfer
   inode and length, and hashes of saved presets and recordings. Expect no
   early p7 mount on normal candidate boots. An older rollback slot can
   still contain the affected code.
3. On fully provisioned candidate cards repeat abrupt cuts at splash,
   startup, idle, preset saves, recording and file deletion. Run at least
   ten cycles per stage on each capacity. Include an open, unlinked file
   with outstanding writes. Log the actual stage, slot, cycle and result.
   Confirm recovery before /data mounts, Launchpad and Houston start,
   USB local and host modes work, and previously synced files survive.
   Track interrupted writes separately. Finish with clean shutdown and
   offline `e2fsck -fn` on a copy. Require exit 0.
4. Negative tests on disposable fixtures only. A failed offline check
   (exit 4 or 8), wrong slot identity or invalid pending record must never
   authorize growth. Verify no partition edits or USB publication. Capture
   the failure before retrying.

Collect `/run/artemis-storage.trace`, `/run/artemis-storage.log`,
`journalctl -b -k` and `journalctl -b -u 'systemd-fsck@*' -u data.mount -u artemis-storage -u artemis-usb-transfer`.
For early failures use the [USB trace procedure](../USB_DATA_TRANSFER.md#factory-provisioning-and-recovery).
Stop on an unexpected edit, orphan/checksum error after recovery, lost synced
file or blocked boot. Preserve a clone and report the exact failure and counts.
A card already unable to reach the updater needs separate service recovery.
