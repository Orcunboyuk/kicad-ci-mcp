# Contributing

Contributions are welcome!

## Development Setup

```bash
git clone https://github.com/Orcunboyuk/kicad-ci-mcp.git
cd kicad-ci-mcp
pip install --no-deps -e .
python -m unittest discover -s tests -v
```

## Guidelines

- Keep `kicad-ci-mcp` **zero-dependency** (Python 3.10+ standard library only).
- Ensure all `unittest` cases pass without requiring `kicad-cli` in CI (mock subprocess calls and use `@unittest.skipUnless` for live `kicad-cli` integration tests).
- Never commit private hardware designs or customer board files.
