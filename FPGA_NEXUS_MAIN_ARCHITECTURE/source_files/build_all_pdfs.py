"""Compile editable Markdown sources in source_files/ into professional A4 PDFs.

Uses the repository's existing PyCairo + PangoCairo + Pygments engine (docs/tools/pdf_builder.py)
and embeds crisp vector Cairo diagrams from generate_diagrams.py.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from docs.tools.pdf_builder import DocMeta, ReportBuilder  # noqa: E402
from generate_diagrams import DRAWERS, export_all  # noqa: E402

SRC_DIR = Path(__file__).resolve().parent
OUT_DIR = SRC_DIR.parent


def _parse_frontmatter(raw: str) -> Tuple[Dict[str, str], str]:
    if not raw.startswith("---\n"):
        return {}, raw
    end = raw.find("\n---\n", 4)
    if end == -1:
        return {}, raw
    meta_block = raw[4:end]
    body = raw[end + 5 :]
    meta: Dict[str, str] = {}
    for line in meta_block.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, body


def _clean_inline(text: str) -> str:
    # Strip nested backticks inside **bold** spans (pdf_builder._inline_markup does not nest markup).
    return re.sub(
        r"\*\*(?!\s)(.+?)(?<!\s)\*\*",
        lambda m: f"**{m.group(1).replace('`', '')}**",
        text,
    )


def _parse_highlights(val: str) -> List[Tuple[str, str, str]]:
    items: List[Tuple[str, str, str]] = []
    for chunk in (val or "").split(";"):
        parts = [p.strip() for p in chunk.split("|")]
        if len(parts) == 3:
            items.append((parts[0], parts[1], parts[2]))
    return items


def _parse_extra_meta(val: str) -> List[Tuple[str, str]]:
    items: List[Tuple[str, str]] = []
    for chunk in (val or "").split(";"):
        if "=" in chunk:
            k, v = chunk.split("=", 1)
            items.append((k.strip(), v.strip()))
    return items


def _render_md(md_path: Path, pdf_path: Path) -> None:
    meta_d, body = _parse_frontmatter(md_path.read_text(encoding="utf-8"))
    meta = DocMeta(
        project="FPGA Nexus",
        report_title=meta_d.get("title", md_path.stem),
        subtitle=meta_d.get("subtitle", "New Architecture Documentation Collection"),
        milestone_label=meta_d.get("label", "Architecture Doc"),
        document_id=meta_d.get("doc_id", md_path.stem[:12]),
        version=meta_d.get("version", "1.0"),
        date_str=meta_d.get("date", "2026-12-22"),
        status_label=meta_d.get("status", "NEW ARCHITECTURE"),
        target_board=meta_d.get("board", "PYNQ-Z2 (XC7Z020) — USB-JTAG Only"),
        extra_meta=_parse_extra_meta(meta_d.get("extra", "")),
        cover_summary=_clean_inline(meta_d.get("summary", "")),
        cover_highlights=_parse_highlights(meta_d.get("highlights", "")),
    )
    rb = ReportBuilder(meta)
    lines = body.splitlines()
    i, n = 0, len(lines)
    h1_num = 0

    while i < n:
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped == "---":
            i += 1
            continue

        # Fenced code/terminal block
        if stripped.startswith("```"):
            lang = stripped[3:].strip().lower() or "text"
            cap = ""
            if ":" in lang:
                lang, cap = lang.split(":", 1)
                lang, cap = lang.strip(), cap.strip()
            buf: List[str] = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1  # skip closing ```
            content = "\n".join(buf)
            if lang == "terminal":
                rb.terminal(content, caption=cap, font_size=6.1)
            else:
                rb.code(content, lang=lang, caption=cap, font_size=6.0)
            continue

        # Diagram directive
        if stripped.startswith("[[DIAGRAM:") and stripped.endswith("]]"):
            inner = stripped[10:-2]
            key, cap = inner.split("|", 1) if "|" in inner else (inner, "")
            key = key.strip()
            if key in DRAWERS:
                fn, dh = DRAWERS[key]
                rb.diagram(dh, fn, cap.strip())
            else:
                rb.callout("WARNING", "Missing Diagram", f"Diagram key '{key}' not found.")
            i += 1
            continue

        # Headings
        if stripped.startswith("# "):
            h1_num += 1
            rb.h1(stripped[2:].replace("`", "").strip(), f"{h1_num:02d}")
            i += 1
            continue
        if stripped.startswith("## "):
            rb.h2(stripped[3:].replace("`", "").strip())
            i += 1
            continue
        if stripped.startswith("### "):
            rb.h3(stripped[4:].replace("`", "").strip())
            i += 1
            continue

        # Callout block: > **KIND:** Title | Body
        if stripped.startswith("> "):
            ctext = stripped[2:]
            m = re.match(r"^\*\*(NOTE|IMPORTANT|WARNING|SECURITY):\*\*\s*([^|]+?)\s*\|\s*(.+)$", ctext)
            if m:
                rb.callout(
                    m.group(1),
                    m.group(2).replace("`", "").strip(),
                    _clean_inline(m.group(3).strip()),
                )
            else:
                rb.callout("NOTE", "Note", _clean_inline(ctext))
            i += 1
            continue

        # Markdown table
        if stripped.startswith("|") and i + 1 < n and lines[i + 1].strip().startswith("|") and "---" in lines[i + 1]:
            def _split_row(r: str) -> List[str]:
                s = r.strip()
                if s.startswith("|"):
                    s = s[1:]
                if s.endswith("|") and not s.endswith(r"\|"):
                    s = s[:-1]
                return [_clean_inline(c.replace(r"\|", "|").strip()) for c in re.split(r"(?<!\\)\|", s)]

            hdr_line = i + 1
            headers = _split_row(stripped)
            i += 2  # skip header + separator
            rows: List[List[str]] = []
            while i < n and lines[i].strip().startswith("|"):
                row = _split_row(lines[i])
                if len(row) != len(headers):
                    raise ValueError(
                        f"{md_path.name}:{i + 1}: table row has {len(row)} columns, "
                        f"expected {len(headers)} (header at line {hdr_line}): {lines[i]}"
                    )
                rows.append(row)
                i += 1
            status_col = -1
            for ci, h in enumerate(headers):
                if h.lower() in ("status", "classification", "state"):
                    status_col = ci
            ncols = len(headers)
            if ncols == 2:
                ratios = [0.30, 0.70]
            elif ncols == 3:
                ratios = [0.26, 0.56, 0.18] if status_col == 2 else [0.28, 0.36, 0.36]
            elif ncols == 4:
                ratios = [0.16, 0.34, 0.34, 0.16] if status_col == 3 else [0.20, 0.28, 0.28, 0.24]
            else:
                ratios = [1.0 / ncols] * ncols
            rb.table(headers, rows, col_ratios=ratios, status_col=status_col, font_size=6.5)
            continue

        # Bullet list
        if stripped.startswith("- ") or stripped.startswith("* "):
            items: List[str] = []
            while i < n and (lines[i].strip().startswith("- ") or lines[i].strip().startswith("* ")):
                items.append(_clean_inline(lines[i].strip()[2:].strip()))
                i += 1
            rb.bullets(items)
            continue

        # Plain paragraph (collect consecutive lines)
        pbuf: List[str] = []
        while (
            i < n
            and lines[i].strip()
            and not lines[i].strip().startswith(("#", "```", "|", "> ", "- ", "* ", "[[DIAGRAM:", "---"))
        ):
            pbuf.append(lines[i].strip())
            i += 1
        if pbuf:
            rb.p(_clean_inline(" ".join(pbuf)))

    rb.render(str(pdf_path))


def main() -> None:
    export_all()
    md_files = sorted(SRC_DIR.glob("*.md"))
    if not md_files:
        raise SystemExit("No Markdown source files found in source_files/")
    for md in md_files:
        pdf = OUT_DIR / (md.stem + ".pdf")
        _render_md(md, pdf)
        print(f"PDF OK: {pdf.name} ({pdf.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
