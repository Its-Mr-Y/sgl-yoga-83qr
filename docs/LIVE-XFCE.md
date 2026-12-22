# RAM-only Xfce hardware trial

**The owner confirmed an Xfce desktop and terminal on the Yoga.** See [the physical trial](HARDWARE-TRIAL.md) and [v1.5 dual boot](DUAL-BOOT.md).

**v1.4 was built on December 21, 2026 for a physical trial.** See the [v1.3.1 storage trial](HARDWARE-TRIAL.md) for the earlier hardware evidence. This separate live image tests the SGL account setup, graphical login, input devices and shutdown on the internal panel. It does not install SGL.

## Media and validation

The [build record](results/v14-build.json) identifies source revision `d3c380647a53d5b8155cea29d8bba320c9ecae92`. The ISO is 230,686,720 bytes (220 MiB). Its SHA-256 is `1df1a5bfb60e7954b90101656810551812e17574d890dead132c7c842758b4ac`. For recovery, download all 16 numbered pieces together with the scripts and report from the [v1.4 archive branch](https://github.com/Its-Mr-Y/sgl-yoga-83qr/tree/images/sgl-83qr-v1.4-xfce-live). Run `python3 scripts/restore-installer.py --live` from that checkout. The command recreates the live ISO and checksum without running an installation. Add `--img` for the raw image.

On the Linux x86-64 build host, 105 tests passed and six were skipped for missing older images or packaging utilities. Shell syntax, simulated storage refusal, board checks and temporary root selection passed. The media audit compared the FAT32 and ISO9660 views, GPT and El Torito boot records, EFI loader and kernel. The readback compared all 4,919 live desktop entries with the original after accounting for the three planned changes below. It also verified 22 runtime checksums and the ARM64 startup programs. Restoring the ISO and checksum from the archived pieces produced identical files.

This revision has not been run in QEMU or on the Yoga. The earlier virtual login test used a different boot path. Do not treat this build as evidence that the internal disk can boot an installed system.

## Scope and isolation

The builder accepts only the pinned v1.3.1 raw IMG. It reuses the original EFI loader and kernel and disables PCIe5 and its PHY in the board description. The other three PCIe hosts are already disabled. PCI and NVMe support remains compiled into the kernel. The live entry point checks the board and all four host and PHY states, refuses enumerated PCI buses, disks or NVMe controllers, and checks again before starting systemd. No firmware settings are changed.

The builder drops the original installation program, target selection flag and installation payload. It reads the pinned desktop ext4 image in memory. The live copy uses a writable tmpfs root and expands hard-linked names into separate copies. It removes the /dev/root entry from fstab, omits the competing tty1 getty link and points the text console Ctrl+Alt+Delete action at poweroff.target. The tty2 login remains available. Unexpected filesystem features stop packaging. The live account is created in volatile memory. Its password and all changes disappear at shutdown. Use a new throwaway password. There is no predefined password.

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

For this trial, write the live ISO to a spare USB drive in raw/DD mode, which overwrites that USB. Use the one-time UEFI boot menu. If any disk-erase prompt appears, stop. That is a different image.

The first marker is `LIVE-PID1`, followed by `LIVE-RAM-PASS`. Enter starts temporary account setup. P followed by Enter powers off. Set a temporary password twice and log in as `yoga`. A usable session should show the Xfce panel, accept keyboard input in a terminal, support pointer movement and click, and offer a clean shutdown. If the desktop shutdown option is unavailable and the keyboard responds, try Ctrl+Alt+F2 to reach the text console, then Ctrl+Alt+Delete once. The poweroff mapping applies after systemd starts in this live image. If startup stops, record the last visible marker without including any passwords. Never type into a black screen.

A live pass still leaves internal UEFI boot, long-term power management, networking and recovery untested. The v1.3.1 installer can erase the entire drive. It is a separate image and requires an independent decision about backups and erasure.
