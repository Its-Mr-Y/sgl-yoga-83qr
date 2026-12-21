# RAM-only Xfce hardware trial

**Development source, no test image validated yet.** See the [v1.3.1 storage trial](HARDWARE-TRIAL.md) for the evidence from physical hardware. The purpose of this branch is to try the SGL account setup, graphical login, input devices and shutdown on the internal panel before considering any replacement of Windows. It does not install SGL.

## Scope and isolation

The builder accepts only the pinned v1.3.1 raw IMG. It reuses the original EFI loader and kernel and disables PCIe5 and its PHY in the board description. The other three PCIe hosts are already disabled. PCI and NVMe support remains compiled into the kernel. The live entry point checks the board and all four host and PHY states, refuses enumerated PCI buses, disks or NVMe controllers, and checks again before starting systemd. No firmware settings are changed.

The builder drops the original installation program, target selection flag and installation payload. It reads the pinned desktop ext4 image in memory. The live copy uses a writable tmpfs root, omits the /dev/root entry from fstab and expands hard-linked names into separate copies. This is a different boot path from a real installation. Unexpected filesystem features stop packaging. The live account is created in volatile memory. Its password and all changes disappear at shutdown. Use a new throwaway password. There is no predefined password.

## Offline build and review

Use a normal checkout with Python 3.11 or newer, a regular file from the v1.3.1 archive and a new output directory. The original IMG can be recovered on the [archive branch](https://github.com/Its-Mr-Y/sgl-yoga-83qr/tree/images/sgl-83qr-v1.3.1-xfce) with `python3 scripts/restore-installer.py --ssd-only --img`. The SHA-256 must be `675147098a0c143b6245ced9e7587a6e3db511cdcc91c4ed78c698ae6cde7e83`.

```sh
python3 -B -m unittest discover -s tests
sh -n scripts/live-init
python3 -B scripts/build-live.py SGL-83QR-v1.3.1-Xfce-installer.img live-out --revision "$(git rev-parse HEAD)"
python3 -B scripts/make-v12-iso.py --live --verify live-out/SGL-83QR-v1.4-Xfce-live.img live-out/SGL-83QR-v1.4-Xfce-live.iso
```

Before any physical test, review the archive and board changes, verify optical and FAT media views, compare all executable and filesystem hashes against the expected live inputs, and archive the verified image and report. Build-time tests do not establish hardware compatibility.

## Observations to collect

The first marker is `LIVE-PID1`, followed by `LIVE-RAM-PASS`. Enter starts temporary account setup. P followed by Enter powers off. The temporary user is `yoga`. A usable session should show the Xfce panel, accept keyboard input in a terminal, support pointer movement and click, and offer a clean shutdown. If startup stops, record the last visible marker without including any passwords. Never type into a black screen.

A live pass still leaves internal UEFI boot, long-term power management, networking and recovery untested. The v1.3.1 installer can erase the entire drive. It is a separate image and requires an independent decision about backups and erasure.
