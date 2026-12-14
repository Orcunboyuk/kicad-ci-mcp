"""Pure-Python physical, mechanical, and manufacturing (DFM) audit engine for KiCad PCBs."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from .sexpr import (
    SExpr,
    SExprError,
    _children,
    _find_project_files,
    _first_child,
    _scalar_value,
    _to_float,
    inspect_pcb,
    inspect_schematic,
    parse_sexpr,
)

# Manufacturing capability baselines (all linear dimensions in mm)
FAB_PROFILES: Dict[str, Dict[str, Dict[str, float]]] = {
    "jlcpcb": {
        "2layer": {
            "min_track_mm": 0.127,
            "min_via_drill_mm": 0.30,
            "min_via_diameter_mm": 0.45,
            "min_annular_ring_mm": 0.125,
            "min_silkscreen_height_mm": 0.80,
            "min_silkscreen_thickness_mm": 0.15,
            "min_board_mm": 10.0,
            "promo_max_mm": 100.0,
        },
        "multilayer": {
            "min_track_mm": 0.09,
            "min_via_drill_mm": 0.20,
            "min_via_diameter_mm": 0.35,
            "min_annular_ring_mm": 0.10,
            "min_silkscreen_height_mm": 0.80,
            "min_silkscreen_thickness_mm": 0.15,
            "min_board_mm": 10.0,
            "promo_max_mm": 100.0,
        },
    },
    "pcbway": {
        "2layer": {
            "min_track_mm": 0.127,
            "min_via_drill_mm": 0.25,
            "min_via_diameter_mm": 0.45,
            "min_annular_ring_mm": 0.125,
            "min_silkscreen_height_mm": 0.80,
            "min_silkscreen_thickness_mm": 0.15,
            "min_board_mm": 10.0,
            "promo_max_mm": 100.0,
        },
        "multilayer": {
            "min_track_mm": 0.10,
            "min_via_drill_mm": 0.20,
            "min_via_diameter_mm": 0.40,
            "min_annular_ring_mm": 0.10,
            "min_silkscreen_height_mm": 0.80,
            "min_silkscreen_thickness_mm": 0.15,
            "min_board_mm": 10.0,
            "promo_max_mm": 100.0,
        },
    },
    "generic": {
        "2layer": {
            "min_track_mm": 0.15,
            "min_via_drill_mm": 0.30,
            "min_via_diameter_mm": 0.60,
            "min_annular_ring_mm": 0.15,
            "min_silkscreen_height_mm": 0.80,
            "min_silkscreen_thickness_mm": 0.15,
            "min_board_mm": 10.0,
            "promo_max_mm": 150.0,
        },
        "multilayer": {
            "min_track_mm": 0.127,
            "min_via_drill_mm": 0.25,
            "min_via_diameter_mm": 0.50,
            "min_annular_ring_mm": 0.125,
            "min_silkscreen_height_mm": 0.80,
            "min_silkscreen_thickness_mm": 0.15,
            "min_board_mm": 10.0,
            "promo_max_mm": 150.0,
        },
    },
}

_SILKSCREEN_LAYERS = {"F.SilkS", "B.SilkS", "F.Silkscreen", "B.Silkscreen"}


def _parse_at(node: Sequence[SExpr]) -> Tuple[float, float, float]:
    at = _first_child(node, "at")
    if not at or len(at) < 3:
        return (0.0, 0.0, 0.0)
    x = _to_float(at[1]) or 0.0
    y = _to_float(at[2]) or 0.0
    rot = _to_float(at[3]) if len(at) >= 4 else 0.0
    return (x, y, rot or 0.0)


def _pad_world_pos(
    fp_x: float, fp_y: float, fp_rot_deg: float, pad_x: float, pad_y: float
) -> Tuple[float, float]:
    """Transform a pad's local offset into KiCad PCB world coordinates (Y-down, CCW positive)."""
    rad = math.radians(fp_rot_deg)
    c = math.cos(rad)
    s = math.sin(rad)
    wx = fp_x + pad_x * c + pad_y * s
    wy = fp_y - pad_x * s + pad_y * c
    return (wx, wy)


