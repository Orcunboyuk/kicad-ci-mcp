"""Pure-Python zero-dependency interactive offline HTML BOM generator."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from .sexpr import _children, _find_project_files, _first_child, inspect_pcb, inspect_schematic, parse_sexpr


def _extract_part_numbers(sch_path: Optional[Path]) -> Dict[str, Dict[str, str]]:
    """Extract LCSC / MPN / Manufacturer / Description fields per reference from .kicad_sch."""
    result: Dict[str, Dict[str, str]] = {}
    if sch_path is None or not sch_path.is_file():
        return result
    try:
        roots = parse_sexpr(sch_path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return result
    if not roots or not isinstance(roots[0], list):
        return result
    for sym in _children(roots[0], "symbol"):
        if _first_child(sym, "at") is None:
            continue
        ref = ""
        meta: Dict[str, str] = {}
        for prop in _children(sym, "property"):
            if len(prop) >= 3 and isinstance(prop[1], str) and isinstance(prop[2], str):
                key = prop[1].strip()
                val = prop[2].strip()
                kl = key.lower()
                if kl == "reference":
                    ref = val
                elif kl in ("lcsc", "lcsc part", "lcsc part #", "jlcpcb") and val:
                    meta["lcsc"] = val
                elif kl in ("mpn", "part number", "mfr_part") and val:
                    meta["mpn"] = val
                elif kl in ("manufacturer", "mfr") and val:
                    meta["manufacturer"] = val
                elif kl == "description" and val:
                    meta["description"] = val
        if ref and not ref.startswith("#"):
            existing = result.setdefault(ref, {})
            existing.update(meta)
    return result


def generate_interactive_bom_html(
    input_path: Union[str, Path],
    output_html: Union[str, Path],
) -> Dict[str, Any]:
    """Generate a self-contained offline interactive HTML BOM checklist from PCB/schematic."""
    target = Path(input_path)
    pcb_path, sch_path = _find_project_files(target)
    if pcb_path is None and sch_path is None:
        raise FileNotFoundError(f"No .kicad_pcb or .kicad_sch found for: {target}")

    pcb_info = inspect_pcb(pcb_path, max_components=5000, max_nets=0) if pcb_path else {}
    sch_info = inspect_schematic(sch_path, max_components=5000, max_nets=0) if sch_path else {}
    part_meta = _extract_part_numbers(sch_path)

    # Build unified component list (prefer PCB placement data enriched with schematic metadata)
    rows_by_ref: Dict[str, Dict[str, Any]] = {}
    for comp in sch_info.get("components", []):
        if comp.get("dnp") or comp.get("in_bom") is False:
            continue
        ref = comp.get("reference", "")
        if not ref:
            continue
        meta = part_meta.get(ref, {})
        rows_by_ref[ref] = {
            "ref": ref,
            "value": comp.get("value", ""),
            "footprint": comp.get("footprint", ""),
            "layer": "-",
            "mount": "-",
            "pos": "-",
            "lcsc": meta.get("lcsc", ""),
            "mpn": meta.get("mpn", ""),
        }

    for fp in pcb_info.get("footprints", []):
        if fp.get("dnp"):
            rows_by_ref.pop(fp.get("reference", ""), None)
            continue
        ref = fp.get("reference", "")
        if not ref:
            continue
        meta = part_meta.get(ref, {})
        entry = rows_by_ref.setdefault(
            ref,
            {
                "ref": ref,
                "value": fp.get("value", ""),
                "footprint": fp.get("footprint", ""),
                "lcsc": meta.get("lcsc", ""),
                "mpn": meta.get("mpn", ""),
            },
        )
        entry["value"] = entry["value"] or fp.get("value", "")
        entry["footprint"] = entry["footprint"] or fp.get("footprint", "")
        entry["layer"] = fp.get("layer", "F.Cu")
        entry["mount"] = fp.get("mount_type", "other")
        entry["pos"] = f"({fp.get('x_mm', 0):.2f}, {fp.get('y_mm', 0):.2f}) {fp.get('rotation_deg', 0):.0f}°"

    # Group by (value, footprint, layer, lcsc, mpn)
    groups: Dict[Tuple[str, str, str, str, str], List[Dict[str, Any]]] = {}
    for item in sorted(rows_by_ref.values(), key=lambda r: r["ref"]):
        key = (item["value"], item["footprint"], item["layer"], item["lcsc"], item["mpn"])
        groups.setdefault(key, []).append(item)

    grouped_rows: List[Dict[str, Any]] = []
    for idx, ((val, fp, layer, lcsc, mpn), items) in enumerate(sorted(groups.items()), start=1):
        grouped_rows.append(
            {
                "id": idx,
                "qty": len(items),
                "refs": ", ".join(it["ref"] for it in items),
                "value": val,
                "footprint": fp,
                "layer": layer,
                "mount": items[0]["mount"],
                "lcsc": lcsc,
                "mpn": mpn,
                "coords": "; ".join(f"{it['ref']}: {it['pos']}" for it in items),
            }
        )

    title_block = pcb_info.get("title_block") or sch_info.get("title_block") or {}
    board_title = title_block.get("title") or (pcb_path.stem if pcb_path else sch_path.stem)  # type: ignore[union-attr]
    dims = (pcb_info.get("board") or {}).get("dimensions") or {}
    dim_str = f"{dims['width_mm']} × {dims['height_mm']} mm" if dims else "N/A"
    storage_key = f"kicad_ci_ibom_{board_title}".replace(" ", "_")

    rows_json = json.dumps(grouped_rows, ensure_ascii=False).replace("</", "<\\/")
    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(board_title)} — Interactive BOM</title>
<style>
  :root {{ --bg:#0f172a; --card:#1e293b; --text:#f1f5f9; --muted:#94a3b8; --border:#334155; --accent:#38bdf8; --ok:#22c55e; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--text); padding:20px; }}
  header {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px; margin-bottom:16px; }}
  h1 {{ margin:0; font-size:1.35rem; }}
  .meta {{ color:var(--muted); font-size:0.9rem; }}
  .controls {{ display:flex; flex-wrap:wrap; gap:10px; margin-bottom:14px; }}
  input[type="search"], select {{ background:var(--card); color:var(--text); border:1px solid var(--border); border-radius:6px; padding:8px 10px; font-size:0.9rem; }}
  button {{ background:var(--card); color:var(--text); border:1px solid var(--border); border-radius:6px; padding:8px 12px; cursor:pointer; }}
  button:hover {{ border-color:var(--accent); }}
  .progress {{ font-size:0.9rem; color:var(--ok); font-weight:600; align-self:center; }}
  table {{ width:100%; border-collapse:collapse; background:var(--card); border-radius:8px; overflow:hidden; font-size:0.88rem; }}
  th, td {{ padding:9px 10px; border-bottom:1px solid var(--border); text-align:left; vertical-align:top; }}
  th {{ background:#0b1220; color:var(--muted); font-weight:600; position:sticky; top:0; }}
  tr.done {{ opacity:0.55; text-decoration:line-through; }}
  a {{ color:var(--accent); text-decoration:none; }}
  .coords {{ color:var(--muted); font-size:0.8rem; max-width:340px; word-break:break-word; }}
</style>
</head>
<body>
<header>
  <div>
    <h1>{html.escape(board_title)} — Interactive BOM</h1>
    <div class="meta">Board: {html.escape(dim_str)} | Groups: {len(grouped_rows)} | Components: {len(rows_by_ref)} | Generated by kicad-ci-mcp</div>
  </div>
  <div class="progress" id="progress">0 / {len(grouped_rows)} placed</div>
</header>
<div class="controls">
  <input id="q" type="search" placeholder="Filter refs, value, footprint, LCSC..." size="34">
  <select id="layer"><option value="">All Layers</option><option value="F.Cu">F.Cu (Top)</option><option value="B.Cu">B.Cu (Bottom)</option></select>
  <button id="reset">Reset Checklist</button>
</div>
<table>
  <thead><tr><th>Done</th><th>Qty</th><th>Designators</th><th>Value</th><th>Footprint</th><th>Layer</th><th>LCSC / MPN</th><th>Placement</th></tr></thead>
  <tbody id="body"></tbody>
</table>
<script>
const ROWS = {rows_json};
const KEY = {json.dumps(storage_key)};
let checked = JSON.parse(localStorage.getItem(KEY) || "{{}}");
const body = document.getElementById("body");
const q = document.getElementById("q");
const layerSel = document.getElementById("layer");
const prog = document.getElementById("progress");
function save() {{ localStorage.setItem(KEY, JSON.stringify(checked)); }}
function esc(s) {{ return String(s||"").replace(/[&<>"']/g, m => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[m])); }}
function render() {{
  const term = q.value.trim().toLowerCase();
  const lyr = layerSel.value;
  let doneCount = 0;
  body.innerHTML = "";
  for (const r of ROWS) {{
    if (checked[r.id]) doneCount++;
    if (lyr && r.layer !== lyr) continue;
    const hay = `${{r.refs}} ${{r.value}} ${{r.footprint}} ${{r.lcsc}} ${{r.mpn}}`.toLowerCase();
    if (term && !hay.includes(term)) continue;
    const tr = document.createElement("tr");
    if (checked[r.id]) tr.className = "done";
    const pn = r.lcsc ? `<a href="https://www.lcsc.com/search?q=${{encodeURIComponent(r.lcsc)}}" target="_blank" rel="noopener">${{esc(r.lcsc)}}</a>` : esc(r.mpn || "-");
    tr.innerHTML = `<td><input type="checkbox" ${{checked[r.id]?"checked":""}}></td><td>${{r.qty}}</td><td><b>${{esc(r.refs)}}</b></td><td>${{esc(r.value)}}</td><td>${{esc(r.footprint)}}</td><td>${{esc(r.layer)}}</td><td>${{pn}}</td><td class="coords">${{esc(r.coords)}}</td>`;
    tr.querySelector("input").addEventListener("change", e => {{ checked[r.id] = e.target.checked; save(); render(); }});
    body.appendChild(tr);
  }}
  prog.textContent = `${{doneCount}} / ${{ROWS.length}} placed`;
}}
q.addEventListener("input", render);
layerSel.addEventListener("change", render);
document.getElementById("reset").addEventListener("click", () => {{ checked = {{}}; save(); render(); }});
render();
</script>
</body>
</html>
"""
    out = Path(output_html)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc, encoding="utf-8")
    return {
        "html_path": str(out),
        "group_count": len(grouped_rows),
        "component_count": len(rows_by_ref),
    }
