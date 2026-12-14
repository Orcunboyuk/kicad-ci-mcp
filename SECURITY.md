# Security Policy

## Supported Versions

| Version | Supported |
| ------- | --------- |
| 0.1.x   | Yes       |

## Reporting a Vulnerability

Please report security issues privately via GitHub Security Advisories at:
https://github.com/Orcunboyuk/kicad-ci-mcp/security/advisories/new

Do not open public issues with exploit details for unpatched vulnerabilities.
`kicad-ci-mcp` executes `kicad-cli` using argument lists (`shell=False`) and parses `.kicad_pcb`/`.kicad_sch` files with an iterative stack-based S-expression parser.
