# Installer development on the 12-core 83QR

The [v1.2 trial](V1.2.md) and its published IMG/ISO are RAM diagnostics. The code here is the next experiment. It builds a rescue environment and an SGL ext4 payload, then attempts an installation rehearsal in a virtual machine. It has no code path that partitions a real disk. Physical NVMe, keyboard, display handoff, shutdown and independent recovery are still unverified.

## Run the preview

Use the original non-root ARM64 Ubuntu WSL account, v1/v1.2 build cache, kas 5.5 virtual environment and an ext4 Linux home. The cache supplies the Linux 7.4 source, successful virtual kernel configuration, Linux tools, pinned layers and v1.2 kernel and loader. Keep both published v1.2 images in the repository's private `work/` directory, either uncompressed or with their `.xz` suffixes. Rebuilt media can differ in FAT timestamps and disk IDs. If an uncompressed file is absent or different, the test looks for its XZ archive. It checks the exact decompressed size and [published SHA-256](results/v12-build.json) in a temporary directory before starting QEMU. Both originals remain untouched.

Run `bash scripts/next-wsl` from this checkout. The launcher snapshots selected source files into a new Linux directory, takes the existing build lock, runs the tests and uses the original BitBake cache. Linux build tools may download missing sources. No supervisor rights or new WSL settings are requested. Each guest has no network or host device passthrough. The script never changes the running Windows boot configuration.

| Command | Checks requested |
| --- | --- |
| `bash scripts/next-wsl media` | Published ISO in optical and USB modes plus the raw IMG in USB mode |
| `bash scripts/next-wsl rescue` | Separate SGL rescue initramfs, diskless PID 1 test and virtual firmware tests on repacked rescue media |
| `bash scripts/next-wsl system` | SGL ext4, direct kernel boot, systemd and an EFI boot of a temporary partitioned VM disk |
| `bash scripts/next-wsl` | All three groups, combined media and a diskless systemd test if the prerequisites pass |
| `bash scripts/next-wsl review preview-xxxxxxxx` | Recheck the v1.2 media and run the diskless test on a previous combined ISO. Use its specific preview directory name. No BitBake or repack of the ISO. |

The main log is `work/next-build.log`. A private `work/preview-*/preview-results.json` reports completed and failed checks. Guest logs, system and VM kernel images stay under `~/sgl-83qr-build/out/preview-*/`. Only media that passed their own checks are copied to the matching Windows preview directory. A partial result can contain a rescue image even when the system test failed. Review the result before promoting any file. Do not publish personal logs.

## What each test establishes

1. The media test uses cached virtual firmware and stops at the EFI stub's exit message. It cannot establish that exit succeeded or that the Yoga peripherals work.
2. The [rescue profile](../kas/yoga-83qr-rescue.yml) replaces v1's PID 1 in a separately built SGL initramfs. It requests shutdown after 180 seconds, rejects unexpected block devices before probing them, and emits fixed progress messages through the kernel log. On hardware it checks the Mahua-compatible tree, 12 CPU nodes and SMBIOS model if available. Those tree checks validate what was supplied to Linux. They cannot independently identify the chip.
3. The [system profile](../kas/yoga-83qr-system.yml) builds a read-only ext4 base from SGL and OE-Core's core-image-minimal. It requires systemd and a locked root account. Boot firmware and kernel stay external. The first virtual boot requires the SGL identity, a read-only ext4 root mounted from the expected virtual device, and a real init executable. The second requires systemd to reach the multi-user target. Neither test is evidence of a desktop or successful user login.
4. The VM-only kernel has virtio-mmio and virtio-blk. The hardware kernel retains its storage exclusions. The [rehearsal](../scripts/rehearse.py) models an empty NVMe inventory, builds primary and backup GPTs in a fresh temporary regular file, adds a FAT32 ESP and the ext4 payload, and checks the copied bytes. EDK2 must find the virtual kernel without a direct kernel argument. The serial output must show EFI startup, vda1 and vda2, ext4 on vda2, and systemd reaching multi-user. The VM sees the disk read-only. The disposable disk and virtual root command line must never be used on the Yoga.
5. The combined preview stages a verified system image of up to 512 MiB as a regular file in the rescue initramfs. The VM must report both `PAYLOAD-PASS` and `RESCUE-USERSPACE-PASS`. This verifies a diskless path for carrying the root filesystem. The preflight does not mount the payload or install it. SHA-256 checks byte integrity only. Signing and trusted delivery remain separate engineering work.
6. The separate RAM test runs with 3 GiB of guest memory and no attached drives. It uses the same ext4 bytes and a private copy of the initramfs with [a VM-only entry point](../scripts/ram-init). PID 1 checks the QEMU board and requires a single RAM disk with Linux device number 1:0. It verifies the payload, copies it into RAM, sets the RAM disk read-only, checks the readback hash, verifies the `ro,noload` ext4 mount and SGL identity, then switches root to the real system. The host requires these milestones in order before systemd reaches multi-user. The test entry point is excluded from the Yoga IMG and ISO. Review mode extracts the initramfs from an existing combined ISO and requires the original hashes, firmware tests and virtual installation rehearsal to match its saved report.

