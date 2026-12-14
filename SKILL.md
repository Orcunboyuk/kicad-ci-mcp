---
name: kicad-ci-mcp
description: >-
  Inspect KiCad 10 schematics/PCBs without context bloat, run deterministic ERC/DRC checks,
  export JLCPCB/PCBWay manufacturing fab packs, and render SVG/3D previews via CLI or MCP.
---

# KiCad CI & MCP Workflow

Use `kicad-ci-mcp` when auditing or shipping KiCad 8/9/10 projects:

1. Inspect board dimensions, copper layers, components, and nets without loading huge raw `.kicad_pcb` files:
   ```bash
   kicad-ci-mcp inspect path/to/project --json
   ```
2. Run deterministic ERC and DRC gates:
   ```bash
   kicad-ci-mcp erc path/to/project --fail-on-errors --json
   kicad-ci-mcp drc path/to/project --fail-on-errors --json
   ```
3. Export a manufacturing fab pack (Gerbers + Excellon drill + JLCPCB/PCBWay BOM & CPL + ZIP):
   ```bash
   kicad-ci-mcp fab-pack path/to/project --fab jlcpcb --out ./fab_out
   ```
4. Render 2D SVG or 3D PNG previews for visual verification:
   ```bash
   kicad-ci-mcp render path/to/project --out ./preview.svg
   kicad-ci-mcp render path/to/project --out ./render_top.png --side top --quality high
   ```
5. Or attach `kicad-ci-mcp mcp` as a stdio MCP server and call `inspect_board`, `run_erc`, `run_drc`, `export_fab_pack`, and `render_preview`.
