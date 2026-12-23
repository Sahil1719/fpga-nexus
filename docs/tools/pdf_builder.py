"""Reusable technical PDF report generator using PyCairo, PangoCairo, and Pygments.

Zero external pip installs required on Ubuntu 24.04 (uses system python3-cairo,
python3-gi / PangoCairo, and python3-pygments). Produces vector A4 PDFs with:
- Styled cover page with metadata grid and status summary
- Two-pass Table of Contents with exact page numbers
- Running headers and footers with "Page X of Y"
- Headings with colored accent bars and keep-with-next pagination
- Wrapped paragraphs, bullet lists, and callout boxes
- Multi-page tables with repeating headers and status pill coloring
- Pygments syntax-highlighted code blocks with filename bar and line numbers
- Dark terminal output blocks
- Custom Cairo vector diagrams (flowcharts / architecture / state machines)
"""

from __future__ import annotations

import html
import math
import os
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence, Tuple

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402
from pygments import lex  # noqa: E402
from pygments.lexers import (  # noqa: E402
    BashLexer,
    JsonLexer,
    PythonLexer,
    TextLexer,
    VerilogLexer,
    get_lexer_by_name,
)
from pygments.token import Token  # noqa: E402

# A4 dimensions in points (72 pt/in)
PAGE_W = 595.28
PAGE_H = 841.89
MARGIN_L = 46.0
MARGIN_R = 46.0
MARGIN_T = 58.0
MARGIN_B = 52.0
CONTENT_W = PAGE_W - MARGIN_L - MARGIN_R
BODY_BOTTOM = PAGE_H - MARGIN_B

# Palette (slate + technical teal/indigo)
NAVY = (0.067, 0.129, 0.216)        # #112137
NAVY_MID = (0.114, 0.208, 0.341)    # #1d3557
TEAL = (0.055, 0.490, 0.569)        # #0e7d91
TEAL_LIGHT = (0.898, 0.961, 0.973)  # #e5f5f8
SLATE = (0.200, 0.255, 0.333)       # #334155
MUTED = (0.392, 0.455, 0.545)       # #64748b
BORDER = (0.808, 0.847, 0.894)      # #ced8e4
BG_LIGHT = (0.957, 0.969, 0.984)    # #f4f7fb
CODE_BG = (0.965, 0.973, 0.984)     # #f6f8fb
TERM_BG = (0.078, 0.106, 0.145)     # #141b25
TERM_FG = (0.878, 0.914, 0.949)     # #e0e9f2
WHITE = (1.0, 1.0, 1.0)

STATUS_COLORS = {
    "PASS": ((0.086, 0.498, 0.259), (0.890, 0.969, 0.922)),
    "TESTED": ((0.086, 0.498, 0.259), (0.890, 0.969, 0.922)),
    "IMPLEMENTED": ((0.055, 0.435, 0.588), (0.882, 0.949, 0.980)),
    "COMPLETE": ((0.086, 0.498, 0.259), (0.890, 0.969, 0.922)),
    "PARTIAL": ((0.690, 0.420, 0.020), (0.996, 0.953, 0.859)),
    "PARTIALLY TESTED": ((0.690, 0.420, 0.020), (0.996, 0.953, 0.859)),
    "PENDING HW": ((0.690, 0.420, 0.020), (0.996, 0.953, 0.859)),
    "NOT TESTED": ((0.392, 0.455, 0.545), (0.933, 0.945, 0.961)),
    "PLANNED": ((0.357, 0.259, 0.635), (0.937, 0.922, 0.984)),
    "FAIL": ((0.718, 0.110, 0.110), (0.992, 0.906, 0.906)),
    "BLOCKED": ((0.718, 0.110, 0.110), (0.992, 0.906, 0.906)),
    "WARN": ((0.690, 0.420, 0.020), (0.996, 0.953, 0.859)),
}

TOKEN_COLORS = {
    Token.Keyword: "#1d4ed8",
    Token.Keyword.Constant: "#1d4ed8",
    Token.Keyword.Declaration: "#1d4ed8",
    Token.Keyword.Namespace: "#7c3aed",
    Token.Keyword.Type: "#0f766e",
    Token.Name.Builtin: "#0f766e",
    Token.Name.Class: "#0f766e",
    Token.Name.Function: "#0369a1",
    Token.Name.Decorator: "#7c3aed",
    Token.Name.Tag: "#1d4ed8",
    Token.Name.Attribute: "#0f766e",
    Token.String: "#15803d",
    Token.Literal.String: "#15803d",
    Token.Number: "#b45309",
    Token.Literal.Number: "#b45309",
    Token.Comment: "#64748b",
    Token.Operator: "#334155",
    Token.Operator.Word: "#1d4ed8",
    Token.Punctuation: "#475569",
}

CALLOUT_STYLES = {
    "NOTE": (TEAL, TEAL_LIGHT, "NOTE"),
    "IMPORTANT": (NAVY_MID, (0.914, 0.937, 0.973), "IMPORTANT"),
    "WARNING": ((0.725, 0.435, 0.024), (0.996, 0.957, 0.875), "WARNING"),
    "SECURITY": ((0.643, 0.133, 0.192), (0.992, 0.918, 0.929), "SECURITY"),
}


def _color_for_token(ttype) -> str:
    cur = ttype
    while cur:
        if cur in TOKEN_COLORS:
            return TOKEN_COLORS[cur]
        cur = cur.parent
    return "#1e293b"


def _rounded_rect(ctx: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w / 2, h / 2)
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    ctx.close_path()


