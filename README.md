# kicad-ci-mcp

[![CI](https://github.com/Orcunboyuk/kicad-ci-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/Orcunboyuk/kicad-ci-mcp/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![MCP](https://img.shields.io/badge/MCP-stdio%20JSON--RPC%202.0-purple.svg)](server.json)

**Zero-dependency Python CLI & Model Context Protocol (MCP) server for KiCad 8/9/10 CI/CD and AI hardware engineering agents.**

*Türkçe dokümantasyon için [README.tr.md](README.tr.md) dosyasına göz atabilirsiniz.*

---

## Why `kicad-ci-mcp`?

Raw `.kicad_pcb` and `.kicad_sch` files are massive S-expression trees that easily consume 50k–300k+ tokens, causing AI coding agents to lose context or hallucinate coordinates. Meanwhile, KiCad's `kicad-cli` emits verbose reports and dumps every auxiliary layer when exporting Gerbers.

`kicad-ci-mcp` solves both problems with **zero Python dependencies**:

1. **Pure-Python S-Expression Inspector (`inspect_board`)** — Extracts board dimensions, copper stackup, SMD/THT/DNP footprints, nets, tracks/vias, and hierarchical schematic sheets into compact JSON *without* requiring `kicad-cli`. Supports **KiCad 10 inline `(net "GND")` syntax** as well as KiCad 6–9 numeric net declarations.
2. **Physical & Manufacturing DFM Audit (`audit_dfm`)** — Pure-Python engine that catches blind spots missed by 2D DRC: **JLCPCB / PCBWay** min track width, via drill/diameter/annular ring limits, **cross-layer THT vs opposite-side SMT collisions**, **mounting hole hardware keepout intrusions**, off-board footprints, silkscreen readability, duplicate references, and BOM/LCSC/DNP readiness.
3. **Deterministic ERC & DRC Gates (`run_erc`, `run_drc`)** — Runs `kicad-cli` in headless JSON mode with `--schematic-parity` and `--refill-zones`, returning crisp violation counts and truncated, context-safe violation summaries.
4. **Authoritative Netlist Extraction (`get_netlist`)** — Exports and parses KiCad's XML netlist (resolving hierarchical sheets, multi-unit ICs, and power rails) into compact JSON.
5. **Surgical S-Expression Property Patcher (`patch_properties`)** — Safely updates or adds `Value`, `Footprint`, `LCSC`, `MPN`, `Manufacturer`, `Datasheet`, `Description`, or `DNP` fields in `.kicad_sch` while preserving formatting, UUIDs, dry-run diff previews, automatic `.bak` backups, and strict S-expression validation.
6. **One-Command Manufacturing Fab Packs (`export_fab_pack`)** — Exports filtered copper + fab Gerbers, Excellon drill files, **JLCPCB/PCBWay** normalized CPL & BOM (including `LCSC Part #`), an offline **Interactive HTML BOM** (`*_bom.html`), optional **Schematic PDF** (`--include-docs`), and ready-to-upload ZIP bundles.
7. **Visual Verification Renders (`render_preview`)** — Exports 2D vector SVGs (`pcb_svg`, `sch_svg`) or 3D raytraced board PNG/JPEG renders (`pcb_3d`, orthographic or isometric perspective).

---

## Installation

```bash
pip install kicad-ci-mcp
# or from source:
git clone https://github.com/Orcunboyuk/kicad-ci-mcp.git
cd kicad-ci-mcp
pip install --no-deps -e .
```

> **Note:** `inspect` and `inspect_board` work anywhere with Python 3.10+ alone. `erc`, `drc`, `fab-pack`, and `render` require KiCad 8/9/10 (`kicad-cli`) installed locally or specified via `KICAD_CLI_PATH` / `--kicad-cli`.

---

## Quickstart (CLI)

```bash
# 1. Verify environment & kicad-cli detection
kicad-ci-mcp doctor

# 2. Inspect a KiCad project/board/schematic (no kicad-cli required)
kicad-ci-mcp inspect tests/fixtures/rc_filter
kicad-ci-mcp inspect tests/fixtures/rc_filter --json

# 3. Run ERC / DRC / physical DFM gates (exit code 2 on errors for CI)
kicad-ci-mcp erc path/to/project --fail-on-errors --json
kicad-ci-mcp drc path/to/project --fail-on-errors --json
kicad-ci-mcp dfm path/to/project --fab jlcpcb --fail-on-errors --json

# 4. Extract authoritative hierarchical netlist or surgically patch LCSC/MPN properties
kicad-ci-mcp netlist path/to/project --json
kicad-ci-mcp patch path/to/project --set R1:LCSC=C17673 --dry-run --json

# 5. Export JLCPCB or PCBWay fabrication bundle (+ offline interactive HTML BOM & optional PDF)
kicad-ci-mcp fab-pack path/to/project --fab jlcpcb --include-docs --out ./fab_out

# 6. Render 2D SVG or 3D PNG preview
kicad-ci-mcp render path/to/project --out ./preview.svg
kicad-ci-mcp render path/to/project --out ./iso.png --perspective --quality high
```

---

## MCP Server Integration

Start the JSON-RPC 2.0 stdio server:

```bash
kicad-ci-mcp mcp
```

### Claude Desktop / Cursor / VS Code / Antigravity Config

```json
{
  "mcpServers": {
    "kicad-ci": {
      "command": "kicad-ci-mcp",
      "args": ["mcp"],
      "env": {
        "KICAD_CLI_PATH": "C:\\Program Files\\KiCad\\10.0\\bin\\kicad-cli.exe"
      }
    }
  }
}
```
*(Omit `env` if `kicad-cli` is already on `PATH` or installed in the default OS directory.)*

### Exposed MCP Tools

| Tool | Description | Requires `kicad-cli` |
| :--- | :--- | :--- |
| `inspect_board` | Parse `.kicad_pcb`, `.kicad_sch`, `.kicad_pro`, or folder into compact JSON | No |
| `audit_dfm` | Pure-Python physical & fab DFM audit (track/via limits, THT-SMT opposite-layer clashes, mounting hole keepouts, silkscreen, BOM/LCSC readiness) | No |
| `patch_properties` | Surgically update/add schematic component properties (`Value`, `LCSC`, `MPN`, `DNP`, etc.) with dry-run and `.bak` backup | No |
| `run_erc` | Run schematic ERC and return counts + truncated violations | Yes |
| `run_drc` | Run PCB DRC (`--schematic-parity`, `--refill-zones`) and return summary | Yes |
| `get_netlist` | Export & parse authoritative KiCad XML netlist (hierarchical sheets & multi-unit ICs) | Yes |
| `export_fab_pack` | Generate Gerber + Drill + normalized JLCPCB/PCBWay BOM & CPL + offline Interactive HTML BOM + optional schematic PDF + ZIPs | Yes |
| `render_preview` | Render PCB 2D SVG, PCB 3D PNG/JPEG, or schematic SVG | Yes |

---

## GitHub Actions CI Example

```yaml
- name: Run KiCad ERC & DRC Gate
  run: |
    pip install kicad-ci-mcp
    kicad-ci-mcp inspect hardware/ --json
    kicad-ci-mcp erc hardware/ --fail-on-errors
    kicad-ci-mcp drc hardware/ --fail-on-errors
    kicad-ci-mcp fab-pack hardware/ --fab jlcpcb --out release/fab
```

---

## Development & Tests

```bash
python -m unittest discover -s tests -v
```

Unit tests mock `kicad-cli` subprocess calls so CI runs cleanly on Linux and Windows without KiCad installed, while `RealKiCadIntegrationTests` automatically runs end-to-end verification whenever `kicad-cli` is detected on the host.

## License

MIT — see [LICENSE](LICENSE).
