"""Unit tests for MCP stdio JSON-RPC 2.0 protocol, CLI, and fab CSV normalization."""

from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kicad_ci_mcp import __version__
from kicad_ci_mcp.cli import main as cli_main
from kicad_ci_mcp.mcp_server import handle_mcp_request
from kicad_ci_mcp.runner import _normalize_bom_for_fab, _normalize_cpl_for_fab

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "rc_filter"


class TestMCPProtocol(unittest.TestCase):
    def test_initialize_ping_and_tools_list(self) -> None:
        init_resp = handle_mcp_request(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
        )
        assert init_resp is not None
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "kicad-ci-mcp")
        self.assertEqual(init_resp["result"]["serverInfo"]["version"], __version__)

        notif = handle_mcp_request(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}
        )
        self.assertIsNone(notif)

        ping_resp = handle_mcp_request({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        assert ping_resp is not None
        self.assertEqual(ping_resp["result"], {})

        tools_resp = handle_mcp_request({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        assert tools_resp is not None
        names = [t["name"] for t in tools_resp["result"]["tools"]]
        self.assertEqual(
            names,
            [
                "inspect_board",
                "run_erc",
                "run_drc",
                "export_fab_pack",
                "render_preview",
                "audit_dfm",
                "get_netlist",
                "patch_properties",
            ],
        )

    def test_mcp_inspect_board_tool_call(self) -> None:
        resp = handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "inspect_board", "arguments": {"path": str(FIXTURE_DIR)}},
            }
        )
        assert resp is not None
        self.assertNotIn("error", resp)
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertEqual(payload["kind"], "project")
        self.assertEqual(payload["pcb_summary"]["footprint_count"], 3)

    def test_mcp_errors(self) -> None:
        missing = handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "inspect_board", "arguments": {}},
            }
        )
        assert missing is not None
        self.assertTrue(missing["result"]["isError"])

        unknown_tool = handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {"name": "nonexistent_tool", "arguments": {}},
            }
        )
        assert unknown_tool is not None
        self.assertEqual(unknown_tool["error"]["code"], -32601)

        unknown_method = handle_mcp_request(
            {"jsonrpc": "2.0", "id": 7, "method": "unknown/method"}
        )
        assert unknown_method is not None
        self.assertEqual(unknown_method["error"]["code"], -32601)

    def test_stdio_subprocess_roundtrip(self) -> None:
        requests = "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "inspect_board",
                            "arguments": {"path": str(FIXTURE_DIR)},
                        },
                    }
                ),
                "{bad json",
            ]
        ) + "\n"
        env_path = str(Path(__file__).resolve().parents[1] / "src")
        env = os.environ.copy()
        env["PYTHONPATH"] = env_path
        env["PATH"] = ""
        env.pop("KICAD_CLI_PATH", None)
        proc = subprocess.run(
            [sys.executable, "-m", "kicad_ci_mcp", "mcp"],
            input=requests,
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [json.loads(line) for line in proc.stdout.strip().splitlines()]
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0]["id"], 1)
        self.assertEqual(lines[1]["id"], 2)
        self.assertEqual(lines[2]["error"]["code"], -32700)


class TestCLIAndNormalization(unittest.TestCase):
    def test_cli_inspect_json(self) -> None:
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = cli_main(["inspect", str(FIXTURE_DIR), "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["board"]["dimensions"]["width_mm"], 30.0)

    def test_cli_missing_file_returns_nonzero(self) -> None:
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = cli_main(["inspect", str(FIXTURE_DIR / "missing.kicad_pcb"), "--json"])
        self.assertEqual(rc, 1)
        data = json.loads(buf.getvalue())
        self.assertIn("error", data)

    def test_normalize_cpl_and_bom_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            raw_pos = tmp_dir / "pos.csv"
            raw_pos.write_text(
                "Ref,Val,Package,PosX,PosY,Rot,Side\n"
                '"R1","1k","R_0805",10.5,-20.0,90.0,top\n'
                '"C1","100nF","C_0805",15.0,-25.0,180.0,bottom\n',
                encoding="utf-8",
            )
            jlcpcb_cpl = tmp_dir / "cpl_jlc.csv"
            n = _normalize_cpl_for_fab(raw_pos, jlcpcb_cpl, "jlcpcb")
            self.assertEqual(n, 2)
            with jlcpcb_cpl.open("r", encoding="utf-8") as f:
                rows = list(csv.reader(f))
            self.assertEqual(rows[0], ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
            self.assertEqual(rows[1], ["R1", "10.5mm", "-20.0mm", "Top", "90.0"])
            self.assertEqual(rows[2], ["C1", "15.0mm", "-25.0mm", "Bottom", "180.0"])

            raw_bom = tmp_dir / "bom.csv"
            raw_bom.write_text(
                '"Refs","Value","Footprint","LCSC","Qty","DNP"\n'
                '"R1","1k","Resistor_SMD:R_0805","C17513","1",""\n'
                '"R2","10k","Resistor_SMD:R_0805","C17414","1","DNP"\n',
                encoding="utf-8",
            )
            fab_bom = tmp_dir / "bom_jlc.csv"
            bn = _normalize_bom_for_fab(raw_bom, fab_bom)
            self.assertEqual(bn, 1)
            with fab_bom.open("r", encoding="utf-8") as f:
                brows = list(csv.reader(f))
            self.assertEqual(brows[0], ["Comment", "Designator", "Footprint", "LCSC Part #", "Quantity"])
            self.assertEqual(brows[1], ["1k", "R1", "Resistor_SMD:R_0805", "C17513", "1"])


if __name__ == "__main__":
    unittest.main()