The preview rescue console offers `k` keyboard, `h` hardware, `b` block inventory, `m` mount list, `v` payload verification and `p` poweroff. The original v1.2 trial still uses `k`, `d` and `p`.

## Offline planning

[scripts/plan-install.py](../scripts/plan-install.py) consumes an explicit, private, regular JSON inventory file. It has no write mode. A synthetic blank disk can yield a hypothetical 1 MiB-aligned GPT layout with a 1 GiB EFI system partition, ext4 root and optional home. The 1 GiB size is a design choice for testing. A drive containing Windows, partitions, signatures or active users is ineligible. A saved inventory cannot establish real identity or emptiness. The trial kernel intentionally exposes no internal NVMe inventory.

## Results on December 21, 2026

The [first integrated run](results/installer-preview.json) took 13 minutes on the 83QR's ARM64 WSL 2 builder using the existing BitBake cache. The host distribution warning for Ubuntu 26.04 remains. The original run passed 40 unit tests and skipped three that need Windows-side media. The [follow-up review](results/installer-review.json) finished in 88 seconds with exit code 0. Of 48 unit tests, Windows ran 43 and WSL ran 45. Each test passed on at least one host.

| Check | Observed outcome |
| --- | --- |
| Rescue | All 2,067 build tasks succeeded. The diskless VM reached rescue userspace. |
| SGL system | All 2,840 build tasks succeeded, including 2,016 reused tasks. The 132 MiB ext4 filesystem passed a read-only filesystem check, the custom root check and a separate systemd multi-user boot. |
| Installation rehearsal | Virtual UEFI discovered an ARM64 kernel in the simulated EFI partition. The VM saw both GPT partitions, mounted ext4 from partition two and reached multi-user. |
| Combined preview | A diskless guest verified the embedded payload. Both preview variants reached all six EFI milestones as optical ISO, USB ISO and USB IMG. Windows verified each pair and checked the embedded ext4 against the VM-tested SHA-256. |
| Original v1.2 comparison | The initial run exited 1 because the local IMG had been rebuilt and differed in disk metadata. The exact published IMG was recovered from its XZ archive. Both originals passed Windows verification and all three virtual EFI paths in the follow-up review. |
| Diskless RAM boot | The follow-up extracted the combined ISO's initramfs and checked its hash. A QEMU-only entry point verified the embedded ext4, checked the RAM disk readback and read-only mount, then handed control to systemd. The guest reached multi-user with no attached drives. |

The 105 MiB combined ISO uses the same Yoga kernel, EFI loader and device tree as v1.2. Its payload is a minimal SGL base with a locked root account. The [physical trial](HARDWARE-TRIAL.md) confirmed rescue PID 1, console input and manual shutdown. Extended stability, recovery and internal storage support remain open. See the [hardware acceptance criteria](PORT.md).

## What to record in a supervised hardware trial

The first goal is to reach the rescue menu on the 12-core Yoga. Leave internal storage and Windows recovery intact. A phone recording of the screen can preserve the final line if the system resets. Record the elapsed time from selecting the USB entry to any restart. Do not share device serials or recovery keys.

| Last visible message | What it establishes |
| --- | --- |
| `SGL12-A`, `B`, `C` or EFI stub output | Firmware reached the loader or EFI kernel stub. |
| `SGL-83QR: RESCUE-PID1` | Linux executed the rescue environment. |
| `SGL-83QR: PAYLOAD-PASS` | The rescue environment checked the embedded filesystem. |
| `SGL-83QR: RESCUE-PREFLIGHT` | The supplied 12-core board description passed the preflight checks. |
| `SGL-83QR: KEYBOARD-PASS` | The console received the letter `k` followed by Enter. |

If the menu appears, record whether `p` followed by Enter powers the machine off. The automatic shutdown request is 180 seconds after rescue PID 1 starts. A restart inside one minute needs investigation. No installation option is enabled.

## Recover the exact preview files

The [image archive](https://github.com/Its-Mr-Y/sgl-yoga-83qr/tree/images/sgl-83qr-v1.2-preview/artifacts) lives on the separate `images/sgl-83qr-v1.2-preview` branch. The combined archives each have three numbered parts. Keep the filenames intact. From a checkout of that branch, run `python3 scripts/restore-preview.py` to recover the combined ISO in the current directory. Use `python3 scripts/restore-preview.py rescue img` for the smaller rescue IMG. The script checks the joined archive, expanded image and copy on disk. It refuses to overwrite an existing file. All four formats were restored locally and compared byte for byte with the original builds.
