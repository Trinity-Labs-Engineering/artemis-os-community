# Version Number
Artemis-OS 1.1.2
Houston Armstrong 1.2
Launchpad 1.1

# Changes

## Jam Help and Feedback

- In Houston, open Jam Help and choose Submit Bug Report or Submit Feature Request. Scan the QR code with your phone to open the corresponding GitHub form.

## Device Password And SSH

- Set a device password during setup or when Terminal or a package installer first needs it. You can leave SSH off.
- This is required to use the recovery terminal, which can show up if things go wrong on the pedal - so it is strongly encouraged that you do this.
- SSH now uses a separate identity for each device. If your computer warns that the host key has changed, verify the new fingerprint on your Artemis before reconnecting.

## Tone3000

- If you used the built-in TONE3000 connection, go to Houston → Settings → TONE3000 and connect once more. Your models, presets and captures stay on the device.
- This means that you will need to connect your account again.

## Expression Calibration

- Choose Calibrate Expression on the Expression page to teach EXP 1 or EXP 2 the full range of your pedal. 
- Calibrate again when you change pedals. 
- Reset Calibration restores the selected jack to 0–127. Houston remembers the pedal position when you finish or cancel, even if you hold it still.

## 64gb and 128gb SD Card Support
- You can now flash a 1.1.2 image to a new SD card, and have it grow to fit the available space.
- This means that a single image handles 32, 64, and 128 gigabyte cards.
- Updating an existing Artemis keeps your files and both storage sizes unchanged.
- On SD production models (the standard factory release), restoring a backup and using Factory Reset leave temporary logs in memory. Factory Reset remembers the last firmware flash.

## Open Source Dev Support

- The code is now open source!
- Use Prod to Dev on a separate, writable standard card. Register your device’s SSH key on GitHub to download the community projects.
- You will need a seperate SD, dev image, and seperate dev bundles to update a dev machine.
- Newly flashed cards use any extra space for internal storage and the USB transfer drive.
- If Storage Setup Failed appears, photograph the message before switching off.

## Packages Support

- In Launchpad, open Packages to install apps on SD models. Files, btop and VNC work offline. Steam needs a writable standard card.

## Sample Pad Utility Preset

- Sample Pads starts with eight empty pads on new cards. 
- Copy short PCM WAV files to Imports/Samples, finish USB transfer and choose Files → Tracks → Library → Samples → Import Samples. 
- In Houston, use Edit Kit to assign sounds or replace missing ones. Existing kits and recordings stay in place. 
- If an older song asks you to choose a kit, check the selection and save the song.
