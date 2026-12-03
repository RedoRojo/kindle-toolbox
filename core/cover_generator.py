"""
Editorial and deterministic generative cover artwork engine for Kindle Toolbox.
Produces high-resolution 1200x1800 (2:3) E-Ink optimized covers without AI:
  1. Primary image mode:
     - Full-bleed cover formatting for real PDF graphic covers or custom book covers.
     - Editorial framed layout for web article hero images (og:image / featured image).
  2. Deterministic generative fallback (seeded from title + author hash):
     - 'bauhaus': Constructivist / Bauhaus geometric print composition.
     - 'topo': Mathematical topographic ridge-wave engraving.
     - 'swiss': International Typographic / Swiss grid with diagonal hatching.
     - 'monogram': Monumental architectural initial emblem.
"""

import hashlib
import io
import math
import os
import random
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps

COVER_W = 1200
COVER_H = 1800

GENERATIVE_STYLES = ("bauhaus", "topo", "swiss", "monogram")
VALID_COVER_STYLES = ("auto", "bauhaus", "topo", "swiss", "monogram")

# Restrained high-contrast print palettes (crisp in both 16-level E-Ink grayscale and color)
EDITORIAL_PALETTES = (
    {"name": "slate", "paper": "#F6F3EC", "ink": "#15181E", "accent": "#2F4858", "muted": "#5E6973", "soft": "#DCE1E6"},
    {"name": "terracotta", "paper": "#F7F3EC", "ink": "#1B1715", "accent": "#8C3B2B", "muted": "#6D5A52", "soft": "#E5D8D0"},
    {"name": "forest", "paper": "#F5F4EE", "ink": "#161B18", "accent": "#2B4C3F", "muted": "#55665E", "soft": "#D7E0DA"},
    {"name": "ochre", "paper": "#F8F4EB", "ink": "#1C1813", "accent": "#8B6220", "muted": "#6E614B", "soft": "#E6DCC8"},
    {"name": "oxblood", "paper": "#F7F3F1", "ink": "#1A1517", "accent": "#6E2838", "muted": "#6B575C", "soft": "#E3D4D8"},
    {"name": "charcoal", "paper": "#F5F5F2", "ink": "#141414", "accent": "#3B424C", "muted": "#60666F", "soft": "#DDE0E4"},
)


