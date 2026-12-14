"""Command-line interface for kicad-ci-mcp."""

from __future__ import annotations

import argparse
import json
import platform
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from . import __version__
from .dfm import audit_dfm
from .mcp_server import serve_stdio
from .patch import patch_schematic_properties
from .runner import (
    KiCadCLINotFoundError,
    KiCadCommandError,
    export_fab_pack,
    find_kicad_cli,
    get_kicad_version,
    get_netlist,
    render_preview,
    run_drc,
    run_erc,
)
from .sexpr import SExprError, inspect_board


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--kicad-cli",
        dest="kicad_cli",
        help="Optional explicit path to kicad-cli executable (overrides KICAD_CLI_PATH)",
    )
    common.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON output",
    )

    parser = argparse.ArgumentParser(
        prog="kicad-ci-mcp",
        description="Zero-dependency KiCad 10 CLI & MCP server for inspection, ERC/DRC, fab-packs, and renders.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")

    # inspect
    p_ins = sub.add_parser("inspect", parents=[common], help="Inspect .kicad_pcb / .kicad_sch / project")
    p_ins.add_argument("path", help="Path to .kicad_pcb, .kicad_sch, .kicad_pro, or directory")
    p_ins.add_argument("--max-components", type=int, default=200)
    p_ins.add_argument("--max-nets", type=int, default=200)

    # erc
    p_erc = sub.add_parser("erc", parents=[common], help="Run KiCad schematic ERC")
    p_erc.add_argument("path", help="Path to .kicad_sch, .kicad_pro, or project directory")
    p_erc.add_argument("--output-dir", type=Path, help="Keep raw ERC JSON report in this directory")
    p_erc.add_argument("--no-severity-all", action="store_true", help="Do not pass --severity-all")
    p_erc.add_argument("--max-violations", type=int, default=100)
    p_erc.add_argument("--fail-on-errors", action="store_true", help="Exit 2 if ERC errors exist")
    p_erc.add_argument("--fail-on-warnings", action="store_true", help="Exit 2 if ERC errors or warnings exist")

    # drc
    p_drc = sub.add_parser("drc", parents=[common], help="Run KiCad PCB DRC")
    p_drc.add_argument("path", help="Path to .kicad_pcb, .kicad_pro, or project directory")
    p_drc.add_argument("--output-dir", type=Path, help="Keep raw DRC JSON report in this directory")
    p_drc.add_argument("--no-schematic-parity", action="store_true", help="Skip schematic parity check")
    p_drc.add_argument("--no-refill-zones", action="store_true", help="Skip refilling copper zones")
    p_drc.add_argument("--no-severity-all", action="store_true", help="Do not pass --severity-all")
    p_drc.add_argument("--max-violations", type=int, default=100)
    p_drc.add_argument("--fail-on-errors", action="store_true", help="Exit 2 if DRC errors/unconnected exist")
    p_drc.add_argument("--fail-on-warnings", action="store_true", help="Exit 2 if any DRC issue exists")

    # fab-pack
    p_fab = sub.add_parser("fab-pack", parents=[common], help="Export JLCPCB/PCBWay Gerber + Drill + BOM + CPL")
    p_fab.add_argument("path", help="Path to .kicad_pcb, .kicad_pro, or project directory")
    p_fab.add_argument("--out", "-o", type=Path, required=True, help="Output directory")
    p_fab.add_argument("--fab", choices=["jlcpcb", "pcbway", "generic"], default="jlcpcb")
    p_fab.add_argument("--no-bom", action="store_true", help="Skip BOM export")
    p_fab.add_argument("--no-cpl", action="store_true", help="Skip pick-and-place CPL export")
    p_fab.add_argument("--no-ibom", action="store_true", help="Skip interactive HTML BOM generation")
    p_fab.add_argument("--include-docs", action="store_true", help="Include schematic PDF in fab bundle")
    p_fab.add_argument("--layers", help="Comma-separated Gerber layers override")

    # dfm
    p_dfm = sub.add_parser("dfm", parents=[common], help="Run pure-Python physical & DFM audit")
    p_dfm.add_argument("path", help="Path to .kicad_pcb, .kicad_pro, or project directory")
    p_dfm.add_argument("--fab", choices=["jlcpcb", "pcbway", "generic"], default="jlcpcb")
    p_dfm.add_argument("--tht-smt-clearance", type=float, default=1.5, help="Opposite-layer THT-SMT clearance (mm)")
    p_dfm.add_argument("--max-findings", type=int, default=100)
    p_dfm.add_argument("--fail-on-errors", action="store_true", help="Exit 2 if DFM errors exist")
    p_dfm.add_argument("--fail-on-warnings", action="store_true", help="Exit 2 if DFM errors or warnings exist")

    # netlist
    p_net = sub.add_parser("netlist", parents=[common], help="Export authoritative schematic netlist JSON")
    p_net.add_argument("path", help="Path to .kicad_sch, .kicad_pro, or project directory")
    p_net.add_argument("--max-components", type=int, default=200)
    p_net.add_argument("--max-nets", type=int, default=200)

    # patch
    p_pat = sub.add_parser("patch", parents=[common], help="Surgically patch .kicad_sch component properties")
    p_pat.add_argument("path", help="Path to .kicad_sch, .kicad_pro, or project directory")
    p_pat.add_argument(
        "--set",
        dest="sets",
        action="append",
        required=True,
        metavar="REF:PROP=VALUE",
        help="Property assignment (repeatable), e.g. --set R1:LCSC=C17673 --set R1:Value=4.7k",
    )
    p_pat.add_argument("--dry-run", action="store_true", help="Preview changes without modifying disk")
    p_pat.add_argument("--no-backup", action="store_true", help="Do not create .bak backup before writing")

    # render
    p_ren = sub.add_parser("render", parents=[common], help="Render SVG or 3D PNG/JPEG preview")
    p_ren.add_argument("path", help="Path to .kicad_pcb, .kicad_sch, .kicad_pro, or directory")
    p_ren.add_argument("--out", "-o", type=Path, required=True, help="Output file (or dir for sch_svg)")
    p_ren.add_argument("--kind", choices=["auto", "pcb_svg", "pcb_3d", "sch_svg"], default="auto")
    p_ren.add_argument("--side", choices=["top", "bottom", "left", "right", "front", "back"], default="top")
    p_ren.add_argument("--quality", choices=["basic", "high"], default="basic")
    p_ren.add_argument("--width", type=int, default=1600)
    p_ren.add_argument("--height", type=int, default=900)
    p_ren.add_argument("--layers", help="Comma-separated layers for pcb_svg")
    p_ren.add_argument("--perspective", action="store_true", help="Enable perspective + floor for pcb_3d")

    # doctor
    sub.add_parser("doctor", parents=[common], help="Check Python and kicad-cli availability")

    # mcp
    sub.add_parser("mcp", parents=[common], help="Start MCP JSON-RPC 2.0 stdio server")
    return parser


