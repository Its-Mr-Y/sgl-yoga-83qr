# Upstream Linux Master (7.5) Mahua DT Sync and EC Backport

This document describes the `feat/dt-mahua-upstream-sync` branch changes for the Lenovo Yoga Slim 7x Gen 11 (83QR, X2E-80-100 Mahua), bringing post-v7.4 upstream Linux `master` device tree fixes and the `lenovo-yoga-slim7x-gen11-ec` mic-mute LED update onto the pinned Linux v7.4 baseline in `sgl-yoga-83qr`.

**Not yet booted on physical Lenovo Yoga Slim 7x Gen 11 (83QR) hardware.** All checks in this branch were performed in the build sandbox (static analysis, `cpp-13`/`dtc`/`fdtoverlay` compilation against pinned Linux v7.4 headers, `audit-v12.py`, mock-sysfs `sgl-ec-ctl` runs, and `unittest`).

## Pinned v7.4 Reference Contract

[hardware/glymur-lenovo-yoga-slim7x.dts](../hardware/glymur-lenovo-yoga-slim7x.dts) remains **byte-identical** to Linux v7.4 (`SHA-256: daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c`), as enforced by [scripts/check.py](../scripts/check.py), [scripts/build-v1](../scripts/build-v1), [scripts/mahua.py](../scripts/mahua.py), and [scripts/build-mahua-upstream-dt.py](../scripts/build-mahua-upstream-dt.py).

Upstream `master` refactored shared Glymur/Mahua regulators and PMIC includes into `glymur-cob.dtsi` and renamed RPMH regulator labels (for example `vreg_l15b_e0` -> `vreg_l15b0`). Because `sgl-yoga-83qr` builds against Linux v7.4, the synced DT artifacts map those upstream fixes back onto v7.4 PMIC includes and `_e0`/`_e1` regulator phandle names.

## Artifacts Added

| File | Role |
| --- | --- |
| [hardware/mahua-lenovo-yoga-slim7x-gen11.dts](../hardware/mahua-lenovo-yoga-slim7x-gen11.dts) | Standalone v7.4-compilable 12-core (`qcom,mahua`, 2x6 clusters) Yoga Slim 7x Gen 11 DTS with post-v7.4 upstream fixes and EC node |
| [hardware/overlays/yoga-83qr-upstream-sync.dtso](../hardware/overlays/yoga-83qr-upstream-sync.dtso) | Modular `/plugin/;` FDT overlay applying the post-v7.4 fixes and EC node onto the v7.4-derived `scripts/mahua.py` DTB |
| [scripts/build-mahua-upstream-dt.py](../scripts/build-mahua-upstream-dt.py) | Compiles and audits both the standalone DTS and `--base-v74` + overlay (`cpp-13`, `dtc -@`, `fdtoverlay`, `fdtget`, `audit-v12.py`) |
| [kernel/patches/0003-platform-arm64-lenovo-yoga-slim7x-gen11-ec.patch](../kernel/patches/0003-platform-arm64-lenovo-yoga-slim7x-gen11-ec.patch) | Backports `platform::micmute` LED (`audio-micmute` trigger) and `select SND_CTL_LED if SND` in `drivers/platform/arm64/` onto Linux v7.4 |
| [kernel/upstream-sync.txt](../kernel/upstream-sync.txt) | Bare Kconfig symbol list for EC hwmon, LEDs, and trigger support (`ARM64_PLATFORM_DEVICES`, `EC_LENOVO_YOGA_SLIM7X_GEN11`, `HWMON`, `NEW_LEDS`, `LEDS_CLASS`, `LEDS_TRIGGERS`) |
| [meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-ec.cfg](../meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-ec.cfg) | Built-in (`=y`) Linux Kconfig fragment for the 83QR EC driver and dependencies |
| [kas/yoga-83qr-upstream-dt.yml](../kas/yoga-83qr-upstream-dt.yml) | SGL `kas` profile referencing `kas/yoga-83qr.yml` and the external upstream-synced Mahua DT/EC build artifacts |
| [host/ec/sgl-ec-ctl](../host/ec/sgl-ec-ctl) | POSIX `/bin/sh` helper for `yoga_slim7x_ec` hwmon, `platform::kbd_backlight`, `fn_lock`, and `platform::micmute` |
| [host/ec/90-sgl-ec.rules](../host/ec/90-sgl-ec.rules) | Udev rules granting group `yoga` write access to `platform::kbd_backlight/brightness` and `fn_lock` |
| [host/ec/README.md](../host/ec/README.md) | Usage and sysfs reference for `sgl-ec-ctl` and `90-sgl-ec.rules` |
| [tests/test_mahua_upstream.py](../tests/test_mahua_upstream.py) | Unit and DT compilation/audit test suite |

