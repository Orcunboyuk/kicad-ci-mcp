"""Zero-dependency KiCad S-expression parser and context-friendly board/schematic inspector."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

SExpr = Union[str, List["SExpr"]]


class SExprError(ValueError):
    """Raised when a KiCad S-expression file cannot be tokenized or parsed."""


def parse_sexpr(text: str) -> List[SExpr]:
    """Parse KiCad S-expression text into nested Python lists/strings iteratively.

    Uses an explicit stack so large multi-megabyte `.kicad_pcb` files never hit
    Python's recursion limit.
    """
    stack: List[List[SExpr]] = [[]]
    n = len(text)
    i = 0

    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "(":
            node: List[SExpr] = []
            stack[-1].append(node)
            stack.append(node)
            i += 1
            continue
        if ch == ")":
            if len(stack) == 1:
                raise SExprError(f"Unexpected ')' at character offset {i}")
            stack.pop()
            i += 1
            continue
        if ch == '"':
            i += 1
            buf: List[str] = []
            closed = False
            while i < n:
                c = text[i]
                if c == "\\":
                    i += 1
                    if i >= n:
                        raise SExprError("Unterminated escape sequence in quoted string")
                    esc = text[i]
                    if esc == "n":
                        buf.append("\n")
                    elif esc == "r":
                        buf.append("\r")
                    elif esc == "t":
                        buf.append("\t")
                    else:
                        buf.append(esc)
                    i += 1
                elif c == '"':
                    closed = True
                    i += 1
                    break
                else:
                    buf.append(c)
                    i += 1
            if not closed:
                raise SExprError("Unterminated quoted string in S-expression")
            stack[-1].append("".join(buf))
            continue

        start = i
        while i < n and not text[i].isspace() and text[i] not in ("(", ")"):
            i += 1
        stack[-1].append(text[start:i])

    if len(stack) != 1:
        raise SExprError("Unclosed '(' in S-expression")
    return stack[0]


def _tag(node: SExpr) -> Optional[str]:
    if isinstance(node, list) and node and isinstance(node[0], str):
        return node[0]
    return None


def _children(node: Sequence[SExpr], tag: str) -> List[List[SExpr]]:
    return [c for c in node[1:] if isinstance(c, list) and c and c[0] == tag]


def _first_child(node: Sequence[SExpr], tag: str) -> Optional[List[SExpr]]:
    for c in node[1:]:
        if isinstance(c, list) and c and c[0] == tag:
            return c
    return None


def _scalar_value(node: Sequence[SExpr], tag: str) -> Optional[str]:
    child = _first_child(node, tag)
    if child and len(child) >= 2 and isinstance(child[1], str):
        return child[1]
    return None


def _to_float(val: Any) -> Optional[float]:
    if isinstance(val, str):
        try:
            return float(val)
        except ValueError:
            return None
    return None


def _to_int(val: Any) -> Optional[int]:
    if isinstance(val, str):
        try:
            return int(val)
        except ValueError:
            return None
    return None


def _parse_xy(node: Sequence[SExpr]) -> Optional[Tuple[float, float]]:
    if len(node) >= 3:
        x = _to_float(node[1])
        y = _to_float(node[2])
        if x is not None and y is not None:
            return (x, y)
    return None


def _parse_at(node: Sequence[SExpr]) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    at_node = _first_child(node, "at")
    if not at_node or len(at_node) < 3:
        return (None, None, None)
    x = _to_float(at_node[1])
    y = _to_float(at_node[2])
    rot = _to_float(at_node[3]) if len(at_node) >= 4 else 0.0
    return (x, y, rot)


def _parse_title_block(root: Sequence[SExpr]) -> Dict[str, str]:
    tb = _first_child(root, "title_block")
    if not tb:
        return {}
    out: Dict[str, str] = {}
    for key in ("title", "date", "rev", "company"):
        val = _scalar_value(tb, key)
        if val:
            out[key] = val
    comments: List[str] = []
    for c in _children(tb, "comment"):
        if len(c) >= 3 and isinstance(c[2], str) and c[2]:
            comments.append(c[2])
    if comments:
        out["comments"] = "; ".join(comments)
    return out


def _transform_point(
    dx: float, dy: float, origin_x: float, origin_y: float, angle_deg: float
) -> Tuple[float, float]:
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    # KiCad footprint rotation: positive angle rotates counter-clockwise in Y-down screen coords
    rx = dx * cos_a + dy * sin_a
    ry = -dx * sin_a + dy * cos_a
    return (origin_x + rx, origin_y + ry)


def _collect_edge_points(
    node: Sequence[SExpr],
    offset: Tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> List[Tuple[float, float]]:
    tag = _tag(list(node))
    layer = _scalar_value(node, "layer")
    if layer != "Edge.Cuts":
        return []

    ox, oy, rot = offset
    use_xform = ox != 0.0 or oy != 0.0 or rot != 0.0

    def pt(x: float, y: float) -> Tuple[float, float]:
        return _transform_point(x, y, ox, oy, rot) if use_xform else (x, y)

    pts: List[Tuple[float, float]] = []
    if tag in ("gr_line", "fp_line", "gr_rect", "fp_rect"):
        for k in ("start", "end"):
            c = _first_child(node, k)
            if c:
                xy = _parse_xy(c)
                if xy:
                    pts.append(pt(*xy))
    elif tag in ("gr_arc", "fp_arc"):
        for k in ("start", "mid", "end"):
            c = _first_child(node, k)
            if c:
                xy = _parse_xy(c)
                if xy:
                    pts.append(pt(*xy))
    elif tag in ("gr_circle", "fp_circle"):
        center_n = _first_child(node, "center")
        end_n = _first_child(node, "end")
        if center_n and end_n:
            c_xy = _parse_xy(center_n)
            e_xy = _parse_xy(end_n)
            if c_xy and e_xy:
                r = math.hypot(e_xy[0] - c_xy[0], e_xy[1] - c_xy[1])
                cx, cy = pt(*c_xy)
                pts.extend([(cx - r, cy - r), (cx + r, cy + r)])
    elif tag in ("gr_poly", "fp_poly", "gr_curve", "fp_curve"):
        pts_node = _first_child(node, "pts")
        if pts_node:
            for xy_node in _children(pts_node, "xy"):
                xy = _parse_xy(xy_node)
                if xy:
                    pts.append(pt(*xy))
    return pts


def _extract_properties(node: Sequence[SExpr]) -> Dict[str, str]:
    props: Dict[str, str] = {}
    for p in _children(node, "property"):
        if len(p) >= 3 and isinstance(p[1], str) and isinstance(p[2], str):
            props[p[1]] = p[2]
    return props


def inspect_pcb(
    path: Union[str, Path],
    *,
    max_components: int = 200,
    max_nets: int = 200,
) -> Dict[str, Any]:
    """Parse a `.kicad_pcb` file and return a context-friendly JSON-serializable summary."""
    pcb_path = Path(path)
    text = pcb_path.read_text(encoding="utf-8", errors="replace")
    parsed = parse_sexpr(text)
    if not parsed or not isinstance(parsed[0], list) or _tag(parsed[0]) != "kicad_pcb":
        raise SExprError(f"File is not a valid KiCad PCB (.kicad_pcb): {pcb_path}")

    root = parsed[0]
    version = _scalar_value(root, "version")
    generator = _scalar_value(root, "generator")
    generator_version = _scalar_value(root, "generator_version")
    paper = _scalar_value(root, "paper")
    title_block = _parse_title_block(root)

    general = _first_child(root, "general")
    thickness_mm: Optional[float] = None
    if general:
        thickness_mm = _to_float(_scalar_value(general, "thickness"))

    # Layers
    layers_node = _first_child(root, "layers")
    copper_layers: List[str] = []
    all_layers: List[Dict[str, Any]] = []
    if layers_node:
        for item in layers_node[1:]:
            if isinstance(item, list) and len(item) >= 3 and isinstance(item[1], str):
                lid = _to_int(item[0]) if isinstance(item[0], str) else None
                lname = item[1]
                ltype = item[2] if isinstance(item[2], str) else ""
                all_layers.append({"id": lid, "name": lname, "type": ltype})
                if lname.endswith(".Cu") or ltype in ("signal", "power", "mixed", "jumper"):
                    copper_layers.append(lname)

    # Net declarations (KiCad 6-9 use `(net <id> "<name>")`; KiCad 10 uses `(net "<name>")` inline)
    nets_by_name: Dict[str, Dict[str, Any]] = {}
    id_to_name: Dict[int, str] = {}

    def _parse_net_node(node: Sequence[SExpr]) -> Tuple[Optional[int], str]:
        if len(node) >= 3 and isinstance(node[1], str) and isinstance(node[2], str):
            nid = _to_int(node[1])
            if nid is not None:
                return nid, node[2]
        if len(node) >= 2 and isinstance(node[1], str):
            nid = _to_int(node[1])
            if nid is not None:
                return nid, id_to_name.get(nid, "")
            return None, node[1]
        return None, ""

    for net_node in _children(root, "net"):
        nid, nname = _parse_net_node(net_node)
        if nid is not None:
            id_to_name[nid] = nname
        if (nid is not None and nid > 0) or nname:
            key = nname or f"net_{nid}"
            nets_by_name[key] = {
                "id": nid,
                "name": nname,
                "pads": 0,
                "segments": 0,
                "vias": 0,
                "zones": 0,
            }

    def _ensure_net(nid: Optional[int], name: str = "") -> Optional[Dict[str, Any]]:
        if not name and nid is not None:
            name = id_to_name.get(nid, "")
        if not name and (nid is None or nid <= 0):
            return None
        key = name or f"net_{nid}"
        if key not in nets_by_name:
            nets_by_name[key] = {
                "id": nid,
                "name": name,
                "pads": 0,
                "segments": 0,
                "vias": 0,
                "zones": 0,
            }
        elif nid is not None and nets_by_name[key]["id"] is None:
            nets_by_name[key]["id"] = nid
        return nets_by_name[key]

    # Tracks, vias, zones
    segment_count = 0
    for tag_name in ("segment", "arc"):
        for tr in _children(root, tag_name):
            segment_count += 1
            net_node = _first_child(tr, "net")
            if net_node:
                nid_val, nname = _parse_net_node(net_node)
                entry = _ensure_net(nid_val, nname)
                if entry:
                    entry["segments"] += 1

    via_count = 0
    for via in _children(root, "via"):
        via_count += 1
        net_node = _first_child(via, "net")
        if net_node:
            nid_val, nname = _parse_net_node(net_node)
            entry = _ensure_net(nid_val, nname)
            if entry:
                entry["vias"] += 1

    zone_count = 0
    for zone in _children(root, "zone"):
        zone_count += 1
        net_node = _first_child(zone, "net")
        nid_val, nname = _parse_net_node(net_node) if net_node else (None, "")
        nname = _scalar_value(zone, "net_name") or nname
        entry = _ensure_net(nid_val, nname)
        if entry:
            entry["zones"] += 1

    # Edge.Cuts points from top-level graphics
    edge_points: List[Tuple[float, float]] = []
    for gtag in ("gr_line", "gr_rect", "gr_arc", "gr_circle", "gr_poly", "gr_curve"):
        for gnode in _children(root, gtag):
            edge_points.extend(_collect_edge_points(gnode))

    # Footprints (and legacy 'module')
    fp_nodes = _children(root, "footprint") + _children(root, "module")
    components: List[Dict[str, Any]] = []
    smd_count = 0
    tht_count = 0
    dnp_count = 0
    unconnected_pads = 0

    for fp in fp_nodes:
        lib_fp = fp[1] if len(fp) >= 2 and isinstance(fp[1], str) else ""
        layer = _scalar_value(fp, "layer") or ""
        x, y, rot = _parse_at(fp)
        props = _extract_properties(fp)

        # Fallback to KiCad 6/7 fp_text if property tags are absent
        ref = props.get("Reference", "")
        val = props.get("Value", "")
        if not ref or not val:
            for fpt in _children(fp, "fp_text"):
                if len(fpt) >= 3 and isinstance(fpt[1], str) and isinstance(fpt[2], str):
                    if fpt[1] == "reference" and not ref:
                        ref = fpt[2]
                    elif fpt[1] == "value" and not val:
                        val = fpt[2]

        # Attributes (smd, through_hole, dnp, exclude_from_bom, exclude_from_pos_files)
        attr_node = _first_child(fp, "attr")
        attr_tokens = (
            [t for t in attr_node[1:] if isinstance(t, str)] if attr_node else []
        )
        is_dnp = _scalar_value(fp, "dnp") == "yes" or "dnp" in attr_tokens
        exclude_from_bom = (
            _scalar_value(fp, "exclude_from_bom") == "yes"
            or "exclude_from_bom" in attr_tokens
        )

        # Pads & nets
        pads = _children(fp, "pad")
        fp_nets: List[str] = []
        seen_fp_nets = set()
        has_thru = False
        has_smd = False
        for pad in pads:
            pad_type = pad[2] if len(pad) >= 3 and isinstance(pad[2], str) else ""
            if pad_type in ("thru_hole", "np_thru_hole"):
                has_thru = True
            elif pad_type == "smd":
                has_smd = True

            net_child = _first_child(pad, "net")
            if net_child and len(net_child) >= 2:
                nid, nname = _parse_net_node(net_child)
                entry = _ensure_net(nid, nname)
                if entry is not None:
                    entry["pads"] += 1
                    label = entry["name"] or f"net_{nid}"
                    if label not in seen_fp_nets:
                        seen_fp_nets.add(label)
                        fp_nets.append(label)
                elif pad_type != "np_thru_hole":
                    unconnected_pads += 1
            elif pad_type != "np_thru_hole":
                unconnected_pads += 1

        if "through_hole" in attr_tokens or has_thru:
            tht_count += 1
            mount_type = "tht"
        elif "smd" in attr_tokens or has_smd:
            smd_count += 1
            mount_type = "smd"
        else:
            mount_type = "other"

        if is_dnp:
            dnp_count += 1

        # Collect Edge.Cuts inside footprint if present
        if x is not None and y is not None:
            for fptag in ("fp_line", "fp_rect", "fp_arc", "fp_circle", "fp_poly", "fp_curve"):
                for fp_geom in _children(fp, fptag):
                    edge_points.extend(_collect_edge_points(fp_geom, (x, y, rot or 0.0)))

        comp: Dict[str, Any] = {
            "reference": ref,
            "value": val,
            "footprint": lib_fp,
            "layer": layer,
            "mount_type": mount_type,
            "x_mm": round(x, 4) if x is not None else None,
            "y_mm": round(y, 4) if y is not None else None,
            "rotation_deg": round(rot, 2) if rot is not None else 0.0,
            "pad_count": len(pads),
            "nets": fp_nets,
        }
        if is_dnp:
            comp["dnp"] = True
        if exclude_from_bom:
            comp["exclude_from_bom"] = True
        components.append(comp)

    components.sort(key=lambda c: (c["reference"] or "~", c["footprint"]))

    # Board dimensions from Edge.Cuts
    dimensions: Optional[Dict[str, float]] = None
    if edge_points:
        xs = [p[0] for p in edge_points]
        ys = [p[1] for p in edge_points]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        width = max_x - min_x
        height = max_y - min_y
        dimensions = {
            "width_mm": round(width, 3),
            "height_mm": round(height, 3),
            "area_mm2": round(width * height, 2),
            "min_x_mm": round(min_x, 3),
            "min_y_mm": round(min_y, 3),
            "max_x_mm": round(max_x, 3),
            "max_y_mm": round(max_y, 3),
        }

    # Sort active nets stably by (id if known else large, name)
    active_nets = sorted(
        nets_by_name.values(),
        key=lambda v: (v["id"] if v["id"] is not None else 10**9, v["name"]),
    )

    return {
        "kind": "pcb",
        "file": str(pcb_path),
        "version": version,
        "generator": generator,
        "generator_version": generator_version,
        "paper": paper,
        "title_block": title_block,
        "board": {
            "dimensions": dimensions,
            "thickness_mm": thickness_mm,
            "copper_layer_count": len(copper_layers),
            "copper_layers": copper_layers,
            "layer_count": len(all_layers),
        },
        "summary": {
            "footprint_count": len(components),
            "smd_count": smd_count,
            "tht_count": tht_count,
            "dnp_count": dnp_count,
            "net_count": len(active_nets),
            "track_segment_count": segment_count,
            "via_count": via_count,
            "zone_count": zone_count,
            "unconnected_pad_count": unconnected_pads,
        },
        "footprints": components[:max_components],
        "footprints_truncated": len(components) > max_components,
        "nets": active_nets[:max_nets],
        "nets_truncated": len(active_nets) > max_nets,
    }


def _resolve_symbol_instance_ref(sym: Sequence[SExpr]) -> Optional[str]:
    inst = _first_child(sym, "instances")
    if not inst:
        return None
    for proj in _children(inst, "project"):
        for path_node in _children(proj, "path"):
            ref = _scalar_value(path_node, "reference")
            if ref:
                return ref
    return None


def inspect_schematic(
    path: Union[str, Path],
    *,
    max_components: int = 200,
    max_nets: int = 200,
) -> Dict[str, Any]:
    """Parse a `.kicad_sch` file and return a context-friendly JSON-serializable summary."""
    sch_path = Path(path)
    text = sch_path.read_text(encoding="utf-8", errors="replace")
    parsed = parse_sexpr(text)
    if not parsed or not isinstance(parsed[0], list) or _tag(parsed[0]) != "kicad_sch":
        raise SExprError(f"File is not a valid KiCad schematic (.kicad_sch): {sch_path}")

    root = parsed[0]
    version = _scalar_value(root, "version")
    generator = _scalar_value(root, "generator")
    generator_version = _scalar_value(root, "generator_version")
    paper = _scalar_value(root, "paper")
    title_block = _parse_title_block(root)

    components: List[Dict[str, Any]] = []
    power_rails: List[str] = []
    seen_power = set()
    power_symbol_count = 0
    dnp_count = 0

    for sym in _children(root, "symbol"):
        lib_id = _scalar_value(sym, "lib_id") or ""
        x, y, rot = _parse_at(sym)
        props = _extract_properties(sym)
        ref = _resolve_symbol_instance_ref(sym) or props.get("Reference", "")
        val = props.get("Value", "")
        footprint = props.get("Footprint", "")
        unit = _to_int(_scalar_value(sym, "unit")) or 1
        in_bom = _scalar_value(sym, "in_bom") != "no"
        on_board = _scalar_value(sym, "on_board") != "no"
        is_dnp = _scalar_value(sym, "dnp") == "yes"

        is_power = (
            lib_id.startswith("power:")
            or ref.startswith("#PWR")
            or ref.startswith("#FLG")
        )
        if is_power:
            power_symbol_count += 1
            if val and not val.startswith("PWR_FLAG") and val not in seen_power:
                seen_power.add(val)
                power_rails.append(val)
            continue

        if is_dnp:
            dnp_count += 1

        comp: Dict[str, Any] = {
            "reference": ref,
            "value": val,
            "lib_id": lib_id,
            "footprint": footprint,
            "unit": unit,
            "x_mm": round(x, 3) if x is not None else None,
            "y_mm": round(y, 3) if y is not None else None,
            "in_bom": in_bom,
            "on_board": on_board,
        }
        if is_dnp:
            comp["dnp"] = True
        components.append(comp)

    components.sort(key=lambda c: (c["reference"] or "~", c["lib_id"]))

    # Labels / nets
    local_labels = sorted(
        {
            n[1]
            for n in _children(root, "label")
            if len(n) >= 2 and isinstance(n[1], str)
        }
    )
    global_labels = sorted(
        {
            n[1]
            for n in _children(root, "global_label")
            if len(n) >= 2 and isinstance(n[1], str)
        }
    )
    hierarchical_labels = sorted(
        {
            n[1]
            for n in _children(root, "hierarchical_label")
            if len(n) >= 2 and isinstance(n[1], str)
        }
    )

    # Sub-sheets
    sheets: List[Dict[str, Any]] = []
    for sh in _children(root, "sheet"):
        sh_props = _extract_properties(sh)
        pins = [
            p[1]
            for p in _children(sh, "pin")
            if len(p) >= 2 and isinstance(p[1], str)
        ]
        sheets.append(
            {
                "name": sh_props.get("Sheetname", ""),
                "file": sh_props.get("Sheetfile", ""),
                "pins": pins,
            }
        )

    wire_count = len(_children(root, "wire"))
    junction_count = len(_children(root, "junction"))
    no_connect_count = len(_children(root, "no_connect"))

    named_nets = sorted(set(local_labels + global_labels + hierarchical_labels + power_rails))

    return {
        "kind": "schematic",
        "file": str(sch_path),
        "version": version,
        "generator": generator,
        "generator_version": generator_version,
        "paper": paper,
        "title_block": title_block,
        "summary": {
            "component_count": len(components),
            "power_symbol_count": power_symbol_count,
            "dnp_count": dnp_count,
            "sheet_count": len(sheets),
            "named_net_count": len(named_nets),
            "wire_count": wire_count,
            "junction_count": junction_count,
            "no_connect_count": no_connect_count,
        },
        "components": components[:max_components],
        "components_truncated": len(components) > max_components,
        "nets": {
            "power_rails": sorted(power_rails)[:max_nets],
            "local_labels": local_labels[:max_nets],
            "global_labels": global_labels[:max_nets],
            "hierarchical_labels": hierarchical_labels[:max_nets],
        },
        "sheets": sheets,
    }


def _find_project_files(target: Path) -> Tuple[Optional[Path], Optional[Path]]:
    if target.is_dir():
        pcbs = sorted(target.glob("*.kicad_pcb"))
        schs = sorted(target.glob("*.kicad_sch"))
        return (pcbs[0] if pcbs else None, schs[0] if schs else None)

    suffix = target.suffix.lower()
    if suffix == ".kicad_pcb":
        sibling_sch = target.with_suffix(".kicad_sch")
        return (target, sibling_sch if sibling_sch.exists() else None)
    if suffix == ".kicad_sch":
        sibling_pcb = target.with_suffix(".kicad_pcb")
        return (sibling_pcb if sibling_pcb.exists() else None, target)
    if suffix == ".kicad_pro":
        pcb = target.with_suffix(".kicad_pcb")
        sch = target.with_suffix(".kicad_sch")
        return (pcb if pcb.exists() else None, sch if sch.exists() else None)

    raise FileNotFoundError(
        f"Expected a .kicad_pcb, .kicad_sch, .kicad_pro file or project directory: {target}"
    )


def inspect_board(
    path: Union[str, Path],
    *,
    max_components: int = 200,
    max_nets: int = 200,
) -> Dict[str, Any]:
    """Inspect a KiCad board, schematic, or project directory into context-friendly JSON."""
    target = Path(path)
    if not target.exists():
        raise FileNotFoundError(f"KiCad target not found: {target}")

    pcb_path, sch_path = _find_project_files(target)
    if pcb_path is None and sch_path is None:
        raise FileNotFoundError(f"No .kicad_pcb or .kicad_sch files found at: {target}")

    # If user explicitly passed a single .kicad_sch or .kicad_pcb, inspect both if sibling exists
    pcb_data = (
        inspect_pcb(pcb_path, max_components=max_components, max_nets=max_nets)
        if pcb_path
        else None
    )
    sch_data = (
        inspect_schematic(sch_path, max_components=max_components, max_nets=max_nets)
        if sch_path
        else None
    )

    if pcb_data and not sch_data:
        return pcb_data
    if sch_data and not pcb_data:
        return sch_data

    assert pcb_data is not None and sch_data is not None
    return {
        "kind": "project",
        "pcb_file": pcb_data["file"],
        "schematic_file": sch_data["file"],
        "board": pcb_data["board"],
        "pcb_summary": pcb_data["summary"],
        "schematic_summary": sch_data["summary"],
        "title_block": pcb_data["title_block"] or sch_data["title_block"],
        "footprints": pcb_data["footprints"],
        "footprints_truncated": pcb_data["footprints_truncated"],
        "components": sch_data["components"],
        "components_truncated": sch_data["components_truncated"],
        "nets": pcb_data["nets"],
        "nets_truncated": pcb_data["nets_truncated"],
        "schematic_labels": sch_data["nets"],
        "sheets": sch_data["sheets"],
    }
