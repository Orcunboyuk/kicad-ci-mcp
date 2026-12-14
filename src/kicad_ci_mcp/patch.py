"""Surgical, format-preserving KiCad 10 S-expression property patcher."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from .sexpr import SExprError, _find_project_files, parse_sexpr


def _escape_sexpr_string(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


def _find_matching_paren(text: str, open_idx: int) -> int:
    """Return index of the ')' matching '(' at `open_idx`, respecting quoted strings."""
    n = len(text)
    depth = 0
    i = open_idx
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise SExprError(f"Unclosed '(' starting at offset {open_idx}")


def _iter_direct_child_spans(text: str, parent_start: int, parent_end: int) -> List[Tuple[str, int, int]]:
    """Return `(tag, start_idx, end_idx_inclusive)` for every direct child S-expression list."""
    spans: List[Tuple[str, int, int]] = []
    i = parent_start + 1
    # Skip parent tag
    while i < parent_end and text[i].isspace():
        i += 1
    while i < parent_end and not text[i].isspace() and text[i] not in ("(", ")"):
        i += 1

    in_str = False
    while i < parent_end:
        ch = text[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            i += 1
            continue
        if ch == "(":
            end = _find_matching_paren(text, i)
            # Extract child tag
            j = i + 1
            while j < end and text[j].isspace():
                j += 1
            tag_start = j
            while j < end and not text[j].isspace() and text[j] not in ("(", ")", '"'):
                j += 1
            tag = text[tag_start:j]
            spans.append((tag, i, end))
            i = end + 1
            continue
        i += 1
    return spans


def _parse_quoted_literal(text: str, pos: int) -> Tuple[str, int, int]:
    """Read a quoted string starting at `pos`; return `(unescaped_value, quote_start, quote_end_inclusive)`."""
    if pos >= len(text) or text[pos] != '"':
        raise SExprError(f"Expected quoted string at offset {pos}")
    i = pos + 1
    buf: List[str] = []
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 1
            if i >= len(text):
                raise SExprError("Unterminated escape sequence")
            esc = text[i]
            buf.append({"n": "\n", "r": "\r", "t": "\t"}.get(esc, esc))
            i += 1
        elif c == '"':
            return ("".join(buf), pos, i)
        else:
            buf.append(c)
            i += 1
    raise SExprError(f"Unterminated string literal at offset {pos}")


def _extract_property_key_and_val_span(
    text: str, prop_start: int, prop_end: int
) -> Optional[Tuple[str, str, int, int]]:
    """For `(property "Key" "Val" ...)`, return `(key, val, val_quote_start, val_quote_end)`."""
    i = prop_start + 1
    while i < prop_end and text[i].isspace():
        i += 1
    while i < prop_end and not text[i].isspace():
        i += 1  # skip 'property'
    while i < prop_end and text[i].isspace():
        i += 1
    if i >= prop_end or text[i] != '"':
        return None
    key, _, key_end = _parse_quoted_literal(text, i)
    j = key_end + 1
    while j < prop_end and text[j].isspace():
        j += 1
    if j >= prop_end or text[j] != '"':
        return None
    val, val_start, val_end = _parse_quoted_literal(text, j)
    return (key, val, val_start, val_end)


def _extract_symbol_at_coords(text: str, sym_start: int, sym_end: int) -> Tuple[str, str]:
    for tag, cs, ce in _iter_direct_child_spans(text, sym_start, sym_end):
        if tag == "at":
            m = re.match(r"\(\s*at\s+([-\d.]+)\s+([-\d.]+)", text[cs : ce + 1])
            if m:
                return (m.group(1), m.group(2))
    return ("0", "0")


def _detect_line_indent(text: str, idx: int) -> str:
    line_start = text.rfind("\n", 0, idx) + 1
    indent = []
    i = line_start
    while i < idx and text[i] in (" ", "\t"):
        indent.append(text[i])
        i += 1
    return "".join(indent)


def patch_schematic_properties(
    input_path: Union[str, Path],
    updates: Dict[str, Dict[str, str]],
    *,
    dry_run: bool = False,
    backup: bool = True,
) -> Dict[str, Any]:
    """Surgically update or add component properties in a `.kicad_sch` file.

    Args:
        input_path: Path to `.kicad_sch`, `.kicad_pro`, or project directory.
        updates: Mapping of `{reference: {property_name: new_value}}`, e.g.
            `{"R1": {"Value": "4.7k", "LCSC": "C17673"}, "C1": {"LCSC": "C49678"}}`.
        dry_run: If True, compute changes and validate without modifying disk.
        backup: If True (and not dry_run), create `<file>.bak` before writing.
    """
    if not updates:
        raise ValueError("`updates` must be a non-empty mapping of {reference: {property: value}}.")

    target = Path(input_path)
    if not target.exists():
        raise FileNotFoundError(f"KiCad input not found: {target}")
    _, sch_path = _find_project_files(target)
    if sch_path is None:
        raise FileNotFoundError(f"No .kicad_sch file found for: {target}")

    original = sch_path.read_text(encoding="utf-8", errors="replace")
    root_start = original.find("(")
    if root_start < 0:
        raise SExprError(f"Invalid S-expression file: {sch_path}")
    root_end = _find_matching_paren(original, root_start)

    # Collect edits as (start_idx, end_idx_exclusive, replacement_text)
    replacements: List[Tuple[int, int, str]] = []
    changes: List[Dict[str, Any]] = []
    matched_refs: set[str] = set()

    for tag, sym_start, sym_end in _iter_direct_child_spans(original, root_start, root_end):
        if tag != "symbol":
            continue
        children = _iter_direct_child_spans(original, sym_start, sym_end)
        # Placed schematic symbols always contain an `(at ...)` child
        if not any(ctag == "at" for ctag, _, _ in children):
            continue

        props_by_name: Dict[str, Tuple[str, int, int, int, int]] = {}
        last_prop_end: Optional[int] = None
        last_prop_start: Optional[int] = None
        for ctag, cs, ce in children:
            if ctag == "property":
                parsed = _extract_property_key_and_val_span(original, cs, ce)
                if parsed:
                    pkey, pval, vs, ve = parsed
                    props_by_name[pkey] = (pval, vs, ve, cs, ce)
                    last_prop_start = cs
                    last_prop_end = ce

        ref_entry = props_by_name.get("Reference")
        if not ref_entry:
            continue
        ref = ref_entry[0]
        if ref not in updates:
            continue

        matched_refs.add(ref)
        prop_updates = updates[ref]
        sx, sy = _extract_symbol_at_coords(original, sym_start, sym_end)
        insert_chunks: List[str] = []
        indent = _detect_line_indent(original, last_prop_start) if last_prop_start is not None else "\t\t"

        for prop_name, new_val in prop_updates.items():
            new_val_str = str(new_val)
            escaped = _escape_sexpr_string(new_val_str)

            # Special handling for schematic `(dnp yes|no)` flag
            if prop_name.upper() == "DNP":
                dnp_token = "yes" if new_val_str.strip().lower() in ("1", "true", "yes", "dnp") else "no"
                dnp_span = next(((cs, ce) for ctag, cs, ce in children if ctag == "dnp"), None)
                if dnp_span is not None:
                    old_dnp = original[dnp_span[0] : dnp_span[1] + 1]
                    new_dnp = f"(dnp {dnp_token})"
                    if old_dnp != new_dnp:
                        replacements.append((dnp_span[0], dnp_span[1] + 1, new_dnp))
                        changes.append(
                            {
                                "reference": ref,
                                "property": "DNP",
                                "action": "updated",
                                "old_value": old_dnp,
                                "new_value": new_dnp,
                            }
                        )
                continue

            if prop_name in props_by_name:
                old_val, vs, ve, _cs, _ce = props_by_name[prop_name]
                if old_val != new_val_str:
                    replacements.append((vs, ve + 1, f'"{escaped}"'))
                    changes.append(
                        {
                            "reference": ref,
                            "property": prop_name,
                            "action": "updated",
                            "old_value": old_val,
                            "new_value": new_val_str,
                        }
                    )
            else:
                new_prop_block = (
                    f'\n{indent}(property "{_escape_sexpr_string(prop_name)}" "{escaped}"\n'
                    f"{indent}\t(at {sx} {sy} 0)\n"
                    f"{indent}\t(effects\n"
                    f"{indent}\t\t(font\n"
                    f"{indent}\t\t\t(size 1.27 1.27)\n"
                    f"{indent}\t\t)\n"
                    f"{indent}\t\t(hide yes)\n"
                    f"{indent}\t)\n"
                    f"{indent})"
                )
                insert_chunks.append(new_prop_block)
                changes.append(
                    {
                        "reference": ref,
                        "property": prop_name,
                        "action": "added",
                        "old_value": None,
                        "new_value": new_val_str,
                    }
                )

        if insert_chunks and last_prop_end is not None:
            replacements.append((last_prop_end + 1, last_prop_end + 1, "".join(insert_chunks)))

    # Apply replacements in reverse offset order so earlier indices remain valid
    patched = original
    for start, end, rep in sorted(replacements, key=lambda r: (r[0], r[1]), reverse=True):
        patched = patched[:start] + rep + patched[end:]

    # Strict validation: patched file MUST parse cleanly as KiCad S-expression before writing
    parsed_check = parse_sexpr(patched)
    if not parsed_check or not isinstance(parsed_check[0], list) or parsed_check[0][0] != "kicad_sch":
        raise SExprError("Patched schematic failed S-expression validation; aborting write.")

    backup_path: Optional[str] = None
    written = False
    if not dry_run and changes:
        if backup:
            bak = sch_path.with_suffix(sch_path.suffix + ".bak")
            shutil.copy2(sch_path, bak)
            backup_path = str(bak)
        sch_path.write_text(patched, encoding="utf-8")
        written = True

    missing_refs = sorted(set(updates.keys()) - matched_refs)
    return {
        "kind": "patch_properties",
        "ok": len(missing_refs) == 0,
        "schematic_file": str(sch_path),
        "dry_run": dry_run,
        "written": written,
        "backup_file": backup_path,
        "change_count": len(changes),
        "changes": changes,
        "unmatched_references": missing_refs,
    }