def _print_json(data: Dict[str, Any]) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _print_inspect_human(data: Dict[str, Any]) -> None:
    kind = data.get("kind")
    if kind == "project":
        print(f"Project: {data.get('pcb_file')} + {data.get('schematic_file')}")
        board = data.get("board") or {}
        dims = board.get("dimensions") or {}
        if dims:
            print(f"  Board: {dims['width_mm']} x {dims['height_mm']} mm, {board.get('copper_layer_count')} copper layers ({', '.join(board.get('copper_layers', []))})")
        ps = data.get("pcb_summary") or {}
        ss = data.get("schematic_summary") or {}
        print(f"  PCB: {ps.get('footprint_count')} footprints ({ps.get('smd_count')} SMD, {ps.get('tht_count')} THT), {ps.get('net_count')} nets, {ps.get('track_segment_count')} tracks, {ps.get('via_count')} vias")
        print(f"  Schematic: {ss.get('component_count')} components, {ss.get('sheet_count')} sub-sheets, {ss.get('named_net_count')} named labels")
    elif kind == "pcb":
        print(f"PCB: {data.get('file')}")
        board = data.get("board") or {}
        dims = board.get("dimensions") or {}
        if dims:
            print(f"  Board: {dims['width_mm']} x {dims['height_mm']} mm, {board.get('copper_layer_count')} copper layers")
        ps = data.get("summary") or {}
        print(f"  Summary: {ps.get('footprint_count')} footprints, {ps.get('net_count')} nets, {ps.get('track_segment_count')} tracks, {ps.get('via_count')} vias")
    else:
        print(f"Schematic: {data.get('file')}")
        ss = data.get("summary") or {}
        print(f"  Summary: {ss.get('component_count')} components, {ss.get('sheet_count')} sub-sheets, {ss.get('named_net_count')} named labels")