def _point_to_segment_distance(
    px: float, py: float, x1: float, y1: float, x2: float, y2: float
) -> float:
    dx = x2 - x1
    dy = y2 - y1
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / seg_len_sq))
    proj_x = x1 + t * dx
    proj_y = y1 + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def _extract_fp_properties(fp: Sequence[SExpr]) -> Tuple[str, str, Dict[str, str]]:
    ref = ""
    val = ""
    props: Dict[str, str] = {}
    for prop in _children(fp, "property"):
        if len(prop) >= 3 and isinstance(prop[1], str) and isinstance(prop[2], str):
            props[prop[1]] = prop[2]
            if prop[1] == "Reference":
                ref = prop[2]
            elif prop[1] == "Value":
                val = prop[2]
    for fp_text in _children(fp, "fp_text"):
        if len(fp_text) >= 3 and isinstance(fp_text[1], str) and isinstance(fp_text[2], str):
            if fp_text[1] == "reference" and not ref:
                ref = fp_text[2]
            elif fp_text[1] == "value" and not val:
                val = fp_text[2]
    return ref, val, props


def _pad_drill_diameter(pad: Sequence[SExpr]) -> float:
    drill = _first_child(pad, "drill")
    if not drill:
        return 0.0
    nums = [v for v in (_to_float(tok) for tok in drill[1:]) if v is not None]
    return max(nums) if nums else 0.0


def _pad_radius(pad: Sequence[SExpr]) -> float:
    size = _first_child(pad, "size")
    if size and len(size) >= 3:
        sx = _to_float(size[1]) or 0.0
        sy = _to_float(size[2]) or 0.0
        return max(sx, sy) / 2.0
    return _pad_drill_diameter(pad) / 2.0


def _pad_layers(pad: Sequence[SExpr]) -> List[str]:
    layers = _first_child(pad, "layers")
    if not layers:
        return []
    return [tok for tok in layers[1:] if isinstance(tok, str)]


def _is_hidden_text(node: Sequence[SExpr]) -> bool:
    for tok in node[1:]:
        if tok == "hide":
            return True
        if isinstance(tok, list) and tok and tok[0] == "hide":
            if len(tok) == 1 or tok[1] == "yes":
                return True
    eff = _first_child(node, "effects")
    if eff:
        for tok in eff[1:]:
            if tok == "hide":
                return True
            if isinstance(tok, list) and tok and tok[0] == "hide":
                if len(tok) == 1 or tok[1] == "yes":
                    return True
    return False


def _text_font_metrics(node: Sequence[SExpr]) -> Tuple[Optional[float], Optional[float]]:
    eff = _first_child(node, "effects")
    if not eff:
        return (None, None)
    font = _first_child(eff, "font")
    if not font:
        return (None, None)
    size = _first_child(font, "size")
    height = None
    if size and len(size) >= 3:
        sx = _to_float(size[1])
        sy = _to_float(size[2])
        if sx is not None and sy is not None:
            height = min(sx, sy)
    thickness = _to_float(_scalar_value(font, "thickness"))
    return (height, thickness)


def _is_mounting_hole_fp(lib_name: str, ref: str, val: str, pads: List[Dict[str, Any]]) -> bool:
    hay = f"{lib_name} {ref} {val}".lower()
    if "mountinghole" in hay or "mounting_hole" in hay or ref.upper().startswith("MH"):
        return True
    if 1 <= len(pads) <= 2:
        max_drill = max((p["drill_mm"] for p in pads), default=0.0)
        if max_drill >= 2.0 and all(
            p["pad_type"] in ("np_thru_hole", "thru_hole") for p in pads
        ):
            return True
    return False


