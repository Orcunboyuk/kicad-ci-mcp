"""Unit and real KiCad 10 integration tests for v0.2.0 features: DFM audit, netlist, ibom, patcher."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from kicad_ci_mcp.bom_html import generate_interactive_bom_html
from kicad_ci_mcp.cli import main as cli_main
from kicad_ci_mcp.dfm import audit_dfm
from kicad_ci_mcp.mcp_server import handle_mcp_request
from kicad_ci_mcp.patch import patch_schematic_properties
from kicad_ci_mcp.runner import (
    KiCadCLINotFoundError,
    export_fab_pack,
    find_kicad_cli,
    get_netlist,
    run_erc,
)

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "rc_filter"


def _has_kicad_cli() -> bool:
    try:
        find_kicad_cli()
        return True
    except KiCadCLINotFoundError:
        return False


_DEFECTIVE_PCB = """(kicad_pcb
\t(version 20260206)
\t(generator "pcbnew")
\t(generator_version "10.0")
\t(general (thickness 1.6))
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(31 "B.Cu" signal)
\t\t(44 "Edge.Cuts" user)
\t)
\t(net 0 "")
\t(net 1 "NET1")
\t(gr_rect (start 0 0) (end 40 30) (layer "Edge.Cuts") (stroke (width 0.1)))
\t(segment (start 5 5) (end 15 5) (width 0.08) (layer "F.Cu") (net 1))
\t(via (at 20 15) (size 0.35) (drill 0.25) (layers "F.Cu" "B.Cu") (net 1))
\t(footprint "MountingHole:MountingHole_3.2mm_M3"
\t\t(layer "F.Cu")
\t\t(at 20 15 0)
\t\t(property "Reference" "MH1" (at 0 0 0) (layer "F.SilkS") (effects (font (size 1.0 1.0) (thickness 0.15))))
\t\t(property "Value" "M3" (at 0 0 0) (layer "F.Fab") (effects (font (size 1.0 1.0) (thickness 0.15))))
\t\t(pad "1" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2) (layers "*.Cu" "*.Mask"))
\t)
\t(footprint "Connector:PinHeader_1x01"
\t\t(layer "F.Cu")
\t\t(at 10 15 0)
\t\t(property "Reference" "J1" (at 0 0 0) (layer "F.SilkS") (effects (font (size 0.5 0.5) (thickness 0.10))))
\t\t(property "Value" "HDR" (at 0 0 0) (layer "F.Fab"))
\t\t(pad "1" thru_hole circle (at 0 0) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask"))
\t)
\t(footprint "Resistor_SMD:R_0603"
\t\t(layer "B.Cu")
\t\t(at 10.5 15 0)
\t\t(property "Reference" "R1" (at 0 0 0) (layer "B.SilkS") (effects (font (size 1.0 1.0) (thickness 0.15))))
\t\t(property "Value" "10k" (at 0 0 0) (layer "B.Fab"))
\t\t(pad "1" smd rect (at 0 0) (size 0.8 0.8) (layers "B.Cu" "B.Paste" "B.Mask"))
\t)
\t(footprint "Resistor_SMD:R_0603"
\t\t(layer "F.Cu")
\t\t(at 55 15 0)
\t\t(property "Reference" "R1" (at 0 0 0) (layer "F.SilkS") (effects (font (size 1.0 1.0) (thickness 0.15))))
\t\t(property "Value" "10k" (at 0 0 0) (layer "F.Fab"))
\t\t(pad "1" smd rect (at 0 0) (size 0.8 0.8) (layers "F.Cu" "F.Paste" "F.Mask"))
\t)
)
"""


class TestDFMAudit(unittest.TestCase):
    def test_clean_fixture_passes_dfm(self) -> None:
        res = audit_dfm(FIXTURE_DIR, fab="jlcpcb")
        self.assertTrue(res["ok"])
        self.assertEqual(res["counts"]["error"], 0)
        self.assertEqual(res["counts"]["warning"], 0)
        self.assertEqual(res["layer_tier"], "2layer")

    def test_defective_board_catches_all_physical_and_fab_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pcb = Path(tmp) / "bad.kicad_pcb"
            pcb.write_text(_DEFECTIVE_PCB, encoding="utf-8")
            res = audit_dfm(pcb, fab="jlcpcb")

        self.assertFalse(res["ok"])
        rules_hit = {f["rule"] for f in res["findings"]}
        expected = {
            "min_track_width",
            "min_via_drill",
            "min_via_diameter",
            "min_annular_ring",
            "tht_smt_opposite_clearance",
            "mounting_hole_keepout",
            "off_board_footprint",
            "silkscreen_height",
            "silkscreen_thickness",
            "duplicate_reference",
        }
        self.assertTrue(expected.issubset(rules_hit), f"Missing rules: {expected - rules_hit}")

    def test_cli_dfm_fail_on_errors_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pcb = Path(tmp) / "bad.kicad_pcb"
            pcb.write_text(_DEFECTIVE_PCB, encoding="utf-8")
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = cli_main(["dfm", str(pcb), "--fail-on-errors", "--json"])
            self.assertEqual(rc, 2)
            data = json.loads(buf.getvalue())
            self.assertFalse(data["ok"])


class TestInteractiveBOMAndPatcher(unittest.TestCase):
    def test_generate_interactive_bom_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_html = Path(tmp) / "bom.html"
            meta = generate_interactive_bom_html(FIXTURE_DIR, out_html)
            self.assertTrue(out_html.is_file())
            self.assertEqual(meta["component_count"], 3)
            html_text = out_html.read_text(encoding="utf-8")
            self.assertIn("RC Low-Pass Filter Fixture", html_text)
            self.assertIn("100nF", html_text)
            self.assertIn("localStorage", html_text)

    def test_patch_properties_dry_run_and_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sch_copy = Path(tmp) / "rc_filter.kicad_sch"
            shutil.copy2(FIXTURE_DIR / "rc_filter.kicad_sch", sch_copy)
            before_text = sch_copy.read_text(encoding="utf-8")

            dry = patch_schematic_properties(
                sch_copy,
                {"R1": {"Value": "4.7k", "LCSC": "C17673"}},
                dry_run=True,
            )
            self.assertTrue(dry["ok"])
            self.assertFalse(dry["written"])
            self.assertEqual(dry["change_count"], 2)
            self.assertEqual(sch_copy.read_text(encoding="utf-8"), before_text)

            applied = patch_schematic_properties(
                sch_copy,
                {"R1": {"Value": "4.7k", "LCSC": "C17673"}, "C1": {"LCSC": "C49678"}},
                dry_run=False,
                backup=True,
            )
            self.assertTrue(applied["ok"])
            self.assertTrue(applied["written"])
            self.assertTrue(Path(applied["backup_file"]).is_file())
            after_text = sch_copy.read_text(encoding="utf-8")
            self.assertIn('"4.7k"', after_text)
            self.assertIn('"C17673"', after_text)
            self.assertIn('"C49678"', after_text)

    def test_mcp_audit_dfm_and_patch_dry_run(self) -> None:
        dfm_resp = handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {"name": "audit_dfm", "arguments": {"path": str(FIXTURE_DIR)}},
            }
        )
        assert dfm_resp is not None
        dfm_data = json.loads(dfm_resp["result"]["content"][0]["text"])
        self.assertTrue(dfm_data["ok"])

        patch_resp = handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "patch_properties",
                    "arguments": {
                        "path": str(FIXTURE_DIR),
                        "updates": {"R1": {"LCSC": "C17673"}},
                        "dry_run": True,
                    },
                },
            }
        )
        assert patch_resp is not None
        patch_data = json.loads(patch_resp["result"]["content"][0]["text"])
        self.assertTrue(patch_data["ok"])
        self.assertEqual(patch_data["change_count"], 1)

    def test_get_netlist_mocked_xml(self) -> None:
        sample_xml = """<?xml version="1.0" encoding="UTF-8"?>
