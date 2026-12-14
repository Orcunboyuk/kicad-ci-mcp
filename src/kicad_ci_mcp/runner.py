"""KiCad 10 CLI wrapper for ERC, DRC, manufacturing fab-packs, and visual renders."""

from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from .bom_html import generate_interactive_bom_html
from .sexpr import _find_project_files, inspect_pcb


class KiCadCLINotFoundError(FileNotFoundError):
    """Raised when `kicad-cli` cannot be located."""


class KiCadCommandError(RuntimeError):
    """Raised when `kicad-cli` fails to execute or returns invalid output."""


_DEFAULT_SVG_LAYERS = "F.Cu,B.Cu,F.Silkscreen,B.Silkscreen,Edge.Cuts"
_STANDARD_NON_CU_FAB_LAYERS = [
    "F.Paste",
    "B.Paste",
    "F.Silkscreen",
    "B.Silkscreen",
    "F.Mask",
    "B.Mask",
    "Edge.Cuts",
]


def find_kicad_cli(explicit_path: Optional[Union[str, Path]] = None) -> Path:
    """Locate `kicad-cli` binary from explicit arg, env var, PATH, or standard install dirs."""
    candidates: List[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path))
    env_path = os.environ.get("KICAD_CLI_PATH")
    if env_path:
        candidates.append(Path(env_path))

    for cand in candidates:
        if cand.is_file():
            return cand
        raise KiCadCLINotFoundError(f"Configured kicad-cli path does not exist: {cand}")

    which = shutil.which("kicad-cli") or shutil.which("kicad-cli.exe")
    if which:
        return Path(which)

    platform_defaults = [
        Path(r"C:\Program Files\KiCad\10.0\bin\kicad-cli.exe"),
        Path(r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe"),
        Path(r"C:\Program Files\KiCad\8.0\bin\kicad-cli.exe"),
        Path(r"C:\Program Files (x86)\KiCad\10.0\bin\kicad-cli.exe"),
        Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"),
        Path("/usr/bin/kicad-cli"),
        Path("/usr/local/bin/kicad-cli"),
    ]
    for p in platform_defaults:
        if p.is_file():
            return p

    raise KiCadCLINotFoundError(
        "Could not find `kicad-cli`. Install KiCad 8/9/10 or set KICAD_CLI_PATH."
    )


def get_kicad_version(kicad_cli: Optional[Union[str, Path]] = None) -> str:
    """Return the version string reported by `kicad-cli --version`."""
    cli_bin = find_kicad_cli(kicad_cli)
    proc = _run_kicad([str(cli_bin), "--version"])
    return proc.stdout.strip() or proc.stderr.strip()


def _run_kicad(
    cmd: Sequence[str],
    *,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    try:
        proc = subprocess.run(
            list(cmd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise KiCadCLINotFoundError(f"kicad-cli executable not found: {cmd[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise KiCadCommandError(f"kicad-cli timed out after {timeout}s: {' '.join(cmd)}") from exc

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise KiCadCommandError(
            f"kicad-cli exited with code {proc.returncode}: {detail or 'no output'}"
        )
    return proc


def _resolve_target(
    input_path: Union[str, Path],
    *,
    require_pcb: bool = False,
    require_sch: bool = False,
) -> Tuple[Optional[Path], Optional[Path]]:
    target = Path(input_path)
    if not target.exists():
        raise FileNotFoundError(f"KiCad input not found: {target}")
    pcb_path, sch_path = _find_project_files(target)
    if require_pcb and pcb_path is None:
        raise FileNotFoundError(f"No .kicad_pcb file found for: {target}")
    if require_sch and sch_path is None:
        raise FileNotFoundError(f"No .kicad_sch file found for: {target}")
    return pcb_path, sch_path


def _compact_violation(v: Dict[str, Any], *, sheet: Optional[str] = None) -> Dict[str, Any]:
    items = []
    for it in (v.get("items") or [])[:4]:
        entry: Dict[str, Any] = {"description": it.get("description", "")}
        if "pos" in it and isinstance(it["pos"], dict):
            entry["pos"] = it["pos"]
        items.append(entry)
    out: Dict[str, Any] = {
        "type": v.get("type", ""),
        "severity": v.get("severity", "error"),
        "description": v.get("description", ""),
        "items": items,
    }
    if sheet is not None:
        out["sheet"] = sheet
    return out


def run_erc(
    input_path: Union[str, Path],
    *,
    output_dir: Optional[Union[str, Path]] = None,
    severity_all: bool = True,
    max_violations: int = 100,
    kicad_cli: Optional[Union[str, Path]] = None,
    timeout: int = 120,
) -> Dict[str, Any]:
    """Run KiCad ERC (`kicad-cli sch erc --format json`) and return structured summary."""
    _, sch_path = _resolve_target(input_path, require_sch=True)
    assert sch_path is not None
    cli_bin = find_kicad_cli(kicad_cli)

    temp_ctx: Optional[tempfile.TemporaryDirectory[str]] = None
    if output_dir is not None:
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        report_path = out_dir / f"{sch_path.stem}_erc.json"
    else:
        temp_ctx = tempfile.TemporaryDirectory(prefix="kicad_ci_erc_")
        report_path = Path(temp_ctx.name) / "erc.json"

    try:
        cmd = [str(cli_bin), "sch", "erc", "--format", "json", "--units", "mm"]
        if severity_all:
            cmd.append("--severity-all")
        cmd.extend(["--output", str(report_path), str(sch_path)])
        _run_kicad(cmd, timeout=timeout)
        raw = json.loads(report_path.read_text(encoding="utf-8", errors="replace"))
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()

    all_violations: List[Dict[str, Any]] = []
    error_count = 0
    warning_count = 0
    exclusion_count = 0
    sheets = raw.get("sheets") or []
    for sh in sheets:
        sh_path = sh.get("path", "/")
        for v in sh.get("violations") or []:
            sev = str(v.get("severity", "error")).lower()
            if sev == "error":
                error_count += 1
            elif sev == "warning":
                warning_count += 1
            elif sev == "exclusion":
                exclusion_count += 1
            all_violations.append(_compact_violation(v, sheet=sh_path))

    result: Dict[str, Any] = {
        "kind": "erc",
        "schematic_file": str(sch_path),
        "kicad_version": raw.get("kicad_version", ""),
        "ok": error_count == 0,
        "passed": error_count == 0 and warning_count == 0,
        "summary": {
            "sheet_count": len(sheets),
            "error_count": error_count,
            "warning_count": warning_count,
            "exclusion_count": exclusion_count,
            "total_violations": len(all_violations),
        },
        "violations": all_violations[:max_violations],
        "violations_truncated": len(all_violations) > max_violations,
    }
    if output_dir is not None:
        result["report_path"] = str(report_path)
    return result


def run_drc(
    input_path: Union[str, Path],
    *,
    output_dir: Optional[Union[str, Path]] = None,
    schematic_parity: bool = True,
    refill_zones: bool = True,
    severity_all: bool = True,
    max_violations: int = 100,
    kicad_cli: Optional[Union[str, Path]] = None,
    timeout: int = 120,
) -> Dict[str, Any]:
    """Run KiCad DRC (`kicad-cli pcb drc --format json`) and return structured summary."""
    pcb_path, _ = _resolve_target(input_path, require_pcb=True)
    assert pcb_path is not None
    cli_bin = find_kicad_cli(kicad_cli)

    temp_ctx: Optional[tempfile.TemporaryDirectory[str]] = None
    if output_dir is not None:
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        report_path = out_dir / f"{pcb_path.stem}_drc.json"
    else:
        temp_ctx = tempfile.TemporaryDirectory(prefix="kicad_ci_drc_")
        report_path = Path(temp_ctx.name) / "drc.json"

    try:
        cmd = [str(cli_bin), "pcb", "drc", "--format", "json", "--units", "mm"]
        if schematic_parity:
            cmd.append("--schematic-parity")
        if refill_zones:
            cmd.append("--refill-zones")
        if severity_all:
            cmd.append("--severity-all")
        cmd.extend(["--output", str(report_path), str(pcb_path)])
        _run_kicad(cmd, timeout=timeout)
        raw = json.loads(report_path.read_text(encoding="utf-8", errors="replace"))
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()

    violations: List[Dict[str, Any]] = []
    error_count = 0
    warning_count = 0
    exclusion_count = 0
    for v in raw.get("violations") or []:
        sev = str(v.get("severity", "error")).lower()
        if sev == "error":
            error_count += 1
        elif sev == "warning":
            warning_count += 1
        elif sev == "exclusion":
            exclusion_count += 1
        violations.append(_compact_violation(v))

    unconnected_raw = raw.get("unconnected_items") or []
    unconnected = [_compact_violation(v) for v in unconnected_raw]

    parity_raw = raw.get("schematic_parity") or []
    parity = [_compact_violation(v) for v in parity_raw]
    parity_errors = sum(
        1 for v in parity_raw if str(v.get("severity", "error")).lower() == "error"
    )

    total_issues = len(violations) + len(unconnected) + len(parity)
    result: Dict[str, Any] = {
        "kind": "drc",
        "pcb_file": str(pcb_path),
        "kicad_version": raw.get("kicad_version", ""),
        "ok": error_count == 0 and len(unconnected) == 0 and parity_errors == 0,
        "passed": total_issues == 0,
        "summary": {
            "error_count": error_count,
            "warning_count": warning_count,
            "exclusion_count": exclusion_count,
            "unconnected_count": len(unconnected),
            "schematic_parity_count": len(parity),
            "total_issues": total_issues,
        },
        "violations": violations[:max_violations],
        "violations_truncated": len(violations) > max_violations,
        "unconnected_items": unconnected[:max_violations],
        "unconnected_truncated": len(unconnected) > max_violations,
        "schematic_parity": parity[:max_violations],
        "parity_truncated": len(parity) > max_violations,
    }
    if output_dir is not None:
        result["report_path"] = str(report_path)
    return result


def _normalize_cpl_for_fab(raw_csv: Path, out_csv: Path, fab: str) -> int:
    """Convert KiCad POS CSV (`Ref,Val,Package,PosX,PosY,Rot,Side`) to JLCPCB/PCBWay CPL CSV."""
    rows_written = 0
    with raw_csv.open("r", encoding="utf-8", errors="replace", newline="") as fin:
        reader = csv.DictReader(fin)
        with out_csv.open("w", encoding="utf-8", newline="") as fout:
            writer = csv.writer(fout)
            if fab == "jlcpcb":
                writer.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
            else:
                writer.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation", "Value", "Package"])

            for row in reader:
                ref = (row.get("Ref") or "").strip()
                if not ref:
                    continue
                side_raw = (row.get("Side") or "").strip().lower()
                layer = "Bottom" if side_raw in ("bottom", "back", "b.cu") else "Top"
                pos_x = (row.get("PosX") or "0").strip()
                pos_y = (row.get("PosY") or "0").strip()
                rot = (row.get("Rot") or "0").strip()
                if fab == "jlcpcb":
                    writer.writerow([ref, f"{pos_x}mm", f"{pos_y}mm", layer, rot])
                else:
                    writer.writerow(
                        [
                            ref,
                            f"{pos_x}mm",
                            f"{pos_y}mm",
                            layer,
                            rot,
                            (row.get("Val") or "").strip(),
                            (row.get("Package") or "").strip(),
                        ]
                    )
                rows_written += 1
    return rows_written


def _normalize_bom_for_fab(raw_csv: Path, out_csv: Path) -> int:
    """Convert KiCad BOM CSV (`Refs,Value,Footprint,Qty,DNP,...`) to JLCPCB/PCBWay BOM CSV."""
    rows_written = 0
    with raw_csv.open("r", encoding="utf-8", errors="replace", newline="") as fin:
        reader = csv.DictReader(fin)
        with out_csv.open("w", encoding="utf-8", newline="") as fout:
            writer = csv.writer(fout)
            writer.writerow(["Comment", "Designator", "Footprint", "LCSC Part #", "Quantity"])
            for row in reader:
                refs = (row.get("Refs") or row.get("Reference") or "").strip()
                val = (row.get("Value") or "").strip()
                fp = (row.get("Footprint") or "").strip()
                qty = (row.get("Qty") or row.get("Quantity") or "1").strip()
                lcsc = (
                    row.get("LCSC")
                    or row.get("LCSC Part #")
                    or row.get("LCSC Part")
                    or row.get("JLCPCB")
                    or row.get("MPN")
                    or ""
                ).strip()
                dnp = (row.get("DNP") or "").strip().lower()
                if not refs or dnp in ("dnp", "yes", "true", "1"):
                    continue
                writer.writerow([val, refs, fp, lcsc, qty])
                rows_written += 1
    return rows_written


def export_fab_pack(
    input_path: Union[str, Path],
    *,
    output_dir: Union[str, Path],
    fab: str = "jlcpcb",
    include_bom: bool = True,
    include_cpl: bool = True,
    include_ibom: bool = True,
    include_docs: bool = False,
    layers: Optional[str] = None,
    kicad_cli: Optional[Union[str, Path]] = None,
    timeout: int = 120,
) -> Dict[str, Any]:
    """Generate Gerber + Excellon drill + optional BOM & CPL + ZIP bundle for JLCPCB/PCBWay."""
    fab_norm = fab.lower().strip()
    if fab_norm not in ("jlcpcb", "pcbway", "generic"):
        raise ValueError(f"Unsupported fab target '{fab}'. Expected: jlcpcb, pcbway, generic.")

    pcb_path, sch_path = _resolve_target(input_path, require_pcb=True)
    assert pcb_path is not None
    cli_bin = find_kicad_cli(kicad_cli)

    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    gerber_dir = out_root / "gerbers"
    gerber_dir.mkdir(parents=True, exist_ok=True)

    # Determine copper layers automatically unless explicitly overridden
    if layers:
        layer_list = layers
    else:
        try:
            pcb_info = inspect_pcb(pcb_path, max_components=0, max_nets=0)
            cu_layers = pcb_info.get("board", {}).get("copper_layers") or ["F.Cu", "B.Cu"]
        except Exception:
            cu_layers = ["F.Cu", "B.Cu"]
        layer_list = ",".join([*cu_layers, *_STANDARD_NON_CU_FAB_LAYERS])

    # 1. Gerbers
    _run_kicad(
        [
            str(cli_bin),
            "pcb",
            "export",
            "gerbers",
            "--layers",
            layer_list,
            "--subtract-soldermask",
            "--use-drill-file-origin",
            "--output",
            str(gerber_dir),
            str(pcb_path),
        ],
        timeout=timeout,
    )

    # 2. Excellon Drill
    _run_kicad(
        [
            str(cli_bin),
            "pcb",
            "export",
            "drill",
            "--format",
            "excellon",
            "--excellon-units",
            "mm",
            "--drill-origin",
            "plot",
            "--output",
            str(gerber_dir),
            str(pcb_path),
        ],
        timeout=timeout,
    )

    gerber_files = sorted(p for p in gerber_dir.iterdir() if p.is_file())
    gerbers_zip = out_root / f"{pcb_path.stem}_gerbers.zip"
    with zipfile.ZipFile(gerbers_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for gf in gerber_files:
            zf.write(gf, arcname=gf.name)

    generated_files: Dict[str, Any] = {
        "gerbers_dir": str(gerber_dir),
        "gerbers_zip": str(gerbers_zip),
        "gerber_file_count": len(gerber_files),
    }

    # 3. CPL / Pick-and-Place
    if include_cpl:
        cpl_raw = out_root / f"{pcb_path.stem}_pos_raw.csv"
        _run_kicad(
            [
                str(cli_bin),
                "pcb",
                "export",
                "pos",
                "--format",
                "csv",
                "--units",
                "mm",
                "--side",
                "both",
                "--use-drill-file-origin",
                "--exclude-dnp",
                "--output",
                str(cpl_raw),
                str(pcb_path),
            ],
            timeout=timeout,
        )
        generated_files["cpl_raw_csv"] = str(cpl_raw)
        if fab_norm in ("jlcpcb", "pcbway"):
            cpl_fab = out_root / f"{pcb_path.stem}_cpl_{fab_norm}.csv"
            cpl_rows = _normalize_cpl_for_fab(cpl_raw, cpl_fab, fab_norm)
            generated_files["cpl_fab_csv"] = str(cpl_fab)
            generated_files["cpl_component_count"] = cpl_rows

    # 4. BOM
    if include_bom and sch_path is not None:
        bom_raw = out_root / f"{sch_path.stem}_bom_raw.csv"
        _run_kicad(
            [
                str(cli_bin),
                "sch",
                "export",
                "bom",
                "--exclude-dnp",
                "--output",
                str(bom_raw),
                str(sch_path),
            ],
            timeout=timeout,
        )
        generated_files["bom_raw_csv"] = str(bom_raw)
        if fab_norm in ("jlcpcb", "pcbway"):
            bom_fab = out_root / f"{sch_path.stem}_bom_{fab_norm}.csv"
            bom_rows = _normalize_bom_for_fab(bom_raw, bom_fab)
            generated_files["bom_fab_csv"] = str(bom_fab)
            generated_files["bom_line_count"] = bom_rows
    elif include_bom:
        generated_files["bom_skipped_reason"] = "No sibling .kicad_sch file found."

    # 4b. Pure-Python offline Interactive HTML BOM
    if include_ibom:
        try:
            ibom_path = out_root / f"{pcb_path.stem}_bom.html"
            ibom_meta = generate_interactive_bom_html(pcb_path, ibom_path)
            generated_files["ibom_html"] = ibom_meta["html_path"]
            generated_files["ibom_group_count"] = ibom_meta["group_count"]
        except Exception as exc:
            generated_files["ibom_skipped_reason"] = str(exc)

    # 4c. Optional Schematic PDF documentation
    if include_docs and sch_path is not None:
        sch_pdf = out_root / f"{sch_path.stem}_schematic.pdf"
        _run_kicad(
            [
                str(cli_bin),
                "sch",
                "export",
                "pdf",
                "--output",
                str(sch_pdf),
                str(sch_path),
            ],
            timeout=timeout,
        )
        generated_files["schematic_pdf"] = str(sch_pdf)

    # 5. Combined manufacturing bundle
    bundle_zip = out_root / f"{pcb_path.stem}_fab_pack_{fab_norm}.zip"
    with zipfile.ZipFile(bundle_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(gerbers_zip, arcname=gerbers_zip.name)
        for key in (
            "cpl_raw_csv",
            "cpl_fab_csv",
            "bom_raw_csv",
            "bom_fab_csv",
            "ibom_html",
            "schematic_pdf",
        ):
            if key in generated_files:
                fp = Path(generated_files[key])
                zf.write(fp, arcname=fp.name)

    generated_files["bundle_zip"] = str(bundle_zip)

    return {
        "kind": "fab_pack",
        "fab": fab_norm,
        "pcb_file": str(pcb_path),
        "schematic_file": str(sch_path) if sch_path else None,
        "layers": layer_list.split(","),
        "output_dir": str(out_root),
        **generated_files,
    }


def render_preview(
    input_path: Union[str, Path],
    *,
    output_path: Union[str, Path],
    kind: str = "auto",
    side: str = "top",
    quality: str = "basic",
    width: int = 1600,
    height: int = 900,
    layers: Optional[str] = None,
    perspective: bool = False,
    rotate: Optional[str] = None,
    kicad_cli: Optional[Union[str, Path]] = None,
    timeout: int = 180,
) -> Dict[str, Any]:
    """Render PCB (SVG or 3D PNG/JPEG) or schematic (SVG) visual preview via `kicad-cli`."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    cli_bin = find_kicad_cli(kicad_cli)

    pcb_path, sch_path = _resolve_target(input_path)
    chosen_kind = kind.lower().strip()
    if chosen_kind == "auto":
        ext = out.suffix.lower()
        target_str = str(input_path).lower()
        if ext in (".png", ".jpg", ".jpeg"):
            chosen_kind = "pcb_3d"
        elif target_str.endswith(".kicad_sch"):
            chosen_kind = "sch_svg"
        elif pcb_path is not None:
            chosen_kind = "pcb_svg"
        else:
            chosen_kind = "sch_svg"

    if chosen_kind == "pcb_svg":
        if pcb_path is None:
            raise FileNotFoundError(f"No .kicad_pcb found for PCB SVG render: {input_path}")
        layer_str = layers or _DEFAULT_SVG_LAYERS
        _run_kicad(
            [
                str(cli_bin),
                "pcb",
                "export",
                "svg",
                "--mode-single",
                "--fit-page-to-board",
                "--exclude-drawing-sheet",
                "--layers",
                layer_str,
                "--output",
                str(out),
                str(pcb_path),
            ],
            timeout=timeout,
        )
        return {
            "kind": "pcb_svg",
            "source_file": str(pcb_path),
            "output_files": [str(out)],
            "layers": layer_str.split(","),
        }

    if chosen_kind == "pcb_3d":
        if pcb_path is None:
            raise FileNotFoundError(f"No .kicad_pcb found for 3D render: {input_path}")
        cmd = [
            str(cli_bin),
            "pcb",
            "render",
            "--side",
            side,
            "--quality",
            quality,
            "--width",
            str(width),
            "--height",
            str(height),
            "--output",
            str(out),
        ]
        if perspective:
            cmd.extend(["--perspective", "--floor", "--rotate", rotate or "-45,0,45"])
        elif rotate:
            cmd.extend(["--rotate", rotate])
        cmd.append(str(pcb_path))
        _run_kicad(cmd, timeout=timeout)
        return {
            "kind": "pcb_3d",
            "source_file": str(pcb_path),
            "output_files": [str(out)],
            "side": side,
            "quality": quality,
            "width": width,
            "height": height,
        }

    if chosen_kind == "sch_svg":
        if sch_path is None:
            raise FileNotFoundError(f"No .kicad_sch found for schematic SVG render: {input_path}")
        svg_dir = out if out.suffix == "" else out.parent
        svg_dir.mkdir(parents=True, exist_ok=True)
        before = set(svg_dir.glob("*.svg"))
        _run_kicad(
            [
                str(cli_bin),
                "sch",
                "export",
                "svg",
                "--output",
                str(svg_dir),
                str(sch_path),
            ],
            timeout=timeout,
        )
        after = set(svg_dir.glob("*.svg"))
        created = sorted(str(p) for p in (after - before) or after)
        return {
            "kind": "sch_svg",
            "source_file": str(sch_path),
            "output_dir": str(svg_dir),
            "output_files": created,
        }

    raise ValueError(f"Unsupported render kind '{kind}'. Expected: auto, pcb_svg, pcb_3d, sch_svg.")


def get_netlist(
    input_path: Union[str, Path],
    *,
    max_components: int = 200,
    max_nets: int = 200,
    kicad_cli: Optional[Union[str, Path]] = None,
    timeout: int = 120,
) -> Dict[str, Any]:
    """Export and parse the authoritative KiCad schematic netlist via `kicad-cli sch export netlist`.

    Resolves hierarchical sheets, multi-unit symbols, and power labels accurately into
    context-friendly JSON.
    """
    _, sch_path = _resolve_target(input_path, require_sch=True)
    assert sch_path is not None
    cli_bin = find_kicad_cli(kicad_cli)

    with tempfile.TemporaryDirectory(prefix="kicad_ci_netlist_") as tmpdir:
        xml_path = Path(tmpdir) / f"{sch_path.stem}_netlist.xml"
        _run_kicad(
            [
                str(cli_bin),
                "sch",
                "export",
                "netlist",
                "--format",
                "kicadxml",
                "--output",
                str(xml_path),
                str(sch_path),
            ],
            timeout=timeout,
        )
        if not xml_path.is_file():
            raise KiCadCommandError(f"kicad-cli did not create netlist XML: {xml_path}")
        xml_text = xml_path.read_text(encoding="utf-8", errors="replace")

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise KiCadCommandError(f"Failed to parse KiCad netlist XML: {exc}") from exc

    tool = root.findtext("./design/tool") or ""
    components: List[Dict[str, Any]] = []
    for comp in root.findall("./components/comp"):
        ref = comp.attrib.get("ref", "")
        val = (comp.findtext("value") or "").strip()
        fp = (comp.findtext("footprint") or "").strip()
        libsource = comp.find("libsource")
        lib_id = ""
        if libsource is not None:
            lib = libsource.attrib.get("lib", "")
            part = libsource.attrib.get("part", "")
            lib_id = f"{lib}:{part}" if lib and part else (part or lib)
        fields: Dict[str, str] = {}
        for fld in comp.findall("./fields/field"):
            fname = fld.attrib.get("name", "").strip()
            fval = (fld.text or "").strip()
            if fname and fval and fname not in ("Footprint",):
                fields[fname] = fval
        entry: Dict[str, Any] = {
            "reference": ref,
            "value": val,
            "footprint": fp,
            "lib_id": lib_id,
        }
        if fields:
            entry["fields"] = fields
        components.append(entry)

    nets: List[Dict[str, Any]] = []
    unconnected_nets: List[str] = []
    for net in root.findall("./nets/net"):
        code = int(net.attrib.get("code", "0") or 0)
        name = net.attrib.get("name", "")
        net_class = net.attrib.get("class", "Default")
        nodes: List[Dict[str, str]] = []
        for node in net.findall("node"):
            nodes.append(
                {
                    "ref": node.attrib.get("ref", ""),
                    "pin": node.attrib.get("pin", ""),
                    "pintype": node.attrib.get("pintype", ""),
                }
            )
        if name.startswith("unconnected-"):
            unconnected_nets.append(name)
        nets.append(
            {
                "code": code,
                "name": name,
                "class": net_class,
                "node_count": len(nodes),
                "nodes": nodes,
            }
        )

    components.sort(key=lambda c: c["reference"])
    nets.sort(key=lambda n: (n["code"], n["name"]))

    return {
        "kind": "netlist",
        "schematic_file": str(sch_path),
        "tool": tool,
        "summary": {
            "component_count": len(components),
            "net_count": len(nets),
            "unconnected_net_count": len(unconnected_nets),
        },
        "components": components[:max_components],
        "components_truncated": len(components) > max_components,
        "nets": nets[:max_nets],
        "nets_truncated": len(nets) > max_nets,
        "unconnected_nets": unconnected_nets[:max_nets],
    }