def _seed_rng(title: str, author: str, salt: str = "") -> random.Random:
    digest = hashlib.sha256(f"{title.strip().lower()}|{author.strip().lower()}|{salt}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def get_available_font(font_type: str = "serif", size: int = 40) -> ImageFont.ImageFont:
    """Locates an installed system TrueType font with a safe fallback."""
    candidates_map = {
        "serif": [
            "/usr/share/fonts/noto/NotoSerif-Bold.ttf",
            "/usr/share/fonts/noto/NotoSerif-Regular.ttf",
            "/usr/share/fonts/liberation/LiberationSerif-Bold.ttf",
            "/usr/share/fonts/TTF/DejaVuSerif-Bold.ttf",
            "/usr/share/fonts/TTF/DejaVuSerif.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        ],
        "serif_black": [
            "/usr/share/fonts/noto/NotoSerif-Black.ttf",
            "/usr/share/fonts/noto/NotoSerif-Bold.ttf",
            "/usr/share/fonts/TTF/DejaVuSerif-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        ],
        "serif_italic": [
            "/usr/share/fonts/noto/NotoSerif-Italic.ttf",
            "/usr/share/fonts/liberation/LiberationSerif-Italic.ttf",
            "/usr/share/fonts/TTF/DejaVuSerif.ttf",
        ],
        "sans": [
            "/usr/share/fonts/noto/NotoSans-Bold.ttf",
            "/usr/share/fonts/TTF/FiraSans-Bold.ttf",
            "/usr/share/fonts/noto/NotoSans-Medium.ttf",
            "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ],
        "sans_regular": [
            "/usr/share/fonts/noto/NotoSans-Medium.ttf",
            "/usr/share/fonts/noto/NotoSans-Regular.ttf",
            "/usr/share/fonts/TTF/FiraSans-Book.ttf",
            "/usr/share/fonts/TTF/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ],
    }

    for path in candidates_map.get(font_type, candidates_map["serif"]):
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass

    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int, max_lines: int = 5) -> List[str]:
    """Wraps text across lines respecting `max_width` and capping at `max_lines`."""
    words = text.split()
    if not words:
        return [""]

    lines: List[str] = []
    curr: List[str] = []

    for word in words:
        candidate = " ".join(curr + [word])
        bbox = draw.textbbox((0, 0), candidate, font=font)
        if (bbox[2] - bbox[0]) <= max_width or not curr:
            curr.append(word)
        else:
            lines.append(" ".join(curr))
            curr = [word]
    if curr:
        lines.append(" ".join(curr))

    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while len(last) > 3:
            test = last.rstrip(" .,;:-") + "…"
            bbox = draw.textbbox((0, 0), test, font=font)
            if (bbox[2] - bbox[0]) <= max_width:
                lines[-1] = test
                break
            last = last[:-1]
    return lines


def _fit_title_block(
    draw: ImageDraw.ImageDraw,
    title: str,
    max_width: int,
    max_height: int,
    font_type: str = "serif",
    start_size: int = 84,
    min_size: int = 44,
    max_lines: int = 4,
) -> Tuple[ImageFont.ImageFont, List[str], int]:
    """Chooses the largest crisp font size so the wrapped title fits cleanly within the box."""
    clean_title = (title or "Digital Edition").strip()
    for sz in range(start_size, min_size - 1, -4):
        font = get_available_font(font_type, size=sz)
        lines = _wrap_text(draw, clean_title, font, max_width, max_lines=max_lines + 2)
        if len(lines) > max_lines and sz > min_size:
            continue
        line_h = int(sz * 1.24)
        total_h = len(lines) * line_h
        if total_h <= max_height:
            return font, lines[:max_lines], line_h

    font = get_available_font(font_type, size=min_size)
    lines = _wrap_text(draw, clean_title, font, max_width, max_lines=max_lines)
    return font, lines, int(min_size * 1.24)


def _draw_tracked_text(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    font: ImageFont.ImageFont,
    fill: str,
    tracking: int = 4,
    align: str = "left",
    box_width: int = 0,
) -> int:
    """Draws letter-spaced uppercase typography cleanly; returns rendered width."""
    if not text:
        return 0
    chars = list(text)
    widths = []
    for ch in chars:
        bbox = draw.textbbox((0, 0), ch, font=font)
        widths.append(max(bbox[2] - bbox[0], int(font.size * 0.28) if ch == " " else 1))

    total_w = sum(widths) + tracking * max(0, len(chars) - 1)
    start_x = x
    if align == "center" and box_width > 0:
        start_x = x + (box_width - total_w) // 2
    elif align == "right" and box_width > 0:
        start_x = x + box_width - total_w

    cursor_x = start_x
    for ch, cw in zip(chars, widths):
        draw.text((cursor_x, y), ch, fill=fill, font=font)
        cursor_x += cw + tracking
    return total_w


def _encode_jpeg(img: Image.Image) -> bytes:
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92, optimize=True)
    return buf.getvalue()


def _clean_author_display(author: str) -> str:
    a = (author or "").strip()
    if not a or a.lower() in ("unknown author", "unknown", "autor desconocido", "none", "null"):
        return ""
    return a.upper()


def _clean_footer_display(sitename: str) -> str:
    s = (sitename or "").strip()
    if not s or s.lower() == "kindle toolbox":
        return "KINDLE TOOLBOX • DIGITAL EDITION"
    return s.upper()


# ---------------------------------------------------------------------------
# Priority 1: Primary Image Covers (Full-Bleed & Editorial Photo Composition)
# ---------------------------------------------------------------------------

def format_full_bleed_cover(image_bytes: bytes) -> bytes:
    """
    Formats an existing graphic cover (e.g., a real PDF cover page or user-supplied cover)
    to crisp 1200x1800 E-Ink dimensions while preserving aspect ratio.
    """
    src = Image.open(io.BytesIO(image_bytes))
    src = ImageOps.exif_transpose(src)
    if src.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", src.size, "#FAF7F2")
        if src.mode == "P":
            src = src.convert("RGBA")
        bg.paste(src, mask=src.split()[-1] if src.mode in ("RGBA", "LA") else None)
        src = bg
    elif src.mode != "RGB":
        src = src.convert("RGB")

    # Fit inside 1200x1800; if ratio is close to 2:3 crop cleanly to fill, else pad neatly
    src_ratio = src.width / max(src.height, 1)
    target_ratio = COVER_W / COVER_H

    if 0.50 <= src_ratio <= 0.85:
        fitted = ImageOps.fit(src, (COVER_W, COVER_H), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
    else:
        fitted = Image.new("RGB", (COVER_W, COVER_H), "#16181D")
        contained = ImageOps.contain(src, (COVER_W, COVER_H), method=Image.Resampling.LANCZOS)
        ox = (COVER_W - contained.width) // 2
        oy = (COVER_H - contained.height) // 2
        fitted.paste(contained, (ox, oy))

    fitted = ImageEnhance.Contrast(fitted).enhance(1.06)
    fitted = ImageEnhance.Sharpness(fitted).enhance(1.10)
    return _encode_jpeg(fitted)


def compose_photo_editorial_cover(
    image_bytes: bytes,
    title: str,
    author: str,
    sitename: str = "",
) -> bytes:
    """
    Composes a web article's primary image (or content photograph) into a refined
    editorial cover: framed high-contrast artwork panel on top + clean typographic
    title/author band below (inspired by Penguin Classics / The New Yorker).
    """
    rng = _seed_rng(title, author, salt="photo")
    palette = EDITORIAL_PALETTES[rng.randrange(len(EDITORIAL_PALETTES))]

    canvas = Image.new("RGB", (COVER_W, COVER_H), palette["paper"])
    draw = ImageDraw.Draw(canvas)

    margin = 64
    inner_w = COVER_W - margin * 2

    # Outer subtle editorial rule
    draw.rectangle([(36, 36), (COVER_W - 36, COVER_H - 36)], outline=palette["ink"], width=3)

    # Top bar: tracked author or publication
    author_txt = _clean_author_display(author)
    top_label = author_txt or _clean_footer_display(sitename)
    top_font = get_available_font("sans", size=26)
    _draw_tracked_text(draw, margin, 74, top_label[:48], top_font, palette["ink"], tracking=4)

    # Editorial accent bar on right of top header
    draw.rectangle([(COVER_W - margin - 90, 82), (COVER_W - margin, 94)], fill=palette["accent"])
    draw.line([(margin, 122), (COVER_W - margin, 122)], fill=palette["ink"], width=2)

    # Primary image frame (top/middle 54% of cover)
    img_top = 154
    img_h = 930
    img_box = (margin, img_top, COVER_W - margin, img_top + img_h)

    src = Image.open(io.BytesIO(image_bytes))
    src = ImageOps.exif_transpose(src)
    if src.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", src.size, palette["paper"])
        if src.mode == "P":
            src = src.convert("RGBA")
        bg.paste(src, mask=src.split()[-1] if src.mode in ("RGBA", "LA") else None)
        src = bg
    elif src.mode != "RGB":
        src = src.convert("RGB")

    # Gentle editorial toning: boost micro-contrast & sharpness for E-Ink clarity
    photo = ImageOps.fit(src, (inner_w, img_h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.42))
    photo = ImageEnhance.Color(photo).enhance(0.85)
    photo = ImageEnhance.Contrast(photo).enhance(1.12)
    photo = ImageEnhance.Sharpness(photo).enhance(1.15)
    canvas.paste(photo, (img_box[0], img_box[1]))
    draw.rectangle(img_box, outline=palette["ink"], width=3)

    # Accent divider stripe below photo
    stripe_y = img_top + img_h + 26
    draw.rectangle([(margin, stripe_y), (margin + 120, stripe_y + 8)], fill=palette["accent"])
    draw.line([(margin + 136, stripe_y + 4), (COVER_W - margin, stripe_y + 4)], fill=palette["muted"], width=2)

    # Prominent serif title below artwork
    title_top = stripe_y + 42
    title_max_h = 430
    title_font, title_lines, line_h = _fit_title_block(
        draw,
        title,
        max_width=inner_w,
        max_height=title_max_h,
        font_type="serif",
        start_size=78,
        min_size=44,
        max_lines=5,
    )
    y_cursor = title_top
    for line in title_lines:
        draw.text((margin, y_cursor), line, fill=palette["ink"], font=title_font)
        y_cursor += line_h

    # Footer bar
    footer_y = COVER_H - 108
    draw.line([(margin, footer_y - 22), (COVER_W - margin, footer_y - 22)], fill=palette["soft"], width=2)
    footer_font = get_available_font("sans_regular", size=22)
    footer_txt = _clean_footer_display(sitename)
    _draw_tracked_text(draw, margin, footer_y, footer_txt[:54], footer_font, palette["muted"], tracking=3)

    return _encode_jpeg(canvas)


# ---------------------------------------------------------------------------
# Priority 2: Deterministic Generative Editorial Covers (2x Supersampled)
# ---------------------------------------------------------------------------

def _draw_header_typography(
    draw: ImageDraw.ImageDraw,
    title: str,
    author: str,
    palette: dict,
    x_margin: int,
    top_y: int,
    max_w: int,
    max_title_h: int,
    scale: int = 2,
) -> int:
    """Draws the crisp upper editorial typography block (author + rule + title). Returns bottom y."""
    s = scale
    author_txt = _clean_author_display(author) or "DIGITAL EDITION"
    author_font = get_available_font("sans", size=28 * s)
    _draw_tracked_text(draw, x_margin, top_y, author_txt[:42], author_font, palette["accent"], tracking=5 * s)

    rule_y = top_y + 48 * s
    draw.line([(x_margin, rule_y), (x_margin + max_w, rule_y)], fill=palette["ink"], width=3 * s)

    title_y = rule_y + 30 * s
    title_font, title_lines, line_h = _fit_title_block(
        draw,
        title,
        max_width=max_w,
        max_height=max_title_h,
        font_type="serif",
        start_size=96 * s,
        min_size=48 * s,
        max_lines=4,
    )
    cur_y = title_y
    for line in title_lines:
        draw.text((x_margin, cur_y), line, fill=palette["ink"], font=title_font)
        cur_y += line_h
    return cur_y


def _render_bauhaus_cover(title: str, author: str, sitename: str, palette: dict, rng: random.Random) -> Image.Image:
    """Constructivist / Bauhaus geometric artwork cover (2x supersampled)."""
    s = 2
    w, h = COVER_W * s, COVER_H * s
    img = Image.new("RGB", (w, h), palette["paper"])
    draw = ImageDraw.Draw(img)

    margin = 76 * s
    inner_w = w - margin * 2

    # Outer hairline frame
    draw.rectangle([(36 * s, 36 * s), (w - 36 * s, h - 36 * s)], outline=palette["ink"], width=3 * s)

    # Upper typographic zone
    title_bottom = _draw_header_typography(
        draw, title, author, palette,
        x_margin=margin, top_y=84 * s, max_w=inner_w, max_title_h=440 * s, scale=s,
    )

    # Lower artwork frame: deterministic Bauhaus modular grid (3x3 cells)
    art_top = max(460 * s, min(650 * s, title_bottom + 72 * s))
    art_bottom = h - 140 * s
    art_h = art_bottom - art_top
    art_box = (margin, art_top, w - margin, art_bottom)

    # Subtle paper-tinted backdrop
    draw.rectangle(art_box, fill=palette["soft"], outline=palette["ink"], width=4 * s)

    cols, rows = 3, 3
    cell_w = inner_w / cols
    cell_h = art_h / rows

    # Pick deterministic Bauhaus motif per cell
    colors = [palette["ink"], palette["accent"], palette["paper"]]
    for r in range(rows):
        for c in range(cols):
            x0 = int(margin + c * cell_w)
            y0 = int(art_top + r * cell_h)
            x1 = int(margin + (c + 1) * cell_w)
            y1 = int(art_top + (r + 1) * cell_h)
            cw = x1 - x0
            ch = y1 - y0

            motif = rng.choice(["quarter_arc", "half_circle", "concentric", "diag_tri", "stripe_bars", "solid_dot"])
            bg_col = rng.choice([palette["paper"], palette["soft"], palette["ink"] if (r + c) % 3 == 0 else palette["paper"]])
            fg_col = palette["accent"] if bg_col == palette["ink"] else rng.choice([palette["ink"], palette["accent"]])
            alt_col = palette["paper"] if fg_col == palette["ink"] else palette["ink"]

            draw.rectangle([(x0, y0), (x1, y1)], fill=bg_col)

            if motif == "quarter_arc":
                corner = rng.randrange(4)
                if corner == 0:
                    bbox = (x0 - cw, y0 - ch, x1, y1)
                    draw.pieslice(bbox, 0, 90, fill=fg_col)
                elif corner == 1:
                    bbox = (x0, y0 - ch, x1 + cw, y1)
                    draw.pieslice(bbox, 90, 180, fill=fg_col)
                elif corner == 2:
                    bbox = (x0, y0, x1 + cw, y1 + ch)
                    draw.pieslice(bbox, 180, 270, fill=fg_col)
                else:
                    bbox = (x0 - cw, y0, x1, y1 + ch)
                    draw.pieslice(bbox, 270, 360, fill=fg_col)
            elif motif == "half_circle":
                side = rng.randrange(4)
                pad = int(min(cw, ch) * 0.08)
                if side == 0:
                    draw.pieslice((x0 + pad, y0 - ch // 2, x1 - pad, y0 + ch // 2), 0, 180, fill=fg_col)
                elif side == 1:
                    draw.pieslice((x0 + pad, y1 - ch // 2, x1 - pad, y1 + ch // 2), 180, 360, fill=fg_col)
                elif side == 2:
                    draw.pieslice((x0 - cw // 2, y0 + pad, x0 + cw // 2, y1 - pad), 270, 90, fill=fg_col)
                else:
                    draw.pieslice((x1 - cw // 2, y0 + pad, x1 + cw // 2, y1 - pad), 90, 270, fill=fg_col)
            elif motif == "concentric":
                cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
                max_r = int(min(cw, ch) * 0.42)
                draw.ellipse((cx - max_r, cy - max_r, cx + max_r, cy + max_r), fill=fg_col)
                mid_r = int(max_r * 0.62)
                draw.ellipse((cx - mid_r, cy - mid_r, cx + mid_r, cy + mid_r), fill=bg_col)
                sm_r = int(max_r * 0.30)
                draw.ellipse((cx - sm_r, cy - sm_r, cx + sm_r, cy + sm_r), fill=alt_col)
            elif motif == "diag_tri":
                orient = rng.randrange(4)
                pts = [
                    [(x0, y0), (x1, y0), (x0, y1)],
                    [(x0, y0), (x1, y0), (x1, y1)],
                    [(x1, y0), (x1, y1), (x0, y1)],
                    [(x0, y0), (x1, y1), (x0, y1)],
                ][orient]
                draw.polygon(pts, fill=fg_col)
            elif motif == "stripe_bars":
                horizontal = rng.choice([True, False])
                stripes = 5
                if horizontal:
                    step = ch / (stripes * 2 - 1)
                    for i in range(stripes):
                        sy0 = int(y0 + i * 2 * step)
                        sy1 = int(sy0 + step)
                        draw.rectangle([(x0, sy0), (x1, min(sy1, y1))], fill=fg_col)
                else:
                    step = cw / (stripes * 2 - 1)
                    for i in range(stripes):
                        sx0 = int(x0 + i * 2 * step)
                        sx1 = int(sx0 + step)
                        draw.rectangle([(sx0, y0), (min(sx1, x1), y1)], fill=fg_col)
            else:  # solid_dot
                cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
                rad = int(min(cw, ch) * 0.34)
                draw.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=fg_col)

            # Crisp cell border
            draw.rectangle([(x0, y0), (x1, y1)], outline=palette["ink"], width=3 * s)

    # Reinforce outer artwork border
    draw.rectangle(art_box, outline=palette["ink"], width=5 * s)

    # Footer
    footer_font = get_available_font("sans_regular", size=22 * s)
    _draw_tracked_text(
        draw, margin, h - 104 * s, _clean_footer_display(sitename)[:54],
        footer_font, palette["muted"], tracking=3 * s,
    )
    return img.resize((COVER_W, COVER_H), Image.Resampling.LANCZOS)


def _render_topo_cover(title: str, author: str, sitename: str, palette: dict, rng: random.Random) -> Image.Image:
    """Mathematical topographic ridge-wave engraving cover (2x supersampled)."""
    s = 2
    w, h = COVER_W * s, COVER_H * s
    img = Image.new("RGB", (w, h), palette["paper"])
    draw = ImageDraw.Draw(img)

    margin = 76 * s
    inner_w = w - margin * 2

    draw.rectangle([(36 * s, 36 * s), (w - 36 * s, h - 36 * s)], outline=palette["ink"], width=3 * s)

    title_bottom = _draw_header_typography(
        draw, title, author, palette,
        x_margin=margin, top_y=84 * s, max_w=inner_w, max_title_h=440 * s, scale=s,
    )

    # Framed topographic artwork panel
    art_top = max(460 * s, min(650 * s, title_bottom + 72 * s))
    art_bottom = h - 140 * s
    art_h = art_bottom - art_top

    panel = Image.new("RGB", (inner_w, art_h), palette["ink"])
    pdraw = ImageDraw.Draw(panel)

    # Subtle vertical grid ticks inside dark panel
    for gx in range(0, inner_w, inner_w // 8):
        pdraw.line([(gx, 0), (gx, art_h)], fill="#232830", width=2)

    # Deterministic harmonic wave parameters
    num_ridges = 22
    peak_center = rng.uniform(0.32, 0.68)
    peak_spread = rng.uniform(0.16, 0.28)
    freq1 = rng.uniform(1.8, 3.6)
    freq2 = rng.uniform(4.5, 8.0)
    phase1 = rng.uniform(0, math.tau)
    phase2 = rng.uniform(0, math.tau)

    steps = 160
    for idx in range(num_ridges):
        t = idx / (num_ridges - 1)
        base_y = int(art_h * (0.14 + t * 0.80))
        pts = []
        for st in range(steps + 1):
            u = st / steps
            x = int(u * inner_w)
            # Gaussian envelope centered near peak_center (shifted gently across ridges)
            center_shift = peak_center + 0.14 * math.sin(t * math.pi * 1.4 + phase1)
            envelope = math.exp(-((u - center_shift) ** 2) / (2 * peak_spread ** 2))
            wave = (
                0.55 * math.sin(u * math.tau * freq1 + t * 4.2 + phase1)
                + 0.30 * math.cos(u * math.tau * freq2 - t * 3.1 + phase2)
                + 0.45
            )
            amp = art_h * 0.135 * (0.45 + 0.75 * math.sin(t * math.pi))
            y = int(base_y - envelope * max(0.0, wave) * amp)
            pts.append((x, y))

        # Fill under ridge to occlude ridges behind it (classic Joy Division / cartographic depth)
        poly = pts + [(inner_w, art_h), (0, art_h)]
        fill_col = palette["accent"] if idx % 6 == 3 else palette["ink"]
        pdraw.polygon(poly, fill=fill_col)

        stroke_col = palette["paper"] if idx % 2 == 0 else palette["soft"]
        stroke_w = 4 if idx % 6 == 3 else 3
        pdraw.line(pts, fill=stroke_col, width=stroke_w)

    img.paste(panel, (margin, art_top))
    draw.rectangle([(margin, art_top), (w - margin, art_bottom)], outline=palette["ink"], width=5 * s)

    footer_font = get_available_font("sans_regular", size=22 * s)
    _draw_tracked_text(
        draw, margin, h - 104 * s, _clean_footer_display(sitename)[:54],
        footer_font, palette["muted"], tracking=3 * s,
    )
    return img.resize((COVER_W, COVER_H), Image.Resampling.LANCZOS)


def _render_swiss_cover(title: str, author: str, sitename: str, palette: dict, rng: random.Random) -> Image.Image:
    """International Typographic / Swiss grid cover with 45-degree engraving hatching (2x supersampled)."""
    s = 2
    w, h = COVER_W * s, COVER_H * s
    img = Image.new("RGB", (w, h), palette["paper"])
    draw = ImageDraw.Draw(img)

    margin = 76 * s
    inner_w = w - margin * 2

    # Strong top accent header band (Penguin Modern / Swiss press feel)
    band_h = 128 * s
    draw.rectangle([(0, 0), (w, band_h)], fill=palette["ink"])
    author_txt = _clean_author_display(author) or "DIGITAL EDITION"
    author_font = get_available_font("sans", size=28 * s)
    _draw_tracked_text(draw, margin, 46 * s, author_txt[:42], author_font, palette["paper"], tracking=5 * s)
    # Accent block on top-right
    draw.rectangle([(w - margin - 60 * s, 0), (w, band_h)], fill=palette["accent"])

    # Prominent serif title in crisp upper-middle zone
    title_top = band_h + 64 * s
    title_font, title_lines, line_h = _fit_title_block(
        draw, title, max_width=inner_w, max_height=430 * s,
        font_type="serif", start_size=92 * s, min_size=48 * s, max_lines=4,
    )
    cur_y = title_top
    for line in title_lines:
        draw.text((margin, cur_y), line, fill=palette["ink"], font=title_font)
        cur_y += line_h

    # Swiss asymmetric artwork composition in lower section
    art_top = max(500 * s, min(690 * s, cur_y + 68 * s))
    art_bottom = h - 140 * s
    art_h = art_bottom - art_top
    panel = Image.new("RGB", (inner_w, art_h), palette["paper"])
    pdraw = ImageDraw.Draw(panel)

    # Diagonal engraved hatching over a deterministic sub-region
    split_x = int(inner_w * rng.uniform(0.36, 0.62))
    split_y = int(art_h * rng.uniform(0.38, 0.60))

    # Quadrant fills
    pdraw.rectangle([(0, 0), (split_x, split_y)], fill=palette["accent"])
    pdraw.rectangle([(split_x, split_y), (inner_w, art_h)], fill=palette["ink"])
    pdraw.rectangle([(0, split_y), (split_x, art_h)], fill=palette["soft"])

    # Fine 45-degree engraving lines in top-right quadrant
    spacing = 22
    for offset in range(-art_h, inner_w + art_h, spacing):
        x_start = split_x + offset
        pdraw.line([(x_start, 0), (x_start - split_y, split_y)], fill=palette["ink"], width=3)

    # Clip/clean left side overdraw from hatching
    pdraw.rectangle([(0, 0), (split_x, split_y)], fill=palette["accent"])
    pdraw.rectangle([(0, split_y), (split_x, art_h)], fill=palette["soft"])
    pdraw.rectangle([(split_x, split_y), (inner_w, art_h)], fill=palette["ink"])

    # Concentric Swiss rings centered at intersection
    cx, cy = split_x, split_y
    radii = [int(min(inner_w, art_h) * r) for r in (0.44, 0.32, 0.20, 0.09)]
    ring_colors = [palette["paper"], palette["ink"], palette["accent"], palette["paper"]]
    for rad, col in zip(radii, ring_colors):
        pdraw.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=col, outline=palette["ink"], width=4)

    # Grid crosshairs
    pdraw.line([(split_x, 0), (split_x, art_h)], fill=palette["ink"], width=5)
    pdraw.line([(0, split_y), (inner_w, split_y)], fill=palette["ink"], width=5)

    img.paste(panel, (margin, art_top))
    draw.rectangle([(margin, art_top), (w - margin, art_bottom)], outline=palette["ink"], width=5 * s)

    footer_font = get_available_font("sans_regular", size=22 * s)
    _draw_tracked_text(
        draw, margin, h - 104 * s, _clean_footer_display(sitename)[:54],
        footer_font, palette["muted"], tracking=3 * s,
    )
    return img.resize((COVER_W, COVER_H), Image.Resampling.LANCZOS)


def _render_monogram_cover(title: str, author: str, sitename: str, palette: dict, rng: random.Random) -> Image.Image:
    """Architectural monumental initial emblem cover with engraved geometric backing (2x supersampled)."""
    s = 2
    w, h = COVER_W * s, COVER_H * s
    img = Image.new("RGB", (w, h), palette["paper"])
    draw = ImageDraw.Draw(img)

    margin = 76 * s
    inner_w = w - margin * 2

    draw.rectangle([(36 * s, 36 * s), (w - 36 * s, h - 36 * s)], outline=palette["ink"], width=3 * s)

    # Upper artwork emblem frame (52% height)
    art_top = 84 * s
    art_h = 920 * s
    art_bottom = art_top + art_h

    panel = Image.new("RGB", (inner_w, art_h), palette["accent"])
    pdraw = ImageDraw.Draw(panel)

    # Fine horizontal engraving lines across background
    for gy in range(18, art_h, 24):
        pdraw.line([(0, gy), (inner_w, gy)], fill=palette["ink"], width=2)

    # Geometric diamond / medallion frame behind initial
    cx, cy = inner_w // 2, art_h // 2
    med_r = int(min(inner_w, art_h) * 0.39)
    if rng.choice([True, False]):
        pdraw.ellipse((cx - med_r, cy - med_r, cx + med_r, cy + med_r), fill=palette["paper"], outline=palette["ink"], width=8)
        inner_r = int(med_r * 0.90)
        pdraw.ellipse((cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r), outline=palette["accent"], width=4)
    else:
        diamond = [(cx, cy - med_r), (cx + med_r, cy), (cx, cy + med_r), (cx - med_r, cy)]
        pdraw.polygon(diamond, fill=palette["paper"], outline=palette["ink"])
        pdraw.line(diamond + [diamond[0]], fill=palette["ink"], width=8)
        ir = int(med_r * 0.87)
        idiam = [(cx, cy - ir), (cx + ir, cy), (cx, cy + ir), (cx - ir, cy)]
        pdraw.line(idiam + [idiam[0]], fill=palette["accent"], width=4)

    # Pick first alphanumeric character from title for the monumental initial
    initial = "E"
    for ch in (title or "").strip():
        if ch.isalnum():
            initial = ch.upper()
            break

    mono_font = get_available_font("serif_black", size=340 * s)
    mbbox = pdraw.textbbox((0, 0), initial, font=mono_font)
    mw = mbbox[2] - mbbox[0]
    mh = mbbox[3] - mbbox[1]
    mx = cx - mw // 2 - mbbox[0]
    my = cy - mh // 2 - mbbox[1]
    pdraw.text((mx, my), initial, fill=palette["ink"], font=mono_font)

    img.paste(panel, (margin, art_top))
    draw.rectangle([(margin, art_top), (w - margin, art_bottom)], outline=palette["ink"], width=5 * s)

    # Lower typography zone
    author_y = art_bottom + 54 * s
    author_txt = _clean_author_display(author) or "DIGITAL EDITION"
    author_font = get_available_font("sans", size=28 * s)
    _draw_tracked_text(
        draw, margin, author_y, author_txt[:42],
        author_font, palette["accent"], tracking=5 * s, align="center", box_width=inner_w,
    )

    title_y = author_y + 66 * s
    title_font, title_lines, line_h = _fit_title_block(
        draw, title, max_width=inner_w - 40 * s, max_height=430 * s,
        font_type="serif", start_size=88 * s, min_size=48 * s, max_lines=4,
    )
    cur_y = title_y
    for line in title_lines:
        lbbox = draw.textbbox((0, 0), line, font=title_font)
        lw = lbbox[2] - lbbox[0]
        draw.text((margin + (inner_w - lw) // 2, cur_y), line, fill=palette["ink"], font=title_font)
        cur_y += line_h

    footer_font = get_available_font("sans_regular", size=22 * s)
    _draw_tracked_text(
        draw, margin, h - 104 * s, _clean_footer_display(sitename)[:54],
        footer_font, palette["muted"], tracking=3 * s, align="center", box_width=inner_w,
    )
    return img.resize((COVER_W, COVER_H), Image.Resampling.LANCZOS)


# ---------------------------------------------------------------------------
# Public Entry Point (Smart Cascade)
# ---------------------------------------------------------------------------

def generate_cover_image(
    title: str,
    author: str,
    sitename: str = "",
    cover_image_bytes: Optional[bytes] = None,
    is_full_cover: bool = False,
    style: str = "auto",
) -> bytes:
    """
    Smart cover cascade (zero AI):
      1. If `cover_image_bytes` is provided:
         - `is_full_cover=True` -> full-bleed high-resolution E-Ink cover (PDF graphic cover / custom cover).
         - `is_full_cover=False` -> editorial framed cover using the article's primary image.
      2. Otherwise -> deterministic generative editorial artwork ('bauhaus', 'topo', 'swiss', 'monogram')
         seeded reproducibly from the book's title and author.
    """
    if cover_image_bytes:
        try:
            if is_full_cover:
                return format_full_bleed_cover(cover_image_bytes)
            return compose_photo_editorial_cover(cover_image_bytes, title=title, author=author, sitename=sitename)
        except Exception:
            # Fall back smoothly to deterministic generative cover if source image is unreadable
            pass

    rng = _seed_rng(title, author)
    palette = EDITORIAL_PALETTES[rng.randrange(len(EDITORIAL_PALETTES))]

    chosen_style = (style or "auto").strip().lower()
    if chosen_style not in GENERATIVE_STYLES:
        chosen_style = GENERATIVE_STYLES[rng.randrange(len(GENERATIVE_STYLES))]

    if chosen_style == "bauhaus":
        img = _render_bauhaus_cover(title, author, sitename, palette, rng)
    elif chosen_style == "topo":
        img = _render_topo_cover(title, author, sitename, palette, rng)
    elif chosen_style == "swiss":
        img = _render_swiss_cover(title, author, sitename, palette, rng)
    else:
        img = _render_monogram_cover(title, author, sitename, palette, rng)

    return _encode_jpeg(img)