def audit_dfm(
    input_path: Union[str, Path],
    *,
    fab: str = "jlcpcb",
    tht_smt_clearance_mm: float = 1.5,
    max_findings: int = 100,
) -> Dict[str, Any]:
    """Run deterministic pure-Python physical, mechanical, and manufacturing DFM checks.

    Catches blind spots missed by standard KiCad 2D DRC:
      - Fab capability limits (min track width, min via drill/diameter/annular ring)
      - Cross-layer THT vs opposite-layer SMT pad collisions
      - Mounting hole hardware keepout intrusions (M2/M2.5/M3/M4 screw & washer zones)
      - Off-board footprint placement & Edge.Cuts sanity
      - Silkscreen readability (height & stroke thickness)
      - Duplicate PCB reference designators & BOM/LCSC/DNP readiness (when schematic exists)
    """
    fab_norm = fab.lower().strip()
    if fab_norm not in FAB_PROFILES:
        raise ValueError(f"Unsupported fab profile '{fab}'. Expected: jlcpcb, pcbway, generic.")

    target = Path(input_path)
    if not target.exists():
        raise FileNotFoundError(f"KiCad input not found: {target}")
    pcb_path, sch_path = _find_project_files(target)
    if pcb_path is None:
        raise FileNotFoundError(f"No .kicad_pcb file found for: {target}")

    pcb_summary = inspect_pcb(pcb_path, max_components=0, max_nets=0)
    copper_count = int(pcb_summary.get("board", {}).get("copper_layer_count") or 2)
    tier = "multilayer" if copper_count >= 4 else "2layer"
    rules = FAB_PROFILES[fab_norm][tier]

    text = pcb_path.read_text(encoding="utf-8", errors="replace")
    roots = parse_sexpr(text)
    if not roots or not isinstance(roots[0], list) or roots[0][0] != "kicad_pcb":
        raise SExprError(f"Expected top-level (kicad_pcb ...) in {pcb_path}")
    root = roots[0]

    findings: List[Dict[str, Any]] = []

    def add_finding(
        severity: str,
        rule: str,
        message: str,
        *,
        location_mm: Optional[Tuple[float, float]] = None,
        items: Optional[List[str]] = None,
    ) -> None:
        entry: Dict[str, Any] = {
            "severity": severity,
            "rule": rule,
            "message": message,
        }
        if location_mm is not None:
            entry["x_mm"] = round(location_mm[0], 3)
            entry["y_mm"] = round(location_mm[1], 3)
        if items:
            entry["items"] = items
        findings.append(entry)

    # 1. Board outline & dimensions
    dims = pcb_summary.get("board", {}).get("dimensions")
    if not dims:
        add_finding("error", "board_outline", "Missing Edge.Cuts board outline geometry.")
    else:
        w = float(dims["width_mm"])
        h = float(dims["height_mm"])
        if w < rules["min_board_mm"] or h < rules["min_board_mm"]:
            add_finding(
                "warning",
                "board_min_size",
                f"Board dimensions ({w} x {h} mm) are below {fab_norm} recommended minimum ({rules['min_board_mm']} mm).",
            )
        if w > rules["promo_max_mm"] or h > rules["promo_max_mm"]:
            add_finding(
                "info",
                "board_size_tier",
                f"Board ({w} x {h} mm) exceeds standard {rules['promo_max_mm']}x{rules['promo_max_mm']} mm promo tier.",
            )

    # 2. Tracks (segments) minimum width
    tracks: List[Tuple[float, float, float, float, float, str]] = []
    min_track_seen: Optional[float] = None
    for seg in _children(root, "segment"):
        start = _first_child(seg, "start")
        end = _first_child(seg, "end")
        width = _to_float(_scalar_value(seg, "width"))
        layer = _scalar_value(seg, "layer") or ""
        if start and end and len(start) >= 3 and len(end) >= 3 and width is not None:
            x1, y1 = _to_float(start[1]) or 0.0, _to_float(start[2]) or 0.0
            x2, y2 = _to_float(end[1]) or 0.0, _to_float(end[2]) or 0.0
            tracks.append((x1, y1, x2, y2, width, layer))
            if min_track_seen is None or width < min_track_seen:
                min_track_seen = width
            if width + 1e-6 < rules["min_track_mm"]:
                add_finding(
                    "error",
                    "min_track_width",
                    f"Track width {width:.4f} mm on {layer} is below {fab_norm} {tier} minimum ({rules['min_track_mm']} mm).",
                    location_mm=((x1 + x2) / 2.0, (y1 + y2) / 2.0),
                )

    # 3. Vias drill, diameter, annular ring
    vias: List[Tuple[float, float, float, float]] = []
    min_via_drill_seen: Optional[float] = None
    for via in _children(root, "via"):
        vx, vy, _ = _parse_at(via)
        size = _to_float(_scalar_value(via, "size"))
        drill = _to_float(_scalar_value(via, "drill"))
        if size is not None and drill is not None:
            vias.append((vx, vy, size, drill))
            if min_via_drill_seen is None or drill < min_via_drill_seen:
                min_via_drill_seen = drill
            annular = (size - drill) / 2.0
            if drill + 1e-6 < rules["min_via_drill_mm"]:
                add_finding(
                    "error",
                    "min_via_drill",
                    f"Via drill {drill:.3f} mm is below {fab_norm} {tier} minimum ({rules['min_via_drill_mm']} mm).",
                    location_mm=(vx, vy),
                )
            if size + 1e-6 < rules["min_via_diameter_mm"]:
                add_finding(
                    "error",
                    "min_via_diameter",
                    f"Via diameter {size:.3f} mm is below {fab_norm} {tier} minimum ({rules['min_via_diameter_mm']} mm).",
                    location_mm=(vx, vy),
                )
            if annular + 1e-6 < rules["min_annular_ring_mm"]:
                add_finding(
                    "error",
                    "min_annular_ring",
                    f"Via annular ring {annular:.3f} mm (size {size:.3f}, drill {drill:.3f}) is below {fab_norm} minimum ({rules['min_annular_ring_mm']} mm).",
                    location_mm=(vx, vy),
                )

    # 4. Footprints, pads, mounting holes, silkscreen, duplicates, off-board
    ref_counts: Dict[str, int] = {}
    all_pads: List[Dict[str, Any]] = []
    mounting_holes: List[Dict[str, Any]] = []
    pcb_dnp_refs: set[str] = set()

    for fp in _children(root, "footprint"):
        lib_name = fp[1] if len(fp) >= 2 and isinstance(fp[1], str) else ""
        layer = _scalar_value(fp, "layer") or "F.Cu"
        fx, fy, frot = _parse_at(fp)
        ref, val, _props = _extract_fp_properties(fp)
        if ref:
            ref_counts[ref] = ref_counts.get(ref, 0) + 1

        attr = _first_child(fp, "attr")
        if attr and any(tok == "dnp" for tok in attr[1:]):
            if ref:
                pcb_dnp_refs.add(ref)

        fp_pads: List[Dict[str, Any]] = []
        for pad in _children(fp, "pad"):
            pad_num = pad[1] if len(pad) >= 2 and isinstance(pad[1], str) else ""
            pad_type = pad[2] if len(pad) >= 3 and isinstance(pad[2], str) else ""
            px_local, py_local, _ = _parse_at(pad)
            wx, wy = _pad_world_pos(fx, fy, frot, px_local, py_local)
            drill_mm = _pad_drill_diameter(pad)
            radius_mm = _pad_radius(pad)
            layers = _pad_layers(pad)
            pad_entry = {
                "ref": ref or lib_name,
                "fp_layer": layer,
                "pad_num": pad_num,
                "pad_type": pad_type,
                "x_mm": wx,
                "y_mm": wy,
                "drill_mm": drill_mm,
                "radius_mm": radius_mm,
                "layers": layers,
            }
            fp_pads.append(pad_entry)
            all_pads.append(pad_entry)

        is_mh = _is_mounting_hole_fp(lib_name, ref, val, fp_pads)
        if is_mh:
            for p in fp_pads:
                if p["drill_mm"] >= 2.0:
                    keepout_r = max(p["drill_mm"] / 2.0 + 1.5, 3.0 if p["drill_mm"] >= 2.9 else 2.5)
                    mounting_holes.append(
                        {
                            "ref": ref or lib_name,
                            "x_mm": p["x_mm"],
                            "y_mm": p["y_mm"],
                            "drill_mm": p["drill_mm"],
                            "keepout_radius_mm": keepout_r,
                        }
                    )

        # Off-board check (with 0.5 mm tolerance for edge connectors)
        if dims and not is_mh and "fiducial" not in lib_name.lower():
            tol = 0.5
            if (
                fx < dims["min_x_mm"] - tol
                or fx > dims["max_x_mm"] + tol
                or fy < dims["min_y_mm"] - tol
                or fy > dims["max_y_mm"] + tol
            ):
                add_finding(
                    "warning",
                    "off_board_footprint",
                    f"Footprint {ref or lib_name} origin ({fx:.2f}, {fy:.2f} mm) lies outside Edge.Cuts outline.",
                    location_mm=(fx, fy),
                    items=[ref or lib_name],
                )

        # Silkscreen text readability on footprint properties & fp_text
        for text_node in [*_children(fp, "property"), *_children(fp, "fp_text")]:
            t_layer = _scalar_value(text_node, "layer") or ""
            if t_layer not in _SILKSCREEN_LAYERS or _is_hidden_text(text_node):
                continue
            t_val = text_node[2] if len(text_node) >= 3 and isinstance(text_node[2], str) else ""
            if not t_val.strip():
                continue
            height, thickness = _text_font_metrics(text_node)
            if height is not None and height + 1e-6 < rules["min_silkscreen_height_mm"]:
                add_finding(
                    "warning",
                    "silkscreen_height",
                    f"Silkscreen text '{t_val}' on {ref or lib_name} ({t_layer}) has height {height:.2f} mm < {rules['min_silkscreen_height_mm']} mm.",
                    location_mm=(fx, fy),
                    items=[ref or lib_name],
                )
            if thickness is not None and thickness + 1e-6 < rules["min_silkscreen_thickness_mm"]:
                add_finding(
                    "warning",
                    "silkscreen_thickness",
                    f"Silkscreen text '{t_val}' on {ref or lib_name} ({t_layer}) has stroke thickness {thickness:.2f} mm < {rules['min_silkscreen_thickness_mm']} mm.",
                    location_mm=(fx, fy),
                    items=[ref or lib_name],
                )

    for ref, cnt in sorted(ref_counts.items()):
        if cnt > 1:
            add_finding(
                "error",
                "duplicate_reference",
                f"Duplicate PCB reference designator '{ref}' appears {cnt} times.",
                items=[ref],
            )

    # 5. Cross-layer THT vs opposite-layer SMT collision check
    tht_pads = [p for p in all_pads if p["pad_type"] in ("thru_hole", "np_thru_hole") and p["drill_mm"] > 0]
    smd_pads = [p for p in all_pads if p["pad_type"] == "smd"]
    for tp in tht_pads:
        for sp in smd_pads:
            if tp["ref"] == sp["ref"]:
                continue
            # Check opposite side: THT on F.Cu vs SMD on B.Cu, or THT on B.Cu vs SMD on F.Cu
            sp_on_bottom = "B.Cu" in sp["layers"] or sp["fp_layer"] == "B.Cu"
            sp_on_top = "F.Cu" in sp["layers"] or sp["fp_layer"] == "F.Cu"
            is_opposite = (tp["fp_layer"] == "F.Cu" and sp_on_bottom) or (
                tp["fp_layer"] == "B.Cu" and sp_on_top
            )
            if not is_opposite:
                continue
            center_dist = math.hypot(tp["x_mm"] - sp["x_mm"], tp["y_mm"] - sp["y_mm"])
            edge_clearance = center_dist - max(tp["radius_mm"], tp["drill_mm"] / 2.0) - sp["radius_mm"]
            if edge_clearance < tht_smt_clearance_mm:
                sev = "error" if edge_clearance < 0.5 else "warning"
                add_finding(
                    sev,
                    "tht_smt_opposite_clearance",
                    (
                        f"Cross-layer THT {tp['ref']}.{tp['pad_num']} ({tp['fp_layer']}) is only "
                        f"{edge_clearance:.2f} mm from opposite-layer SMD {sp['ref']}.{sp['pad_num']} "
                        f"({sp['fp_layer']}); required >= {tht_smt_clearance_mm:.2f} mm."
                    ),
                    location_mm=(sp["x_mm"], sp["y_mm"]),
                    items=[f"{tp['ref']}.{tp['pad_num']}", f"{sp['ref']}.{sp['pad_num']}"],
                )

    # 6. Mounting hole hardware keepout audit
    for mh in mounting_holes:
        kr = mh["keepout_radius_mm"]
        for p in all_pads:
            if p["ref"] == mh["ref"]:
                continue
            dist = math.hypot(p["x_mm"] - mh["x_mm"], p["y_mm"] - mh["y_mm"]) - p["radius_mm"]
            if dist < kr:
                add_finding(
                    "error",
                    "mounting_hole_keepout",
                    (
                        f"Pad {p['ref']}.{p['pad_num']} intrudes into mounting hole {mh['ref']} "
                        f"hardware keepout (clearance {dist:.2f} mm < required radius {kr:.2f} mm)."
                    ),
                    location_mm=(p["x_mm"], p["y_mm"]),
                    items=[mh["ref"], f"{p['ref']}.{p['pad_num']}"],
                )
        for vx, vy, vsize, _vdrill in vias:
            dist = math.hypot(vx - mh["x_mm"], vy - mh["y_mm"]) - vsize / 2.0
            if dist < kr:
                add_finding(
                    "error",
                    "mounting_hole_keepout",
                    f"Via at ({vx:.2f}, {vy:.2f} mm) intrudes into mounting hole {mh['ref']} keepout ({dist:.2f} mm < {kr:.2f} mm).",
                    location_mm=(vx, vy),
                    items=[mh["ref"]],
                )
        for x1, y1, x2, y2, tw, tlayer in tracks:
            dist = _point_to_segment_distance(mh["x_mm"], mh["y_mm"], x1, y1, x2, y2) - tw / 2.0
            if dist < kr:
                add_finding(
                    "warning",
                    "mounting_hole_keepout",
                    f"Track on {tlayer} intrudes into mounting hole {mh['ref']} keepout ({dist:.2f} mm < {kr:.2f} mm).",
                    location_mm=((x1 + x2) / 2.0, (y1 + y2) / 2.0),
                    items=[mh["ref"]],
                )

    # 7. Schematic BOM/LCSC & DNP parity audit (when sibling .kicad_sch exists)
    bom_audit: Optional[Dict[str, Any]] = None
    if sch_path is not None:
        try:
            sch_data = inspect_schematic(sch_path, max_components=5000, max_nets=0)
            sch_text = sch_path.read_text(encoding="utf-8", errors="replace")
            sch_roots = parse_sexpr(sch_text)
            part_numbers_by_ref: Dict[str, bool] = {}
            if sch_roots and isinstance(sch_roots[0], list):
                for sym in _children(sch_roots[0], "symbol"):
                    # Skip lib_symbols definitions (they lack (at ...))
                    if _first_child(sym, "at") is None:
                        continue
                    s_ref = ""
                    has_pn = False
                    for prop in _children(sym, "property"):
                        if len(prop) >= 3 and isinstance(prop[1], str) and isinstance(prop[2], str):
                            k = prop[1].strip().lower()
                            v = prop[2].strip()
                            if k == "reference":
                                s_ref = v
                            elif k in ("lcsc", "lcsc part", "lcsc part #", "mpn", "part number", "jlcpcb") and v:
                                has_pn = True
                    if s_ref and not s_ref.startswith("#"):
                        part_numbers_by_ref[s_ref] = part_numbers_by_ref.get(s_ref, False) or has_pn

            missing_fp: List[str] = []
            missing_pn: List[str] = []
            sch_dnp_refs: set[str] = set()
            for comp in sch_data.get("components", []):
                cref = comp.get("reference", "")
                if comp.get("dnp"):
                    sch_dnp_refs.add(cref)
                    continue
                if not comp.get("footprint"):
                    missing_fp.append(cref)
                if not part_numbers_by_ref.get(cref, False):
                    missing_pn.append(cref)

            if missing_fp:
                add_finding(
                    "error",
                    "bom_missing_footprint",
                    f"{len(missing_fp)} schematic component(s) have no Footprint assigned.",
                    items=sorted(missing_fp)[:20],
                )
            if missing_pn:
                add_finding(
                    "info",
                    "bom_missing_mpn",
                    f"{len(missing_pn)} component(s) lack LCSC/MPN property (recommended for turnkey PCBA).",
                    items=sorted(missing_pn)[:20],
                )
            dnp_mismatch = sorted(sch_dnp_refs ^ pcb_dnp_refs)
            if dnp_mismatch:
                add_finding(
                    "warning",
                    "dnp_parity_mismatch",
                    f"DNP attribute mismatch between schematic and PCB for {len(dnp_mismatch)} component(s).",
                    items=dnp_mismatch[:20],
                )
            bom_audit = {
                "schematic_file": str(sch_path),
                "missing_footprint_count": len(missing_fp),
                "missing_mpn_count": len(missing_pn),
                "dnp_mismatch_count": len(dnp_mismatch),
            }
        except Exception:
            bom_audit = None

    error_count = sum(1 for f in findings if f["severity"] == "error")
    warning_count = sum(1 for f in findings if f["severity"] == "warning")
    info_count = sum(1 for f in findings if f["severity"] == "info")

    return {
        "kind": "dfm_audit",
        "ok": error_count == 0,
        "passed": error_count == 0,
        "fab": fab_norm,
        "layer_tier": tier,
        "copper_layer_count": copper_count,
        "rules_applied": rules,
        "pcb_file": str(pcb_path),
        "schematic_file": str(sch_path) if sch_path else None,
        "metrics": {
            "track_count": len(tracks),
            "min_track_width_mm": round(min_track_seen, 4) if min_track_seen is not None else None,
            "via_count": len(vias),
            "min_via_drill_mm": round(min_via_drill_seen, 4) if min_via_drill_seen is not None else None,
            "mounting_hole_count": len(mounting_holes),
        },
        "bom_audit": bom_audit,
        "counts": {
            "error": error_count,
            "warning": warning_count,
            "info": info_count,
            "total": len(findings),
        },
        "findings": findings[:max_findings],
        "findings_truncated": len(findings) > max_findings,
    }
