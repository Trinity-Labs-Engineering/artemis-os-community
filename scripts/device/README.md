# Device diagnostics and hotfixes

| Script | Use |
| --- | --- |
| `inspect-pcm3060-runtime.sh` | Run on the device to print kernel, device-tree and ALSA diagnostics for the PCM3060 audio path. |
| `profile-boot.py --output FILE` | Capture boot measurements to JSON. Add `--compare BASELINE` to compare an earlier capture. |
| `apply-boot-performance.py` | Preview boot service changes. Use `--apply` to install with a backup, or `--apply --restore BACKUP` to restore it. `--root DIR` selects a mounted root. |
| `apply-audio-boot-hotfix.sh` | Run as root on an older device image to repair the JACK and Guitarix systemd overrides and restart those services. |
| `apply-display-rotation-hotfix.sh` | Repair the Wayland rotation and splash startup using this checkout's image assets. Run as root on a live device. Set `ARTEMIS_TARGET_ROOT` for a mounted image or `ARTEMIS_RESTART_KIOSK=0` to skip the live restart. |
