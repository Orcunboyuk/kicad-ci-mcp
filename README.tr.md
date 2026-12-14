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
2. **Fiziksel & Üretim DFM Denetimi (`audit_dfm`)** — `kicad-cli` olmadan JLCPCB/PCBWay minimum yol genişliği, via delik/annular ring limitleri, **karşı yüz THT–SMT pad çakışması**, **vida deliği (M2.5/M3) keepout ihlali**, kart dışı footprint, silkscreen okunabilirliği ve BOM/LCSC/DNP eksiklerini yakalar.
3. **Deterministik ERC & DRC Kapıları (`run_erc`, `run_drc`)** — `kicad-cli` üzerinden `--schematic-parity` ve `--refill-zones` destekli JSON rapor alır; hata/uyarı/bağlanmamış pin sayılarını temiz özet olarak döner.
4. **Tam Netlist Çıkarımı (`get_netlist`)** — Hiyerarşik sayfaları ve çok-birimli IC'leri çözen resmi KiCad netlist'ini kompakt JSON'a dönüştürür.
5. **Güvenli Şematik Özellik Yaması (`patch_properties`)** — `.kicad_sch` içindeki `Value`, `Footprint`, `LCSC`, `MPN`, `DNP` alanlarını biçimlendirmeyi ve UUID'leri bozmadan (`.bak` yedeği ve `--dry-run` desteğiyle) günceller.
6. **Tek Komutla Üretim Paketi (`export_fab_pack`)** — Gerber + Excellon delik + **JLCPCB/PCBWay** uyumlu CPL & `LCSC Part #` destekli BOM + çevrimdışı **İnteraktif HTML BOM** (`*_bom.html`) + opsiyonel **Şematik PDF** (`--include-docs`) + ZIP üretir.
7. **Görsel Doğrulama (`render_preview`)** — 2D vektör SVG (`pcb_svg`, `sch_svg`) veya 3D PNG/JPEG (`pcb_3d`) görseller üretir.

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

# ERC / DRC / fiziksel DFM doğrulaması (hata varsa exit code 2)
kicad-ci-mcp erc proje_klasoru --fail-on-errors --json
kicad-ci-mcp drc proje_klasoru --fail-on-errors --json
kicad-ci-mcp dfm proje_klasoru --fab jlcpcb --fail-on-errors --json

# Netlist çıkarımı ve güvenli LCSC/MPN özellik yaması
kicad-ci-mcp netlist proje_klasoru --json
kicad-ci-mcp patch proje_klasoru --set R1:LCSC=C17673 --dry-run --json

# JLCPCB üretim paketi (+ interaktif HTML BOM ve şematik PDF)
kicad-ci-mcp fab-pack proje_klasoru --fab jlcpcb --include-docs --out ./fab_out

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
