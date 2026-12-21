# Hardware handoff and acceptance gates

## Confirmed by owner

- Lenovo 83QR, Yoga Slim 7 14Q8Y11 / Yoga Slim 7x Gen 11, 32 GB RAM.
- Snapdragon X2 Elite X2E-80-100, Qualcomm Oryon, ARM64, 12-core Mahua. The 18-core Glymur variant shares the 83QR model number.
- Windows reports BIOS `TCCN37WW` dated 2026-05-20. The earlier handoff had an extra W. No firmware change is required by the builder.
- Goal: option C, bare-metal Space Grade Linux only. The Yoga currently runs Windows and hosts the WSL 2 build. Preserve it, the recovery path and all partitions. The target state does not grant permission to erase a drive.

## Hardware reference

`hardware/glymur-lenovo-yoga-slim7x.dts` is the unmodified [Linux v7.4 board source](https://github.com/torvalds/linux/blob/v7.4/arch/arm64/boot/dts/qcom/glymur-lenovo-yoga-slim7x.dts), BSD-3-Clause. It describes the 18-core variant. For the X2E-80-100 apply the [v1.2 adaptation](V1.2.md) and compile against the matching kernel tree. Expect `lenovo,yoga-slim7x-gen11` and `qcom,mahua`. Never use an X1 Elite or a reference-board DTB.

The DT asks for the following under `qcom/glymur/LENOVO/83QR/`:

- `qcadsp8480.mbn`, `adsp_dtbs.elf`
- `qccdsp8480.mbn`, `cdsp_dtbs.elf`

Windows on this 83QR contains all four names in the Qualcomm Driver Store packages. The INF files refer to them and each file was readable for SHA-256 hashing. Linux compatibility and redistribution rights are unverified. The v1 build omits the firmware and disables remote processors. Keep any device firmware private and outside Git; verify license, source, hardware applicability and checksums before use. Missing firmware may affect audio, DSP and power/peripheral services. The PowerShell helper is optional historical source only, not tested on Windows. Never substitute another model's binaries. Do not upload keys, serials or unsanitized hardware logs.

## Current hardware status

The [v1.2 rescue trial](HARDWARE-TRIAL.md) reached an interactive console on this machine. The [v1.3 installer](INSTALLER.md) now includes an Xfce desktop, PCIe5 and NVMe, with a successful isolated installation and graphical login check. The v1.3.1 menu showed the onboard NVMe and its four partitions read-only on the physical Yoga. Check keyboard response, cancellation and a RAM-only desktop session before considering an installation. Preserve Windows and the current builder until independent recovery, backups and a separate decision on erasure. The installed desktop and internal UEFI boot are still untested on hardware.

## Original roadmap and longer-term goals

1. Boot and test upstream SGL base in isolated QEMU; record build host, effective kas configuration and exact dependency revisions. Test Space ROS core separately. Base SGL is `core-image-minimal`, not a desktop.
2. Build and verify the new `meta-sgl-lenovo-glymur` layer and kas machine configuration with `DISTRO = sgl`. See [the v1 test plan](V1.md). No such upstream target was present in the pinned tree. Select a supported kernel source with the necessary Glymur enablement; v7.4 is the reference, not a production update policy. The initial stub uses an external DTB and initramfs. Storage drivers, PCIe and NVMe belong in later stages after the RAM trial. Include required firmware per license. Keep Linux modules and kernel identical in version and configuration.
3. Produce a non-installing removable UEFI image first. Verify DT handoff, console, display, keyboard, power, thermals, USB and shutdown. Then test NVMe enumeration without writing to it; do not inherit the diagnostic ISO's `module_blacklist=nvme` for the final system. Test recovery from USB repeatedly.
4. Only after the above, design a whole-disk SGL installer with explicit drive identification and confirmation, EFI system partition, tested boot rollback and rescue path. No Windows partition. Require unique credentials, no empty-root login, verified updates, and review Secure Boot and data encryption recovery before deployment.
5. Integrate Wayland desktop and developer/scientific tools, validate graphics, Wi-Fi, Bluetooth, audio, charging, battery and resume. Add Space ROS, telemetry and simulation packages in a separate workstation image. Confirm requirements for cFS/F Prime before adding optional frameworks. Test offline boot and sustained workloads. No mission use or reliability claims without separate qualification.
