# Prod to Dev

Keep the original card and an off-device backup. Prepare a **separate development card** with the standard factory image and its writable root. Install only matching standard bundles on that card. A signed update cannot convert an SD production card to standard. Do not remount production root, edit the marker or use the old SSH removal procedure.

The terminal and Launchpad wizard require the installed, root-owned source policy, standard profile, explicit development user, writable ext4 root and data, and an unredirected application tree under the configured home. Old unmarked builds must receive a matching signed standard update first. Git Soft Update requires a writable source installation with Git metadata. Signed USB and Wi-Fi updates, firmware recovery and rollback operate independently.

## On a Development Card

1. Close VSCodium. Check free space on **root**, independent of the card capacity or the transfer volume. Opening requires 3 GiB free. This is a preflight estimate. A build holds 512 MiB in reserve and may stop if dependencies grow.
2. Connect to Wi-Fi. Open **Prod To Dev** from recovery or tap a non-network Launchpad title ten times. Enter the Git identity, register the public key and confirm replacement. Keep the private key on the device.
3. The wizard shallow-clones `dev` from `Trinity-Labs-Engineering/artemis-os-community` into the existing `artemis-os` installation path, prepares firmware and Launchpad dependencies and builds both UIs in a hidden sibling folder. Each command rechecks the installation. A successful Linux directory exchange leaves the previous tree in the reported `.artemis-stage-*` directory. Reboot separately.
4. On failure keep both trees and the conversion log in `/data/artemis/settings/appman`. Check the cause before retrying. An interrupted clone can leave a partial directory. Do not delete the active checkout for space. Use fresh development media if there is insufficient headroom. Verify launch, recovery, Git and local edits before manually archiving an old tree.

## Community Sources

Prod to Dev uses the registered SSH key for the OS and Trinity submodules, including nested AppMan and artwork checkouts. The wizard ignores inherited Git URL rewrites during conversion. It leaves the player’s Git settings intact. The community repositories require read access while private.

The bootstrap step checks each runtime repository against its expected community destination before fetching. The firmware repository is `artemis-fw-runtime-community`. The Files dependency uses Trinity’s `nnn` fork and the MIDI library uses OpenMIDI. If a destination is unexpected, the conversion stops before replacing the installed system.

This is a development workflow. The remote must contain all pinned revisions before an end-to-end clone can succeed. Use a separately prepared development card for manual SSH work as well.
