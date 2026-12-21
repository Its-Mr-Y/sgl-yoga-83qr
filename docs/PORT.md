# Hardware handoff and acceptance gates

## Confirmed by owner

- Lenovo 83QR, Yoga Slim 7 14Q8Y11 / Yoga Slim 7x Gen 11, 32 GB RAM.
- Snapdragon X2 Elite X2E-80-100, Qualcomm Oryon, ARM64 / Glymur. Not the older X1E80/83ED.
- BIOS reported as `TCCN37WWW`, 2026-05-20. Recheck exact spelling on the firmware screen before using any vendor package. No BIOS update is implied.
- Goal: option C, bare-metal Space Grade Linux only. Treat SSD as blank but positively identify model, capacity and removable drives before any future destructive procedure. Do not infer an erase authorization from these notes.

## Hardware reference

`hardware/glymur-lenovo-yoga-slim7x.dts` is the unmodified [Linux v7.4 board source](https://github.com/torvalds/linux/blob/v7.4/arch/arm64/boot/dts/qcom/glymur-lenovo-yoga-slim7x.dts), BSD-3-Clause. Build the DTB from a matching kernel tree with its includes, not the single file. Compatible strings: `lenovo,yoga-slim7x-gen11`, `qcom,glymur`. Never use an X1 Elite or reference-board DTB.

The DT asks for the following under `qcom/glymur/LENOVO/83QR/`:

- `qcadsp8480.mbn`, `adsp_dtbs.elf`
- `qccdsp8480.mbn`, `cdsp_dtbs.elf`

These four files were not in the public packages checked for the VM probe. Keep any device firmware private and outside Git; verify license, source, hardware applicability and checksums before use. Missing firmware may affect audio, DSP and power/peripheral services. The PowerShell helper is optional historical source only, not tested on Windows. Never substitute another model's binaries. Do not upload keys, serials or unsanitized hardware logs.

## Work remaining, in order

1. Boot and test upstream SGL base in isolated QEMU; record build host, effective kas configuration and exact dependency revisions. Test Space ROS core separately. Base SGL is `core-image-minimal`, not a desktop.
2. Create a separate `meta-sgl-lenovo-glymur` layer and kas machine config, keeping `DISTRO = sgl`. No such upstream target was present in the pinned tree. Select a supported kernel source with the necessary Glymur enablement; v7.4 is the reference, not a production update policy. Enable EFI stub, aarch64 UEFI loader, matching DTB, initramfs, ext4, USB storage, HID, clocks, regulators, interconnects, PCIe and NVMe. Include required firmware per license. Keep Linux modules and kernel identical in version and configuration.
3. Produce a non-installing removable UEFI image first. Verify DT handoff, console, display, keyboard, power, thermals, USB and shutdown. Then test NVMe enumeration without writing to it; do not inherit the diagnostic ISO's `module_blacklist=nvme` for the final system. Test recovery from USB repeatedly.
4. Only after the above, design a whole-disk SGL installer with explicit drive identification and confirmation, EFI system partition, tested boot rollback and rescue path. No Windows partition. Require unique credentials, no empty-root login, verified updates, and review Secure Boot and data encryption recovery before deployment.
5. Integrate Wayland desktop and developer/scientific tools, validate graphics, Wi-Fi, Bluetooth, audio, charging, battery and resume. Add Space ROS, telemetry and simulation packages in a separate workstation image. Confirm requirements for cFS/F Prime before adding optional frameworks. Test offline boot and sustained workloads. No mission use or reliability claims without separate qualification.
