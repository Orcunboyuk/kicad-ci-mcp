"""Unit and optional KiCad integration tests for kicad_ci_mcp.runner."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from kicad_ci_mcp.runner import (
    KiCadCLINotFoundError,
    export_fab_pack,
    find_kicad_cli,
    render_preview,
    run_drc,
    run_erc,
)

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "rc_filter"


def _has_real_kicad() -> bool:
    try:
        find_kicad_cli()
        return True
    except KiCadCLINotFoundError:
        return False


class RunnerMockTests(unittest.TestCase):
    def test_find_kicad_cli_via_env_var(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_cli = Path(tmp) / "kicad-cli"
            fake_cli.write_text("#!/bin/sh\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"KICAD_CLI_PATH": str(fake_cli)}):
                self.assertEqual(find_kicad_cli(), fake_cli)

    def test_find_kicad_cli_raises_when_missing(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch("kicad_ci_mcp.runner.shutil.which", return_value=None):
                with mock.patch("pathlib.Path.is_file", return_value=False):
                    with self.assertRaises(KiCadCLINotFoundError):
                        find_kicad_cli()

    def test_run_erc_parses_json_summary(self) -> None:
        erc_payload = {
            "kicad_version": "10.0.3",
            "sheets": [
                {
                    "path": "/",
                    "violations": [
                        {"type": "pin_not_connected", "severity": "warning", "description": "Pin not connected", "items": []},
                        {"type": "power_pin_not_driven", "severity": "error", "description": "Input power pin not driven", "items": []},
                    ],
                }
            ],
        }

        def fake_run(cmd, **kwargs):
            out_idx = cmd.index("--output") + 1
            Path(cmd[out_idx]).write_text(json.dumps(erc_payload), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            fake_cli = Path(tmp) / "kicad-cli"
            fake_cli.write_text("stub", encoding="utf-8")
            with mock.patch("kicad_ci_mcp.runner.subprocess.run", side_effect=fake_run):
                res = run_erc(FIXTURE_DIR, kicad_cli=fake_cli)

        self.assertFalse(res["ok"])
        self.assertFalse(res["passed"])
        self.assertEqual(res["summary"]["error_count"], 1)
        self.assertEqual(res["summary"]["warning_count"], 1)
        self.assertEqual(res["kicad_version"], "10.0.3")

    def test_run_drc_parses_violations_unconnected_and_parity(self) -> None:
        drc_payload = {
            "kicad_version": "10.0.3",
            "violations": [{"type": "clearance", "severity": "warning", "description": "Track clearance", "items": []}],
            "unconnected_items": [{"type": "unconnected_items", "severity": "error", "description": "Unconnected", "items": []}],
            "schematic_parity": [],
        }

        def fake_run(cmd, **kwargs):
            out_idx = cmd.index("--output") + 1
            Path(cmd[out_idx]).write_text(json.dumps(drc_payload), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            fake_cli = Path(tmp) / "kicad-cli"
            fake_cli.write_text("stub", encoding="utf-8")
            with mock.patch("kicad_ci_mcp.runner.subprocess.run", side_effect=fake_run):
                res = run_drc(FIXTURE_DIR, kicad_cli=fake_cli)

        self.assertFalse(res["ok"])
        self.assertEqual(res["summary"]["warning_count"], 1)
        self.assertEqual(res["summary"]["unconnected_count"], 1)

    def test_export_fab_pack_jlcpcb_normalization_and_zip(self) -> None:
        def fake_run(cmd, **kwargs):
            out_idx = cmd.index("--output") + 1
            target = Path(cmd[out_idx])
            if "gerbers" in cmd:
                target.mkdir(parents=True, exist_ok=True)
                (target / "rc_filter-F_Cu.gtl").write_text("G04 test*\n", encoding="utf-8")
                (target / "rc_filter-Edge_Cuts.gm1").write_text("G04 edge*\n", encoding="utf-8")
            elif "drill" in cmd:
                target.mkdir(parents=True, exist_ok=True)
                (target / "rc_filter.drl").write_text("M48\n", encoding="utf-8")
            elif "pos" in cmd:
                target.write_text(
                    'Ref,Val,Package,PosX,PosY,Rot,Side\n"R1","330","R_0805",115.0,-110.0,90.0,top\n"C1","100nF","C_0603",120.0,-110.0,0.0,bottom\n',
                    encoding="utf-8",
                )
            elif "bom" in cmd:
                target.write_text(
                    '"Refs","Value","Footprint","Qty","DNP"\n"R1","330","Resistor_SMD:R_0805","1",""\n"R2","10k","Resistor_SMD:R_0805","1","DNP"\n',
                    encoding="utf-8",
                )
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            fake_cli = Path(tmp) / "kicad-cli"
            fake_cli.write_text("stub", encoding="utf-8")
            out_dir = Path(tmp) / "fab_out"
            with mock.patch("kicad_ci_mcp.runner.subprocess.run", side_effect=fake_run):
                res = export_fab_pack(FIXTURE_DIR, output_dir=out_dir, fab="jlcpcb", kicad_cli=fake_cli)

            self.assertEqual(res["gerber_file_count"], 3)
            self.assertEqual(res["cpl_component_count"], 2)
            self.assertEqual(res["bom_line_count"], 1)  # R2 DNP filtered out
            cpl_text = Path(res["cpl_fab_csv"]).read_text(encoding="utf-8")
            self.assertIn("Designator,Mid X,Mid Y,Layer,Rotation", cpl_text)
            self.assertIn("R1,115.0mm,-110.0mm,Top,90.0", cpl_text)
            self.assertIn("C1,120.0mm,-110.0mm,Bottom,0.0", cpl_text)
            with zipfile.ZipFile(res["bundle_zip"]) as zf:
                names = zf.namelist()
                self.assertIn("rc_filter_gerbers.zip", names)
                self.assertIn("rc_filter_cpl_jlcpcb.csv", names)
                self.assertIn("rc_filter_bom_jlcpcb.csv", names)

    def test_render_preview_auto_detects_modes(self) -> None:
        def fake_run(cmd, **kwargs):
            out_idx = cmd.index("--output") + 1
            target = Path(cmd[out_idx])
            if "sch" in cmd:
                target.mkdir(parents=True, exist_ok=True)
                (target / "rc_filter.svg").write_text("<svg/>", encoding="utf-8")
            else:
                target.write_text("<svg/>", encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            fake_cli = Path(tmp) / "kicad-cli"
            fake_cli.write_text("stub", encoding="utf-8")
            with mock.patch("kicad_ci_mcp.runner.subprocess.run", side_effect=fake_run):
                svg = render_preview(FIXTURE_DIR, output_path=Path(tmp) / "b.svg", kicad_cli=fake_cli)
                png = render_preview(FIXTURE_DIR, output_path=Path(tmp) / "b.png", perspective=True, kicad_cli=fake_cli)
                sch = render_preview(FIXTURE_DIR / "rc_filter.kicad_sch", output_path=Path(tmp) / "sch_svg", kicad_cli=fake_cli)

            self.assertEqual(svg["kind"], "pcb_svg")
            self.assertEqual(png["kind"], "pcb_3d")
            self.assertEqual(sch["kind"], "sch_svg")


@unittest.skipUnless(_has_real_kicad(), "kicad-cli not installed in environment")
class RealKiCadIntegrationTests(unittest.TestCase):
    def test_end_to_end_real_kicad_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            erc = run_erc(FIXTURE_DIR, output_dir=out / "erc")
            self.assertTrue(erc["ok"])
            drc = run_drc(FIXTURE_DIR, output_dir=out / "drc")
            self.assertTrue(drc["ok"])
            fab = export_fab_pack(FIXTURE_DIR, output_dir=out / "fab", fab="jlcpcb")
            self.assertTrue(Path(fab["bundle_zip"]).is_file())
            svg = render_preview(FIXTURE_DIR, output_path=out / "rc_filter.svg")
            self.assertTrue(Path(svg["output_files"][0]).is_file())


if __name__ == "__main__":
    unittest.main()
