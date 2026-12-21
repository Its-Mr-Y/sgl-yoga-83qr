# Space Grade Linux • Yoga Slim 7x Gen 11 (83QR)

**Project handoff, not an installer.** Target: a Windows-free, native UEFI boot on the internal NVMe SSD, with the official SGL distribution, a graphical workstation and Space ROS. No dual boot, WSL or permanent host OS on that disk. This is an independent port, not an official Lenovo or Linux Foundation release.

## Start here if the SSD is empty

An empty laptop cannot clone a repository on its own. Use another computer to prepare an external ARM64 Linux system **known to boot this board**, or use a separate Linux build host. Keep the internal SSD untouched until an SGL USB image has been built and tested. Have a separate bootable recovery USB and power supply. No disk-writing operation is provided here.

A spare drive with a Linux filesystem is recommended for the Yocto build tree. Budget several hundred GB of free space for the extended stack; 32 GB RAM is available on the target. A supported x86-64 Linux build host is a good first choice; compilation on the X2 laptop itself is not verified. Don't build on FAT/exFAT or in a RAM-only live session. If Windows is already gone, don't reinstall it for this project. The missing board firmware needs a lawful source such as owner backups or an applicable vendor package.

Clone the private repo with GitHub CLI after signing in, or copy the offline Git bundle on a USB drive:

```sh
git clone /path/to/sgl-yoga-83qr.bundle sgl-yoga-83qr
cd sgl-yoga-83qr
```

## Milestone 1 — official SGL virtual ARM64 baseline

On a Linux host with [Yocto Scarthgap host requirements](https://docs.yoctoproject.org/5.0/ref-manual/system-requirements.html) satisfied, use an unprivileged, non-root account. The configuration check also works on macOS. A network connection is required for fetch and compilation.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install kas PyYAML
# Optional: export SGL_WORK_DIR=/absolute/path/on/a/large/linux/volume
scripts/sgl fetch
scripts/sgl check
# Linux only: choose ONE for the first build, beginning with base
scripts/sgl build base
# After verifying the base in an isolated QEMU environment:
# scripts/sgl build core     # Space ROS Jazzy core
# scripts/sgl build world    # larger Space ROS Jazzy package group
```

These use the [official meta-sgl build flow](https://github.com/Space-Grade-Linux/meta-sgl/blob/f5a226c6e6ce0bd323ac857c69ab7f0939a623a4/docs/building.md), Scarthgap and Space ROS 2026.04. `scripts/sgl` pins the SGL checkout and uses its local-checkout override. Other layer branches can still move; capture a full dependency lock before releasing. Select a different empty work directory rather than replacing an existing checkout. `work/build/tmp*/deploy/images/qemuarm64/` is for **QEMU only**. Upstream `kas/common.yml` permits empty root passwords for development: isolate these images and replace that policy before hardware deployment.

## Milestone 2 — native hardware, then the mission workstation

See [PORT.md](docs/PORT.md) for board evidence, remaining work, acceptance criteria and what to preserve. **Never flash the QEMU output to the Lenovo.** No native SGL build, hardware verification or flight qualification is claimed.

`reference/ubuntu-probe/` contains earlier Mac-based diagnostic work, isolated from SGL. Its stock Ubuntu filesystem, installer components and mainline test kernel are **not SGL**. It only reached GNOME in a generic ARM64 VM. Its NVMe blacklist intentionally prevents using it to install on the SSD. The source and checksum are included; not the 4.64 GB ISO, proprietary firmware, user data or build caches. Notes there about Windows are historical, not prerequisites.

## Checks performed

Fetched the pinned public SGL revision, verified the reference board DTS against Linux v7.4 and traversed the YAML includes for all three profiles. These are static checks, not `kas build`, BitBake, ROS or hardware tests. No disk was installed or modified on the target. Upstream files retain their own licenses.
