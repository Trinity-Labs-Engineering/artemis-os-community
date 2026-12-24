# Version Number
Artemis-OS 1.1.3
Houston Armstrong 1.3
Launchpad 1.2

# Changes

- After a power cut, Artemis checks the SD card for errors before reading storage settings. Startup may take longer while it recovers.

- In Launchpad, select an LED on Calibrate LEDs to light only that LED while adjusting its colour or hardware mix.

- In tag and artist fields, swipe through saved choices from Presets, Songs, Setlists and Banks, and tap to add or remove them. In Jam, preset tags update after you save and long tags scroll across their slots.

- In Presets, Songs and Setlists, confirm before deleting and check where a Preset or Song is used. Opening an item with missing dependencies explains what is missing and lets you continue or go back.

- In Presets, Songs and Setlists, coloured tile summaries show key details such as loop positions, song tempo and the first and last songs.

- In Presets, Songs and Setlists, tap a missing-item warning to see the tile details, then tap the details to return to the warning.

- In Houston, Home confirmations for leaving a screen, Return to Launchpad, Restart and Shut Down are easier to read and use their action colours.

- In Launchpad, Create Archive stays above the keyboard so you can name and create your archive.

- CPU Temperature Warning is easier to read, shows the current temperature and has a QR code to email support.

- In Modulation, add Rotary to set the drum and horn speeds independently, adjust Drive and Crossover, and blend the rotating speaker sound with Mix.

- In Jam, open Song BPM to switch Bypass Amp and Bypass Cab independently across songs. Bypass Amp covers amp heads and amp NAM captures.

- In Jam’s Stompbox Mode, hold FS5 for Bus B and Virtual Loops. Tap a loop to toggle it, hold to edit it, or drag V1 or V2 along either path. Tap the circles at each end to change inputs and outputs.
- In Launchpad, open System to see both versions, audio settings, firmware status, CPU temperature and IP address. Tap the Artemis-OS version to show or hide the build hash, or tap the IP address to refresh it.
- In Jam, copy a preset to multiple slots and use the tick on any selected slot to confirm, or its X to remove that slot from the selection.
- Browser password save prompts and update promotions are disabled throughout the device, including when changing the SSH password.
- In Pedalboard, choose White, Black or a shade of Grey when adding or customising a pedal.
- In Houston Preferences, choose Keyboard Layout to change the letter order throughout Houston and Launchpad. Screen Brightness is also saved with your device preferences.

## Jam Help and Feedback

- In Houston, open Jam Help and choose Submit Bug Report or Submit Feature Request. Scan the QR code with your phone to open the corresponding GitHub form.

## Device Password And SSH

- Set a device password during setup or when Terminal or a package installer first needs it. You can leave SSH off.
- This is required to use the recovery terminal, which can show up if things go wrong on the pedal - so it is strongly encouraged that you do this.
- SSH now uses a separate identity for each device. If your computer warns that the host key has changed, verify the new fingerprint on your Artemis before reconnecting.

## Tone3000

- If you used the built-in TONE3000 connection, go to Houston → Settings → TONE3000 and connect once more. Your models, presets and captures stay on the device.

## Expression Calibration

- Choose Calibrate Expression on the Expression page to teach EXP 1 or EXP 2 the full range of your pedal.
- Calibrate again when you change pedals.
- Reset Calibration restores the selected jack to 0–127. Houston remembers the pedal position when you finish or cancel, even if you hold it still.

## 64 GB and 128 GB SD Card Support
- You can now flash a 1.1.2 image to a new SD card, and have it grow to fit the available space.
- This means that a single image handles 32, 64, and 128 gigabyte cards.
- Updating an existing Artemis keeps your files and both storage sizes unchanged.
- On SD production models (the standard factory release), restoring a backup and using Factory Reset leave temporary logs in memory. Factory Reset remembers the last firmware flash.

## Open Source Dev Support

- The code is now open source!
- Use Prod to Dev on a separate, writable standard card. Register your device’s SSH key on GitHub to download the community projects.
- In Updates → USB, choose the standard bundle for a writable system or the SD production bundle for a read-only system.
- Newly flashed cards use any extra space for internal storage and the USB transfer drive.
- If Storage Setup Failed appears, photograph the message before switching off.

## Packages Support

- In Launchpad, open Packages to install apps on SD models. Files, btop and VNC work offline. Steam needs a writable standard card.

## Sample Pad Utility Preset

- Sample Pads starts with eight empty pads on new cards.
- Copy short PCM WAV files to Imports/Samples, finish USB transfer and choose Files → Tracks → Library → Samples → Import Samples.
- In Houston, use Edit Kit to assign sounds or replace missing ones. Existing kits and recordings stay in place.
- If an older song asks you to choose a kit, check the selection and save the song.