<export version="E">
  <design><tool>Eeschema 10.0.3</tool></design>
  <components>
    <comp ref="R1"><value>1k</value><footprint>R_0805</footprint><libsource lib="Device" part="R"/></comp>
  </components>
  <nets>
    <net code="1" name="VIN" class="Default"><node ref="R1" pin="1" pintype="passive"/></net>
  </nets>
</export>"""

        def fake_run(cmd, **kwargs):
            out_idx = cmd.index("--output") + 1
            Path(cmd[out_idx]).write_text(sample_xml, encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            fake_cli = Path(tmp) / "kicad-cli"
            fake_cli.write_text("stub", encoding="utf-8")
            with mock.patch("kicad_ci_mcp.runner.subprocess.run", side_effect=fake_run):
                res = get_netlist(FIXTURE_DIR, kicad_cli=fake_cli)
        self.assertEqual(res["summary"]["component_count"], 1)
        self.assertEqual(res["summary"]["net_count"], 1)
        self.assertEqual(res["nets"][0]["name"], "VIN")


@unittest.skipUnless(_has_kicad_cli(), "kicad-cli not installed")
class TestKiCad10V02Integration(unittest.TestCase):
    def test_real_netlist_and_patched_erc_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "rc_filter"
            shutil.copytree(FIXTURE_DIR, work_dir)

            patch_res = patch_schematic_properties(
                work_dir,
                {"R1": {"Value": "2.2k", "LCSC": "C17520"}, "C1": {"LCSC": "C49678"}},
                dry_run=False,
                backup=True,
            )
            self.assertTrue(patch_res["ok"])

            erc = run_erc(work_dir)
            self.assertTrue(erc["ok"], f"Patched schematic failed ERC: {erc}")

            netlist = get_netlist(work_dir)
            self.assertEqual(netlist["summary"]["component_count"], 3)
            self.assertEqual(netlist["summary"]["net_count"], 3)
            net_names = {n["name"] for n in netlist["nets"]}
            self.assertEqual(net_names, {"GND", "VIN", "VOUT"})
            r1 = next(c for c in netlist["components"] if c["reference"] == "R1")
            self.assertEqual(r1["value"], "2.2k")
            self.assertEqual(r1["fields"]["LCSC"], "C17520")

    def test_real_fab_pack_with_ibom_and_schematic_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "fab_v02"
            res = export_fab_pack(
                FIXTURE_DIR,
                output_dir=out_dir,
                fab="jlcpcb",
                include_ibom=True,
                include_docs=True,
            )
            self.assertTrue(Path(res["ibom_html"]).is_file())
            self.assertTrue(Path(res["schematic_pdf"]).is_file())
            self.assertGreater(Path(res["schematic_pdf"]).stat().st_size, 1000)
            with zipfile.ZipFile(res["bundle_zip"]) as zf:
                names = set(zf.namelist())
                self.assertIn("rc_filter_bom.html", names)
                self.assertIn("rc_filter_schematic.pdf", names)


if __name__ == "__main__":
    unittest.main()
