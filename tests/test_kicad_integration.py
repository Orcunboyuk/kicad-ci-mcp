"""Integration tests executed against an installed KiCad 10+ kicad-cli binary."""

from __future__ import annotations

import csv
import io
import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from kicad_ci_mcp.cli import main as cli_main
from kicad_ci_mcp.mcp_server import handle_mcp_request
from kicad_ci_mcp.runner import (
    KiCadCLINotFoundError,
    export_fab_pack,
    find_kicad_cli,
    get_kicad_version,
    render_preview,
    run_drc,
    run_erc,
)

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "rc_filter"


def _has_kicad_cli() -> bool:
    try:
        find_kicad_cli()
        return True
    except KiCadCLINotFoundError:
        return False


@unittest.skipUnless(_has_kicad_cli(), "kicad-cli binary not installed in environment")
class TestKiCadIntegration(unittest.TestCase):
    def test_doctor_and_version(self) -> None:
        version = get_kicad_version()
        self.assertTrue(len(version) > 0)
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = cli_main(["doctor", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertTrue(data["kicad_cli_found"])

    def test_erc_and_drc_clean_fixture(self) -> None:
        erc = run_erc(FIXTURE_DIR / "rc_filter.kicad_sch")
        self.assertEqual(erc["kind"], "erc")
        self.assertTrue(erc["ok"])
        self.assertEqual(erc["summary"]["error_count"], 0)

        drc = run_drc(FIXTURE_DIR / "rc_filter.kicad_pcb")
        self.assertEqual(drc["kind"], "drc")
        self.assertTrue(drc["ok"])
        self.assertEqual(drc["summary"]["error_count"], 0)
        self.assertEqual(drc["summary"]["unconnected_count"], 0)
        self.assertEqual(drc["summary"]["schematic_parity_count"], 0)

    def test_drc_detects_unconnected_violation_and_ci_gate_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            for ext in (".kicad_pcb", ".kicad_sch", ".kicad_pro"):
                shutil.copy2(FIXTURE_DIR / f"rc_filter{ext}", tmp_dir / f"rc_filter{ext}")
            pcb_copy = tmp_dir / "rc_filter.kicad_pcb"
            # Remove one track segment so net VIN becomes unconnected
            text = pcb_copy.read_text(encoding="utf-8")
            broken = text.replace('(start 106 107.46)', '(start 108 107.46)', 1)
            pcb_copy.write_text(broken, encoding="utf-8")

            drc = run_drc(pcb_copy)
            self.assertFalse(drc["ok"])
            self.assertGreater(drc["summary"]["unconnected_count"], 0)

            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = cli_main(["drc", str(pcb_copy), "--fail-on-errors", "--json"])
            self.assertEqual(rc, 2)

    def test_export_fab_pack_jlcpcb_and_pcbway(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_jlc = Path(tmp) / "jlc"
            res = export_fab_pack(FIXTURE_DIR, output_dir=out_jlc, fab="jlcpcb")
            self.assertGreaterEqual(res["gerber_file_count"], 10)
            self.assertEqual(res["cpl_component_count"], 3)
            self.assertEqual(res["bom_line_count"], 3)
            gerbers_zip = Path(res["gerbers_zip"])
            bundle_zip = Path(res["bundle_zip"])
            self.assertTrue(gerbers_zip.is_file())
            self.assertTrue(bundle_zip.is_file())

            with zipfile.ZipFile(gerbers_zip, "r") as zf:
                names = zf.namelist()
            self.assertTrue(any(n.endswith(".gtl") for n in names))
            self.assertTrue(any(n.endswith(".gbl") for n in names))
            self.assertTrue(any(n.endswith(".gm1") for n in names))
            self.assertTrue(any(n.endswith(".drl") for n in names))

            with Path(res["cpl_fab_csv"]).open("r", encoding="utf-8") as f:
                cpl_rows = list(csv.reader(f))
            self.assertEqual(cpl_rows[0], ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
            self.assertEqual(len(cpl_rows), 4)

            out_way = Path(tmp) / "pcbway"
            res_way = export_fab_pack(FIXTURE_DIR, output_dir=out_way, fab="pcbway")
            self.assertTrue(Path(res_way["bundle_zip"]).is_file())

    def test_render_preview_svg_and_png(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pcb_svg = render_preview(FIXTURE_DIR, output_path=tmp_dir / "board.svg", kind="pcb_svg")
            svg_path = Path(pcb_svg["output_files"][0])
            self.assertTrue(svg_path.is_file())
            self.assertIn("<svg", svg_path.read_text(encoding="utf-8", errors="replace"))

            pcb_png = render_preview(
                FIXTURE_DIR,
                output_path=tmp_dir / "board.png",
                kind="pcb_3d",
                width=400,
                height=300,
            )
            png_path = Path(pcb_png["output_files"][0])
            self.assertTrue(png_path.is_file())
            self.assertTrue(png_path.read_bytes().startswith(b"\x89PNG"))

            sch_svg = render_preview(FIXTURE_DIR, output_path=tmp_dir / "sch", kind="sch_svg")
            self.assertTrue(len(sch_svg["output_files"]) >= 1)
            self.assertTrue(Path(sch_svg["output_files"][0]).is_file())

    def test_mcp_calls_all_kicad_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            for tool_name, arguments in [
                ("run_erc", {"path": str(FIXTURE_DIR)}),
                ("run_drc", {"path": str(FIXTURE_DIR)}),
                ("export_fab_pack", {"path": str(FIXTURE_DIR), "output_dir": str(tmp_dir / "fab")}),
                (
                    "render_preview",
                    {"path": str(FIXTURE_DIR), "output_path": str(tmp_dir / "preview.svg")},
                ),
            ]:
                resp = handle_mcp_request(
                    {
                        "jsonrpc": "2.0",
                        "id": tool_name,
                        "method": "tools/call",
                        "params": {"name": tool_name, "arguments": arguments},
                    }
                )
                assert resp is not None
                self.assertFalse(resp["result"].get("isError", False), msg=resp)
                payload = json.loads(resp["result"]["content"][0]["text"])
                self.assertIn("kind", payload)


if __name__ == "__main__":
    unittest.main()
