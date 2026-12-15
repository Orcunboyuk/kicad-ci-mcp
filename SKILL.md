---
name: kicad-ci-mcp
description: Inspect KiCad 8/9/10 schematics and PCBs without context bloat, run deterministic ERC/DRC and physical DFM audits, extract netlists, surgically patch component properties (LCSC/MPN/Value/DNP), export JLCPCB/PCBWay fab packs + interactive HTML BOM, and render SVG/3D previews via MCP or CLI.
---

# KiCad CI & MCP Workflow (v0.2.0)

Use `kicad-ci-mcp` whenever inspecting, auditing, patching metadata, rendering, or preparing KiCad 8/9/10 projects for manufacturing. Prefer the MCP tools when connected, or the `kicad-ci-mcp` CLI as fallback:

1. **Context-safe board inspection (pure Python, no `kicad-cli` needed):**
   - MCP: `inspect_board(path="path/to/project")`
   - CLI: `kicad-ci-mcp inspect path/to/project --json`
2. **Physical & Manufacturing DFM Audit (pure Python, catches 2D DRC blind spots):**
   - MCP: `audit_dfm(path="path/to/project", fab="jlcpcb")`
   - CLI: `kicad-ci-mcp dfm path/to/project --fab jlcpcb --fail-on-errors --json`
   - Checks fab min track/via/annular-ring limits, cross-layer THT vs opposite-layer SMT collisions, mounting hole keepout intrusions, off-board footprints, silkscreen readability, duplicate refs, and BOM/LCSC/DNP readiness.
3. **Deterministic ERC, DRC & Netlist gates:**
   - MCP: `run_erc`, `run_drc`, `get_netlist`
   - CLI:
     ```bash
     kicad-ci-mcp erc path/to/project --fail-on-errors --json
     kicad-ci-mcp drc path/to/project --fail-on-errors --json
     kicad-ci-mcp netlist path/to/project --json
     ```
4. **Surgical Schematic Property Patching (`Value`, `LCSC`, `MPN`, `DNP`, etc.):**
   - MCP: `patch_properties(path="...", updates={"R1": {"LCSC": "C17673"}}, dry_run=true)`
   - CLI: `kicad-ci-mcp patch path/to/project --set R1:LCSC=C17673 --dry-run --json`
5. **2D SVG & 3D Raytraced Visual Verification:**
   - MCP: `render_preview(path="...", output_path="...", kind="auto|pcb_svg|pcb_3d|sch_svg", side="top|bottom", quality="high")`
   - CLI: `kicad-ci-mcp render path/to/project --out ./render_top.png --side top --quality high`
6. **Manufacturing Fab Pack (Gerbers + Drill + JLCPCB/PCBWay BOM/CPL + Interactive HTML BOM + optional Schematic PDF + ZIP):**
   - MCP: `export_fab_pack(path="...", output_dir="./fab_out", fab="jlcpcb", include_ibom=true, include_docs=true)`
   - CLI: `kicad-ci-mcp fab-pack path/to/project --fab jlcpcb --include-docs --out ./fab_out --json`
