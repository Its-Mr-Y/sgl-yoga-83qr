"""Unit tests for scripts/sgl-dt-audit.py, host/bench/sgl-hw-bench, and host/bench/sgl-bench-compare.py.

Zero external dependencies (Python 3.12+ stdlib only; no dtc or physical Yoga 83QR hardware required).
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
AUDIT_SCRIPT = REPO_ROOT / "scripts" / "sgl-dt-audit.py"
BENCH_SCRIPT = REPO_ROOT / "host" / "bench" / "sgl-hw-bench"
COMPARE_SCRIPT = REPO_ROOT / "host" / "bench" / "sgl-bench-compare.py"
BOARD_DTS = REPO_ROOT / "hardware" / "glymur-lenovo-yoga-slim7x.dts"

audit_mod = runpy.run_path(str(AUDIT_SCRIPT))
bench_mod = runpy.run_path(str(BENCH_SCRIPT))
compare_mod = runpy.run_path(str(COMPARE_SCRIPT))


# ---------------------------------------------------------------------------
# Pure-Python FDT (v17 DTB) Builder Helpers
# ---------------------------------------------------------------------------

FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_END = 9


def _align4(buf: bytearray) -> None:
    while len(buf) % 4 != 0:
        buf.append(0)


def _cstr(text: str) -> bytes:
    return text.encode("utf-8") + b"\x00"


def _strlist(*items: str) -> bytes:
    return b"".join(_cstr(item) for item in items)


def _u32(*vals: int) -> bytes:
    return struct.pack(f">{len(vals)}I", *vals)


def _u64(*vals: int) -> bytes:
    return struct.pack(f">{len(vals)}Q", *vals)


def build_fdt_blob(tree: dict[str, object]) -> bytes:
    """Serialize a nested dict ({'props': {...}, 'children': {...}}) into an FDT v17 DTB."""
    struct_buf = bytearray()
    strings_buf = bytearray()
    string_offsets: dict[str, int] = {}

    def intern_str(name: str) -> int:
        if name not in string_offsets:
            string_offsets[name] = len(strings_buf)
            strings_buf.extend(name.encode("ascii") + b"\x00")
        return string_offsets[name]

    def emit_node(name: str, node: dict[str, object]) -> None:
        struct_buf.extend(_u32(FDT_BEGIN_NODE))
        struct_buf.extend(name.encode("ascii") + b"\x00")
        _align4(struct_buf)
        props = node.get("props", {})
        assert isinstance(props, dict)
        for prop_name, prop_val in props.items():
            assert isinstance(prop_val, (bytes, bytearray))
            nameoff = intern_str(str(prop_name))
            struct_buf.extend(_u32(FDT_PROP, len(prop_val), nameoff))
            struct_buf.extend(prop_val)
            _align4(struct_buf)
        children = node.get("children", {})
        assert isinstance(children, dict)
        for child_name, child_node in children.items():
            assert isinstance(child_node, dict)
            emit_node(str(child_name), child_node)
        struct_buf.extend(_u32(FDT_END_NODE))

    emit_node("", tree)
    struct_buf.extend(_u32(FDT_END))

    off_mem_rsvmap = 40
    mem_rsvmap = struct.pack(">2Q", 0, 0)
    off_dt_struct = off_mem_rsvmap + len(mem_rsvmap)
    off_dt_strings = off_dt_struct + len(struct_buf)
    totalsize = off_dt_strings + len(strings_buf)

    header = struct.pack(
        ">10I",
        FDT_MAGIC,
        totalsize,
        off_dt_struct,
        off_dt_strings,
        off_mem_rsvmap,
        17,  # version
        16,  # last_comp_version
        0,   # boot_cpuid_phys
        len(strings_buf),
        len(struct_buf),
    )
    return header + mem_rsvmap + bytes(struct_buf) + bytes(strings_buf)


def make_valid_mahua_tree() -> dict[str, object]:
    """Construct a complete, safety-compliant 12-core Mahua Yoga 83QR tree dict."""
    cpu_children: dict[str, object] = {}
    cpu_map_children: dict[str, object] = {}
    next_ph = 100

    for cl in range(2):
        cluster_cores: dict[str, object] = {}
        compat = ("qcom,oryon-2-2", "arm,armv8") if cl == 0 else ("qcom,oryon-2-1", "arm,armv8")
        cap = 1024 if cl == 0 else 1372
        for core in range(6):
            mpidr = (cl << 16) | (core << 8)
            ph = next_ph
            next_ph += 1
            cpu_children[f"cpu@{mpidr:x}"] = {
                "props": {
                    "device_type": _cstr("cpu"),
                    "compatible": _strlist(*compat),
                    "reg": _u64(mpidr),
                    "capacity-dmips-mhz": _u32(cap),
                    "phandle": _u32(ph),
                },
                "children": {},
            }
            cluster_cores[f"core{core}"] = {
                "props": {"cpu": _u32(ph)},
                "children": {},
            }
        cpu_map_children[f"cluster{cl}"] = {"props": {}, "children": cluster_cores}

    cpu_children["cpu-map"] = {"props": {}, "children": cpu_map_children}

    tlmm_ph = 500
    pmic_glink_connectors: dict[str, object] = {}
    phy_endpoints: dict[str, object] = {}
    for cid in range(3):
        ports: dict[str, object] = {}
        for pid in range(2):
            ep_ph = 600 + cid * 10 + pid
            rem_ph = 700 + cid * 10 + pid
            ports[f"port@{pid}"] = {
                "props": {"reg": _u32(pid)},
                "children": {
                    "endpoint": {
                        "props": {"phandle": _u32(ep_ph), "remote-endpoint": _u32(rem_ph)},
                        "children": {},
                    }
                },
            }
            phy_endpoints[f"usb-ep-{cid}-{pid}"] = {
                "props": {"phandle": _u32(rem_ph), "remote-endpoint": _u32(ep_ph)},
                "children": {},
            }
        pmic_glink_connectors[f"connector@{cid}"] = {
            "props": {"compatible": _cstr("usb-c-connector"), "reg": _u32(cid)},
            "children": {"ports": {"props": {}, "children": ports}},
        }

    return {
        "props": {
            "model": _cstr("Lenovo Yoga Slim 7x Gen 11 (83QR X2E-80-100 Mahua)"),
            "compatible": _strlist("lenovo,yoga-slim7x-gen11", "qcom,mahua"),
        },
        "children": {
            "cpus": {"props": {}, "children": cpu_children},
            "soc@0": {
                "props": {},
                "children": {
                    "pinctrl@f100000": {
                        "props": {
                            "compatible": _cstr("qcom,mahua-tlmm"),
                            "gpio-reserved-ranges": _u32(4, 4, 10, 2, 44, 4, 65, 1),
                            "phandle": _u32(tlmm_ph),
                        },
                        "children": {
                            "lid-pin-state": {
                                "props": {"pins": _cstr("gpio92"), "phandle": _u32(510)},
                                "children": {},
                            }
                        },
                    },
                    "geniqup@ac0000": {
                        "props": {},
                        "children": {
                            "i2c@a94000": {
                                "props": {"reg": _u64(0xA94000, 0x4000), "status": _cstr("disabled")},
                                "children": {},
                            },
                            "spi@a94000": {
                                "props": {"reg": _u64(0xA94000, 0x4000), "status": _cstr("okay")},
                                "children": {},
                            },
                        },
                    },
                    "arbiter@c400000": {
                        "props": {},
                        "children": {
                            "spmi@c426000": {
                                "props": {},
                                "children": {
                                    "pmic@1": {"props": {"status": _cstr("okay")}, "children": {}},
                                    "pmic@2": {"props": {"status": _cstr("okay")}, "children": {}},
                                },
                            }
                        },
                    },
                    "pcie@1bf0000": {"props": {"status": _cstr("okay")}, "children": {}},
                    "pcie@1b40000": {"props": {"status": _cstr("okay")}, "children": {}},
                    "pcie@1c00000": {"props": {"status": _cstr("disabled")}, "children": {}},
                    **phy_endpoints,
                },
            },
            "thermal-zones": {
                "props": {},
                "children": {
                    "cpu-0-0-0-thermal": {
                        "props": {},
                        "children": {
                            "trips": {
                                "props": {},
                                "children": {
                                    "cpu-0-0-0-critical": {
                                        "props": {
                                            "temperature": _u32(115000),
                                            "hysteresis": _u32(1000),
                                            "type": _cstr("critical"),
                                        },
                                        "children": {},
                                    }
                                },
                            }
                        },
                    }
                },
            },
            "regulators": {
                "props": {},
                "children": {
                    "vreg_l1b": {
                        "props": {
                            "regulator-name": _cstr("vreg_l1b"),
                            "regulator-min-microvolt": _u32(1800000),
                            "regulator-max-microvolt": _u32(3300000),
                        },
                        "children": {},
                    },
                    "vreg-3p3": {
                        "props": {
                            "compatible": _cstr("regulator-fixed"),
                            "regulator-name": _cstr("vreg_3p3"),
                            "regulator-min-microvolt": _u32(3300000),
                            "regulator-max-microvolt": _u32(3300000),
                        },
                        "children": {},
                    },
                },
            },
            "pmic-glink": {
                "props": {"compatible": _strlist("qcom,glymur-pmic-glink", "qcom,pmic-glink")},
                "children": pmic_glink_connectors,
            },
        },
    }


def make_valid_mahua_dts() -> str:
    """Return a standalone valid 12-core Mahua DTS source string."""
    cpu_nodes: list[str] = []
    cmap_clusters: list[str] = []
    for cl in range(2):
        compat = '"qcom,oryon-2-2", "arm,armv8"' if cl == 0 else '"qcom,oryon-2-1", "arm,armv8"'
        cap = 1024 if cl == 0 else 1372
        cores: list[str] = []
        for core in range(6):
            mpidr = (cl << 16) | (core << 8)
            lbl = f"cpu{cl * 6 + core}"
            cpu_nodes.append(
                f"\t\t{lbl}: cpu@{mpidr:x} {{\n"
                f'\t\t\tdevice_type = "cpu";\n'
                f"\t\t\tcompatible = {compat};\n"
                f"\t\t\treg = <0x0 0x{mpidr:x}>;\n"
                f"\t\t\tcapacity-dmips-mhz = <{cap}>;\n"
                f"\t\t}};\n"
            )
            cores.append(f"\t\t\t\tcore{core} {{ cpu = <&{lbl}>; }};")
        cmap_clusters.append(
            f"\t\t\tcluster{cl} {{\n" + "\n".join(cores) + "\n\t\t\t};"
        )

    return (
        "/dts-v1/;\n\n"
        "/ {\n"
        '\tmodel = "Lenovo Yoga Slim 7x Gen 11 (83QR X2E-80-100 Mahua)";\n'
        '\tcompatible = "lenovo,yoga-slim7x-gen11", "qcom,mahua";\n\n'
        "\tcpus {\n"
        + "".join(cpu_nodes)
        + "\t\tcpu-map {\n"
        + "\n".join(cmap_clusters)
        + "\n\t\t};\n"
        + "\t};\n\n"
        + "\tsoc@0 {\n"
        + "\t\ttlmm: pinctrl@f100000 {\n"
        + '\t\t\tcompatible = "qcom,mahua-tlmm";\n'
        + "\t\t\tgpio-reserved-ranges = <4 4>, <10 2>, <44 4>, <65 1>;\n"
        + "\t\t};\n"
        + "\t\tgeniqup@ac0000 {\n"
        + '\t\t\ti2c@a94000 { reg = <0x0 0xa94000 0x0 0x4000>; status = "disabled"; };\n'
        + '\t\t\tspi@a94000 { reg = <0x0 0xa94000 0x0 0x4000>; status = "okay"; };\n'
        + "\t\t};\n"
        + "\t\tarbiter@c400000 {\n"
        + "\t\t\tspmi@c426000 {\n"
        + '\t\t\t\tpmic@2 { status = "okay"; };\n'
        + "\t\t\t};\n"
        + "\t\t};\n"
        + "\t};\n\n"
        + "\tthermal-zones {\n"
        + "\t\tcpu-0-0-0-thermal {\n"
        + "\t\t\ttrips {\n"
        + "\t\t\t\tcpu_crit: cpu-0-0-0-critical {\n"
        + "\t\t\t\t\ttemperature = <115000>;\n"
        + "\t\t\t\t\thysteresis = <1000>;\n"
        + '\t\t\t\t\ttype = "critical";\n'
        + "\t\t\t\t};\n"
        + "\t\t\t};\n"
        + "\t\t};\n"
        + "\t};\n\n"
        + "\tregulators {\n"
        + "\t\tvreg_l1b {\n"
        + '\t\t\tregulator-name = "vreg_l1b";\n'
        + "\t\t\tregulator-min-microvolt = <1800000>;\n"
        + "\t\t\tregulator-max-microvolt = <3300000>;\n"
        + "\t\t};\n"
        + "\t};\n"
        + "};\n"
    )


def write_sysfs_dt_tree(root: Path, tree: dict[str, object]) -> None:
    """Materialize a tree dict as a /sys/firmware/devicetree/base directory fixture."""
    root.mkdir(parents=True, exist_ok=True)
    props = tree.get("props", {})
    assert isinstance(props, dict)
    for k, v in props.items():
        assert isinstance(v, (bytes, bytearray))
        (root / str(k)).write_bytes(bytes(v))
    children = tree.get("children", {})
    assert isinstance(children, dict)
    for cname, cnode in children.items():
        assert isinstance(cnode, dict)
        write_sysfs_dt_tree(root / str(cname), cnode)


def run_cli(script: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(script), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )


def check_by_id(scorecard: dict[str, object], check_id: str) -> dict[str, object]:
    for chk in scorecard["checks"]:  # type: ignore[index]
        if chk["id"] == check_id:
            return chk
    raise AssertionError(f"Missing check {check_id} in scorecard")


# ---------------------------------------------------------------------------
# 1. sgl-dt-audit.py Tests
# ---------------------------------------------------------------------------

class TestDtAuditRepoAndValid(unittest.TestCase):
    """Verify repo board DTS SHA-256, mahua.py::adapt(), and valid FDT/DTS/sysfs audits."""

    def test_repo_board_dts_and_check_repo_pass(self):
        proc = run_cli(
            AUDIT_SCRIPT,
            "--dts", str(BOARD_DTS),
            "--check-repo",
            "--strict",
            "--json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["mode"], "static-dts")
        self.assertEqual(data["profile"], "glymur")
        self.assertEqual(check_by_id(data, "SGL-DT-001")["status"], "PASS")
        self.assertEqual(check_by_id(data, "SGL-DT-006")["status"], "PASS")
        self.assertEqual(check_by_id(data, "SGL-DT-009")["status"], "PASS")
        self.assertEqual(check_by_id(data, "SGL-DT-010")["status"], "PASS")
        self.assertEqual(check_by_id(data, "SGL-DT-012")["status"], "PASS")

    def test_markdown_and_quiet_output_files_use_lf(self):
        with tempfile.TemporaryDirectory() as tmp:
            md_out = Path(tmp) / "scorecard.md"
            proc = run_cli(
                AUDIT_SCRIPT,
                "--dts", str(BOARD_DTS),
                "--markdown",
                "--out", str(md_out),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            raw = md_out.read_bytes()
            self.assertNotIn(b"\r\n", raw)
            self.assertIn(b"# SGL Device Tree Safety Audit Scorecard", raw)
            self.assertIn(b"`SGL-DT-001`", raw)

            q_proc = run_cli(AUDIT_SCRIPT, "--dts", str(BOARD_DTS), "--quiet")
            self.assertEqual(q_proc.returncode, 0)
            self.assertIn("sgl-dt-audit: PASS", q_proc.stdout)

    def test_modified_board_sha_pin_and_allow_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_board = Path(tmp) / "modified.dts"
            mod_board.write_text(BOARD_DTS.read_text(encoding="utf-8") + "\n/* tweak */\n", encoding="utf-8")
            fail_res = audit_mod["check_board_sha"](mod_board, allow_modified=False)
            self.assertEqual(fail_res.status, "FAIL")
            warn_res = audit_mod["check_board_sha"](mod_board, allow_modified=True)
            self.assertEqual(warn_res.status, "WARN")

    def test_valid_mahua_fdt_passes_all_checks_and_policy_flags(self):
        blob = build_fdt_blob(make_valid_mahua_tree())
        locations: dict[tuple[str, str], int] = {}
        parsed_nodes = audit_mod["nodes"](blob, locations=locations)
        self.assertIn("/cpus/cpu@0", parsed_nodes)
        self.assertIn(("/", "compatible"), locations)

        with tempfile.TemporaryDirectory() as tmp:
            dtb = Path(tmp) / "mahua.dtb"
            dtb.write_bytes(blob)
            proc = run_cli(
                AUDIT_SCRIPT,
                "--dtb", str(dtb),
                "--profile", "mahua",
                "--expect-pcie4", "on",
                "--expect-pcie5", "on",
                "--expect-pcie6", "off",
                "--expect-pmic-b", "on",
                "--strict",
                "--json",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            data = json.loads(proc.stdout)
            self.assertTrue(data["ok"])
            self.assertEqual(data["metrics"]["cpu_count"], 12)
            self.assertEqual(data["metrics"]["clusters"], [6, 6])
            self.assertEqual(data["metrics"]["pmic_glink_endpoints"], 6)
            for cid in ("SGL-DT-002", "SGL-DT-003", "SGL-DT-004", "SGL-DT-005",
                        "SGL-DT-006", "SGL-DT-007", "SGL-DT-008", "SGL-DT-009",
                        "SGL-DT-010", "SGL-DT-011"):
                self.assertEqual(check_by_id(data, cid)["status"], "PASS", cid)

    def test_valid_mahua_sysfs_tree_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            sysfs_dt = Path(tmp) / "base"
            write_sysfs_dt_tree(sysfs_dt, make_valid_mahua_tree())
            proc = run_cli(AUDIT_SCRIPT, "--sysfs", str(sysfs_dt), "--strict", "--json")
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            data = json.loads(proc.stdout)
            self.assertEqual(data["mode"], "sysfs")
            self.assertTrue(data["ok"])

    def test_static_dts_preprocessor_include_macros_and_deletes(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            (tdir / "defs.h").write_text(
                "#define CRIT_TEMP_MC 115000\n"
                "#define MAX_UV (3300 * 1000)\n",
                encoding="utf-8",
            )
            (tdir / "base.dtsi").write_text(
                "/ {\n"
                "\tphantom_c2: cpu@20000 { reg = <0x0 0x20000>; };\n"
                "\tsoc@0 {\n"
                '\t\tbad_prop_node { stale = "yes"; };\n'
                "\t};\n"
                "};\n",
                encoding="utf-8",
            )
            board = tdir / "board.dts"
            board.write_text(
                '/dts-v1/;\n'
                '#include "defs.h"\n'
                '#include "base.dtsi"\n'
                '/delete-node/ &phantom_c2;\n'
                '/ {\n'
                '\tcompatible = "lenovo,yoga-slim7x-gen11", "qcom,mahua";\n'
                '\tsoc@0 {\n'
                '\t\tbad_prop_node { /delete-property/ stale; };\n'
                '\t\tpinctrl@f100000 { gpio-reserved-ranges = <4 4>, <10 2>, <44 4>, <65 1>; };\n'
                '\t};\n'
                '\tthermal-zones { z0 { trips { c0 { temperature = <CRIT_TEMP_MC>; type = "critical"; }; }; }; };\n'
                '\tregulators { r0 { regulator-min-microvolt = <1800000>; regulator-max-microvolt = <MAX_UV>; }; };\n'
                '};\n',
                encoding="utf-8",
            )
            snap = audit_mod["parse_dts_static"](board.read_text(), include_dirs=[tdir], base_dir=tdir)
            self.assertNotIn("/phantom_c2", snap.nodes)
            self.assertNotIn("stale", snap.nodes["/soc@0/bad_prop_node"])
            self.assertEqual(
                struct.unpack(">I", snap.nodes["/thermal-zones/z0/trips/c0"]["temperature"])[0],
                115000,
            )
            self.assertEqual(
                struct.unpack(">I", snap.nodes["/regulators/r0"]["regulator-max-microvolt"])[0],
                3300000,
            )


class TestDtAuditSyntheticCorruptions(unittest.TestCase):
    """Adversarial tests: synthetically corrupted DTBs and DTSes must fail safety checks."""

    def _audit_fdt_tree(self, tree: dict[str, object], profile: str = "mahua") -> tuple[int, dict[str, object]]:
        blob = build_fdt_blob(tree)
        with tempfile.TemporaryDirectory() as tmp:
            dtb = Path(tmp) / "corrupt.dtb"
            dtb.write_bytes(blob)
            proc = run_cli(AUDIT_SCRIPT, "--dtb", str(dtb), "--profile", profile, "--json")
            return proc.returncode, json.loads(proc.stdout)

    def _audit_dts_text(self, text: str, profile: str = "mahua") -> tuple[int, dict[str, object]]:
        with tempfile.TemporaryDirectory() as tmp:
            dts = Path(tmp) / "corrupt.dts"
            dts.write_text(text, encoding="utf-8")
            proc = run_cli(AUDIT_SCRIPT, "--dts", str(dts), "--profile", profile, "--json")
            return proc.returncode, json.loads(proc.stdout)

    def test_missing_gpio65_reservation_fails_fdt_and_dts(self):
        # FDT: drop <65 1> from gpio-reserved-ranges
        tree = make_valid_mahua_tree()
        tlmm = tree["children"]["soc@0"]["children"]["pinctrl@f100000"]  # type: ignore[index]
        tlmm["props"]["gpio-reserved-ranges"] = _u32(4, 4, 10, 2, 44, 4)  # type: ignore[index]
        rc, data = self._audit_fdt_tree(tree)
        self.assertEqual(rc, 1)
        self.assertFalse(data["ok"])
        self.assertEqual(check_by_id(data, "SGL-DT-006")["status"], "FAIL")

        # DTS: drop <65 1> AND also test a consumer referencing <&tlmm 65 0>
        bad_dts = make_valid_mahua_dts().replace(
            "gpio-reserved-ranges = <4 4>, <10 2>, <44 4>, <65 1>;",
            "gpio-reserved-ranges = <4 4>, <10 2>, <44 4>;",
        )
        rc2, data2 = self._audit_dts_text(bad_dts)
        self.assertEqual(rc2, 1)
        self.assertEqual(check_by_id(data2, "SGL-DT-006")["status"], "FAIL")

        consumer_dts = (
            make_valid_mahua_dts()[:-3]
            + '\tbad-reset-user { status = "okay"; reset-gpios = <&tlmm 65 0>; };\n};\n'
        )
        rc3, data3 = self._audit_dts_text(consumer_dts)
        self.assertEqual(rc3, 1)
        chk3 = check_by_id(data3, "SGL-DT-006")
        self.assertEqual(chk3["status"], "FAIL")
        self.assertIn("65", chk3["message"])

    def test_18_cpus_cluster2_rejected_under_mahua_fdt_and_dts(self):
        # FDT: inject cluster2 (cpu@20000..20500) + cluster2 cpu-map + pcie3a
        tree = make_valid_mahua_tree()
        cpus_children = tree["children"]["cpus"]["children"]  # type: ignore[index]
        cmap_cores: dict[str, object] = {}
        for core in range(6):
            mpidr = 0x20000 | (core << 8)
            ph = 300 + core
            cpus_children[f"cpu@{mpidr:x}"] = {
                "props": {
                    "device_type": _cstr("cpu"),
                    "compatible": _strlist("qcom,oryon-2-1", "arm,armv8"),
                    "reg": _u64(mpidr),
                    "capacity-dmips-mhz": _u32(1372),
                    "phandle": _u32(ph),
                },
                "children": {},
            }
            cmap_cores[f"core{core}"] = {"props": {"cpu": _u32(ph)}, "children": {}}
        cpus_children["cpu-map"]["children"]["cluster2"] = {"props": {}, "children": cmap_cores}  # type: ignore[index]
        tree["children"]["soc@0"]["children"]["pcie@1c10000"] = {"props": {"status": _cstr("okay")}, "children": {}}  # type: ignore[index]

        rc, data = self._audit_fdt_tree(tree, profile="mahua")
        self.assertEqual(rc, 1)
        self.assertEqual(data["metrics"]["cpu_count"], 18)
        self.assertEqual(check_by_id(data, "SGL-DT-004")["status"], "FAIL")
        self.assertEqual(check_by_id(data, "SGL-DT-005")["status"], "FAIL")

        # DTS: inject cpu@20000..20500 and cluster2 thermal zone
        extra_cpus = "".join(
            f'\t\tcpu@20{i}00 {{ compatible = "qcom,oryon-2-1"; reg = <0x0 0x20{i}00>; }};\n'
            for i in range(6)
        )
        bad_dts = make_valid_mahua_dts().replace("\t\tcpu-map {", extra_cpus + "\t\tcpu-map {")
        bad_dts = bad_dts.replace(
            "\tthermal-zones {",
            "\tthermal-zones {\n\t\tcpu-2-0-0-thermal { trips { c { temperature = <115000>; type = \"critical\"; }; }; };",
        )
        rc2, data2 = self._audit_dts_text(bad_dts, profile="mahua")
        self.assertEqual(rc2, 1)
        self.assertEqual(check_by_id(data2, "SGL-DT-004")["status"], "FAIL")
        self.assertEqual(check_by_id(data2, "SGL-DT-005")["status"], "FAIL")

    def test_130c_critical_trip_fails_fdt_and_dts(self):
        tree = make_valid_mahua_tree()
        crit = (
            tree["children"]["thermal-zones"]["children"]["cpu-0-0-0-thermal"]  # type: ignore[index]
            ["children"]["trips"]["children"]["cpu-0-0-0-critical"]
        )
        crit["props"]["temperature"] = _u32(130000)

        rc, data = self._audit_fdt_tree(tree)
        self.assertEqual(rc, 1)
        chk = check_by_id(data, "SGL-DT-008")
        self.assertEqual(chk["status"], "FAIL")
        self.assertIn("130000", chk["message"])

        bad_dts = make_valid_mahua_dts().replace("temperature = <115000>;", "temperature = <130000>;")
        rc2, data2 = self._audit_dts_text(bad_dts)
        self.assertEqual(rc2, 1)
        self.assertEqual(check_by_id(data2, "SGL-DT-008")["status"], "FAIL")

    def test_inverted_regulator_fails_fdt_and_dts(self):
        tree = make_valid_mahua_tree()
        reg = tree["children"]["regulators"]["children"]["vreg_l1b"]  # type: ignore[index]
        reg["props"]["regulator-min-microvolt"] = _u32(3300000)
        reg["props"]["regulator-max-microvolt"] = _u32(1800000)

        rc, data = self._audit_fdt_tree(tree)
        self.assertEqual(rc, 1)
        chk = check_by_id(data, "SGL-DT-009")
        self.assertEqual(chk["status"], "FAIL")
        self.assertIn("inverted regulator range", chk["message"])

        bad_dts = make_valid_mahua_dts().replace(
            "regulator-min-microvolt = <1800000>;\n\t\t\tregulator-max-microvolt = <3300000>;",
            "regulator-min-microvolt = <3300000>;\n\t\t\tregulator-max-microvolt = <1800000>;",
        )
        rc2, data2 = self._audit_dts_text(bad_dts)
        self.assertEqual(rc2, 1)
        self.assertEqual(check_by_id(data2, "SGL-DT-009")["status"], "FAIL")

    def test_dual_enabled_geni_siblings_fail_fdt_and_dts(self):
        tree = make_valid_mahua_tree()
        geni = tree["children"]["soc@0"]["children"]["geniqup@ac0000"]["children"]  # type: ignore[index]
        geni["i2c@a94000"]["props"]["status"] = _cstr("okay")

        rc, data = self._audit_fdt_tree(tree)
        self.assertEqual(rc, 1)
        chk = check_by_id(data, "SGL-DT-007")
        self.assertEqual(chk["status"], "FAIL")
        self.assertIn("i2c@a94000", chk["message"])
        self.assertIn("spi@a94000", chk["message"])

        bad_dts = make_valid_mahua_dts().replace(
            'i2c@a94000 { reg = <0x0 0xa94000 0x0 0x4000>; status = "disabled"; };',
            'i2c@a94000 { reg = <0x0 0xa94000 0x0 0x4000>; status = "okay"; };',
        )
        rc2, data2 = self._audit_dts_text(bad_dts)
        self.assertEqual(rc2, 1)
        self.assertEqual(check_by_id(data2, "SGL-DT-007")["status"], "FAIL")

    def test_asymmetric_remote_endpoint_fails_fdt(self):
        tree = make_valid_mahua_tree()
        ep = (
            tree["children"]["pmic-glink"]["children"]["connector@0"]  # type: ignore[index]
            ["children"]["ports"]["children"]["port@0"]["children"]["endpoint"]
        )
        ep["props"]["remote-endpoint"] = _u32(99999)
        rc, data = self._audit_fdt_tree(tree)
        self.assertEqual(rc, 1)
        self.assertEqual(check_by_id(data, "SGL-DT-010")["status"], "FAIL")

    def test_malformed_fdt_framing_returns_exit_2(self):
        valid = bytearray(build_fdt_blob(make_valid_mahua_tree()))
        bad_magic = bytes(b"\xde\xad\xbe\xef" + valid[4:])
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.dtb"
            p.write_bytes(bad_magic)
            proc = run_cli(AUDIT_SCRIPT, "--dtb", str(p))
            self.assertEqual(proc.returncode, 2)

            p.write_bytes(bytes(valid[:-8]))
            proc2 = run_cli(AUDIT_SCRIPT, "--dtb", str(p))
            self.assertEqual(proc2.returncode, 2)

    @unittest.skipUnless(shutil.which("dtc") and (shutil.which("cpp") or shutil.which("cpp-13")),
                         "dtc and cpp not installed")
    def test_dtc_mode_smoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            dts = Path(tmp) / "mahua.dts"
            dts.write_text(make_valid_mahua_dts(), encoding="utf-8")
            proc = run_cli(AUDIT_SCRIPT, "--mode", "dtc", "--dts", str(dts), "--json")
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            data = json.loads(proc.stdout)
            self.assertEqual(data["mode"], "dtc")
            self.assertTrue(data["ok"])

    @unittest.skipUnless(
        shutil.which("dtc")
        and (shutil.which("cpp") or shutil.which("cpp-13"))
        and shutil.which("fdtoverlay"),
        "dtc, cpp, and fdtoverlay not installed",
    )
    def test_dtc_mode_overlay_merge_and_error_handling(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            dts = tdir / "mahua.dts"
            dts.write_text(make_valid_mahua_dts(), encoding="utf-8")

            good_dtso = tdir / "good.dtso"
            good_dtso.write_text(
                '/dts-v1/;\n/plugin/;\n'
                '/ {\n'
                '\tfragment@0 {\n'
                '\t\ttarget-path = "/regulators";\n'
                '\t\t__overlay__ {\n'
                '\t\t\tvreg_ov {\n'
                '\t\t\t\tregulator-name = "vreg_ov";\n'
                '\t\t\t\tregulator-min-microvolt = <1800000>;\n'
                '\t\t\t\tregulator-max-microvolt = <1800000>;\n'
                '\t\t\t};\n'
                '\t\t};\n'
                '\t};\n'
                '};\n',
                encoding="utf-8",
            )
            proc_ok = run_cli(AUDIT_SCRIPT, "--dts", str(dts), "--overlay", str(good_dtso), "--json")
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr + proc_ok.stdout)
            data_ok = json.loads(proc_ok.stdout)
            self.assertEqual(data_ok["mode"], "dtc")
            self.assertTrue(data_ok["ok"])
            self.assertGreaterEqual(data_ok["metrics"]["regulators_checked"], 2)

            # Also verify precompiled .dtbo input works with fdtoverlay
            dtbo = tdir / "good.dtbo"
            dtc_res = subprocess.run(
                [shutil.which("dtc"), "-I", "dts", "-O", "dtb", "-@", "-o", str(dtbo), str(good_dtso)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(dtc_res.returncode, 0, dtc_res.stderr)
            proc_dtbo = run_cli(AUDIT_SCRIPT, "--mode", "dtc", "--dts", str(dts), "--overlay", str(dtbo), "--json")
            self.assertEqual(proc_dtbo.returncode, 0, proc_dtbo.stderr + proc_dtbo.stdout)
            self.assertTrue(json.loads(proc_dtbo.stdout)["ok"])

            # Adversarial overlay raising critical thermal trip to 130C must fail SGL-DT-008
            bad_thermal_dtso = tdir / "bad_thermal.dtso"
            bad_thermal_dtso.write_text(
                '/dts-v1/;\n/plugin/;\n'
                '&cpu_crit {\n'
                '\ttemperature = <130000>;\n'
                '};\n',
                encoding="utf-8",
            )
            proc_unsafe = run_cli(
                AUDIT_SCRIPT, "--mode", "dtc", "--dts", str(dts), "--overlay", str(bad_thermal_dtso), "--json"
            )
            self.assertEqual(proc_unsafe.returncode, 1, proc_unsafe.stderr + proc_unsafe.stdout)
            self.assertEqual(check_by_id(json.loads(proc_unsafe.stdout), "SGL-DT-008")["status"], "FAIL")

            # Malformed .dtso must exit cleanly with code 2 (no unhandled CalledProcessError traceback)
            syntax_err_dtso = tdir / "broken.dtso"
            syntax_err_dtso.write_text("/dts-v1/;\n/plugin/;\n/ { broken = ; };\n", encoding="utf-8")
            proc_bad = run_cli(
                AUDIT_SCRIPT, "--mode", "dtc", "--dts", str(dts), "--overlay", str(syntax_err_dtso)
            )
            self.assertEqual(proc_bad.returncode, 2)
            self.assertNotIn("Traceback", proc_bad.stderr)


# ---------------------------------------------------------------------------
# 2. host/bench/sgl-hw-bench Tests
# ---------------------------------------------------------------------------

class TestSglHwBench(unittest.TestCase):
    """Test sgl-hw-bench mock collection, verify, diff, PII sanitization, and preflight guards."""

    def test_mock_collect_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "mock.json"
            proc = run_cli(BENCH_SCRIPT, "collect", "--mode", "mock", "--window", "0", "--out", str(out_json))
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertNotIn(b"\r\n", out_json.read_bytes())

            report = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(report["schema"], "sgl-hw-bench/v1")
            self.assertEqual(report["mode"], "mock")
            self.assertFalse(report["hardware_verified"])
            self.assertTrue(report["preflight"]["verified"])
            self.assertEqual(report["preflight"]["online_cpus"], list(range(12)))
            self.assertTrue(report["preflight"]["gpio65_ec_reset_reserved"])
            self.assertEqual(report["preflight"]["critical_trip_violations"], [])
            self.assertAlmostEqual(report["power"]["mean_power_w"], 7.85, places=2)
            self.assertTrue(report["sleep"]["rpmh"]["available"])
            self.assertIn("cluster0", {p["cluster"] for p in report["cpu"]["policies"].values()})
            self.assertIn("cluster1", {p["cluster"] for p in report["cpu"]["policies"].values()})
            self.assertIn("ddr_working_set", report["memory"]["bandwidth_benchmark"])
            self.assertIn("llcc_working_set", report["memory"]["bandwidth_benchmark"])
            self.assertEqual(report["nvme"]["read_benchmark"]["status"], "ok")
            self.assertEqual(report["usbc"]["port_count"], 3)
            self.assertEqual(report["audio"]["card_count"], 1)

            ver = run_cli(BENCH_SCRIPT, "verify", str(out_json), "--json")
            self.assertEqual(ver.returncode, 0, ver.stdout)
            self.assertTrue(json.loads(ver.stdout)["ok"])

    def test_top_level_mode_mock_json_flag(self):
        proc = run_cli(BENCH_SCRIPT, "--mode", "mock", "--window", "0", "--skip-mem", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["schema"], "sgl-hw-bench/v1")
        self.assertIsNone(report["memory"]["bandwidth_benchmark"])

    def test_pii_sanitization_and_verify_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            sys_r, proc_r, dbg_r, dev_r = bench_mod["populate_mock_fixture"](base)
            # Inject forbidden PII files & PII strings in read fields
            (sys_r / "class/power_supply/qcom-battmgr-bat/serial_number").write_text("SECRET-SN-999\n")
            (sys_r / "class/dmi/id/product_uuid").write_text("12345678-1234-1234-1234-123456789abc\n")
            (sys_r / "class/nvme/nvme0/model").write_text(
                "NVMe aa:bb:cc:dd:ee:ff 12345678-1234-1234-1234-123456789abc\n"
            )
            out_json = base / "sanitized.json"
            proc = run_cli(
                BENCH_SCRIPT,
                "collect",
                "--mode", "quick",
                "--window", "0",
                "--sysfs", str(sys_r),
                "--proc", str(proc_r),
                "--debugfs", str(dbg_r),
                "--dev", str(dev_r),
                "--out", str(out_json),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            text = out_json.read_text(encoding="utf-8")
            self.assertNotIn("SECRET-SN-999", text)
            self.assertNotIn("aa:bb:cc:dd:ee:ff", text)
            self.assertNotIn("12345678-1234-1234-1234-123456789abc", text)
            self.assertIn("[REDACTED-MAC]", text)
            self.assertIn("[REDACTED-UUID]", text)

            # Verify scrub_string strips home usernames and hostnames
            scrubbed = bench_mod["scrub_string"]("host=yogabox path=/home/alice/secret", "yogabox")
            self.assertNotIn("alice", scrubbed)
            self.assertNotIn("yogabox", scrubbed)
            self.assertIn("[REDACTED-USER]", scrubbed)
            self.assertIn("[REDACTED-HOST]", scrubbed)

            # Corrupt JSON with unredacted PII and verify `verify` rejects each type
            base_obj = json.loads(text)
            for label, mutator in (
                ("forbidden_key", lambda d: d.__setitem__("serial_number", "LEAK")),
                ("raw_mac", lambda d: d["nvme"]["inventory"]["controllers"][0].__setitem__("model", "aa:bb:cc:dd:ee:ff")),
                ("raw_uuid", lambda d: d["nvme"]["inventory"]["controllers"][0].__setitem__("model", "12345678-1234-1234-1234-123456789abc")),
                ("raw_home", lambda d: d["nvme"]["inventory"]["controllers"][0].__setitem__("model", "/home/alice/key")),
            ):
                with self.subTest(case=label):
                    bad = copy.deepcopy(base_obj)
                    mutator(bad)
                    bad_path = base / f"bad_{label}.json"
                    bad_path.write_text(json.dumps(bad), encoding="utf-8")
                    ver = run_cli(BENCH_SCRIPT, "verify", str(bad_path), "--json")
                    self.assertEqual(ver.returncode, 1)
                    self.assertFalse(json.loads(ver.stdout)["ok"])

    def test_preflight_guards_block_bad_gpio_cpus_and_thermals(self):
        cases = ("gpio65", "cpus18", "thermal130")
        for case in cases:
            with self.subTest(case=case):
                with tempfile.TemporaryDirectory() as tmp:
                    base = Path(tmp)
                    sys_r, proc_r, dbg_r, dev_r = bench_mod["populate_mock_fixture"](base)
                    if case == "gpio65":
                        (proc_r / "device-tree/soc@0/pinctrl@f100000/gpio-reserved-ranges").write_bytes(
                            _u32(4, 4, 10, 2, 44, 4)
                        )
                    elif case == "cpus18":
                        (sys_r / "devices/system/cpu/online").write_text("0-17\n")
                    elif case == "thermal130":
                        (sys_r / "class/thermal/thermal_zone0/trip_point_0_temp").write_text("130000\n")

                    proc = run_cli(
                        BENCH_SCRIPT,
                        "collect",
                        "--mode", "quick",
                        "--window", "0",
                        "--sysfs", str(sys_r),
                        "--proc", str(proc_r),
                        "--debugfs", str(dbg_r),
                        "--dev", str(dev_r),
                    )
                    self.assertEqual(proc.returncode, 1, f"Expected preflight failure for {case}")

                    # With --allow-non-83qr, collection proceeds marked unverified
                    proc_allow = run_cli(
                        BENCH_SCRIPT,
                        "collect",
                        "--mode", "quick",
                        "--window", "0",
                        "--allow-non-83qr",
                        "--sysfs", str(sys_r),
                        "--proc", str(proc_r),
                        "--debugfs", str(dbg_r),
                        "--dev", str(dev_r),
                        "--json",
                    )
                    self.assertEqual(proc_allow.returncode, 0, proc_allow.stderr)
                    rep = json.loads(proc_allow.stdout)
                    self.assertFalse(rep["preflight"]["verified"])
                    self.assertFalse(rep["hardware_verified"])

    def test_diff_subcommand_improved_and_strict_regression(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            p_base = tdir / "base.json"
            p_good = tdir / "good.json"
            p_bad = tdir / "bad.json"
            run_cli(BENCH_SCRIPT, "collect", "--mode", "mock", "--window", "0", "--out", str(p_base))
            base = json.loads(p_base.read_text(encoding="utf-8"))

            good = copy.deepcopy(base)
            good["power"]["mean_power_w"] = 6.20  # lower power = improved
            good["sleep"]["rpmh"]["domains"]["aosd"]["residency_pct"] = 85.0
            base["sleep"]["rpmh"]["domains"]["aosd"]["residency_pct"] = 40.0
            p_base.write_text(json.dumps(base), encoding="utf-8")
            p_good.write_text(json.dumps(good), encoding="utf-8")

            bad = copy.deepcopy(base)
            bad["power"]["mean_power_w"] = 10.50  # +33.8% power draw = regression
            p_bad.write_text(json.dumps(bad), encoding="utf-8")

            ok_diff = run_cli(BENCH_SCRIPT, "diff", str(p_base), str(p_good), "--strict", "--json")
            self.assertEqual(ok_diff.returncode, 0, ok_diff.stdout)
            self.assertEqual(json.loads(ok_diff.stdout)["regressions"], [])

            bad_diff = run_cli(BENCH_SCRIPT, "diff", str(p_base), str(p_bad), "--strict", "--json")
            self.assertEqual(bad_diff.returncode, 1)
            self.assertIn("battery_mean_power_w", json.loads(bad_diff.stdout)["regressions"])

    def test_compute_rpmh_deltas_ticks_vs_ms_low_residency(self):
        compute_rpmh = bench_mod["compute_rpmh_deltas"]
        # 10s window in 19.2 MHz ticks:
        # - aosd: 0.5% residency -> 50 ms * 19200 = 960000 ticks (previously inflated to 100%)
        # - cxsd: 0.05% residency -> 5 ms * 19200 = 96000 ticks
        # - ddrd: 0.002% residency -> 0.2 ms * 19200 = 3840 ticks (same source family as aosd)
        start_ticks = {
            "sources": ["/sys/kernel/debug/qcom_sleep_stats/aosd"],
            "domains": {
                "aosd": {"count": 10, "accumulated_duration": 1000000},
                "cxsd": {"count": 20, "accumulated_duration": 2000000},
                "ddrd": {"count": 30, "accumulated_duration": 3000000},
            },
        }
        end_ticks = {
            "sources": ["/sys/kernel/debug/qcom_sleep_stats/aosd"],
            "domains": {
                "aosd": {"count": 12, "accumulated_duration": 1960000},
                "cxsd": {"count": 21, "accumulated_duration": 2096000},
                "ddrd": {"count": 31, "accumulated_duration": 3003840},
            },
        }
        res_ticks = compute_rpmh(start_ticks, end_ticks, 10.0)
        self.assertAlmostEqual(res_ticks["domains"]["aosd"]["residency_pct"], 0.5, places=2)
        self.assertAlmostEqual(res_ticks["domains"]["cxsd"]["residency_pct"], 0.05, places=2)
        self.assertAlmostEqual(res_ticks["domains"]["ddrd"]["residency_pct"], 0.0, places=2)
        self.assertAlmostEqual(res_ticks["domains"]["ddrd"]["accumulated_delta_ms"], 0.2, places=2)

        # 10s window in milliseconds (including slight 20 ms sampling jitter at 100% sleep)
        start_ms = {
            "sources": ["/sys/power/system_sleep/stats"],
            "domains": {
                "aosd": {"count": 5, "accumulated_duration": 1000},
                "cxsd": {"count": 8, "accumulated_duration": 2000},
            },
        }
        end_ms = {
            "sources": ["/sys/power/system_sleep/stats"],
            "domains": {
                "aosd": {"count": 6, "accumulated_duration": 6000},
                "cxsd": {"count": 9, "accumulated_duration": 12020},
            },
        }
        res_ms = compute_rpmh(start_ms, end_ms, 10.0)
        self.assertAlmostEqual(res_ms["domains"]["aosd"]["residency_pct"], 50.0, places=2)
        self.assertAlmostEqual(res_ms["domains"]["cxsd"]["residency_pct"], 100.0, places=2)


# ---------------------------------------------------------------------------
# 3. host/bench/sgl-bench-compare.py Tests
# ---------------------------------------------------------------------------

class TestSglBenchCompare(unittest.TestCase):
    """Test Markdown & JSON multi-snapshot comparison in host/bench/sgl-bench-compare.py."""

    def _make_snapshot(self, *, mode: str = "battery", hw: bool = False, power_w: float = 8.0,
                       aosd: float = 40.0, ddr_mb_s: float = 22000.0, nvme_mb_s: float = 2400.0) -> dict[str, object]:
        return {
            "schema": "sgl-hw-bench/v1",
            "timestamp_utc": "2026-12-28T23:00:00Z",
            "mode": mode,
            "hardware_verified": hw,
            "preflight": {
                "verified": True,
                "online_cpus": list(range(12)),
                "gpio65_ec_reset_reserved": True,
                "board_model": "Lenovo Yoga Slim 7x Gen 11 (83QR X2E-80-100 Mahua)",
            },
            "power": {"mean_power_w": power_w, "energy_delta_power_w": power_w},
            "sleep": {
                "rpmh": {"domains": {"aosd": {"residency_pct": aosd}, "cxsd": {"residency_pct": aosd - 2.0}}},
                "cpuidle_residency_pct": {"cluster0": {"WFI": 5.0, "oryon-pc": 90.0}},
            },
            "cpu": {
                "policies": {
                    "policy0": {"cluster": "cluster0", "cur_mhz": 1900.8},
                    "policy6": {"cluster": "cluster1", "cur_mhz": 2688.0},
                },
                "utilization": {"total_busy_pct": 8.5},
            },
            "thermals": {"end": {"max_temp_c": 46.1, "cpu_max_temp_c": 46.1, "mean_temp_c": 41.6}},
            "memory": {
                "bandwidth_benchmark": {
                    "ddr_working_set": {"copy_mb_s": ddr_mb_s, "dram_traffic_mb_s": ddr_mb_s * 2.0},
                    "llcc_working_set": {"copy_mb_s": ddr_mb_s + 1500.0},
                },
                "devfreq_bwmon": [{"device": "100c400.pmu", "cur_freq_hz": 6835200000}],
            },
            "nvme": {"read_benchmark": {"read_mb_s": nvme_mb_s, "avg_chunk_latency_ms": 1.65}},
            "usbc": {"port_count": 3},
            "audio": {"card_count": 1},
        }

    def test_two_snapshot_markdown_and_strict_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            p0 = tdir / "v18.json"
            p1 = tdir / "battery_pm.json"
            p2 = tdir / "regressed.json"
            out_md = tdir / "delta.md"

            p0.write_text(json.dumps(self._make_snapshot(power_w=8.5, aosd=35.0, ddr_mb_s=22000.0)), encoding="utf-8")
            p1.write_text(json.dumps(self._make_snapshot(power_w=6.8, aosd=78.0, ddr_mb_s=25000.0)), encoding="utf-8")
            p2.write_text(json.dumps(self._make_snapshot(power_w=10.2, aosd=20.0, ddr_mb_s=18000.0)), encoding="utf-8")

            proc_ok = run_cli(
                COMPARE_SCRIPT,
                str(p0), str(p1),
                "--labels", "v1.8", "battery-pm",
                "--strict",
                "--out", str(out_md),
            )
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr + proc_ok.stdout)
            md = out_md.read_text(encoding="utf-8")
            self.assertNotIn(b"\r\n", out_md.read_bytes())
            self.assertIn("## Hardware Telemetry Delta: v1.8 vs battery-pm", md)
            self.assertIn("Battery Power (mean)", md)
            self.assertIn("Improved", md)
            self.assertIn("**Gate:** PASS", md)
            self.assertIn("hardware_verified=false", md)

            proc_fail = run_cli(
                COMPARE_SCRIPT,
                str(p0), str(p2),
                "--strict",
                "--json",
            )
            self.assertEqual(proc_fail.returncode, 1)
            j = json.loads(proc_fail.stdout)
            reg_keys = {r["key"] for r in j["strict_regressions"]}
            self.assertIn("battery_power_w", reg_keys)
            self.assertIn("rpmh_aosd_pct", reg_keys)
            self.assertIn("ram_ddr_gb_s", reg_keys)

    def test_three_snapshot_comparison_and_error_handling(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            s0 = tdir / "a.json"
            s1 = tdir / "b.json"
            s2 = tdir / "c.json"
            s0.write_text(json.dumps(self._make_snapshot(hw=True, power_w=8.0, ddr_mb_s=21000.0)), encoding="utf-8")
            s1.write_text(json.dumps(self._make_snapshot(hw=True, power_w=6.5, ddr_mb_s=21500.0)), encoding="utf-8")
            s2.write_text(json.dumps(self._make_snapshot(hw=True, power_w=6.4, ddr_mb_s=28000.0)), encoding="utf-8")

            proc = run_cli(
                COMPARE_SCRIPT,
                str(s0), str(s1), str(s2),
                "--labels", "v1.8", "battery-pm", "bwmon-perf",
                "--title", "Yoga 83QR Comparison",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("## Yoga 83QR Comparison", proc.stdout)
            self.assertIn("Δ vs v1.8", proc.stdout)
            self.assertNotIn("hardware_verified=false", proc.stdout)

            # Single file -> argparse error (exit 2)
            proc_one = run_cli(COMPARE_SCRIPT, str(s0))
            self.assertEqual(proc_one.returncode, 2)

            # Missing file -> exit 2
            proc_missing = run_cli(COMPARE_SCRIPT, str(s0), str(tdir / "missing.json"))
            self.assertEqual(proc_missing.returncode, 2)


if __name__ == "__main__":
    unittest.main()