## Post-v7.4 Upstream DT Changes Synced

1. **Embedded Controller (`&i2c9` / `&tlmm`)**:
   - Adds `embedded-controller@70` (`compatible = "lenovo,yoga-slim7x-gen11-ec"`, `reg = <0x70>`, `interrupts-extended = <&tlmm 66 IRQ_TYPE_EDGE_FALLING>`).
   - Enables `bias-pull-up` on TLMM GPIO 66 (`ec_int_n_default` in the standalone DTS; dedicated `ec_int_n_pull_up` pinctrl state in the `.dtso` because FDT overlays cannot delete `bias-disable` from the base DTB's node).
   - Preserves `gpio-reserved-ranges = <4 4>, <10 2>, <44 4>, <65 1>` (`<65 1>` guards EC reset).
2. **Mahua GPU & GMU Compatibles**:
   - Sets `&gmu` `compatible = "qcom,adreno-gmu-x285.0", "qcom,adreno-gmu";` and `&gpu` `compatible = "qcom,adreno-44060000", "qcom,adreno";`.
3. **USB, Type-C Repeater & TCSR Supplies**:
   - Enables `&smb2370_l_e2` (`status = "okay"`).
   - Adds `snps,resume-hs-terminations;` to `&usb_0`, `&usb_1`, `&usb_2`, `&usb_hs`, and `&usb_mp`.
   - Updates `&usb_0_qmpphy`, `&usb_1_qmpphy`, `&usb_2_qmpphy`, and `&tcsr` power-supply bindings to match upstream CoB fixes using v7.4 phandles.
4. **Audio & eDP Display**:
   - Adds `vdd-micb-supply = <&vreg_l1b_e0>;` on `&lpass_vamacro` (while preserving `qcom,dmic-sample-rate = <4800000>;`, `/delete-property/ #sound-dai-cells;` on `&mdss_dp3`, and `"samsung,atna40hq08", "samsung,atna33xc20"` from v7.4).
5. **Regulator Updates (Mapped from `glymur-cob.dtsi` to v7.4 Labels)**:
   - Adds `regulator-always-on;` to `vreg_l15b_e0` (1.8 V) and `vreg_l18b_e0` (1.2 V).
   - Adds `regulator-boot-on;` to `vreg_l4c_e1` (0.912 V).
   - Updates `vreg_l2c_e1` (1.216 V), `vreg_l3c_e1` (0.952 V), `vreg_l2f_e0` (0.944 V), and `vreg_l1f_e1` (0.904 V), and adds `vreg_s9f_e0` (1.904 V, PMCX0104 input) in the standalone DTS.
   - Note: FDT overlays cannot delete properties or nodes from the base DTB, so `yoga-83qr-upstream-sync.dtso` retains the base v7.4 `tcsr` extra supply properties, `smb2370_l_e2_eusb2_repeater` `status`, and `vreg_l9b_e0`, and leaves `vreg_s9f_e0` to the standalone DTS.
6. **12-Core Mahua Topology & Thermal Safety**:
   - Keeps `qcom,mahua`, 2x6 CPU clusters (`cpu@0`..`cpu@500`, `cpu@10000`..`cpu@10500`), and the 6 cluster-2 PMIC `/delete-node/` omissions.
   - Leaves all thermal critical trip temperatures untouched (`<= 115000` mC).
   - Commits no proprietary firmware binaries (`.mbn`, `.elf`, `.fw`, `.bin`, `.tlv`), `.dtb`, `.dtbo`, or keys.

## EC Driver Backport & Kernel Symbols

The base `drivers/platform/arm64/lenovo-yoga-slim7x-gen11-ec.c` driver, its `Kconfig` entry, and its `Makefile` rule already exist in Linux v7.4. [0003-platform-arm64-lenovo-yoga-slim7x-gen11-ec.patch](../kernel/patches/0003-platform-arm64-lenovo-yoga-slim7x-gen11-ec.patch) backports the post-v7.4 addition of the `platform::micmute` LED (`SLIM7X11_EC_KBLT_MIC_MUTE` bit 6 in `SLIM7X11_EC_KBLT`, `default_trigger = "audio-micmute"`) and `select SND_CTL_LED if SND` in `Kconfig`.

In [kernel/upstream-sync.txt](../kernel/upstream-sync.txt), `LEDS_TRIGGER_AUDIO` is noted as legacy and absent from Linux v7.4 `Kconfig`; the `audio-micmute` LED trigger is provided by `SND_CTL_LED` (selected by `EC_LENOVO_YOGA_SLIM7X_GEN11` when `SND=y`) together with `LEDS_TRIGGERS`.

## Verification Scope

### Verified in Sandbox (Static, DTC/fdtoverlay, and Unit Tests)

- **Pinned reference DTS**: SHA-256 of `hardware/glymur-lenovo-yoga-slim7x.dts` verified unchanged (`daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c`).
- **Standalone DTS compilation & audit**: `scripts/build-mahua-upstream-dt.py` compiles `hardware/mahua-lenovo-yoga-slim7x-gen11.dts` with `cpp-13` + `dtc -@` against pinned Linux v7.4 headers and passes `fdtget` + `scripts/audit-v12.py` (12 CPUs, GPIO 65 reserved, 34 shared-address pairs with no dual-enabled siblings, EC `@70` on `i2c9`, `smb2370_l_e2` okay, Mahua GPU/GMU compatibles, thermal critical trips `<= 115000` mC).
- **v7.4 base + overlay compilation & audit**: `scripts/build-mahua-upstream-dt.py --base-v74` compiles `hardware/overlays/yoga-83qr-upstream-sync.dtso`, applies it to the `scripts/mahua.py` v7.4 base DTB with `fdtoverlay`, and passes `fdtget` + `scripts/audit-v12.py` (including `ec_int_n_pull_up` on `embedded-controller@70`).
- **Patch & config static checks**: `tests/test_mahua_upstream.py` validates unified-diff headers and hunk line counts for `0003-platform-arm64-lenovo-yoga-slim7x-gen11-ec.patch` and bare uppercase Kconfig symbol formatting in `kernel/upstream-sync.txt`.
- **Host EC helper**: `sh -n` and `bash -n` syntax checks pass on `host/ec/sgl-ec-ctl`, and mock-sysfs tests exercise `status`, `temps`, `fan`, `kbd`, `fn-lock`, `micmute`, and invalid-argument error paths.
- **Branch verifier**: `tools/verify_branch.py` checks forbidden file types, line endings/syntax, DT compilation/overlay/safety, and runs the `unittest` suite.

### Not Verified (Requires Kernel Build or Physical Yoga 83QR Hardware)

- **Kernel patch application & `olddefconfig`**: `0003-platform-arm64-lenovo-yoga-slim7x-gen11-ec.patch` has not yet been applied to a full unpacked Linux v7.4 source tree (`patch -p1 --fuzz=0`) or compiled into an `arm64` `Image` with `kernel/upstream-sync.txt` symbols.
- **Physical Yoga Slim 7x Gen 11 (83QR) boot**: Neither the standalone DTB nor the overlaid v7.4 DTB has been booted on physical 83QR hardware.
- **Live EC hardware & udev**: I2C communication with EC `@0x70` over `&i2c9`, GPIO 66 edge-falling interrupts, thermistor readings, fan RPM, keyboard backlight levels, Fn-lock hardware toggling, `platform::micmute` `audio-micmute` trigger behavior, and live `udevadm` group `yoga` permission rules are unverified on hardware.
- **Runtime subsystem behavior**: Runtime GPU/GMU probing with the Mahua compatibles, `lpass_vamacro` DMIC capture, USB HS resume terminations, and regulator `always-on`/`boot-on` power sequencing have not been tested on device.
