"""Unit tests for pure-Python KiCad S-expression parser and inspector."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from kicad_ci_mcp.sexpr import SExprError, inspect_board, inspect_pcb, inspect_schematic, parse_sexpr

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "rc_filter"


class SExprTests(unittest.TestCase):
    def test_parse_sexpr_handles_quotes_and_escapes(self) -> None:
        src = '(kicad_pcb (version 20260206) (note "hello \\"world\\""))'
        parsed = parse_sexpr(src)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0][0], "kicad_pcb")
        self.assertEqual(parsed[0][2][1], 'hello "world"')

    def test_parse_sexpr_raises_on_unbalanced_parens(self) -> None:
        with self.assertRaises(SExprError):
            parse_sexpr("(kicad_pcb (version 1)")
        with self.assertRaises(SExprError):
            parse_sexpr("(kicad_pcb))")

    def test_inspect_rc_filter_project_fixture(self) -> None:
        data = inspect_board(FIXTURE_DIR)
        self.assertEqual(data["kind"], "project")
        self.assertEqual(data["board"]["dimensions"]["width_mm"], 30.0)
        self.assertEqual(data["board"]["dimensions"]["height_mm"], 20.0)
        self.assertEqual(data["board"]["copper_layers"], ["F.Cu", "B.Cu"])
        self.assertEqual(data["pcb_summary"]["footprint_count"], 3)
        self.assertEqual(data["pcb_summary"]["smd_count"], 2)
        self.assertEqual(data["pcb_summary"]["tht_count"], 1)
        self.assertEqual(data["pcb_summary"]["net_count"], 3)
        self.assertEqual(data["pcb_summary"]["track_segment_count"], 8)
        refs = [f["reference"] for f in data["footprints"]]
        self.assertEqual(refs, ["C1", "J1", "R1"])
        self.assertEqual(data["schematic_summary"]["component_count"], 3)
        self.assertEqual(data["schematic_summary"]["named_net_count"], 3)

    def test_inspect_legacy_kicad_numeric_nets_and_fp_text(self) -> None:
        pcb_text = """(kicad_pcb (version 20231120) (generator "pcbnew")
          (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
          (net 0 "")
          (net 1 "GND")
          (net 2 "+3V3")
          (gr_line (start 0 0) (end 50 0) (layer "Edge.Cuts"))
          (gr_line (start 50 0) (end 50 40) (layer "Edge.Cuts"))
          (gr_line (start 50 40) (end 0 40) (layer "Edge.Cuts"))
          (gr_line (start 0 40) (end 0 0) (layer "Edge.Cuts"))
          (footprint "Connector:PinHeader" (layer "F.Cu") (at 10 20 90)
            (fp_text reference "J1" (at 0 0) (layer "F.SilkS"))
            (fp_text value "Conn_01x02" (at 0 2) (layer "F.Fab"))
            (attr through_hole dnp)
            (pad "1" thru_hole rect (at 0 0) (size 1.7 1.7) (net 1 "GND"))
            (pad "2" thru_hole oval (at 2.54 0) (size 1.7 1.7) (net 2 "+3V3"))
          )
          (via (at 15 20) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1))
        )"""
        with tempfile.TemporaryDirectory() as tmp:
            pcb = Path(tmp) / "legacy.kicad_pcb"
            pcb.write_text(pcb_text, encoding="utf-8")
            res = inspect_pcb(pcb)
            self.assertEqual(res["board"]["dimensions"]["width_mm"], 50.0)
            self.assertEqual(res["board"]["dimensions"]["height_mm"], 40.0)
            self.assertEqual(res["summary"]["tht_count"], 1)
            self.assertEqual(res["summary"]["dnp_count"], 1)
            self.assertEqual(res["summary"]["via_count"], 1)
            self.assertEqual(res["summary"]["net_count"], 2)
            self.assertEqual(res["footprints"][0]["reference"], "J1")
            self.assertTrue(res["footprints"][0]["dnp"])
            self.assertEqual(res["footprints"][0]["nets"], ["GND", "+3V3"])

    def test_inspect_schematic_power_symbols_and_sheets(self) -> None:
        sch_text = """(kicad_sch (version 20260306) (generator "eeschema")
          (symbol (lib_id "power:GND") (at 10 10 0)
            (property "Reference" "#PWR01")
            (property "Value" "GND")
          )
          (symbol (lib_id "Device:C") (at 20 20 0)
            (property "Reference" "C1")
            (property "Value" "100nF")
            (property "Footprint" "Capacitor_SMD:C_0603")
          )
          (sheet (at 50 50) (size 20 15)
            (property "Sheetname" "PowerStage")
            (property "Sheetfile" "power.kicad_sch")
          )
          (global_label "SDA" (at 30 30 0))
        )"""
        with tempfile.TemporaryDirectory() as tmp:
            sch = Path(tmp) / "top.kicad_sch"
            sch.write_text(sch_text, encoding="utf-8")
            res = inspect_schematic(sch)
            self.assertEqual(res["summary"]["component_count"], 1)
            self.assertEqual(res["summary"]["power_symbol_count"], 1)
            self.assertEqual(res["summary"]["sheet_count"], 1)
            self.assertEqual(res["sheets"][0]["name"], "PowerStage")
            self.assertIn("GND", res["nets"]["power_rails"])
            self.assertIn("SDA", res["nets"]["global_labels"])


if __name__ == "__main__":
    unittest.main()
