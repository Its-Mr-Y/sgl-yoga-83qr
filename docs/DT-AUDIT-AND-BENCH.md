# Device Tree Safety Auditor, CI Workflow & Hardware Telemetry Suite

Zero-external-dependency Device Tree verification (`scripts/sgl-dt-audit.py`), offline-capable GitHub Actions gating (`.github/workflows/dt-audit.yml`), and hardware telemetry/benchmarking (`host/bench/sgl-hw-bench`, `host/bench/sgl-bench-compare.py`) for the Lenovo Yoga Slim 7x Gen 11 (83QR, Snapdragon X2 Elite X2E-80-100, 12-core Mahua).

---

## 1. Components

| Path | Role | Dependencies |
| --- | --- | --- |
| [`scripts/sgl-dt-audit.py`](../scripts/sgl-dt-audit.py) | Pure-Python FDT, static DTS, `dtc`, and `sysfs` safety auditor | Python 3.12+ stdlib (optional `cpp`/`dtc`/`fdtoverlay` for `--mode dtc`) |
| [`.github/workflows/dt-audit.yml`](../.github/workflows/dt-audit.yml) | PR & manual CI workflow running `unittest`, DT audit, and mock bench smoke test | `ubuntu-24.04`, `device-tree-compiler`, `cpio` |
| [`host/bench/sgl-hw-bench`](../host/bench/sgl-hw-bench) | Read-only hardware telemetry collector, microbenchmarks, `verify`, and `diff` | Python 3.12+ stdlib |
| [`host/bench/sgl-bench-compare.py`](../host/bench/sgl-bench-compare.py) | Multi-snapshot Markdown/JSON delta table renderer with `--strict` regression gate | Python 3.12+ stdlib |
| [`tests/test_dt_audit_bench.py`](../tests/test_dt_audit_bench.py) | Unit tests covering valid/corrupted FDTs & DTSes, mock bench, PII, and compare | Python 3.12+ `unittest` (optional `dtc` test skipped if absent) |

See also [`host/bench/README.md`](../host/bench/README.md) for telemetry sysfs/debugfs source paths.

---

## 2. Device Tree Safety Auditor (`scripts/sgl-dt-audit.py`)

### Execution modes

1. **Static DTS (`--mode static`, default for `--dts`):** Strips comments, resolves `#include` headers/DTSIs when `-I` paths are supplied, tracks `/delete-node/` and `/delete-property/`, evaluates integer macro expressions without `eval()`, and validates [`hardware/glymur-lenovo-yoga-slim7x.dts`](../hardware/glymur-lenovo-yoga-slim7x.dts) (plus [`scripts/mahua.py`](../scripts/mahua.py)`::adapt()` under `--check-repo`) with no `dtc` binary required.
2. **Pure-Python FDT (`--mode fdt`, default for `--dtb`):** Parses compiled `.dtb`/`.dtbo` blobs (`0xd00dfeed`, FDT v17+) directly in Python without `libfdt` or `fdtget`, checking header bounds, `mem_rsvmap` termination, non-overlapping `dt_struct`/`dt_strings`, balanced tokens, unique nodes/properties, and unique nonzero `phandle` values. Also exposes `nodes(data, locations=None)` compatible with [`scripts/audit-v12.py`](../scripts/audit-v12.py).
3. **Full Toolchain (`--mode dtc`):** Runs `cpp`/`gcc` + `dtc` (and `fdtoverlay` when `--overlay` is passed) in a temporary directory and feeds the resulting `.dtb` into the FDT auditor.
4. **Sysfs (`--mode sysfs`, default for `--sysfs`):** Walks `/sys/firmware/devicetree/base` (or a synthetic sysfs fixture directory).

### Safety check IDs