def main(argv: Optional[Sequence[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = _build_parser()
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    if not args.command:
        parser.print_help()
        return 0

    kicad_cli = getattr(args, "kicad_cli", None)
    as_json = bool(getattr(args, "as_json", False))

    if args.command == "mcp":
        return serve_stdio(kicad_cli=kicad_cli)

    try:
        if args.command == "doctor":
            info: Dict[str, Any] = {
                "kicad_ci_mcp_version": __version__,
                "python": platform.python_version(),
                "platform": platform.platform(),
            }
            try:
                cli_path = find_kicad_cli(kicad_cli)
                info["kicad_cli_found"] = True
                info["kicad_cli_path"] = str(cli_path)
                info["kicad_cli_version"] = get_kicad_version(cli_path)
            except KiCadCLINotFoundError as exc:
                info["kicad_cli_found"] = False
                info["error"] = str(exc)
            if as_json:
                _print_json(info)
            else:
                print(f"kicad-ci-mcp {__version__} (Python {info['python']})")
                if info["kicad_cli_found"]:
                    print(f"kicad-cli: {info['kicad_cli_path']} (v{info['kicad_cli_version']})")
                else:
                    print(f"kicad-cli: NOT FOUND ({info['error']})")
            return 0 if info["kicad_cli_found"] else 1

        if args.command == "inspect":
            res = inspect_board(
                args.path,
                max_components=args.max_components,
                max_nets=args.max_nets,
            )
            if as_json:
                _print_json(res)
            else:
                _print_inspect_human(res)
            return 0

        if args.command == "erc":
            res = run_erc(
                args.path,
                output_dir=args.output_dir,
                severity_all=not args.no_severity_all,
                max_violations=args.max_violations,
                kicad_cli=kicad_cli,
            )
            if as_json:
                _print_json(res)
            else:
                s = res["summary"]
                print(f"ERC ({res['schematic_file']}): errors={s['error_count']}, warnings={s['warning_count']}, total={s['total_violations']}")
            if args.fail_on_warnings and not res["passed"]:
                return 2
            if args.fail_on_errors and not res["ok"]:
                return 2
            return 0

        if args.command == "drc":
            res = run_drc(
                args.path,
                output_dir=args.output_dir,
                schematic_parity=not args.no_schematic_parity,
                refill_zones=not args.no_refill_zones,
                severity_all=not args.no_severity_all,
                max_violations=args.max_violations,
                kicad_cli=kicad_cli,
            )
            if as_json:
                _print_json(res)
            else:
                s = res["summary"]
                print(
                    f"DRC ({res['pcb_file']}): errors={s['error_count']}, warnings={s['warning_count']}, "
                    f"unconnected={s['unconnected_count']}, parity={s['schematic_parity_count']}"
                )
            if args.fail_on_warnings and not res["passed"]:
                return 2
            if args.fail_on_errors and not res["ok"]:
                return 2
            return 0

        if args.command == "fab-pack":
            res = export_fab_pack(
                args.path,
                output_dir=args.out,
                fab=args.fab,
                include_bom=not args.no_bom,
                include_cpl=not args.no_cpl,
                include_ibom=not args.no_ibom,
                include_docs=bool(args.include_docs),
                layers=args.layers,
                kicad_cli=kicad_cli,
            )
            if as_json:
                _print_json(res)
            else:
                print(f"Fab pack ({res['fab']}): {res['bundle_zip']}")
                print(f"  Gerbers ZIP: {res['gerbers_zip']} ({res['gerber_file_count']} files)")
                if "cpl_fab_csv" in res:
                    print(f"  CPL CSV: {res['cpl_fab_csv']} ({res.get('cpl_component_count')} parts)")
                if "bom_fab_csv" in res:
                    print(f"  BOM CSV: {res['bom_fab_csv']} ({res.get('bom_line_count')} lines)")
                if "ibom_html" in res:
                    print(f"  Interactive BOM: {res['ibom_html']} ({res.get('ibom_group_count')} groups)")
                if "schematic_pdf" in res:
                    print(f"  Schematic PDF: {res['schematic_pdf']}")
            return 0

        if args.command == "dfm":
            res = audit_dfm(
                args.path,
                fab=args.fab,
                tht_smt_clearance_mm=args.tht_smt_clearance,
                max_findings=args.max_findings,
            )
            if as_json:
                _print_json(res)
            else:
                c = res["counts"]
                print(
                    f"DFM ({res['fab']} {res['layer_tier']}): errors={c['error']}, "
                    f"warnings={c['warning']}, info={c['info']}"
                )
            if args.fail_on_warnings and (res["counts"]["error"] > 0 or res["counts"]["warning"] > 0):
                return 2
            if args.fail_on_errors and not res["ok"]:
                return 2
            return 0

        if args.command == "netlist":
            res = get_netlist(
                args.path,
                max_components=args.max_components,
                max_nets=args.max_nets,
                kicad_cli=kicad_cli,
            )
            if as_json:
                _print_json(res)
            else:
                s = res["summary"]
                print(
                    f"Netlist ({res['schematic_file']}): {s['component_count']} components, "
                    f"{s['net_count']} nets ({s['unconnected_net_count']} unconnected)"
                )
            return 0

        if args.command == "patch":
            updates: Dict[str, Dict[str, str]] = {}
            for spec in args.sets:
                if ":" not in spec or "=" not in spec:
                    raise ValueError(f"Invalid --set format '{spec}'. Expected REF:PROP=VALUE.")
                ref_part, rest = spec.split(":", 1)
                prop_name, prop_val = rest.split("=", 1)
                updates.setdefault(ref_part.strip(), {})[prop_name.strip()] = prop_val
            res = patch_schematic_properties(
                args.path,
                updates,
                dry_run=args.dry_run,
                backup=not args.no_backup,
            )
            if as_json:
                _print_json(res)
            else:
                mode = "DRY-RUN" if res["dry_run"] else "PATCHED"
                print(f"{mode} ({res['schematic_file']}): {res['change_count']} change(s)")
            return 0 if res["ok"] else 1

        if args.command == "render":
            res = render_preview(
                args.path,
                output_path=args.out,
                kind=args.kind,
                side=args.side,
                quality=args.quality,
                width=args.width,
                height=args.height,
                layers=args.layers,
                perspective=args.perspective,
                kicad_cli=kicad_cli,
            )
            if as_json:
                _print_json(res)
            else:
                print(f"Rendered ({res['kind']}): {', '.join(res['output_files'])}")
            return 0

    except (
        FileNotFoundError,
        ValueError,
        SExprError,
        KiCadCLINotFoundError,
        KiCadCommandError,
    ) as exc:
        if as_json:
            _print_json({"error": str(exc)})
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0
