"""Zero-dependency MCP (Model Context Protocol) JSON-RPC 2.0 stdio server for kicad-ci-mcp."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from . import __version__
from .dfm import audit_dfm
from .patch import patch_schematic_properties
from .runner import (
    KiCadCLINotFoundError,
    KiCadCommandError,
    export_fab_pack,
    get_netlist,
    render_preview,
    run_drc,
    run_erc,
)
from .sexpr import SExprError, inspect_board

PROTOCOL_VERSION = "2024-11-05"


def _tool_schemas() -> List[Dict[str, Any]]:
    return [
        {
            "name": "inspect_board",
            "description": (
                "Parse a KiCad .kicad_pcb, .kicad_sch, .kicad_pro file or project directory "
                "using a pure-Python S-expression parser (no kicad-cli required) and return "
                "context-friendly JSON (board dimensions, copper layers, component/footprint summaries, "
                "nets, and hierarchical sheets)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to .kicad_pcb, .kicad_sch, .kicad_pro, or KiCad project directory.",
                    },
                    "max_components": {
                        "type": "integer",
                        "description": "Max components/footprints to include in response (default 200).",
                        "default": 200,
                    },
                    "max_nets": {
                        "type": "integer",
                        "description": "Max nets/labels to include in response (default 200).",
                        "default": 200,
                    },
                },
                "required": ["path"],
            },
        },
        {
            "name": "run_erc",
            "description": (
                "Run KiCad Electrical Rules Check (kicad-cli sch erc) and return a compact JSON "
                "summary with error/warning counts and truncated violation details."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to .kicad_sch, .kicad_pro, or KiCad project directory.",
                    },
                    "output_dir": {
                        "type": "string",
                        "description": "Optional directory to keep the full raw ERC JSON report.",
                    },
                    "severity_all": {
                        "type": "boolean",
                        "description": "Include all severities (errors, warnings, exclusions). Default true.",
                        "default": True,
                    },
                    "max_violations": {
                        "type": "integer",
                        "description": "Max violation entries to return in response (default 100).",
                        "default": 100,
                    },
                },
                "required": ["path"],
            },
        },
        {
            "name": "run_drc",
            "description": (
                "Run KiCad Design Rules Check (kicad-cli pcb drc) with optional schematic parity "
                "and zone refill, returning a compact JSON summary of violations, unconnected items, "
                "and schematic parity discrepancies."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to .kicad_pcb, .kicad_pro, or KiCad project directory.",
                    },
                    "output_dir": {
                        "type": "string",
                        "description": "Optional directory to keep the full raw DRC JSON report.",
                    },
                    "schematic_parity": {
                        "type": "boolean",
                        "description": "Check parity between PCB and schematic (default true).",
                        "default": True,
                    },
                    "refill_zones": {
                        "type": "boolean",
                        "description": "Refill copper zones before running DRC (default true).",
                        "default": True,
                    },
                    "severity_all": {
                        "type": "boolean",
                        "description": "Include all severities (default true).",
                        "default": True,
                    },
                    "max_violations": {
                        "type": "integer",
                        "description": "Max items per category to return (default 100).",
                        "default": 100,
                    },
                },
                "required": ["path"],
            },
        },
        {
            "name": "export_fab_pack",
            "description": (
                "Export a manufacturing package (Gerbers, Excellon drill files, normalized BOM and "
                "CPL/pick-and-place CSVs, and ZIP archives) tailored for JLCPCB, PCBWay, or generic fabs."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to .kicad_pcb, .kicad_pro, or KiCad project directory.",
                    },
                    "output_dir": {
                        "type": "string",
                        "description": "Destination directory for exported Gerbers, CSVs, and ZIP bundles.",
                    },
                    "fab": {
                        "type": "string",
                        "enum": ["jlcpcb", "pcbway", "generic"],
                        "description": "Target PCB fab house formatting preset (default 'jlcpcb').",
                        "default": "jlcpcb",
                    },
                    "include_bom": {
                        "type": "boolean",
                        "description": "Export BOM CSV if sibling .kicad_sch exists (default true).",
                        "default": True,
                    },
                    "include_cpl": {
                        "type": "boolean",
                        "description": "Export pick-and-place CPL CSV (default true).",
                        "default": True,
                    },
                    "include_ibom": {
                        "type": "boolean",
                        "description": "Generate pure-Python offline interactive HTML BOM checklist (default true).",
                        "default": True,
                    },
                    "include_docs": {
                        "type": "boolean",
                        "description": "Export schematic PDF via kicad-cli and include in bundle ZIP (default false).",
                        "default": False,
                    },
                    "layers": {
                        "type": "string",
                        "description": "Optional comma-separated Gerber layer list override.",
                    },
                },
                "required": ["path", "output_dir"],
            },
        },
        {
            "name": "render_preview",
            "description": (
                "Render a visual preview via kicad-cli: PCB 2D vector SVG (pcb_svg), "
                "3D board PNG/JPEG render (pcb_3d), or schematic SVG (sch_svg)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to .kicad_pcb, .kicad_sch, .kicad_pro, or project directory.",
                    },
                    "output_path": {
                        "type": "string",
                        "description": "Output file path (or directory for sch_svg).",
                    },
                    "kind": {
                        "type": "string",
                        "enum": ["auto", "pcb_svg", "pcb_3d", "sch_svg"],
                        "description": "Render mode (default 'auto' inferred from output extension/input).",
                        "default": "auto",
                    },
                    "side": {
                        "type": "string",
                        "enum": ["top", "bottom", "left", "right", "front", "back"],
                        "description": "Camera side for pcb_3d (default 'top').",
                        "default": "top",
                    },
                    "quality": {
                        "type": "string",
                        "enum": ["basic", "high"],
                        "description": "Render quality for pcb_3d (default 'basic').",
                        "default": "basic",
                    },
                    "width": {
                        "type": "integer",
                        "description": "Image width in pixels for pcb_3d (default 1600).",
                        "default": 1600,
                    },
                    "height": {
                        "type": "integer",
                        "description": "Image height in pixels for pcb_3d (default 900).",
                        "default": 900,
                    },
                    "layers": {
                        "type": "string",
                        "description": "Comma-separated layer list for pcb_svg.",
                    },
                    "perspective": {
                        "type": "boolean",
                        "description": "Enable perspective + floor + isometric angle for pcb_3d.",
                        "default": False,
                    },
                },
                "required": ["path", "output_path"],
            },
        },
        {
            "name": "audit_dfm",
            "description": (
                "Run pure-Python physical, mechanical, and manufacturing DFM checks (no kicad-cli needed): "
                "fab min track/via/annular-ring limits (JLCPCB/PCBWay/generic), cross-layer THT vs opposite-layer "
                "SMT pad collisions, mounting hole hardware keepout intrusions, off-board footprints, "
                "silkscreen readability, duplicate references, and BOM/LCSC/DNP readiness."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to .kicad_pcb, .kicad_pro, or KiCad project directory.",
                    },
                    "fab": {
                        "type": "string",
                        "enum": ["jlcpcb", "pcbway", "generic"],
                        "description": "Target fab capability baseline (default 'jlcpcb').",
                        "default": "jlcpcb",
                    },
                    "tht_smt_clearance_mm": {
                        "type": "number",
                        "description": "Min clearance in mm between THT pads and opposite-side SMD pads (default 1.5).",
                        "default": 1.5,
                    },
                    "max_findings": {
                        "type": "integer",
                        "description": "Max DFM findings to return (default 100).",
                        "default": 100,
                    },
                },
                "required": ["path"],
            },
        },
        {
            "name": "get_netlist",
            "description": (
                "Export and parse the authoritative KiCad schematic netlist (resolving hierarchical sheets, "
                "multi-unit symbols, and power nets) into compact JSON via kicad-cli."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to .kicad_sch, .kicad_pro, or KiCad project directory.",
                    },
                    "max_components": {
                        "type": "integer",
                        "description": "Max components to return (default 200).",
                        "default": 200,
                    },
                    "max_nets": {
                        "type": "integer",
                        "description": "Max nets to return (default 200).",
                        "default": 200,
                    },
                },
                "required": ["path"],
            },
        },
        {
            "name": "patch_properties",
            "description": (
                "Surgically update or add component properties (Value, Footprint, LCSC, MPN, Manufacturer, "
                "Datasheet, Description, DNP) in a .kicad_sch file while preserving formatting, UUIDs, and "
                "S-expression validity (with optional dry_run and automatic .bak backup)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to .kicad_sch, .kicad_pro, or KiCad project directory.",
                    },
                    "updates": {
                        "type": "object",
                        "description": "Mapping of {reference: {property_name: new_value}}, e.g. {\"R1\": {\"LCSC\": \"C17673\"}}.",
                    },
                    "dry_run": {
                        "type": "boolean",
                        "description": "If true, preview changes without modifying disk (default false).",
                        "default": False,
                    },
                    "backup": {
                        "type": "boolean",
                        "description": "Create a .bak backup file before writing (default true).",
                        "default": True,
                    },
                },
                "required": ["path", "updates"],
            },
        },
    ]


def _text_result(payload: Any) -> Dict[str, Any]:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": text}]}


def _error_result(message: str) -> Dict[str, Any]:
    return {"isError": True, "content": [{"type": "text", "text": message}]}


def handle_mcp_request(
    req: Dict[str, Any],
    *,
    kicad_cli: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    """Handle one JSON-RPC 2.0 MCP message; return None for notifications."""
    if not isinstance(req, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request: expected JSON object"},
        }
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}

    if method == "notifications/initialized" or req_id is None:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "kicad-ci-mcp", "version": __version__},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": _tool_schemas()}}

    if method == "tools/call":
        tool_name = params.get("name")
        args = params.get("arguments") or {}

        try:
            if tool_name == "inspect_board":
                res = inspect_board(
                    args["path"],
                    max_components=int(args.get("max_components", 200)),
                    max_nets=int(args.get("max_nets", 200)),
                )
                return {"jsonrpc": "2.0", "id": req_id, "result": _text_result(res)}

            if tool_name == "run_erc":
                res = run_erc(
                    args["path"],
                    output_dir=args.get("output_dir"),
                    severity_all=bool(args.get("severity_all", True)),
                    max_violations=int(args.get("max_violations", 100)),
                    kicad_cli=kicad_cli,
                )
                return {"jsonrpc": "2.0", "id": req_id, "result": _text_result(res)}

            if tool_name == "run_drc":
                res = run_drc(
                    args["path"],
                    output_dir=args.get("output_dir"),
                    schematic_parity=bool(args.get("schematic_parity", True)),
                    refill_zones=bool(args.get("refill_zones", True)),
                    severity_all=bool(args.get("severity_all", True)),
                    max_violations=int(args.get("max_violations", 100)),
                    kicad_cli=kicad_cli,
                )
                return {"jsonrpc": "2.0", "id": req_id, "result": _text_result(res)}

            if tool_name == "export_fab_pack":
                res = export_fab_pack(
                    args["path"],
                    output_dir=args["output_dir"],
                    fab=str(args.get("fab", "jlcpcb")),
                    include_bom=bool(args.get("include_bom", True)),
                    include_cpl=bool(args.get("include_cpl", True)),
                    include_ibom=bool(args.get("include_ibom", True)),
                    include_docs=bool(args.get("include_docs", False)),
                    layers=args.get("layers"),
                    kicad_cli=kicad_cli,
                )
                return {"jsonrpc": "2.0", "id": req_id, "result": _text_result(res)}

            if tool_name == "render_preview":
                res = render_preview(
                    args["path"],
                    output_path=args["output_path"],
                    kind=str(args.get("kind", "auto")),
                    side=str(args.get("side", "top")),
                    quality=str(args.get("quality", "basic")),
                    width=int(args.get("width", 1600)),
                    height=int(args.get("height", 900)),
                    layers=args.get("layers"),
                    perspective=bool(args.get("perspective", False)),
                    kicad_cli=kicad_cli,
                )
                return {"jsonrpc": "2.0", "id": req_id, "result": _text_result(res)}

            if tool_name == "audit_dfm":
                res = audit_dfm(
                    args["path"],
                    fab=str(args.get("fab", "jlcpcb")),
                    tht_smt_clearance_mm=float(args.get("tht_smt_clearance_mm", 1.5)),
                    max_findings=int(args.get("max_findings", 100)),
                )
                return {"jsonrpc": "2.0", "id": req_id, "result": _text_result(res)}

            if tool_name == "get_netlist":
                res = get_netlist(
                    args["path"],
                    max_components=int(args.get("max_components", 200)),
                    max_nets=int(args.get("max_nets", 200)),
                    kicad_cli=kicad_cli,
                )
                return {"jsonrpc": "2.0", "id": req_id, "result": _text_result(res)}

            if tool_name == "patch_properties":
                updates = args["updates"]
                if not isinstance(updates, dict):
                    raise ValueError("`updates` must be an object mapping references to property dicts.")
                res = patch_schematic_properties(
                    args["path"],
                    updates,
                    dry_run=bool(args.get("dry_run", False)),
                    backup=bool(args.get("backup", True)),
                )
                return {"jsonrpc": "2.0", "id": req_id, "result": _text_result(res)}

            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
            }
        except KeyError as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": _error_result(f"Missing required argument: {exc}"),
            }
        except (
            FileNotFoundError,
            ValueError,
            SExprError,
            KiCadCLINotFoundError,
            KiCadCommandError,
        ) as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": _error_result(str(exc)),
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio(*, kicad_cli: Optional[Union[str, Path]] = None) -> int:
    """Run blocking line-delimited JSON-RPC 2.0 MCP server on stdin/stdout."""
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except json.JSONDecodeError as exc:
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            sys.stdout.write(json.dumps(err_resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue

        resp = handle_mcp_request(req, kicad_cli=kicad_cli)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0