| ID | Check | Enforced Invariant |
| --- | --- | --- |
| `SGL-DT-001` | Board DTS SHA-256 Pin | `hardware/glymur-lenovo-yoga-slim7x.dts` matches pinned Linux v7.4 SHA-256 `daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c` (`--allow-modified-board` downgrades mismatch to `WARN`). |
| `SGL-DT-002` | FDT / DTS / Sysfs Structure | Valid FDT v17+ framing, clean DTS parse, or valid sysfs root. |
| `SGL-DT-003` | Board & SoC Identity | `/` `compatible` equals `["lenovo,yoga-slim7x-gen11", "qcom,mahua"]` (or `qcom,glymur` under `--profile glymur`). |
| `SGL-DT-004` | CPU Topology & `cpu-map` | Mahua: 12 CPUs (`cpu@0..500` `qcom,oryon-2-2` @ 1024 DMIPS/MHz, `cpu@10000..10500` `qcom,oryon-2-1` @ 1372 DMIPS/MHz) and matching `cpu-map` `cluster0`/`cluster1` `core0..5` phandles. |
| `SGL-DT-005` | Cluster2 & PMIC Exclusion | Rejects cluster2 CPUs (`cpu@20000..20500`), `cpu-map/cluster2`, `pmu@100e400`, `pcie@1c10000` (`pcie3a`), `tsens6`/`tsens7`, cluster2 thermal zones, and phantom PMICs (`pmic@3`, `pmic@8`, `pmic@9`) while requiring shared `pmic@2` when SPMI0 is present. |
| `SGL-DT-006` | TLMM GPIO-65 EC Reset Lock | `/soc@0/pinctrl@f100000` `gpio-reserved-ranges` equals `[4, 4, 10, 2, 44, 4, 65, 1]`, and no enabled consumer claims reserved GPIOs (`4..7`, `10..11`, `44..47`, `65`). |
| `SGL-DT-007` | Shared-Address Mutual Exclusion | Sibling nodes sharing a parent and unit address (e.g., GENI I2C/SPI/UART) never have more than one enabled (`okay`/`ok`) sibling. |
| `SGL-DT-008` | Thermal Critical Trips | Critical trips lie within `75000`–`115000` mC (`<= 115 °C`); enabled thermal zones with `trips` must include a `critical` trip. |
| `SGL-DT-009` | Regulator Voltage Bounds | `0 < min <= max <= 5500000` uV; RPMh `vreg_l*`/`vreg_s*` `<= 3600000` uV; `WARN` if `regulator-fixed` has `min != max`. |
| `SGL-DT-010` | `pmic-glink` & Endpoints | Verifies 3 USB-C connectors x 2 ports under `/pmic-glink` and bidirectional symmetry of all `remote-endpoint` links. |
| `SGL-DT-011` | PCIe & PMIC Policy | Optional `--expect-pcie4`, `--expect-pcie5`, `--expect-pcie6`, and `--expect-pmic-b` (`on`/`off`/`any`) enforcement. |
| `SGL-DT-012` | Repo Hygiene & Mahua Transform | Rejects proprietary firmware/binaries/images/keys in Git and `hardware/`; validates `scripts/mahua.py::adapt()` output in-memory. |

### Common auditor commands

```sh
# Offline static audit + SHA-256 pin + mahua.py::adapt() + repo binary hygiene
python3 -B scripts/sgl-dt-audit.py --dts hardware/glymur-lenovo-yoga-slim7x.dts --check-repo --strict

# Full include-resolved static audit when an upstream Linux tree is available
python3 -B scripts/sgl-dt-audit.py \
  --dts hardware/glymur-lenovo-yoga-slim7x.dts \
  -I /path/to/linux/arch/arm64/boot/dts/qcom \
  -I /path/to/linux/include \
  --strict

# Audit a compiled DTB (e.g. YOGA.DTB) in pure Python without dtc/libfdt
python3 -B scripts/sgl-dt-audit.py --dtb path/to/YOGA.DTB --profile mahua --strict --json

# Audit a live system's /sys/firmware/devicetree/base
python3 -B scripts/sgl-dt-audit.py --sysfs --strict
```

Exit codes: `0` pass, `1` safety invariant failure (or `WARN` with `--strict`), `2` malformed FDT or toolchain/input error.

---

## 3. CI Workflow (`.github/workflows/dt-audit.yml`)

Triggered on `workflow_dispatch` and `pull_request` changes under `.github/workflows/dt-audit.yml`, `hardware/**`, `scripts/**`, `tests/**`, `kernel/**`, `host/**`, and `meta-sgl-lenovo-glymur/**` with `permissions: contents: read` and `persist-credentials: false`:

1. Installs `device-tree-compiler` and `cpio` on `ubuntu-24.04`.
2. Byte-compiles `scripts/sgl-dt-audit.py` and `host/bench/sgl-hw-bench` (`python3 -B -m py_compile`).
3. Runs the full `python3 -B -m unittest discover -s tests -v` suite.
4. Audits `hardware/glymur-lenovo-yoga-slim7x.dts --check-repo --strict --markdown`, appends the scorecard to `$GITHUB_STEP_SUMMARY`, and checks any additional `.dts`/`.dtso` files in `hardware/`, `kernel/`, and `meta-sgl-lenovo-glymur/`.
5. Smoke-tests `host/bench/sgl-hw-bench collect --mode mock --window 0` and `verify`.

---

## 4. Hardware Telemetry & Benchmark Suite (`host/bench/`)

`host/bench/sgl-hw-bench` collects sanitized `sgl-hw-bench/v1` JSON snapshots across battery power (`qcom-battmgr-bat`), RPMH sleep residency (`qcom_sleep_stats`), CPUidle residency, cluster0/cluster1 `cpufreq` & compute throughput, thermal zones/`hwmon`, memory `devfreq` (`bwmon`) & LLCC/DDR copy bandwidth, read-only NVMe inventory/read speed (`--nvme-raw`), USB-C/UCSI ports, and ALSA sound cards.

### Safety guards

