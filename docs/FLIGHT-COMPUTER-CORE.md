# Space Grade Linux — Flight Computer Core (Lenovo Yoga Slim 7x Gen 11 / 83QR)

This branch turns untapped Qualcomm Snapdragon X2 Elite (`X2E-80-100` Mahua) silicon blocks already present in Linux v7.4 `glymur.dtsi` into a fault-tolerant flight-computer telemetry, hardware-crypto, black-box crash-recording, and multi-overlay Super-DTB composition stack.

## What This Adds

1. **Untapped Silicon Telemetry & Hardware Crypto Overlay** ([yoga-83qr-flight-telemetry.dtso](../hardware/overlays/yoga-83qr-flight-telemetry.dtso)):
   - Enables `&crypto` (`qcom,glymur-qce` @ `0x1dfa000`) + `&cryptobam` (`qcom,bam-v1.7.4`) for hardware cryptographic offload alongside ARMv8.4 Crypto Extensions (`AES-XTS`, `SHA2-512`, `GHASH`) accelerating the v1.8 LUKS2 root filesystem.
   - Enables `&rng` (`qcom,glymur-trng` @ `0x10c3000`) for hardware entropy.
   - Enables `&stm` (`arm,coresight-stm` @ `0x10002000`) for zero-overhead CoreSight hardware-timestamped flight-software tracing.
   - Pairs with [kernel/flight-computer.txt](../kernel/flight-computer.txt) enabling `EDAC_QCOM` (Qualcomm 12-bank LLCC hardware ECC interrupt `GIC_SPI 266`), `ARM_PMUV3`, `CORESIGHT_*`, `PSTORE_RAM` + `REED_SOLOMON`, and `CRYPTO_DEV_QCE` / `ARM64_CRYPTO`.
2. **Reed-Solomon ECC Persistent Black-Box Flight Recorder** ([yoga-83qr-blackbox-ramoops.dtso](../hardware/overlays/yoga-83qr-blackbox-ramoops.dtso) + [sgl-iomem-carveout.py](../scripts/sgl-iomem-carveout.py)):
   - Opt-in 4 MiB `/reserved-memory/ramoops@94000000` buffer (`ecc-size = <16>`) preserving panic/oops logs, early console output, ftrace, and `/dev/pmsg0` heartbeats across warm reboots—directly solving blind black-screen boot crashes.
   - Includes `scripts/sgl-iomem-carveout.py` to mathematically verify ZERO overlap against both DTB `/reserved-memory` regions and a real physical `/proc/iomem` capture from the Yoga 83QR (plus `--suggest` to find the lowest safe aligned address if BIOS `TCCN37WW` occupies `0x94000000`).
3. **Conflict-Detecting Multi-Overlay "Super-DTB" Composer** ([sgl-dt-composer.py](../scripts/sgl-dt-composer.py)):
   - Compiles and composes any ordered stack of `.dtso` overlays via `cpp` + `dtc -@` + `fdtoverlay`.
   - Detects silent cross-overlay property/supply/status conflicts (`HIGH` / `MEDIUM` / `REDUNDANT`) **before** merging and refuses `HIGH` conflicts unless explicitly overridden.
   - Audits the composed Super-DTB for 12-core Mahua topology, zero cluster2 PMICs, untouched TLMM GPIO 65 EC reset reservation, zero dual-enabled shared GENI addresses, thermal critical trips $\le 115^\circ\text{C}$, zero silent regulator voltage mutations, and zero overlapping `/reserved-memory` physical intervals, emitting a SHA-256 flight build manifest.
4. **Autonomous Flight Computer Supervisor & Mission Control Cockpit** ([sgl-flight-cockpit](../host/flight-computer/sgl-flight-cockpit)):
   - Live ANSI TUI (`--mode tui`) showing all 12 Oryon cores across Cluster 0 & Cluster 1, TSENS + EC thermal field + predictive $dT/dt$, battery Watts/RPMH sleep counters, ARMv8-CE/QCE/TRNG status, LLCC EDAC CE/UE fault counters, CoreSight devices, and `/sys/fs/pstore` records.
   - Deterministic hysteresis + predictive thermal/power/SEU supervisor (`NOMINAL` → `THERMAL_GUARD` / `POWER_CONSERVE` → `SAFE_MODE`) with tamper-evident SHA-256 hash-chained JSONL flight logging and `/sys/fs/pstore` black-box archiving.
5. **Authentic SGL Yocto / Kas Integration**:
   - `meta-sgl-lenovo-glymur/recipes-core/sgl-flight-computer/sgl-flight-computer_1.0.bb` (services disabled by default; opt-in), `yoga-83qr-flight-computer.cfg`, and `kas/yoga-83qr-flight-computer.yml`.

## Verification Performed (Offline Only)

- **Static / Compiler / FDT / Unit Tests:**
  - Verified both overlays compile via `cpp-13` + `dtc 1.7.0`, compose together cleanly onto the v7.4 Mahua base DTB via `scripts/sgl-dt-composer.py` (`fdtoverlay`), pass `audit-v12.py`, preserve GPIO 65 and thermal critical limits, and have zero `/reserved-memory` interval overlaps.
  - Verified `tests/test_flight_computer.py` plus all 206 existing repository tests pass with zero regressions.
- **Not Yet Verified on Physical Hardware:**
  - **Not booted on the physical Lenovo Yoga Slim 7x Gen 11 (83QR).**
  - Before booting `yoga-83qr-blackbox-ramoops.dtso`, capture `/proc/iomem` on the Yoga and validate the base address with `scripts/sgl-iomem-carveout.py`.
  - Confirm `qcom-qce` and `qcom_edac` probe cleanly under TZ/hyp access policies on BIOS `TCCN37WW` (Qualcomm TrustZone occasionally restricts direct `qce` BAM or LLCC EDAC register access on consumer laptops; if restricted, ARMv8.4 CE crypto and CoreSight/pstore still operate independently).
  - No mission or flight qualification is claimed without full physical hardware qualification per `AGENTS.md`.