def _inline_markup(text: str) -> str:
    """Convert minimal inline markdown (`code` and **bold**) to escaped Pango markup."""
    out: List[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "`":
            j = text.find("`", i + 1)
            if j != -1:
                code = html.escape(text[i + 1 : j])
                out.append(
                    f'<span font_desc="DejaVu Sans Mono 7.8" foreground="#0f172a" '
                    f'background="#e8eef5"> {code} </span>'
                )
                i = j + 1
                continue
        if text.startswith("**", i):
            j = text.find("**", i + 2)
            if j != -1:
                inner = html.escape(text[i + 2 : j])
                out.append(f"<b>{inner}</b>")
                i = j + 2
                continue
        out.append(html.escape(text[i]))
        i += 1
    return "".join(out)


def _highlight_code_lines(code: str, lang: str) -> List[str]:
    lang_l = (lang or "text").lower()
    if lang_l in ("py", "python"):
        lexer = PythonLexer()
    elif lang_l in ("sh", "bash", "shell"):
        lexer = BashLexer()
    elif lang_l == "json":
        lexer = JsonLexer()
    elif lang_l in ("v", "verilog"):
        lexer = VerilogLexer()
    elif lang_l in ("text", "txt", "plain", ""):
        lexer = TextLexer()
    else:
        try:
            lexer = get_lexer_by_name(lang_l)
        except Exception:
            lexer = TextLexer()

    lines: List[List[str]] = [[]]
    for ttype, value in lex(code.rstrip("\n"), lexer):
        color = _color_for_token(ttype)
        is_comment = ttype in Token.Comment
        parts = value.split("\n")
        for idx, part in enumerate(parts):
            if idx > 0:
                lines.append([])
            if part:
                esc = html.escape(part)
                style = " style=\"italic\"" if is_comment else ""
                lines[-1].append(f'<span foreground="{color}"{style}>{esc}</span>')
    return ["".join(parts) if parts else " " for parts in lines]


@dataclass
class DocMeta:
    project: str
    report_title: str
    subtitle: str
    milestone_label: str
    document_id: str
    version: str
    date_str: str
    status_label: str
    author: str = "FPGA Nexus Engineering (Autonomous Handover)"
    target_board: str = "PYNQ-Z2 (xc7z020clg400-1)"
    extra_meta: List[Tuple[str, str]] = field(default_factory=list)
    cover_summary: str = ""
    cover_highlights: List[Tuple[str, str, str]] = field(default_factory=list)  # (label, value, status_key)


class ReportBuilder:
    """Two-pass Cairo/PangoCairo PDF report builder."""

    def __init__(self, meta: DocMeta) -> None:
        self.meta = meta
        self.elements: List[Tuple[str, dict]] = []

    # ---- High-level element API ----
    def page_break(self) -> None:
        self.elements.append(("page_break", {}))

    def h1(self, title: str, number: str = "") -> None:
        self.elements.append(("h1", {"title": title, "number": number}))

    def h2(self, title: str) -> None:
        self.elements.append(("h2", {"title": title}))

    def h3(self, title: str) -> None:
        self.elements.append(("h3", {"title": title}))

    def p(self, text: str, space_after: float = 6.0) -> None:
        self.elements.append(("p", {"text": text, "space_after": space_after}))

    def bullets(self, items: Sequence[str], space_after: float = 6.0) -> None:
        self.elements.append(("bullets", {"items": list(items), "space_after": space_after}))

    def callout(self, kind: str, title: str, body: str) -> None:
        self.elements.append(("callout", {"kind": kind.upper(), "title": title, "body": body}))

    def table(
        self,
        headers: Sequence[str],
        rows: Sequence[Sequence[str]],
        col_ratios: Optional[Sequence[float]] = None,
        status_col: Optional[int] = None,
        font_size: float = 7.6,
        space_after: float = 9.0,
    ) -> None:
        self.elements.append(
            (
                "table",
                {
                    "headers": list(headers),
                    "rows": [list(r) for r in rows],
                    "col_ratios": list(col_ratios) if col_ratios else None,
                    "status_col": status_col,
                    "font_size": font_size,
                    "space_after": space_after,
                },
            )
        )

    def code(
        self,
        content: str,
        lang: str = "python",
        caption: str = "",
        line_numbers: bool = True,
        font_size: float = 6.8,
        start_line: int = 1,
    ) -> None:
        self.elements.append(
            (
                "code",
                {
                    "content": content,
                    "lang": lang,
                    "caption": caption,
                    "line_numbers": line_numbers,
                    "font_size": font_size,
                    "start_line": start_line,
                },
            )
        )

    def terminal(self, content: str, caption: str = "", font_size: float = 6.6) -> None:
        self.elements.append(
            (
                "terminal",
                {"content": content, "caption": caption, "font_size": font_size},
            )
        )

    def diagram(
        self,
        height: float,
        draw_fn: Callable[[cairo.Context, float, float, float, float], None],
        caption: str = "",
    ) -> None:
        self.elements.append(
            ("diagram", {"height": height, "draw_fn": draw_fn, "caption": caption})
        )

    def spacer(self, height: float) -> None:
        self.elements.append(("spacer", {"height": height}))

    def render(self, output_path: str) -> int:
        # Pass 1: dry-run on PDFSurface(os.devnull) so font metrics match Pass 2 identically
        dummy_surface = cairo.PDFSurface(os.devnull, PAGE_W, PAGE_H)
        toc_entries, total_pages = self._render_pass(
            dummy_surface, toc_entries_in=[], total_pages=1, draw=False
        )
        dummy_surface.finish()
        # Pass 2: real PDF output with exact TOC pages and Page X of Y
        pdf_surface = cairo.PDFSurface(output_path, PAGE_W, PAGE_H)
        _, final_pages = self._render_pass(
            pdf_surface, toc_entries_in=toc_entries, total_pages=total_pages, draw=True
        )
        pdf_surface.finish()
        return final_pages

    # ---- Layout helper ----
    def _make_layout(
        self,
        ctx: cairo.Context,
        text: str,
        font_desc: str,
        width: float,
        markup: bool = False,
        line_spacing: float = 1.25,
        wrap_char: bool = False,
    ) -> Tuple[Pango.Layout, float]:
        layout = PangoCairo.create_layout(ctx)
        layout.set_font_description(Pango.FontDescription(font_desc))
        layout.set_width(int(width * Pango.SCALE))
        layout.set_wrap(Pango.WrapMode.WORD_CHAR if wrap_char else Pango.WrapMode.WORD_CHAR)
        layout.set_spacing(int(max(0.0, (line_spacing - 1.0)) * 7.5 * Pango.SCALE))
        if markup:
            layout.set_markup(text)
        else:
            layout.set_text(text)
        _, logical = layout.get_pixel_extents()
        return layout, float(logical.height)

    def _draw_chrome(self, ctx: cairo.Context, page_num: int, total_pages: int) -> None:
        # Top subtle bar
        ctx.set_source_rgb(*TEAL)
        ctx.rectangle(MARGIN_L, 26, 22, 2.2)
        ctx.fill()

        ctx.set_source_rgb(*NAVY)
        lh, _ = self._make_layout(
            ctx,
            f"<b>{html.escape(self.meta.project)}</b>  ·  {html.escape(self.meta.milestone_label)}",
            "DejaVu Sans 7.2",
            CONTENT_W * 0.65,
            markup=True,
        )
        ctx.move_to(MARGIN_L + 28, 22)
        PangoCairo.show_layout(ctx, lh)

        rh, _ = self._make_layout(
            ctx,
            self.meta.document_id,
            "DejaVu Sans Mono 6.8",
            CONTENT_W * 0.35,
            markup=False,
        )
        rh.set_alignment(Pango.Alignment.RIGHT)
        ctx.set_source_rgb(*MUTED)
        ctx.move_to(MARGIN_L + CONTENT_W * 0.65, 22.5)
        PangoCairo.show_layout(ctx, rh)

        ctx.set_source_rgb(*BORDER)
        ctx.set_line_width(0.6)
        ctx.move_to(MARGIN_L, 38)
        ctx.line_to(PAGE_W - MARGIN_R, 38)
        ctx.stroke()

        # Footer rule & text
        fy = PAGE_H - 34
        ctx.set_source_rgb(*BORDER)
        ctx.set_line_width(0.6)
        ctx.move_to(MARGIN_L, fy)
        ctx.line_to(PAGE_W - MARGIN_R, fy)
        ctx.stroke()

        ctx.set_source_rgb(*MUTED)
        fl, _ = self._make_layout(
            ctx,
            f"{self.meta.project} Technical Documentation  |  {self.meta.date_str}  |  v{self.meta.version}",
            "DejaVu Sans 6.9",
            CONTENT_W * 0.72,
        )
        ctx.move_to(MARGIN_L, fy + 7)
        PangoCairo.show_layout(ctx, fl)

        fr, _ = self._make_layout(
            ctx,
            f"Page {page_num} of {total_pages}",
            "DejaVu Sans Bold 6.9",
            CONTENT_W * 0.28,
        )
        fr.set_alignment(Pango.Alignment.RIGHT)
        ctx.set_source_rgb(*NAVY_MID)
        ctx.move_to(MARGIN_L + CONTENT_W * 0.72, fy + 7)
        PangoCairo.show_layout(ctx, fr)

    def _draw_cover(self, ctx: cairo.Context) -> None:
        # Full-bleed dark navy top hero
        hero_h = 288
        ctx.set_source_rgb(*NAVY)
        ctx.rectangle(0, 0, PAGE_W, hero_h)
        ctx.fill()

        # Geometric FPGA grid motif on right side
        ctx.save()
        ctx.set_source_rgba(0.055, 0.490, 0.569, 0.16)
        ctx.set_line_width(0.8)
        for gx in range(360, int(PAGE_W) + 20, 24):
            ctx.move_to(gx, 0)
            ctx.line_to(gx, hero_h)
        for gy in range(0, hero_h + 20, 24):
            ctx.move_to(350, gy)
            ctx.line_to(PAGE_W, gy)
        ctx.stroke()
        # Highlighted logic cells motif
        cells = [(384, 48), (432, 72), (480, 48), (408, 120), (456, 144), (504, 120), (432, 192), (480, 216), (528, 168)]
        for cx, cy in cells:
            ctx.set_source_rgba(0.055, 0.490, 0.569, 0.30)
            ctx.rectangle(cx, cy, 24, 24)
            ctx.fill()
            ctx.set_source_rgba(0.42, 0.85, 0.92, 0.45)
            ctx.set_line_width(0.8)
            ctx.rectangle(cx, cy, 24, 24)
            ctx.stroke()
        ctx.restore()

        # Teal accent bar along bottom of hero
        ctx.set_source_rgb(*TEAL)
        ctx.rectangle(0, hero_h, PAGE_W, 6)
        ctx.fill()

        # Eyebrow pill
        _rounded_rect(ctx, MARGIN_L, 42, 195, 22, 11)
        ctx.set_source_rgb(*TEAL)
        ctx.fill()
        eye, _ = self._make_layout(
            ctx, self.meta.milestone_label.upper(), "DejaVu Sans Bold 7.8", 185, markup=False
        )
        eye.set_alignment(Pango.Alignment.CENTER)
        ctx.set_source_rgb(*WHITE)
        ctx.move_to(MARGIN_L + 5, 47)
        PangoCairo.show_layout(ctx, eye)

        # Project brand
        brand, bh = self._make_layout(
            ctx, self.meta.project.upper(), "DejaVu Sans Bold 10.5", 340, markup=False
        )
        ctx.set_source_rgba(0.65, 0.87, 0.92, 0.95)
        ctx.move_to(MARGIN_L, 80)
        PangoCairo.show_layout(ctx, brand)

        # Main title
        title_l, th = self._make_layout(
            ctx, self.meta.report_title, "DejaVu Sans Bold 22.5", 455, markup=False, line_spacing=1.14
        )
        ctx.set_source_rgb(*WHITE)
        ctx.move_to(MARGIN_L, 102)
        PangoCairo.show_layout(ctx, title_l)

        # Subtitle
        sub_l, sh = self._make_layout(
            ctx, self.meta.subtitle, "DejaVu Sans 10.0", 435, markup=False, line_spacing=1.32
        )
        ctx.set_source_rgba(0.84, 0.89, 0.95, 0.95)
        ctx.move_to(MARGIN_L, 102 + th + 12)
        PangoCairo.show_layout(ctx, sub_l)

        # Status badge on cover bottom-left of hero
        fg, bg = STATUS_COLORS.get(self.meta.status_label.upper(), (TEAL, TEAL_LIGHT))
        badge_txt, _ = self._make_layout(
            ctx, f"STATUS: {self.meta.status_label.upper()}", "DejaVu Sans Bold 7.2", 320, markup=False
        )
        bw = badge_txt.get_pixel_size()[0] + 20
        _rounded_rect(ctx, MARGIN_L, hero_h - 38, bw, 20, 4)
        ctx.set_source_rgb(*bg)
        ctx.fill()
        ctx.set_source_rgb(*fg)
        ctx.move_to(MARGIN_L + 10, hero_h - 33)
        PangoCairo.show_layout(ctx, badge_txt)

        # Cover summary paragraph
        y = hero_h + 26
        if self.meta.cover_summary:
            sec_lbl, _ = self._make_layout(ctx, "EXECUTIVE SUMMARY", "DejaVu Sans Bold 7.8", CONTENT_W)
            ctx.set_source_rgb(*TEAL)
            ctx.move_to(MARGIN_L, y)
            PangoCairo.show_layout(ctx, sec_lbl)
            y += 14
            sum_l, sum_h = self._make_layout(
                ctx, _inline_markup(self.meta.cover_summary), "DejaVu Sans 8.6", CONTENT_W, markup=True, line_spacing=1.38
            )
            ctx.set_source_rgb(*SLATE)
            ctx.move_to(MARGIN_L, y)
            PangoCairo.show_layout(ctx, sum_l)
            y += sum_h + 18

        # Highlight cards (up to 4)
        if self.meta.cover_highlights:
            n_cards = min(len(self.meta.cover_highlights), 4)
            gap = 10
            cw = (CONTENT_W - gap * (n_cards - 1)) / n_cards
            ch = 54
            for i, (lbl, val, skey) in enumerate(self.meta.cover_highlights[:4]):
                cx = MARGIN_L + i * (cw + gap)
                _rounded_rect(ctx, cx, y, cw, ch, 5)
                ctx.set_source_rgb(*BG_LIGHT)
                ctx.fill()
                ctx.set_source_rgb(*BORDER)
                ctx.set_line_width(0.8)
                ctx.stroke()

                bar_fg, _ = STATUS_COLORS.get(skey.upper(), (TEAL, TEAL_LIGHT))
                ctx.set_source_rgb(*bar_fg)
                ctx.rectangle(cx, y, cw, 3.0)
                ctx.fill()

                ll, _ = self._make_layout(ctx, lbl.upper(), "DejaVu Sans Bold 6.2", cw - 14, markup=False)
                ctx.set_source_rgb(*MUTED)
                ctx.move_to(cx + 7, y + 10)
                PangoCairo.show_layout(ctx, ll)

                vl, _ = self._make_layout(ctx, val, "DejaVu Sans Bold 9.4", cw - 14, markup=False)
                ctx.set_source_rgb(*NAVY)
                ctx.move_to(cx + 7, y + 25)
                PangoCairo.show_layout(ctx, vl)
            y += ch + 20

        # Document metadata table anchored safely above bottom footer
        meta_rows = [
            ("Document ID", self.meta.document_id),
            ("Version", self.meta.version),
            ("Date", self.meta.date_str),
            ("Prepared By", self.meta.author),
            ("Target Hardware", self.meta.target_board),
        ] + list(self.meta.extra_meta)

        row_h = 18.0
        table_h = 20.0 + len(meta_rows) * row_h
        meta_top = min(max(y, PAGE_H - 54 - table_h), PAGE_H - 52 - table_h)
        ctx.set_source_rgb(*NAVY)
        ctx.rectangle(MARGIN_L, meta_top, CONTENT_W, 20.0)
        ctx.fill()
        mh, _ = self._make_layout(ctx, "DOCUMENT CONTROL METADATA", "DejaVu Sans Bold 7.2", CONTENT_W - 16)
        ctx.set_source_rgb(*WHITE)
        ctx.move_to(MARGIN_L + 10, meta_top + 5)
        PangoCairo.show_layout(ctx, mh)

        ry = meta_top + 20.0
        for idx, (k, v) in enumerate(meta_rows):
            bg = BG_LIGHT if idx % 2 == 0 else WHITE
            ctx.set_source_rgb(*bg)
            ctx.rectangle(MARGIN_L, ry, CONTENT_W, row_h)
            ctx.fill()
            ctx.set_source_rgb(*BORDER)
            ctx.set_line_width(0.45)
            ctx.rectangle(MARGIN_L, ry, CONTENT_W, row_h)
            ctx.stroke()

            kl, _ = self._make_layout(ctx, k, "DejaVu Sans Bold 7.0", 140, markup=False)
            ctx.set_source_rgb(*NAVY_MID)
            ctx.move_to(MARGIN_L + 10, ry + 4.0)
            PangoCairo.show_layout(ctx, kl)

            vl, _ = self._make_layout(ctx, v, "DejaVu Sans 7.0", CONTENT_W - 165, markup=False)
            ctx.set_source_rgb(*SLATE)
            ctx.move_to(MARGIN_L + 152, ry + 4.0)
            PangoCairo.show_layout(ctx, vl)
            ry += row_h

        # Bottom subtle line
        ctx.set_source_rgb(*MUTED)
        foot, _ = self._make_layout(
            ctx,
            "Open-Source Remote FPGA Access Platform  ·  Evidence-Based Technical Record",
            "DejaVu Sans 7.0",
            CONTENT_W,
        )
        foot.set_alignment(Pango.Alignment.CENTER)
        ctx.move_to(MARGIN_L, PAGE_H - 36)
        PangoCairo.show_layout(ctx, foot)

    def _draw_toc(
        self,
        ctx: cairo.Context,
        toc_entries: List[Tuple[str, str, int]],
        draw: bool,
    ) -> None:
        y = MARGIN_T + 4
        if draw:
            ctx.set_source_rgb(*TEAL)
            ctx.rectangle(MARGIN_L, y, 36, 3.2)
            ctx.fill()
            ttl, _ = self._make_layout(ctx, "Table of Contents", "DejaVu Sans Bold 18", CONTENT_W)
            ctx.set_source_rgb(*NAVY)
            ctx.move_to(MARGIN_L, y + 10)
            PangoCairo.show_layout(ctx, ttl)
        y += 44

        for num, title, pg in toc_entries:
            is_h2 = num == ""
            indent = 16 if is_h2 else 0
            font = "DejaVu Sans 8.3" if is_h2 else "DejaVu Sans Bold 9.1"
            label = f"{title}" if is_h2 else (f"{num}  {title}" if num else title)
            if y > BODY_BOTTOM - 22:
                break
            if draw:
                lbl_l, _ = self._make_layout(ctx, label, font, CONTENT_W - indent - 45, markup=False)
                ctx.set_source_rgb(*(SLATE if is_h2 else NAVY))
                ctx.move_to(MARGIN_L + indent, y)
                PangoCairo.show_layout(ctx, lbl_l)

                # Dotted leader
                text_w = lbl_l.get_pixel_size()[0]
                dot_x1 = MARGIN_L + indent + text_w + 8
                dot_x2 = PAGE_W - MARGIN_R - 28
                if dot_x2 > dot_x1 + 10:
                    ctx.save()
                    ctx.set_source_rgba(0.55, 0.62, 0.70, 0.6)
                    ctx.set_dash([1.5, 3.0])
                    ctx.set_line_width(0.7)
                    ctx.move_to(dot_x1, y + 8)
                    ctx.line_to(dot_x2, y + 8)
                    ctx.stroke()
                    ctx.restore()

                pg_l, _ = self._make_layout(ctx, str(pg), font, 30)
                pg_l.set_alignment(Pango.Alignment.RIGHT)
                ctx.set_source_rgb(*(MUTED if is_h2 else TEAL))
                ctx.move_to(PAGE_W - MARGIN_R - 30, y)
                PangoCairo.show_layout(ctx, pg_l)
            y += 16 if is_h2 else 20

    def _render_pass(
        self,
        surface: cairo.Surface,
        toc_entries_in: List[Tuple[str, str, int]],
        total_pages: int,
        draw: bool,
    ) -> Tuple[List[Tuple[str, str, int]], int]:
        ctx = cairo.Context(surface)
        toc_recorded: List[Tuple[str, str, int]] = []

        # Page 1: Cover
        page_num = 1
        if draw:
            self._draw_cover(ctx)
        surface.show_page()

        # Page 2: Table of Contents (skip if <= 3 h1s? Always nice for substantial reports)
        page_num = 2
        if draw:
            self._draw_chrome(ctx, page_num, total_pages)
            self._draw_toc(ctx, toc_entries_in, draw=True)
        surface.show_page()

        # Page 3+: Body
        page_num = 3
        y = MARGIN_T
        if draw:
            self._draw_chrome(ctx, page_num, total_pages)

        def new_page() -> None:
            nonlocal page_num, y
            surface.show_page()
            page_num += 1
            y = MARGIN_T
            if draw:
                self._draw_chrome(ctx, page_num, total_pages)

        def ensure(needed: float) -> None:
            if y + needed > BODY_BOTTOM and y > MARGIN_T + 8:
                new_page()

        for kind, d in self.elements:
            if kind == "page_break":
                if y > MARGIN_T + 8:
                    new_page()
                continue

            if kind == "spacer":
                y += d["height"]
                continue

            if kind == "h1":
                ensure(62)
                if y > MARGIN_T + 4:
                    y += 12
                num = d["number"]
                title = d["title"]
                toc_recorded.append((num, title, page_num))
                if draw:
                    ctx.set_source_rgb(*TEAL)
                    ctx.rectangle(MARGIN_L, y + 1, 4, 20)
                    ctx.fill()
                    heading_txt = f'<span foreground="#0e7d91">{html.escape(num)}</span>   {html.escape(title)}' if num else html.escape(title)
                    lay, lh = self._make_layout(ctx, heading_txt, "DejaVu Sans Bold 13.5", CONTENT_W - 14, markup=True)
                    ctx.set_source_rgb(*NAVY)
                    ctx.move_to(MARGIN_L + 11, y)
                    PangoCairo.show_layout(ctx, lay)
                    ctx.set_source_rgb(*BORDER)
                    ctx.set_line_width(0.8)
                    ctx.move_to(MARGIN_L, y + max(lh, 20) + 5)
                    ctx.line_to(PAGE_W - MARGIN_R, y + max(lh, 20) + 5)
                    ctx.stroke()
                    y += max(lh, 20) + 12
                else:
                    _, lh = self._make_layout(ctx, f"{num}   {title}", "DejaVu Sans Bold 13.5", CONTENT_W - 14)
                    y += max(lh, 20) + 12
                continue

            if kind == "h2":
                ensure(38)
                y += 6
                toc_recorded.append(("", d["title"], page_num))
                lay, lh = self._make_layout(ctx, d["title"], "DejaVu Sans Bold 10.2", CONTENT_W, markup=False)
                if draw:
                    ctx.set_source_rgb(*NAVY_MID)
                    ctx.move_to(MARGIN_L, y)
                    PangoCairo.show_layout(ctx, lay)
                y += lh + 5
                continue

            if kind == "h3":
                ensure(26)
                y += 4
                lay, lh = self._make_layout(ctx, d["title"], "DejaVu Sans Bold 8.8", CONTENT_W, markup=False)
                if draw:
                    ctx.set_source_rgb(*TEAL)
                    ctx.move_to(MARGIN_L, y)
                    PangoCairo.show_layout(ctx, lay)
                y += lh + 3.5
                continue

            if kind == "p":
                lay, lh = self._make_layout(
                    ctx, _inline_markup(d["text"]), "DejaVu Sans 8.4", CONTENT_W, markup=True, line_spacing=1.38
                )
                ensure(min(lh, 60))
                if y + lh > BODY_BOTTOM and y > MARGIN_T + 8:
                    new_page()
                if draw:
                    ctx.set_source_rgb(*SLATE)
                    ctx.move_to(MARGIN_L, y)
                    PangoCairo.show_layout(ctx, lay)
                y += lh + d["space_after"]
                continue

            if kind == "bullets":
                for item in d["items"]:
                    lay, lh = self._make_layout(
                        ctx,
                        _inline_markup(item),
                        "DejaVu Sans 8.3",
                        CONTENT_W - 16,
                        markup=True,
                        line_spacing=1.34,
                    )
                    ensure(lh + 3)
                    if draw:
                        ctx.new_path()
                        ctx.set_source_rgb(*TEAL)
                        ctx.arc(MARGIN_L + 6, y + 5.5, 2.0, 0, 2 * math.pi)
                        ctx.fill()
                        ctx.set_source_rgb(*SLATE)
                        ctx.move_to(MARGIN_L + 15, y)
                        PangoCairo.show_layout(ctx, lay)
                    y += lh + 3.5
                y += d["space_after"] - 2
                continue

            if kind == "callout":
                fg, bg, lbl = CALLOUT_STYLES.get(d["kind"], CALLOUT_STYLES["NOTE"])
                title_l, th = self._make_layout(
                    ctx, f"{lbl}: {d['title']}", "DejaVu Sans Bold 7.9", CONTENT_W - 28, markup=False
                )
                body_l, bh = self._make_layout(
                    ctx, _inline_markup(d["body"]), "DejaVu Sans 7.9", CONTENT_W - 28, markup=True, line_spacing=1.33
                )
                box_h = th + bh + 18
                ensure(box_h + 6)
                if draw:
                    _rounded_rect(ctx, MARGIN_L, y, CONTENT_W, box_h, 4)
                    ctx.set_source_rgb(*bg)
                    ctx.fill()
                    ctx.set_source_rgb(*fg)
                    ctx.rectangle(MARGIN_L, y, 3.8, box_h)
                    ctx.fill()
                    ctx.move_to(MARGIN_L + 14, y + 7)
                    PangoCairo.show_layout(ctx, title_l)
                    ctx.set_source_rgb(*SLATE)
                    ctx.move_to(MARGIN_L + 14, y + 7 + th + 3)
                    PangoCairo.show_layout(ctx, body_l)
                y += box_h + 9
                continue

            if kind == "table":
                self._render_table(ctx, d, draw, new_page, lambda: y)
                y = self._last_y
                continue

            if kind == "code":
                self._render_code(ctx, d, draw, new_page, lambda: y, lambda ny: self._set_last_y(ny))
                y = self._last_y
                continue

            if kind == "terminal":
                self._render_terminal(ctx, d, draw, new_page, lambda: y, lambda ny: self._set_last_y(ny))
                y = self._last_y
                continue

            if kind == "diagram":
                h = d["height"]
                cap = d["caption"]
                cap_layout = None
                cap_h = 0.0
                if cap:
                    cap_layout, measured_ch = self._make_layout(
                        ctx, cap, "DejaVu Sans Italic 7.3", CONTENT_W, markup=False
                    )
                    cap_layout.set_alignment(Pango.Alignment.CENTER)
                    cap_h = measured_ch + 6.0
                ensure(h + cap_h + 10)
                if draw:
                    _rounded_rect(ctx, MARGIN_L, y, CONTENT_W, h, 4)
                    ctx.set_source_rgb(*WHITE)
                    ctx.fill()
                    ctx.set_source_rgb(*BORDER)
                    ctx.set_line_width(0.8)
                    ctx.stroke()
                    ctx.save()
                    d["draw_fn"](ctx, MARGIN_L, y, CONTENT_W, h)
                    ctx.restore()
                    if cap_layout is not None:
                        ctx.set_source_rgb(*MUTED)
                        ctx.move_to(MARGIN_L, y + h + 4)
                        PangoCairo.show_layout(ctx, cap_layout)
                y += h + cap_h + 11
                continue

        # Helper closure workaround avoided cleanly by updating y through self._last_y
        surface.show_page()
        return toc_recorded, page_num

    def _set_last_y(self, val: float) -> None:
        self._last_y = val

    def _render_table(
        self,
        ctx: cairo.Context,
        d: dict,
        draw: bool,
        new_page: Callable[[], None],
        get_y: Callable[[], float],
    ) -> None:
        headers = d["headers"]
        rows = d["rows"]
        n = len(headers)
        ratios = d["col_ratios"] or [1.0 / n] * n
        s = sum(ratios)
        widths = [CONTENT_W * r / s for r in ratios]
        status_col = d["status_col"]
        fs = d["font_size"]
        pad_x = 6.0
        pad_y = 4.5
        y = get_y()

        def measure_row(cells: Sequence[str], is_hdr: bool) -> Tuple[List[Pango.Layout], float]:
            lays = []
            max_h = 0.0
            font = f"DejaVu Sans Bold {fs}" if is_hdr else f"DejaVu Sans {fs}"
            for i, cell in enumerate(cells):
                txt = html.escape(str(cell)) if is_hdr else _inline_markup(str(cell))
                lay, lh = self._make_layout(
                    ctx, txt, font, max(20.0, widths[i] - 2 * pad_x), markup=True, line_spacing=1.22
                )
                lays.append(lay)
                max_h = max(max_h, lh)
            return lays, max_h + 2 * pad_y

        def draw_header(yy: float) -> float:
            hlays, hh = measure_row(headers, True)
            if draw:
                ctx.set_source_rgb(*NAVY)
                ctx.rectangle(MARGIN_L, yy, CONTENT_W, hh)
                ctx.fill()
                cx = MARGIN_L
                for i, lay in enumerate(hlays):
                    ctx.set_source_rgb(*WHITE)
                    ctx.move_to(cx + pad_x, yy + pad_y)
                    PangoCairo.show_layout(ctx, lay)
                    cx += widths[i]
            return yy + hh

        _, hdr_h = measure_row(headers, True)
        if y + hdr_h + 22 > BODY_BOTTOM and y > MARGIN_T + 8:
            new_page()
            y = MARGIN_T
        y = draw_header(y)

        for r_idx, row in enumerate(rows):
            rlays, rh = measure_row(row, False)
            if y + rh > BODY_BOTTOM and y > MARGIN_T + hdr_h + 4:
                new_page()
                y = draw_header(MARGIN_T)
            if draw:
                bg = WHITE if r_idx % 2 == 0 else BG_LIGHT
                ctx.set_source_rgb(*bg)
                ctx.rectangle(MARGIN_L, y, CONTENT_W, rh)
                ctx.fill()
                ctx.set_source_rgb(*BORDER)
                ctx.set_line_width(0.45)
                ctx.move_to(MARGIN_L, y + rh)
                ctx.line_to(MARGIN_L + CONTENT_W, y + rh)
                ctx.stroke()
                cx = MARGIN_L
                for i, lay in enumerate(rlays):
                    if status_col is not None and i == status_col:
                        raw = str(row[i]).strip().upper()
                        fg, pbg = STATUS_COLORS.get(raw, (SLATE, BG_LIGHT))
                        b_lay, bh = self._make_layout(
                            ctx, raw, f"DejaVu Sans Bold {max(fs - 1.0, 6.0)}", widths[i] - 12, markup=False
                        )
                        bw = min(widths[i] - 8, b_lay.get_pixel_size()[0] + 10)
                        pill_h = min(rh - 4.0, bh + 6.0)
                        py = y + (rh - pill_h) / 2.0
                        _rounded_rect(ctx, cx + pad_x - 2, py, bw, pill_h, 3)
                        ctx.set_source_rgb(*pbg)
                        ctx.fill()
                        ctx.set_source_rgb(*fg)
                        ctx.move_to(cx + pad_x + 3, py + (pill_h - bh) / 2.0)
                        PangoCairo.show_layout(ctx, b_lay)
                    else:
                        ctx.set_source_rgb(*SLATE)
                        ctx.move_to(cx + pad_x, y + pad_y)
                        PangoCairo.show_layout(ctx, lay)
                    cx += widths[i]
            y += rh

        self._last_y = y + d["space_after"]

    def _render_code(
        self,
        ctx: cairo.Context,
        d: dict,
        draw: bool,
        new_page: Callable[[], None],
        get_y: Callable[[], float],
        set_y: Callable[[float], None],
    ) -> None:
        fs = d["font_size"]
        gutter_w = 28.0 if d["line_numbers"] else 6.0
        code_w = CONTENT_W - gutter_w - 10.0
        cap = d["caption"]
        hdr_h = 17.0 if cap else 0.0
        highlighted = _highlight_code_lines(d["content"], d["lang"])
        start_ln = d["start_line"]
        line_layouts: List[Tuple[int, Pango.Layout, float]] = []
        for idx, mk in enumerate(highlighted):
            lay, lh = self._make_layout(
                ctx, mk, f"DejaVu Sans Mono {fs}", code_w, markup=True, line_spacing=1.18, wrap_char=True
            )
            line_layouts.append((start_ln + idx, lay, max(lh, fs * 1.32)))

        y = get_y()
        idx = 0
        total_lines = len(line_layouts)
        first_chunk = True
        while idx < total_lines:
            avail = BODY_BOTTOM - y - (hdr_h if first_chunk else 0) - 10
            min_chunk = min(3, total_lines - idx)
            need_min = sum(line_layouts[idx + k][2] for k in range(min_chunk)) + (hdr_h if first_chunk else 0) + 10
            if avail < need_min and y > MARGIN_T + 8:
                new_page()
                y = MARGIN_T
                avail = BODY_BOTTOM - y - (hdr_h if first_chunk else 0) - 10

            chunk_end = idx
            used = 0.0
            while chunk_end < total_lines and (used + line_layouts[chunk_end][2] <= avail or chunk_end == idx):
                used += line_layouts[chunk_end][2]
                chunk_end += 1

            block_h = used + 10
            if draw:
                top_y = y
                if first_chunk and cap:
                    ctx.set_source_rgb(*NAVY_MID)
                    ctx.rectangle(MARGIN_L, y, CONTENT_W, hdr_h)
                    ctx.fill()
                    cl, _ = self._make_layout(ctx, cap, "DejaVu Sans Bold 6.9", CONTENT_W - 60, markup=False)
                    ctx.set_source_rgb(*WHITE)
                    ctx.move_to(MARGIN_L + 8, y + 4)
                    PangoCairo.show_layout(ctx, cl)
                    ll_tag, _ = self._make_layout(ctx, d["lang"].upper(), "DejaVu Sans Mono 6.2", 50)
                    ll_tag.set_alignment(Pango.Alignment.RIGHT)
                    ctx.set_source_rgba(0.65, 0.87, 0.92, 0.95)
                    ctx.move_to(MARGIN_L + CONTENT_W - 58, y + 4.5)
                    PangoCairo.show_layout(ctx, ll_tag)
                    y += hdr_h

                ctx.set_source_rgb(*CODE_BG)
                ctx.rectangle(MARGIN_L, y, CONTENT_W, block_h)
                ctx.fill()
                if d["line_numbers"]:
                    ctx.set_source_rgb(0.922, 0.937, 0.957)
                    ctx.rectangle(MARGIN_L, y, gutter_w, block_h)
                    ctx.fill()
                ctx.set_source_rgb(*BORDER)
                ctx.set_line_width(0.6)
                ctx.rectangle(MARGIN_L, top_y, CONTENT_W, block_h + (hdr_h if first_chunk else 0))
                ctx.stroke()

                ly = y + 5
                for ln, lay, lh in line_layouts[idx:chunk_end]:
                    if d["line_numbers"]:
                        nl, _ = self._make_layout(ctx, str(ln), f"DejaVu Sans Mono {max(fs - 0.5, 5.8)}", gutter_w - 6)
                        nl.set_alignment(Pango.Alignment.RIGHT)
                        ctx.set_source_rgb(*MUTED)
                        ctx.move_to(MARGIN_L + 2, ly)
                        PangoCairo.show_layout(ctx, nl)
                    ctx.move_to(MARGIN_L + gutter_w + 6, ly)
                    PangoCairo.show_layout(ctx, lay)
                    ly += lh
                y += block_h
            else:
                if first_chunk and cap:
                    y += hdr_h
                y += block_h

            idx = chunk_end
            first_chunk = False
            if idx < total_lines:
                new_page()
                y = MARGIN_T

        set_y(y + 8)

    def _render_terminal(
        self,
        ctx: cairo.Context,
        d: dict,
        draw: bool,
        new_page: Callable[[], None],
        get_y: Callable[[], float],
        set_y: Callable[[float], None],
    ) -> None:
        fs = d["font_size"]
        cap = d["caption"]
        hdr_h = 16.0 if cap else 0.0
        lines = d["content"].rstrip("\n").splitlines() or [""]
        lays: List[Tuple[Pango.Layout, float]] = []
        for ln in lines:
            lay, lh = self._make_layout(
                ctx, ln if ln else " ", f"DejaVu Sans Mono {fs}", CONTENT_W - 18, markup=False, line_spacing=1.18, wrap_char=True
            )
            lays.append((lay, max(lh, fs * 1.32)))

        y = get_y()
        idx = 0
        first = True
        while idx < len(lays):
            avail = BODY_BOTTOM - y - (hdr_h if first else 0) - 10
            min_n = min(3, len(lays) - idx)
            need = sum(lays[idx + k][1] for k in range(min_n)) + (hdr_h if first else 0) + 10
            if avail < need and y > MARGIN_T + 8:
                new_page()
                y = MARGIN_T
                avail = BODY_BOTTOM - y - (hdr_h if first else 0) - 10

            end = idx
            used = 0.0
            while end < len(lays) and (used + lays[end][1] <= avail or end == idx):
                used += lays[end][1]
                end += 1

            bh = used + 12
            if draw:
                if first and cap:
                    ctx.set_source_rgb(0.145, 0.188, 0.247)
                    ctx.rectangle(MARGIN_L, y, CONTENT_W, hdr_h)
                    ctx.fill()
                    # Three tiny terminal dots
                    for di, col in enumerate(((0.93, 0.36, 0.35), (0.96, 0.72, 0.24), (0.31, 0.78, 0.47))):
                        ctx.set_source_rgb(*col)
                        ctx.arc(MARGIN_L + 10 + di * 9, y + 8, 2.3, 0, 2 * math.pi)
                        ctx.fill()
                    cl, _ = self._make_layout(ctx, cap, "DejaVu Sans Bold 6.7", CONTENT_W - 50, markup=False)
                    ctx.set_source_rgb(0.79, 0.85, 0.91)
                    ctx.move_to(MARGIN_L + 40, y + 3.8)
                    PangoCairo.show_layout(ctx, cl)
                    y += hdr_h

                ctx.set_source_rgb(*TERM_BG)
                ctx.rectangle(MARGIN_L, y, CONTENT_W, bh)
                ctx.fill()
                ly = y + 6
                ctx.set_source_rgb(*TERM_FG)
                for lay, lh in lays[idx:end]:
                    ctx.move_to(MARGIN_L + 9, ly)
                    PangoCairo.show_layout(ctx, lay)
                    ly += lh
                y += bh
            else:
                if first and cap:
                    y += hdr_h
                y += bh

            idx = end
            first = False
            if idx < len(lays):
                new_page()
                y = MARGIN_T

        set_y(y + 8)


# ---- Diagram primitives for Cairo draw_fn callbacks ----
def draw_box(
    ctx: cairo.Context,
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    subtitle: str = "",
    fill=BG_LIGHT,
    stroke=TEAL,
    title_color=NAVY,
    sub_color=MUTED,
    title_size: float = 8.0,
    sub_size: float = 6.7,
) -> None:
    _rounded_rect(ctx, x, y, w, h, 5)
    ctx.set_source_rgb(*fill)
    ctx.fill()
    ctx.set_source_rgb(*stroke)
    ctx.set_line_width(1.2)
    ctx.stroke()

    tl = PangoCairo.create_layout(ctx)
    tl.set_font_description(Pango.FontDescription(f"DejaVu Sans Bold {title_size}"))
    tl.set_width(int((w - 10) * Pango.SCALE))
    tl.set_alignment(Pango.Alignment.CENTER)
    tl.set_text(title)
    th = tl.get_pixel_extents()[1].height

    if subtitle:
        sl = PangoCairo.create_layout(ctx)
        sl.set_font_description(Pango.FontDescription(f"DejaVu Sans {sub_size}"))
        sl.set_width(int((w - 10) * Pango.SCALE))
        sl.set_alignment(Pango.Alignment.CENTER)
        sl.set_text(subtitle)
        sh = sl.get_pixel_extents()[1].height
        top = y + (h - (th + sh + 2)) / 2
        ctx.set_source_rgb(*title_color)
        ctx.move_to(x + 5, top)
        PangoCairo.show_layout(ctx, tl)
        ctx.set_source_rgb(*sub_color)
        ctx.move_to(x + 5, top + th + 2)
        PangoCairo.show_layout(ctx, sl)
    else:
        ctx.set_source_rgb(*title_color)
        ctx.move_to(x + 5, y + (h - th) / 2)
        PangoCairo.show_layout(ctx, tl)


def draw_arrow(
    ctx: cairo.Context,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    color=NAVY_MID,
    label: str = "",
    dashed: bool = False,
) -> None:
    ctx.save()
    ctx.set_source_rgb(*color)
    ctx.set_line_width(1.2)
    if dashed:
        ctx.set_dash([4.0, 3.0])
    ctx.move_to(x1, y1)
    ctx.line_to(x2, y2)
    ctx.stroke()
    ctx.set_dash([])
    angle = math.atan2(y2 - y1, x2 - x1)
    ah = 6.0
    ctx.move_to(x2, y2)
    ctx.line_to(x2 - ah * math.cos(angle - 0.42), y2 - ah * math.sin(angle - 0.42))
    ctx.line_to(x2 - ah * math.cos(angle + 0.42), y2 - ah * math.sin(angle + 0.42))
    ctx.close_path()
    ctx.fill()
    if label:
        ll = PangoCairo.create_layout(ctx)
        ll.set_font_description(Pango.FontDescription("DejaVu Sans 6.2"))
        ll.set_text(label)
        tw, th = ll.get_pixel_size()
        mx, my = (x1 + x2) / 2 - tw / 2, (y1 + y2) / 2 - th - 2
        ctx.set_source_rgba(1, 1, 1, 0.9)
        ctx.rectangle(mx - 2, my - 1, tw + 4, th + 2)
        ctx.fill()
        ctx.set_source_rgb(*MUTED)
        ctx.move_to(mx, my)
        PangoCairo.show_layout(ctx, ll)
    ctx.restore()