- **Read-only preflight (unless `--allow-non-83qr`):** Requires `/proc/device-tree/compatible` == `["lenovo,yoga-slim7x-gen11", "qcom,mahua"]`, `/sys/devices/system/cpu/online` == `0-11` (no `cpu12..17` or `cluster2`), `/soc@0/pinctrl@f100000/gpio-reserved-ranges` == `(4, 4, 10, 2, 44, 4, 65, 1)`, and all thermal `critical` trips `<= 115000` mC.
- **Zero-write NVMe policy:** Never opens `/dev/nvme*` for writing; `--nvme-raw` opens strictly with `O_RDONLY` (`O_DIRECT` when supported).
- **PII / secret stripping:** Reads only allowlisted telemetry files (never `serial_number`, `product_uuid`, `wwid`, `nguid`, `eui`, `machine-id`, `PARTUUID`, or `UUID`) and recursively scrubs MACs, UUIDs, home paths, and local hostnames before writing JSON. `sgl-hw-bench verify` rejects reports with schema violations, failed Mahua safety guards, or unredacted PII.

### Example usage

```sh
# Offline synthetic 83QR Mahua fixture (safe in CI / off-target hosts)
python3 -B host/bench/sgl-hw-bench collect --mode mock --window 0 --out /tmp/mock.json
python3 -B host/bench/sgl-hw-bench verify /tmp/mock.json

# On physical Yoga 83QR: 15s battery/RPMH idle sample + full perf pass
sgl-hw-bench collect --mode battery --window 15 --out baseline-battery.json
sgl-hw-bench collect --mode perf --nvme-raw --out candidate-perf.json

# Compare two or more snapshots as a Markdown delta table (exit 1 on >= 5% regression)
python3 -B host/bench/sgl-bench-compare.py baseline.json candidate.json \
  --labels baseline candidate --strict --out delta.md
```

---

## 5. Verification Status

### Verified in this environment (offline / synthetic)

- `python3 -B -m unittest -v tests/test_dt_audit_bench.py`: **21 passed, 2 skipped** (`test_dtc_mode_smoke` and `test_dtc_mode_overlay_merge_and_error_handling` skipped because `dtc`, `cpp`, and `fdtoverlay` are not installed in the local WSL environment). Covers:
  - Repo board DTS SHA-256 verification (`SGL-DT-001`) and `scripts/mahua.py::adapt()` in-memory validation (`SGL-DT-012`).
  - Valid 12-core Mahua FDT (`--dtb`), static DTS (`--dts`), and synthetic sysfs (`--sysfs`) audits.
  - Adversarial corrupted DTBs and DTSes: missing GPIO 65 reservation / GPIO 65 consumer, 18-CPU / cluster2 injection, 130 °C (`130000` mC) critical thermal trip, inverted regulator (`min > max`), dual-enabled shared-address GENI siblings, asymmetric `remote-endpoint`, and malformed FDT framing (exit `2`).
  - `sgl-hw-bench collect --mode mock`, `verify`, `diff --strict`, PII allowlist/redaction & `verify` rejection, and preflight aborts on bad GPIO 65 / 18 CPUs / 130 °C critical trips.
  - `sgl-bench-compare.py` 2-snapshot and 3-snapshot Markdown/JSON output and `--strict` >= 5% regression exit code `1`.
- `python3 -B scripts/sgl-dt-audit.py --dts hardware/glymur-lenovo-yoga-slim7x.dts --check-repo --strict`: **PASS** (9 passed, 0 failed, 0 warned, 2 skipped in partial board-only AST mode).
- `python3 -B scripts/sgl-dt-audit.py --dts hardware/glymur-lenovo-yoga-slim7x.dts -I .../upstream-ref/v7.4/arch/arm64/boot/dts/qcom -I .../upstream-ref/v7.4/include --strict`: **PASS** (9 passed, 0 failed, 0 warned, 1 skipped `SGL-DT-005` under `glymur` profile; 1487 nodes, 103 critical trips, 31 regulators, 128 symmetric endpoint links).
- `python3 -B host/bench/sgl-hw-bench collect --mode mock --window 0`, `verify`, and `sgl-bench-compare.py --strict`: **PASS**.

### Not verified in this environment

- **Physical Lenovo Yoga Slim 7x Gen 11 (83QR) hardware:** `sgl-hw-bench` has **not** been executed on physical 83QR hardware; live `qcom-battmgr-bat` power draw, `qcom_sleep_stats` RPMH residency, Oryon cluster0/1 frequency scaling, LPDDR5x/LLCC `bwmon` bandwidth, PCIe5 NVMe `O_DIRECT` throughput, UCSI Type-C ports, and ALSA audio cards remain unverified on hardware.
- **GitHub Actions `dt-audit.yml` (`dtc`, `fdtoverlay`, `cpio`):** Not executed locally in full because `dtc` and `cpio` are absent in the local WSL container (note: `tests/test_hw.py::Boot.test_appended_files_win` also requires `cpio`, which `dt-audit.yml` installs on `ubuntu-24.04`).
