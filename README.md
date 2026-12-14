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
2. **Deterministic ERC & DRC Gates (`run_erc`, `run_drc`)** — Runs `kicad-cli` in headless JSON mode with `--schematic-parity` and `--refill-zones`, returning crisp violation counts and truncated, context-safe violation summaries.
3. **One-Command Manufacturing Fab Packs (`export_fab_pack`)** — Exports only the required copper + fab layers (no Courtyard/Margin noise), generates Excellon drill files, normalizes KiCad POS/BOM into **JLCPCB** (`Designator,Mid X,Mid Y,Layer,Rotation` & `Comment,Designator,Footprint,Quantity`, DNP filtered) or **PCBWay** formats, and bundles clean ZIP archives.
4. **Visual Verification Renders (`render_preview`)** — Exports 2D vector SVGs (`pcb_svg`, `sch_svg`) or 3D raytraced board PNG/JPEG renders (`pcb_3d`, orthographic or isometric perspective).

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

# 3. Run ERC / DRC gates (exit code 2 on errors for CI)
kicad-ci-mcp erc path/to/project --fail-on-errors --json
kicad-ci-mcp drc path/to/project --fail-on-errors --json

# 4. Export JLCPCB or PCBWay fabrication bundle
kicad-ci-mcp fab-pack path/to/project --fab jlcpcb --out ./fab_out

# 5. Render 2D SVG or 3D PNG preview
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
| `run_erc` | Run schematic ERC and return counts + truncated violations | Yes |
| `run_drc` | Run PCB DRC (`--schematic-parity`, `--refill-zones`) and return summary | Yes |
| `export_fab_pack` | Generate Gerber + Drill + normalized JLCPCB/PCBWay BOM & CPL + ZIPs | Yes |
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
