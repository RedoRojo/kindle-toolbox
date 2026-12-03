"""
Editorial and deterministic generative cover artwork engine for Kindle Toolbox.
Produces high-resolution 1200x1800 (2:3) E-Ink optimized covers without AI:
  1. Primary image mode:
     - Full-bleed cover formatting for real PDF graphic covers or custom book covers.
     - Editorial framed layout for web article hero images (og:image / featured image).
  2. Deterministic generative fallback (seeded from title + author hash):
     - 'bauhaus': Constructivist / Bauhaus modular geometric print composition.
     - 'topo': Mathematical topographic ridge-wave engraving.
     - 'swiss': International Typographic / Swiss grid with diagonal hatching.
     - 'constructivist': Avant-garde diagonal wedge, disk, and tension-line poster.
     - 'halftone': Mid-century optical print halftone dot-matrix wave field.
     - 'orbits': Scientific astronomical arcs, meridians, and nodal geometry.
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

GENERATIVE_STYLES = ("bauhaus", "topo", "swiss", "constructivist", "halftone", "orbits")
VALID_COVER_STYLES = ("auto", "bauhaus", "topo", "swiss", "constructivist", "halftone", "orbits")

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


def _render_constructivist_cover(title: str, author: str, sitename: str, palette: dict, rng: random.Random) -> Image.Image:
    """Avant-garde Constructivist diagonal wedge, focal disk, and tension lines cover (2x supersampled)."""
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

    art_top = max(460 * s, min(650 * s, title_bottom + 72 * s))
    art_bottom = h - 140 * s
    art_h = art_bottom - art_top

    panel = Image.new("RGB", (inner_w, art_h), palette["soft"])
    pdraw = ImageDraw.Draw(panel)

    flip = rng.choice([False, True])

    def _px(nx: float) -> int:
        return int((1.0 - nx if flip else nx) * inner_w)

    def _py(ny: float) -> int:
        return int(ny * art_h)

    # Large structural ink triangle anchored in one corner
    tri_base = [(_px(0.0), _py(1.0)), (_px(0.0), _py(rng.uniform(0.18, 0.34))), (_px(rng.uniform(0.68, 0.88)), _py(1.0))]
    pdraw.polygon(tri_base, fill=palette["ink"])

    # Secondary paper cut-out wedge for crisp layering
    cut_wedge = [(_px(0.0), _py(0.55)), (_px(0.42), _py(0.76)), (_px(0.0), _py(0.92))]
    pdraw.polygon(cut_wedge, fill=palette["paper"])

    # Bold Constructivist focal circle in upper opposite quadrant
    cx = _px(rng.uniform(0.62, 0.74))
    cy = _py(rng.uniform(0.28, 0.40))
    disk_r = int(min(inner_w, art_h) * rng.uniform(0.23, 0.29))
    pdraw.ellipse((cx - disk_r, cy - disk_r, cx + disk_r, cy + disk_r), fill=palette["accent"], outline=palette["ink"], width=5)

    # Dynamic diagonal accent spear piercing across the composition
    bar_y0 = _py(rng.uniform(0.72, 0.84))
    bar_y1 = _py(rng.uniform(0.08, 0.20))
    bar_w = int(inner_w * 0.065)
    spear = [
        (_px(0.12), bar_y0),
        (_px(0.12) + bar_w, bar_y0),
        (_px(0.92), bar_y1),
        (_px(0.92) - bar_w, bar_y1),
    ]
    pdraw.polygon(spear, fill=palette["ink"])

    # Parallel crisp tension bars / counterweight stripes
    stripe_y = _py(rng.uniform(0.52, 0.62))
    for i in range(4):
        sy = stripe_y + i * 28
        pdraw.line([(_px(0.48), sy), (_px(0.94), sy)], fill=palette["ink"] if i % 2 == 0 else palette["accent"], width=9)

    # Small contrasting geometric square counterweight
    sq = int(inner_w * 0.11)
    sx = _px(0.22) - sq // 2
    sy = _py(0.18) - sq // 2
    pdraw.rectangle([(sx, sy), (sx + sq, sy + sq)], fill=palette["paper"], outline=palette["ink"], width=5)

    # Fine diagonal construction line
    pdraw.line([(_px(0.0), _py(0.0)), (cx, cy)], fill=palette["ink"], width=4)

    img.paste(panel, (margin, art_top))
    draw.rectangle([(margin, art_top), (w - margin, art_bottom)], outline=palette["ink"], width=5 * s)

    footer_font = get_available_font("sans_regular", size=22 * s)
    _draw_tracked_text(
        draw, margin, h - 104 * s, _clean_footer_display(sitename)[:54],
        footer_font, palette["muted"], tracking=3 * s,
    )
    return img.resize((COVER_W, COVER_H), Image.Resampling.LANCZOS)


def _render_halftone_cover(title: str, author: str, sitename: str, palette: dict, rng: random.Random) -> Image.Image:
    """Mid-century optical print halftone dot-matrix interference field cover (2x supersampled)."""
    s = 2
    w, h = COVER_W * s, COVER_H * s
    img = Image.new("RGB", (w, h), palette["paper"])
    draw = ImageDraw.Draw(img)

    margin = 76 * s
    inner_w = w - margin * 2

    # Crisp double-rule top editorial band
    draw.rectangle([(36 * s, 36 * s), (w - 36 * s, h - 36 * s)], outline=palette["ink"], width=3 * s)

    title_bottom = _draw_header_typography(
        draw, title, author, palette,
        x_margin=margin, top_y=84 * s, max_w=inner_w, max_title_h=440 * s, scale=s,
    )

    art_top = max(460 * s, min(650 * s, title_bottom + 72 * s))
    art_bottom = h - 140 * s
    art_h = art_bottom - art_top

    panel = Image.new("RGB", (inner_w, art_h), palette["ink"])
    pdraw = ImageDraw.Draw(panel)

    # Deterministic wave/radial interference centers
    mode = rng.choice(["radial_interference", "diagonal_wave", "ripple"])
    c1x, c1y = rng.uniform(0.22, 0.45), rng.uniform(0.25, 0.55)
    c2x, c2y = rng.uniform(0.58, 0.82), rng.uniform(0.45, 0.78)
    freq = rng.uniform(2.4, 4.2)
    phase = rng.uniform(0, math.tau)
    angle = rng.uniform(0.4, 1.2)

    cols = 26
    step = inner_w / (cols + 1)
    rows = max(16, int(art_h / step) - 1)
    off_x = (inner_w - (cols - 1) * step) / 2.0
    off_y = (art_h - (rows - 1) * step) / 2.0
    max_r = step * 0.44

    for r in range(rows):
        for c in range(cols):
            u = c / max(cols - 1, 1)
            v = r / max(rows - 1, 1)

            if mode == "radial_interference":
                d1 = math.hypot(u - c1x, v - c1y)
                d2 = math.hypot(u - c2x, v - c2y)
                val = 0.5 + 0.25 * math.cos(d1 * math.tau * freq + phase) + 0.25 * math.cos(d2 * math.tau * freq - phase)
            elif mode == "diagonal_wave":
                proj = u * math.cos(angle) + v * math.sin(angle)
                ortho = -u * math.sin(angle) + v * math.cos(angle)
                val = 0.5 + 0.35 * math.sin(proj * math.tau * freq + 0.7 * math.sin(ortho * math.tau * 1.5 + phase))
            else:  # ripple
                d1 = math.hypot(u - 0.5, v - 0.5)
                val = 0.5 + 0.45 * math.cos(d1 * math.tau * (freq + 0.8) + phase) * math.exp(-d1 * 0.9)

            val = max(0.08, min(1.0, val))
            rad = max_r * (0.14 + 0.86 * (val ** 1.15))

            cx = off_x + c * step
            cy = off_y + r * step

            # Accent dots in peak interference zones, crisp paper dots elsewhere
            dot_col = palette["accent"] if val > 0.76 else (palette["paper"] if val > 0.42 else palette["muted"])
            pdraw.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=dot_col)

    img.paste(panel, (margin, art_top))
    draw.rectangle([(margin, art_top), (w - margin, art_bottom)], outline=palette["ink"], width=5 * s)

    footer_font = get_available_font("sans_regular", size=22 * s)
    _draw_tracked_text(
        draw, margin, h - 104 * s, _clean_footer_display(sitename)[:54],
        footer_font, palette["muted"], tracking=3 * s,
    )
    return img.resize((COVER_W, COVER_H), Image.Resampling.LANCZOS)


def _render_orbits_cover(title: str, author: str, sitename: str, palette: dict, rng: random.Random) -> Image.Image:
    """Astronomical / architectural orbital arcs, meridians, and nodal geometry cover (2x supersampled)."""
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

    art_top = max(460 * s, min(650 * s, title_bottom + 72 * s))
    art_bottom = h - 140 * s
    art_h = art_bottom - art_top

    dark_bg = rng.choice([True, False])
    bg_col = palette["ink"] if dark_bg else palette["paper"]
    line_col = palette["paper"] if dark_bg else palette["ink"]
    sub_col = "#363D48" if dark_bg else palette["soft"]

    panel = Image.new("RGB", (inner_w, art_h), bg_col)
    pdraw = ImageDraw.Draw(panel)

    cx = int(inner_w * rng.uniform(0.42, 0.58))
    cy = int(art_h * rng.uniform(0.44, 0.56))
    max_r = int(min(inner_w, art_h) * 0.44)

    # Architectural crosshair & diagonal meridian guides
    pdraw.line([(0, cy), (inner_w, cy)], fill=sub_col, width=3)
    pdraw.line([(cx, 0), (cx, art_h)], fill=sub_col, width=3)
    diag_angle = rng.uniform(0.55, 1.05)
    dx, dy = int(math.cos(diag_angle) * inner_w), int(math.sin(diag_angle) * inner_w)
    pdraw.line([(cx - dx, cy - dy), (cx + dx, cy + dy)], fill=sub_col, width=2)
    pdraw.line([(cx - dx, cy + dy), (cx + dx, cy - dy)], fill=sub_col, width=2)

    # Outer graduated degree tick ring
    tick_r_in = int(max_r * 0.94)
    tick_r_out = int(max_r * 1.03)
    for deg in range(0, 360, 5):
        rad_a = math.radians(deg)
        r0 = tick_r_in - (20 if deg % 30 == 0 else 0)
        x0 = cx + int(math.cos(rad_a) * r0)
        y0 = cy + int(math.sin(rad_a) * r0)
        x1 = cx + int(math.cos(rad_a) * tick_r_out)
        y1 = cy + int(math.sin(rad_a) * tick_r_out)
        pdraw.line([(x0, y0), (x1, y1)], fill=line_col if deg % 30 == 0 else sub_col, width=5 if deg % 30 == 0 else 3)

    # Concentric orbital rings + partial bold accent arcs
    num_rings = 6
    for idx in range(1, num_rings + 1):
        r = int(max_r * (idx / num_rings))
        stroke_w = 6 if idx in (2, 4, 6) else 4
        pdraw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=line_col if idx % 2 == 0 else sub_col, width=stroke_w)

        # Bold partial accent arc on alternating rings
        if idx in (2, 4, 5):
            a0 = rng.randint(0, 359)
            span = rng.randint(65, 155)
            pdraw.arc((cx - r, cy - r, cx + r, cy + r), start=a0, end=a0 + span, fill=palette["accent"], width=16)

        # Solid planetary node positioned deterministically on each orbit
        node_ang = math.radians(rng.uniform(0, 360))
        nx = cx + int(math.cos(node_ang) * r)
        ny = cy + int(math.sin(node_ang) * r)
        nr = 28 if idx == 4 else (22 if idx % 2 == 0 else 14)
        n_fill = palette["accent"] if idx in (2, 5) else line_col
        pdraw.ellipse((nx - nr, ny - nr, nx + nr, ny + nr), fill=n_fill, outline=bg_col, width=5)

    # Off-center secondary intersecting harmonic circle
    sec_ang = math.radians(rng.uniform(0, 360))
    scx = cx + int(math.cos(sec_ang) * max_r * 0.34)
    scy = cy + int(math.sin(sec_ang) * max_r * 0.34)
    sr = int(max_r * 0.56)
    pdraw.ellipse((scx - sr, scy - sr, scx + sr, scy + sr), outline=palette["accent"], width=7)

    # Central focal core
    core_r = int(max_r * 0.13)
    pdraw.ellipse((cx - core_r, cy - core_r, cx + core_r, cy + core_r), fill=palette["accent"], outline=line_col, width=6)

    img.paste(panel, (margin, art_top))
    draw.rectangle([(margin, art_top), (w - margin, art_bottom)], outline=palette["ink"], width=5 * s)

    footer_font = get_available_font("sans_regular", size=22 * s)
    _draw_tracked_text(
        draw, margin, h - 104 * s, _clean_footer_display(sitename)[:54],
        footer_font, palette["muted"], tracking=3 * s,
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
      2. Otherwise -> deterministic generative editorial artwork
         ('bauhaus', 'topo', 'swiss', 'constructivist', 'halftone', 'orbits')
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

    renderers = {
        "bauhaus": _render_bauhaus_cover,
        "topo": _render_topo_cover,
        "swiss": _render_swiss_cover,
        "constructivist": _render_constructivist_cover,
        "halftone": _render_halftone_cover,
        "orbits": _render_orbits_cover,
    }
    img = renderers[chosen_style](title, author, sitename, palette, rng)
    return _encode_jpeg(img)
