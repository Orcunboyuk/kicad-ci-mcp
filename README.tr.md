# kicad-ci-mcp

[![CI](https://github.com/Orcunboyuk/kicad-ci-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/Orcunboyuk/kicad-ci-mcp/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**KiCad 8/9/10 CI/CD süreçleri ve yapay zeka donanım ajanları için sıfır bağımlılıklı Python CLI & MCP (Model Context Protocol) sunucusu.**

*English documentation: [README.md](README.md)*

---

## Neden `kicad-ci-mcp`?

Ham `.kicad_pcb` ve `.kicad_sch` dosyaları kolayca 50.000–300.000+ tokena ulaşarak yapay zeka ajanlarının bağlam penceresini şişirir. Ayrıca `kicad-cli` ham Gerber çıktısında üretim dışı yardımcı katmanları da (`Courtyard`, `Margin`, `Fab`) dışa aktarır.

`kicad-ci-mcp` bunları **hiçbir ek Python paketi olmadan** çözer:

1. **Saf Python S-Expression Analizörü (`inspect_board`)** — `kicad-cli` olmadan kart boyutlarını, bakır katmanlarını, SMD/THT/DNP komponentleri, net bağlantılarını, yol/via sayılarını ve alt şemaları özet JSON olarak çıkarır. **KiCad 10'un yeni `(net "GND")` sözdizimini** ve KiCad 6–9 `(net 1 "GND")` formatını birlikte destekler.
2. **Deterministik ERC & DRC Kapıları (`run_erc`, `run_drc`)** — `kicad-cli` üzerinden `--schematic-parity` ve `--refill-zones` destekli JSON rapor alır; hata/uyarı/bağlanmamış pin sayılarını temiz özet olarak döner.
3. **Tek Komutla Üretim Paketi (`export_fab_pack`)** — Yalnızca üretim için gerekli Gerber + Excellon delik dosyalarını alır; **JLCPCB** (`Designator,Mid X,Mid Y,Layer,Rotation` CPL ve DNP filtrelenmiş `Comment,Designator,Footprint,Quantity` BOM) veya **PCBWay** formatına dönüştürüp ZIP paketler.
4. **Görsel Doğrulama (`render_preview`)** — 2D vektör SVG (`pcb_svg`, `sch_svg`) veya 3D PNG/JPEG (`pcb_3d`) görseller üretir.

---

## Kurulum ve Hızlı Başlangıç

```bash
git clone https://github.com/Orcunboyuk/kicad-ci-mcp.git
cd kicad-ci-mcp
pip install --no-deps -e .

# Ortam kontrolü
kicad-ci-mcp doctor

# Proje inceleme (kicad-cli gerekmez)
kicad-ci-mcp inspect tests/fixtures/rc_filter

# ERC / DRC doğrulaması (hata varsa exit code 2)
kicad-ci-mcp erc proje_klasoru --fail-on-errors --json
kicad-ci-mcp drc proje_klasoru --fail-on-errors --json

# JLCPCB üretim paketi
kicad-ci-mcp fab-pack proje_klasoru --fab jlcpcb --out ./fab_out

# SVG / 3D PNG önizleme
kicad-ci-mcp render proje_klasoru --out ./onizleme.svg
```

## MCP Sunucusu Olarak Kullanım

```json
{
  "mcpServers": {
    "kicad-ci": {
      "command": "kicad-ci-mcp",
      "args": ["mcp"]
    }
  }
}
```

## Lisans

MIT — ayrıntılar için [LICENSE](LICENSE).
