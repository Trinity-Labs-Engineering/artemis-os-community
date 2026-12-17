# Version Number
Artemis-OS 1.1.2
Houston Armstrong 1.2
Launchpad 1.1

# Changes

- In Houston, choose Capture → Modulation Capture to record a repeating effect. Use Detail for rotary speakers and hold the speed steady so Houston can measure the bass and treble rotors separately. Calibrate & Record checks the bass response, level and polarity. Check the error in Details, then open My Captures and tap Add to Chain in either virtual loop or Bank mode. Tap Manual on the LTVIR pedal to switch from Rate to Position. Existing captures keep their original sound.

## Jam Help and Feedback

- In Houston, open Jam Help and choose Submit Bug Report or Submit Feature Request. Scan the QR code with your phone to open the corresponding GitHub form.

## Storage, Updates and MIDI

![Tap Enable Transfer to share files over USB.](release-note-images/usb.png#64.8,64.6,30.8,18.1)

- Choose Calibrate Expression on the Expression page to teach EXP 1 or EXP 2 the full range of your pedal. Calibrate again when you change pedals. Reset Calibration restores the selected jack to 0–127. Houston remembers the pedal position when you finish or cancel, even if you hold it still.
- If you used the built-in TONE3000 connection, go to Houston → Settings → TONE3000 and connect once more. Your models, presets and captures stay on the device.
- Set a device password during setup or when Terminal or a package installer first needs it. You can leave SSH off.
- An unused update slot on a new card no longer triggers an interrupted update warning.
- Sample Pads starts with eight empty pads on new cards. Copy short PCM WAV files to Imports/Samples, finish USB transfer and choose Files → Tracks → Library → Samples → Import Samples. In Houston, use Edit Kit to assign sounds or replace missing ones. Existing kits and recordings stay in place. If an older song asks you to choose a kit, check the selection and save the song.
- SSH now uses a separate identity for each device. If your computer warns that the host key has changed, verify the new fingerprint on your Artemis before reconnecting.
- Newly flashed cards use the extra space for internal storage and the USB transfer drive, even before the clock is set. If Storage Setup Failed appears, photograph the message before switching off.
- Updating an existing Artemis keeps your files and both storage sizes unchanged.
- Factory checks now cover USB updates, all 647 movable-loop routes, both MIDI ports, cooling and physical controls. Factory Reset clears test data and saved logins before shipping.
- On SD models, restoring a backup and using Factory Reset leave temporary logs in memory. Factory Reset remembers the last firmware flash.
- Wi-Fi Updates checks for newer versions for your model. Use USB to reinstall the same version.
- Bluetooth MIDI has been retired. Use wired MIDI instead. Older wireless mappings remain inactive.
- In Launchpad, open Packages to install apps on SD models. Files, btop and VNC work offline. Steam needs a writable standard card.
- Use Prod to Dev on a separate, writable standard card. Register your device’s SSH key on GitHub to download the community projects.
