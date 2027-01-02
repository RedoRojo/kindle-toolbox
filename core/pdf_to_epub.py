"""
Versatile PDF-to-EPUB extraction engine for Kindle Toolbox.
Handles complex single- and multi-column layouts, automatic word de-hyphenation,
surgical line-level footnote extraction (numeric and symbol markers like *, **, †, ‡)
with EPUB3 popup hyperlinking, adaptive margin header/footer removal, content-first
title extraction, and structured chapter/section segmentation.
"""

from collections import Counter
from difflib import SequenceMatcher
from html import escape as html_escape
import io
import re
import unicodedata
from pathlib import Path
from typing import Dict, Any, List, Tuple, Optional

import pymupdf
from PIL import Image


HEADING_REGEX = re.compile(
    r"^(PREFACE|PREFACES|FOREWORD|PROLOGUE|INTRODUCTION|EPILOGUE|APPENDIX|"
    r"PREFACIO|PREFACIOS|PR[ÓO]LOGO|INTRODUCCI[ÓO]N|EP[ÍI]LOGO|AP[ÉE]NDICE|ÍNDICE|INDICE|"
    r"CONTENTS|TABLE\s+OF\s+CONTENTS|"
    r"PART\s+(?:ONE|TWO|THREE|FOUR|FIVE|SIX|\d+|[IVXLCDM]+)|"
    r"(?:FIRST|SECOND|THIRD|FOURTH|FIFTH|SIXTH)\s+PART|"
    r"(?:PRIMERA|SEGUNDA|TERCERA|CUARTA|QUINTA|SEXTA)\s+PARTE|"
    r"[IVXLCDM]+\.\s+[A-ZÁÉÍÓÚÑ]|"
    r"(?:CHAPTER|CAP[ÍI]TULO)\s+[IVXLCDM\d]+)",
    re.IGNORECASE,
)

PART_REGEX = re.compile(
    r"^(?:(?:PRIMERA|SEGUNDA|TERCERA|CUARTA|QUINTA|SEXTA)\s+PARTE|"
    r"(?:FIRST|SECOND|THIRD|FOURTH|FIFTH|SIXTH)\s+PART|"
    r"PART\s+(?:ONE|TWO|THREE|FOUR|FIVE|SIX|\d+|[IVXLCDM]+))\b",
    re.IGNORECASE,
)

DATE_SIG_REGEX = re.compile(
    r"^(?:"
    r"[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+,\s+\d{1,2}\s+de\s+[a-záéíóúñ]+\s+de\s+\d{4}|"
    r"[A-Z][a-zA-Z\.\s]+,\s+(?:[A-Z][a-z]+\s+\d{1,2},|\d{1,2}\s+[A-Z][a-z]+)\s+\d{4}"
    r")"
)

GENERIC_TITLES = {
    "document",
    "documento",
    "microsoft word",
    "untitled",
    "sin título",
    "sin titulo",
    "pdf",
    "",
}

GENERIC_AUTHORS = {
    "unknown author",
    "unknown",
    "autor desconocido",
    "desconocido",
    "usuario",
    "user",
    "admin",
    "administrador",
    "administrator",
    "owner",
    "default",
    "calibre",
    "none",
    "null",
    "",
}

SOURCE_FILE_EXT_RE = re.compile(
    r"\.(?:qxd|qxp|indd|indt|doc|docx|rtf|odt|pmd|p65|fm|tex|wpd|ps|eps|html?|txt)$",
    re.IGNORECASE,
)

BACK_MATTER_TOC_RE = re.compile(
    r"^(?:bibliograf[ií]a|bibliography|references|referencias|"
    r"[ií]ndice\s+(?:onom[aá]stico|anal[ií]tico|de\s+nombres|de\s+materias|general)|"
    r"index|name\s+index|subject\s+index|glosario|glossary|"
    r"ap[eé]ndice|appendix|anexo|cronolog[ií]a|chronology|ep[ií]logo|epilogue)\b",
    re.IGNORECASE,
)

ARCHIVE_JUNK_WORDS = (
    "z-library",
    "1lib",
    "z-lib",
    "b-ok",
    "libgen",
    "oceanofpdf",
    "dokumen",
    "annas-archive",
    "pdfdrive",
)

PUBLISHER_HINT_WORDS = (
    "press",
    "publisher",
    "publishers",
    "publishing",
    "edition",
    "edición",
    "edicion",
    "editorial",
    "books",
    "university",
    "vintage",
    "penguin",
    "versobooks",
    "verso",
    "routledge",
    "springer",
    "oxford",
    "cambridge",
    "pathfinder",
    "vol.",
    "ed.",
)

NON_AUTHOR_FIRST_WORDS = {
    "the",
    "a",
    "an",
    "on",
    "in",
    "of",
    "for",
    "to",
    "chapter",
    "part",
    "section",
    "volume",
    "vol",
    "book",
    "essay",
    "essays",
    "introduction",
    "preface",
    "understanding",
    "el",
    "la",
    "los",
    "las",
    "un",
    "una",
    "sobre",
    "capítulo",
    "capitulo",
    "parte",
}

NUMERIC_FOOTNOTE_START_RE = re.compile(r"^(\d{1,3})([\.\)]?)\s+([A-ZÁÉÍÓÚÑ\(\"“'‘¡¿].*)")
SYMBOL_FOOTNOTE_START_RE = re.compile(r"^(\*{1,3}|†|‡|§)\s*([A-ZÁÉÍÓÚÑa-z\"“'\(\[].*)")
DATE_MONTH_AFTER_NUM_RE = re.compile(
    r"^(?:January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Jan\.?|Feb\.?|Mar\.?|Apr\.?|Jun\.?|Jul\.?|Aug\.?|Sep\.?|Sept\.?|Oct\.?|Nov\.?|Dec\.?|"
    r"enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre)"
    r"(?:,|\s+\d{4}\b)",
    re.IGNORECASE,
)

UNICODE_LIGATURE_MAP = str.maketrans(
    {
        "\ufb00": "ff",
        "\ufb01": "fi",
        "\ufb02": "fl",
        "\ufb03": "ffi",
        "\ufb04": "ffl",
        "\ufb05": "st",
        "\ufb06": "st",
    }
)

_TH_UPPER_SUFFIXES = {
    "e", "at", "is", "ey", "ere", "ese", "eir", "en", "us", "ree", "ird",
    "ose", "ough", "ought", "eory", "eses", "omas", "ank", "an", "rough",
    "eodore", "em", "emselves", "erefore", "at's", "at’s", "ey're", "ey’re",
    "ere's", "ere’s", "ink", "inking", "roughout", "ousand", "ousands",
}

_TOC_SKIP_TITLES = {
    "cover",
    "title",
    "title page",
    "half title",
    "copyright",
    "credits",
    "table of contents",
    "contents",
    "índice",
    "indice",
    "cubierta",
    "portada",
    "portadilla",
}


def detect_pua_ligature_map(doc: pymupdf.Document) -> Dict[str, str]:
    """
    Scans the PDF for Private Use Area (U+E000..U+F8FF) ligature glyphs (commonly produced
    by Adobe/InDesign/Calibre Type3 font subsets, e.g. 'Th', 'fi', 'fl', 'ff') and infers
    their clean ASCII replacements automatically from word-context statistics.
    """
    total = len(doc)
    if total == 0:
        return {}

    # Sample up to 160 evenly-spaced pages across the document for speed + coverage
    step = max(1, total // 160)
    sample_pnos = list(range(0, total, step))
    if (total - 1) not in sample_pnos:
        sample_pnos.append(total - 1)

    word_start_suffixes: Dict[str, Counter] = {}
    mid_word_contexts: Dict[str, Counter] = {}

    pua_word_re = re.compile(r"([A-Za-z'’]*)([\ue000-\uf8ff])([A-Za-z'’]*)")
    for pno in sample_pnos:
        txt = doc[pno].get_text("text")
        if not any("\ue000" <= ch <= "\uf8ff" for ch in txt):
            continue
        for m in pua_word_re.finditer(txt):
            pre, ch, suf = m.group(1), m.group(2), m.group(3)
            if not pre and suf:
                word_start_suffixes.setdefault(ch, Counter())[suf.lower()] += 1
            elif pre or suf:
                mid_word_contexts.setdefault(ch, Counter())[(pre.lower(), suf.lower())] += 1

    mapping: Dict[str, str] = {}
    all_chars = set(word_start_suffixes.keys()) | set(mid_word_contexts.keys())

    for ch in all_chars:
        start_c = word_start_suffixes.get(ch, Counter())
        mid_c = mid_word_contexts.get(ch, Counter())

        # Check capitalized 'Th' ligature (e.g. \ue053e -> The, \ue04eeses -> Theses)
        th_distinct = sum(1 for suf in start_c if suf in _TH_UPPER_SUFFIXES)
        th_hits = sum(cnt for suf, cnt in start_c.items() if suf in _TH_UPPER_SUFFIXES)
        total_start = sum(start_c.values())
        if th_distinct >= 2 or (th_hits >= 3 and total_start > 0 and th_hits / total_start >= 0.6):
            mapping[ch] = "Th"
            continue

        # Check common mid-word ligatures (ffi, ffl, ff, fi, fl, th)
        ctx_strs = [f"{p}|{s}" for (p, s) in mid_c]
        start_strs = [f"|{s}" for s in start_c]
        all_ctx = ctx_strs + start_strs
        if not all_ctx:
            continue

        def _score(patterns: Tuple[str, ...]) -> int:
            return sum(1 for pat in patterns if any(pat in item for item in all_ctx))

        scores = {
            "ffi": _score(("o|ce", "o|cial", "di|cult", "su|cient", "e|cient")),
            "ffl": _score(("ba|e", "shu|e", "ri|e", "mu|e")),
            "ff": _score(("di|er", "e|ect", "su|er", "a|air", "o|er", "sta|")),
            "fi": _score(("|rst", "|nd", "|ve", "|nal", "|gure", "signi|c", "con|rm", "de|n", "speci|c")),
            "fl": _score(("in|uenc", "con|ict", "re|ect", "|ag", "|ow", "|oor", "|ight")),
            "th": _score(("wi|", "o|er", "bo|", "no|ing", "fa|er", "mo|er", "au|or")),
        }
        best_lig, best_score = max(scores.items(), key=lambda kv: kv[1])
        if best_score >= 2:
            mapping[ch] = best_lig

    return mapping


def clean_pdf_text_artifacts(text: str, pua_map: Optional[Dict[str, str]] = None) -> str:
    """
    Sanitizes common encoding artifacts found in PDFs:
    - Converts Ghostscript/PDFCreator control glyphs \\x02 and \\x15 to uppercase 'N'.
    - Expands standard Unicode presentation ligatures (ﬁ, ﬂ, ﬀ, ﬃ, ﬄ) to plain letters.
    - Applies detected Private Use Area ligature replacements (e.g. \\ue053 -> 'Th').
    - Strips non-printable ASCII control characters.
    """
    if not text:
        return ""
    t = text.replace("\x02", "N").replace("\x15", "N")
    t = t.translate(UNICODE_LIGATURE_MAP)
    if pua_map:
        for bad_ch, repl in pua_map.items():
            if bad_ch in t:
                t = t.replace(bad_ch, repl)
    t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x14\x16-\x1f]", "", t)
    return t


def _join_dehyphenated_lines(lines: List[str]) -> str:
    """Joins wrapped lines while rejoining words split by trailing hyphens."""
    parts: List[str] = []
    for raw in lines:
        seg = raw.strip()
        if not seg:
            continue
        if not parts:
            parts.append(seg)
            continue
        prev = parts[-1]
        if prev.endswith("-") and not prev.endswith(("--", " -")):
            if seg[0].islower() or seg[0] in "áéíóúñ":
                parts[-1] = prev[:-1] + seg
            else:
                parts[-1] = prev + seg
        else:
            parts.append(seg)
    return " ".join(parts)


def _strip_balanced_parens(text: str, predicate) -> str:
    """
    Removes top-level balanced (...) or [...] groups whose inner text satisfies `predicate`.
    Handles nested parentheses such as `(1980, Pathfinder Press (NY))`.
    """
    out = []
    i = 0
    n = len(text)
    pairs = {"(": ")", "[": "]"}

    while i < n:
        ch = text[i]
        if ch in pairs:
            close_ch = pairs[ch]
            depth = 1
            j = i + 1
            while j < n and depth > 0:
                if text[j] == ch:
                    depth += 1
                elif text[j] == close_ch:
                    depth -= 1
                j += 1
            if depth == 0:
                inner = text[i + 1 : j - 1]
                if predicate(inner):
                    i = j
                    continue
        out.append(ch)
        i += 1
    return "".join(out)


def _is_junk_or_pub_parenthetical(inner: str) -> bool:
    """Returns True if a parenthetical looks like a download tag, year, or publisher citation."""
    low = inner.lower().strip()
    if not low:
        return True
    if any(w in low for w in ARCHIVE_JUNK_WORDS):
        return True
    # Starts with a 4-digit year e.g. "1980, Pathfinder Press (NY)" or "1867"
    if re.match(r"^(1[5-9]\d{2}|20\d{2})\b", low):
        return True
    if re.match(r"^part\s*\d+$", low):
        return True
    if any(w in low for w in PUBLISHER_HINT_WORDS):
        return True
    return False


def _looks_like_person_name(candidate: str) -> bool:
    """Heuristic check for whether a short string looks like an author's name."""
    c = candidate.strip()
    if not c or len(c) < 3 or len(c) > 55:
        return False
    if any(ch.isdigit() for ch in c):
        return False
    words = [w for w in re.split(r"\s+", c) if w]
    if not (1 <= len(words) <= 5):
        return False
    first_clean = re.sub(r"[^a-zA-ZáéíóúñÁÉÍÓÚÑ]", "", words[0]).lower()
    if first_clean in NON_AUTHOR_FIRST_WORDS:
        return False
    # Most words (ignoring particles like "de", "van", "von") should start uppercase
    particles = {"de", "del", "la", "las", "los", "da", "do", "dos", "van", "von", "der", "y", "and", "&"}
    sig_words = [w for w in words if w.lower() not in particles]
    if not sig_words:
        return False
    cap_count = sum(1 for w in sig_words if w[0].isupper())
    return cap_count == len(sig_words)


def _strip_archive_suffixes(text: str) -> str:
    """Removes trailing archive/split suffixes like ' - libgen.li-part-2' or '-part-2'."""
    t = text.strip()
    # Remove trailing archive domains + optional part suffix
    t = re.sub(
        r"\s*[-_]\s*(?:libgen(?:\.\w+)?|z-?lib(?:rary)?(?:\.\w+)?|1lib(?:\.\w+)?|b-ok(?:\.\w+)?|annas-archive(?:\.\w+)?)(?:[-_\s]*part[-_\s]*\d+)?\s*$",
        "",
        t,
        flags=re.IGNORECASE,
    )
    # Remove standalone trailing split suffixes like "-part-2", "_part_3"
    t = re.sub(r"\s*[-_]\s*part\s*[-_]?\s*\d+\s*$", "", t, flags=re.IGNORECASE)
    return t.strip()


def _parse_filename_metadata(filename: str) -> Tuple[str, str]:
    """
    Parses a best-effort (title, author) pair from a PDF filename while stripping
    libgen/z-library tags, publication year/publisher blocks, and split-part suffixes.
    """
    stem = Path(filename).stem if filename else ""
    if not stem:
        return "", ""

    cleaned = _strip_archive_suffixes(stem)
    cleaned = _strip_balanced_parens(cleaned, _is_junk_or_pub_parenthetical)
    cleaned = _strip_archive_suffixes(cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_")

    fn_title = cleaned
    fn_author = ""

    # Pattern 1: "Title (Author)"
    m_paren = re.match(r"^([^(]+?)\s*\(([^()]+)\)\s*$", cleaned)
    if m_paren:
        cand_title = m_paren.group(1).strip()
        cand_author = m_paren.group(2).strip()
        if len(cand_author) > 2 and not _is_junk_or_pub_parenthetical(cand_author):
            fn_title = cand_title
            fn_author = cand_author

    # Pattern 2: "Author - Title"
    if not fn_author and " - " in cleaned:
        left, right = cleaned.split(" - ", 1)
        left = left.strip()
        right = right.strip()
        if right and _looks_like_person_name(left):
            fn_author = left
            fn_title = right

    # Restore filesystem-escaped colons ("History_ Marxist" -> "History: Marxist")
    fn_title = re.sub(r"(?<=[A-Za-z0-9])_\s+", ": ", fn_title)
    fn_title = re.sub(r"\s+", " ", fn_title).strip(" -_")
    fn_author = re.sub(r"\s+", " ", fn_author).strip(" -_")
    return fn_title, fn_author


def detect_pdf_language(lines: List[Dict[str, Any]]) -> str:
    """
    Infers the primary language ('en' or 'es') from extracted document lines.
    """
    sample_text = " ".join(l.get("text", "") for l in lines[:120]).lower()
    sample = f" {sample_text} "
    es_hits = sum(sample.count(w) for w in (" de ", " la ", " el ", " los ", " las ", " que ", " por ", " para "))
    en_hits = sum(sample.count(w) for w in (" the ", " and ", " of ", " to ", " in ", " that ", " for ", " with "))
    if es_hits > en_hits and es_hits >= 6:
        return "es"
    return "en"


def _is_junk_metadata_title(raw_title: str) -> bool:
    """
    Returns True if a PDF's embedded metadata title is generic or looks like a raw
    source/DTP filename (e.g. '01-PREVIO_Bol.qxd', 'Microsoft Word - draft.doc', 'book.indd').
    """
    t = (raw_title or "").strip()
    if not t or len(t) < 3:
        return True
    low = t.lower()
    if low in GENERIC_TITLES:
        return True
    if SOURCE_FILE_EXT_RE.search(t):
        return True
    if low.startswith(("microsoft word", "coreldraw", "pagemaker", "quarkxpress", "untitled")):
        return True
    return False


def clean_title_and_author(raw_title: str, raw_author: str, filename: str = "") -> Tuple[str, str]:
    """
    Cleans extracted PDF title and author metadata, stripping common archive/download tags
    such as (z-library.sk, 1lib.sk, z-lib.sk), (libgen), [b-ok], publication parentheticals,
    and split suffixes, inferring clean fallback values from the filename when needed.
    """
    t = clean_pdf_text_artifacts(raw_title or "").strip()
    a = clean_pdf_text_artifacts(raw_author or "").strip()

    if _is_junk_metadata_title(t):
        t = ""

    t = _strip_balanced_parens(t, _is_junk_or_pub_parenthetical)
    t = _strip_archive_suffixes(t)
    t = re.sub(r"\.pdf$", "", t, flags=re.IGNORECASE).strip()

    a = _strip_balanced_parens(a, _is_junk_or_pub_parenthetical)
    a = _strip_archive_suffixes(a).strip()

    fn_title, fn_author = _parse_filename_metadata(filename)

    # Parse "Title (Author)" if present in raw metadata title
    if t and "(" in t and ")" in t:
        m = re.match(r"^([^(]+?)\s*\(([^()]+)\)\s*$", t)
        if m:
            cand_t = m.group(1).strip()
            cand_a = m.group(2).strip()
            if len(cand_a) > 2 and not _is_junk_or_pub_parenthetical(cand_a):
                t = cand_t
                if not a or a.lower() in GENERIC_AUTHORS:
                    a = cand_a

    if not t or len(t) < 3 or t.lower() in GENERIC_TITLES:
        t = fn_title

    if (not a or a.lower() in GENERIC_AUTHORS) and fn_author:
        a = fn_author

    t = re.sub(r"\s+", " ", t).strip(" -_")
    a = re.sub(r"\s+", " ", a).strip(" -_")

    if not a or a.lower() in GENERIC_AUTHORS:
        a = "Unknown Author"

    return t or "Digital Book", a


def extract_pdf_cover_image(page: pymupdf.Page) -> Optional[bytes]:
    """
    Detects whether an opening PDF page is a true visual book cover (artwork/photo cover
    rather than a scanned prose page or plain-text credits page) and renders it to JPEG bytes.
    Returns None if the page is primarily text.
    """
    text = clean_pdf_text_artifacts(page.get_text("text")).strip()
    # Real book covers contain short title/author text, never full paragraphs of body prose
    if len(text) > 280:
        return None
    if is_title_credits_page(page):
        return None

    page_area = max(page.rect.width * page.rect.height, 1.0)
    td = page.get_text("dict")
    max_img_ratio = 0.0
    for b in td.get("blocks", []):
        if b.get("type") == 1:
            x0, y0, x1, y1 = b.get("bbox", (0, 0, 0, 0))
            area = max(0.0, x1 - x0) * max(0.0, y1 - y0)
            max_img_ratio = max(max_img_ratio, area / page_area)

    if max_img_ratio < 0.35:
        return None

    # Quick low-res pixel check to distinguish real cover artwork from a white scanned text page
    probe_pix = page.get_pixmap(matrix=pymupdf.Matrix(0.4, 0.4), alpha=False)
    samples = probe_pix.samples
    total_px = probe_pix.width * probe_pix.height
    if total_px <= 0:
        return None

    # Count non-white pixels (any channel < 235)
    non_white = 0
    for i in range(0, len(samples), 3):
        if samples[i] < 235 or samples[i + 1] < 235 or samples[i + 2] < 235:
            non_white += 1

    if (non_white / total_px) < 0.18:
        return None

    # Render full-resolution cover image (~1200x1800 target)
    zoom = max(1200.0 / max(page.rect.width, 1.0), 1800.0 / max(page.rect.height, 1.0), 2.0)
    zoom = min(zoom, 4.0)
    hi_pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    return hi_pix.tobytes("jpeg")


def is_title_credits_page(page: pymupdf.Page, pua_map: Optional[Dict[str, str]] = None) -> bool:
    """
    Detects whether an opening PDF page is a title/half-title or publisher credits page.
    Matches pages with relatively short text containing editorial metadata keywords.
    """
    text = clean_pdf_text_artifacts(page.get_text("text"), pua_map).strip()
    if not text or len(text) > 850:
        return False

    keywords = (
        "edition:",
        "second edition",
        "first edition",
        "language:",
        "digitized",
        "distributed",
        "publisher",
        "press",
        "isbn",
        "translation:",
        "translated by",
        "copyright",
        "all rights reserved",
        "published by",
        "printed in",
        "proof-reading",
        "ebook produced",
        "wellred books",
        "smashwords",
        "edición:",
        "edicion:",
        "lengua:",
        "digitalización:",
        "digitalizacion:",
        "distribución:",
        "distribucion:",
        "editorial",
        "traducción:",
        "traduccion:",
        "todos los derechos",
        "publicado por",
        "impreso en",
    )
    text_low = text.lower()
    matches = sum(1 for kw in keywords if kw in text_low)
    return matches >= 2 or (len(text) < 350 and matches >= 1)


def extract_p1_info(page: pymupdf.Page, pua_map: Optional[Dict[str, str]] = None) -> Tuple[str, str, str]:
    """
    Extracts title, author, and formatted edition credits HTML from an opening credits page.
    Returns (detected_title, detected_author, credits_html).
    """
    text = clean_pdf_text_artifacts(page.get_text("text"), pua_map).strip()
    lines = [clean_pdf_text_artifacts(l, pua_map).strip() for l in text.splitlines() if l.strip()]
    # Drop standalone page number at top/bottom of credits page
    lines = [l for l in lines if not re.match(r"^\d{1,3}$", l)]

    title_candidate = ""
    author_candidate = ""
    credits_lines = []

    credit_kws = (
        "edition:",
        "second edition",
        "first edition",
        "language:",
        "digitized",
        "distributed",
        "publisher",
        "isbn",
        "translation:",
        "translated by",
        "copyright",
        "published by",
        "proof-reading",
        "layout and",
        "ebook produced",
        "all images",
        "books,",
        "edición:",
        "edicion:",
        "lengua:",
        "digitalización:",
        "digitalizacion:",
        "distribución:",
        "distribucion:",
        "editorial",
        "traducción:",
        "traduccion:",
    )

    for l in lines:
        l_low = l.lower()
        if any(kw in l_low for kw in credit_kws):
            credits_lines.append(l)
        elif not title_candidate and len(l) > 3 and not any(kw in l_low for kw in ("http:", "https:", "www.")):
            title_candidate = l
        elif title_candidate and not author_candidate and len(l) > 2 and not any(kw in l_low for kw in ("http:", "https:", "www.")):
            author_candidate = l
        else:
            credits_lines.append(l)

    credits_html = "".join(f"<p>{html_escape(cl, quote=False)}</p>" for cl in credits_lines) if credits_lines else ""
    return title_candidate, author_candidate, credits_html


_ORG_CITY_HINTS = (
    "fundación",
    "fundacion",
    "editorial",
    "ediciones",
    "press",
    "publisher",
    "publishing",
    "books",
    "university",
    "universidad",
    "instituto",
    "institute",
    "sociedad",
    "madrid",
    "barcelona",
    "london",
    "new york",
    "buenos aires",
    "méxico",
    "mexico",
    "paris",
    "moscú",
    "moscow",
    "bogotá",
    "lima",
    "santiago",
    "la habana",
)


def is_typographic_title_page(
    page: pymupdf.Page,
    dominant_size: float = 11.0,
    pua_map: Optional[Dict[str, str]] = None,
) -> bool:
    """
    Detects a dedicated text-only typographic title page (portadilla / half-title page)
    such as a page containing only large centered Title, Subtitle, Author, and Publisher
    without body prose or copyright boilerplate.
    """
    if is_printed_toc_page(page, pua_map):
        return False

    raw_text = clean_pdf_text_artifacts(page.get_text("text"), pua_map).strip()
    if not raw_text or len(raw_text) < 6 or len(raw_text) > 550:
        return False

    page_w = page.rect.width
    lines_info: List[Dict[str, Any]] = []
    td = page.get_text("dict")
    for b in td.get("blocks", []):
        if b.get("type") != 0:
            continue
        for l in b.get("lines", []):
            spans = l.get("spans", [])
            if not spans:
                continue
            txt = clean_pdf_text_artifacts("".join(s["text"] for s in spans), pua_map).strip()
            if not txt or re.match(r"^\d{1,3}$", txt):
                continue
            sz = _line_dominant_size(l, dominant_size)
            bbox = l.get("bbox", (0, 0, 0, 0))
            is_centered = abs(((bbox[0] + bbox[2]) / 2.0) - (page_w / 2.0)) < page_w * 0.14
            lines_info.append({"text": txt, "size": sz, "is_centered": is_centered, "bbox": bbox})

    if not lines_info or len(lines_info) > 14:
        return False

    # Reject pages containing full prose sentences or chapter/part headings
    if any(len(li["text"]) > 95 for li in lines_info):
        return False
    if any(len(li["text"]) > 40 and li["text"].endswith(".") for li in lines_info):
        return False
    if any(HEADING_REGEX.search(li["text"]) or PART_REGEX.match(li["text"]) for li in lines_info):
        return False

    # Ignore single-character drop caps when checking for display title typography
    non_drop_sizes = [
        li["size"]
        for li in lines_info
        if len([ch for ch in li["text"] if ch.isalpha()]) > 1
    ]
    if not non_drop_sizes:
        return False
    max_sz = max(non_drop_sizes)
    if max_sz < max(dominant_size * 1.45, dominant_size + 4.0):
        return False

    centered_ratio = sum(1 for li in lines_info if li["is_centered"]) / len(lines_info)
    return centered_ratio >= 0.5 or len(lines_info) <= 6


def extract_typographic_title_page(
    page: pymupdf.Page,
    dominant_size: float = 11.0,
    pua_map: Optional[Dict[str, str]] = None,
) -> Tuple[str, str, str]:
    """
    Extracts (title, author, edition_info_html) from a dedicated typographic title page.
    Combines the primary large title with an immediate display subtitle (e.g.
    'BOLCHEVISMO' + 'EL CAMINO A LA REVOLUCIÓN' -> 'BOLCHEVISMO: EL CAMINO A LA REVOLUCIÓN'),
    identifies the standalone author line, and preserves descriptive subtitles & imprint
    details for the credits page.
    """
    lines_info: List[Dict[str, Any]] = []
    td = page.get_text("dict")
    for b in td.get("blocks", []):
        if b.get("type") != 0:
            continue
        for l in b.get("lines", []):
            spans = l.get("spans", [])
            if not spans:
                continue
            txt = clean_pdf_text_artifacts("".join(s["text"] for s in spans), pua_map).strip()
            if not txt or re.match(r"^\d{1,3}$", txt):
                continue
            sz = _line_dominant_size(l, dominant_size)
            is_bold = _line_is_bold(l)
            is_italic = any(bool(s.get("flags", 0) & 2) or "italic" in (s.get("font") or "").lower() for s in spans)
            lines_info.append(
                {
                    "text": txt,
                    "size": sz,
                    "is_bold": is_bold,
                    "is_italic": is_italic,
                    "bbox": l.get("bbox", (0, 0, 0, 0)),
                }
            )

    if not lines_info:
        return "", "", ""

    lines_info.sort(key=lambda c: (c["bbox"][1], c["bbox"][0]))
    max_sz = max(c["size"] for c in lines_info)

    # Identify primary title line(s) at or near max_sz
    used_idxs: set = set()
    main_title_parts: List[str] = []
    first_main_idx: Optional[int] = None
    last_main_idx: Optional[int] = None

    for i, c in enumerate(lines_info):
        if c["size"] >= max_sz - 1.5:
            if first_main_idx is None:
                first_main_idx = i
            last_main_idx = i
            main_title_parts.append(c["text"])
            used_idxs.add(i)
        elif first_main_idx is not None:
            break

    # Include an immediately following bold/display subtitle (e.g. 'EL CAMINO A LA REVOLUCIÓN')
    subtitle_parts: List[str] = []
    if last_main_idx is not None:
        prev_y1 = lines_info[last_main_idx]["bbox"][3]
        for j in range(last_main_idx + 1, len(lines_info)):
            c = lines_info[j]
            gap = c["bbox"][1] - prev_y1
            if (
                c["is_bold"]
                and not c["is_italic"]
                and c["size"] >= dominant_size * 1.35
                and gap <= max_sz * 1.2
                and not any(h in c["text"].lower() for h in _ORG_CITY_HINTS)
            ):
                subtitle_parts.append(c["text"])
                used_idxs.add(j)
                prev_y1 = c["bbox"][3]
            else:
                break

    main_title = _join_dehyphenated_lines(main_title_parts)
    if subtitle_parts:
        sub_joined = _join_dehyphenated_lines(subtitle_parts)
        if main_title.endswith((":", ".", "—", "-")):
            full_title = f"{main_title} {sub_joined}"
        else:
            full_title = f"{main_title}: {sub_joined}"
    else:
        full_title = main_title

    # Detect author line among remaining lines (prefer non-italic standalone person name)
    author_cand = ""
    for i, c in enumerate(lines_info):
        if i in used_idxs or c["is_italic"]:
            continue
        low = c["text"].lower()
        if any(h in low for h in _ORG_CITY_HINTS):
            continue
        # Handle "By Author" or standalone "Alan Woods"
        m_by = re.match(r"^(?:by|por)\s+(.+)$", c["text"], re.IGNORECASE)
        cand_name = m_by.group(1).strip() if m_by else c["text"]
        if _looks_like_person_name(cand_name):
            author_cand = cand_name
            used_idxs.add(i)
            break

    # Remaining lines (descriptive subtitle + publisher/imprint) become edition_info HTML
    extra_lines = [lines_info[i]["text"] for i in range(len(lines_info)) if i not in used_idxs]
    edition_html = "".join(f"<p>{html_escape(el, quote=False)}</p>" for el in extra_lines)
    return full_title.strip(), author_cand.strip(), edition_html


def extract_opening_visual_title(
    page: pymupdf.Page,
    dominant_size: float,
    top_margin: Optional[float] = None,
    bottom_margin: Optional[float] = None,
) -> Tuple[str, str, List[Tuple[float, float, float, float]]]:
    """
    Inspects the upper portion of the first narrative PDF page to extract the document's
    visual title (and optional 'By ...' byline) directly from the page content.
    Returns (visual_title, visual_author, consumed_bboxes).
    """
    page_w = page.rect.width
    page_h = page.rect.height
    t_margin = top_margin if top_margin is not None else page_h * 0.066
    b_margin = bottom_margin if bottom_margin is not None else page_h * 0.945

    candidates = []
    td = page.get_text("dict")
    for b in td.get("blocks", []):
        if b.get("type") != 0:
            continue
        bbox = b.get("bbox", (0, 0, 0, 0))
        if bbox[3] <= t_margin or bbox[1] >= b_margin:
            continue
        if bbox[1] > page_h * 0.55:
            continue
        for l in b.get("lines", []):
            spans = l.get("spans", [])
            if not spans:
                continue
            txt = clean_pdf_text_artifacts("".join(s["text"] for s in spans)).strip()
            if not txt:
                continue
            lbbox = l.get("bbox", bbox)
            sz = _line_dominant_size(l, dominant_size)
            font = spans[0].get("font", "")
            is_bold = "bold" in font.lower() or bool(spans[0].get("flags", 0) & 16)
            candidates.append(
                {
                    "text": txt,
                    "size": sz,
                    "font": font,
                    "is_bold": is_bold,
                    "bbox": lbbox,
                }
            )

    if not candidates:
        return "", "", []

    candidates.sort(key=lambda c: (c["bbox"][1], c["bbox"][0]))

    def _is_isolated_number(s: str) -> bool:
        return bool(re.match(r"^(?:\d{1,3}|[IVXLCDM]{1,6})\.?$", s.strip()))

    def _is_single_char_drop_cap(s: str) -> bool:
        st = s.strip()
        alpha = [ch for ch in st if ch.isalpha()]
        return len(alpha) <= 1 and len(st) <= 2

    # 1. Prefer lines with a distinctly larger font size than body text (excluding single-letter drop caps)
    min_title_size = max(dominant_size + 2.2, dominant_size * 1.20)
    large_idxs = [
        idx
        for idx, c in enumerate(candidates)
        if c["size"] >= min_title_size
        and not _is_isolated_number(c["text"])
        and not _is_single_char_drop_cap(c["text"])
        and len(c["text"]) <= 120
    ]

    title_lines: List[Dict[str, Any]] = []
    if large_idxs:
        # Take the first prominent title block (and merge consecutive large lines of similar size)
        first_idx = large_idxs[0]
        base_sz = candidates[first_idx]["size"]
        title_lines.append(candidates[first_idx])
        last_y1 = candidates[first_idx]["bbox"][3]

        for idx in range(first_idx + 1, len(candidates)):
            c = candidates[idx]
            gap = c["bbox"][1] - last_y1
            if (
                abs(c["size"] - base_sz) <= 1.8
                and gap <= base_sz * 1.8
                and not _is_isolated_number(c["text"])
                and not _is_single_char_drop_cap(c["text"])
                and len(c["text"]) <= 120
            ):
                title_lines.append(c)
                last_y1 = c["bbox"][3]
            else:
                break
    else:
        # 2. Fallback: centered ALL-CAPS title at the very top of the opening page
        for c in candidates:
            if _is_isolated_number(c["text"]) or _is_single_char_drop_cap(c["text"]):
                continue
            x0, _y0, x1, _y1 = c["bbox"]
            is_centered = abs(((x0 + x1) / 2.0) - (page_w / 2.0)) < page_w * 0.12 and (x1 - x0) < page_w * 0.85
            alpha = [ch for ch in c["text"] if ch.isalpha()]
            min_alpha = 2 if title_lines else 4
            if is_centered and len(alpha) >= min_alpha and c["text"] == c["text"].upper() and not c["text"].endswith("."):
                if not title_lines or (c["bbox"][1] - title_lines[-1]["bbox"][3]) <= dominant_size * 1.8:
                    title_lines.append(c)
                else:
                    break
            elif title_lines:
                break
            else:
                # First non-number line is regular body prose -> no visual title
                break

    if not title_lines:
        return "", "", []

    visual_title = _join_dehyphenated_lines([c["text"] for c in title_lines])
    # Strip trailing footnote markers like "*" from title metadata
    visual_title = re.sub(r"[\*†‡§]+$", "", visual_title).strip()
    consumed_bboxes = [c["bbox"] for c in title_lines]

    # Check if the immediately following line is an explicit byline ("By Author Name")
    visual_author = ""
    last_title_idx = candidates.index(title_lines[-1])
    if last_title_idx + 1 < len(candidates):
        nxt = candidates[last_title_idx + 1]
        if (nxt["bbox"][1] - title_lines[-1]["bbox"][3]) <= dominant_size * 3.0:
            m_by = re.match(r"^(?:by|por)\s+([A-ZÁÉÍÓÚÑ][^\d\n]{2,55})$", nxt["text"], re.IGNORECASE)
            if m_by and _looks_like_person_name(m_by.group(1)):
                visual_author = m_by.group(1).strip()
                consumed_bboxes.append(nxt["bbox"])

    return visual_title, visual_author, consumed_bboxes


def is_printed_toc_page(page: pymupdf.Page, pua_map: Optional[Dict[str, str]] = None) -> bool:
    """
    Detects whether a PDF page is a printed table of contents — either classic print style
    with dot leaders ('Chapter 1 ....... 15') or Calibre/digital style ('Table of Contents'
    followed by short chapter-title entries without dot leaders).
    """
    text = clean_pdf_text_artifacts(page.get_text("text"), pua_map)
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not lines:
        return False

    # Ignore standalone page numbers when inspecting TOC headers
    non_num_lines = [l for l in lines if not re.match(r"^\d{1,3}$", l)]
    if not non_num_lines:
        return False

    head_sample = "\n".join(non_num_lines[:3])
    has_toc_header = bool(
        re.search(r"^\s*(CONTENTS|TABLE\s+OF\s+CONTENTS|ÍNDICE|INDICE|TABLA\s+DE\s+CONTENIDO)\b", head_sample, re.I | re.M)
    )

    dotted_lines = sum(
        1
        for l in non_num_lines
        if re.search(r"(\.{3,}|\…|\.\s*\.\s*\.)\s*\d+\s*$", l) or re.search(r"(\.{3,}|\…|\.\s+\.\s+\.)", l)
    )

    if has_toc_header:
        # Classic dotted TOC or digital list-of-titles TOC (short lines without sentence punctuation)
        short_title_lines = sum(1 for l in non_num_lines[1:] if len(l) <= 75 and not l.endswith("."))
        if dotted_lines >= 3 or len(non_num_lines) < 25 or short_title_lines >= 6:
            return True

    if dotted_lines >= 5:
        return True

    return False


def _detect_running_header_footer_margins(
    doc: pymupdf.Document,
    sample_pnos: List[int],
    dominant_size: float,
) -> Tuple[float, float]:
    """
    Adaptively detects the vertical band occupied by running headers (top) and running
    footers/page numbers (bottom) across sampled narrative pages.
    Returns (top_margin_ratio, bottom_margin_ratio), defaulting to (0.066, 0.945).
    Prevents running headers placed around 8–12% from top (common in print-layout PDFs)
    from leaking into body paragraphs while never clipping real body lines or footnotes.
    """
    default_top = 0.066
    default_bottom = 0.945
    if len(sample_pnos) < 4:
        return default_top, default_bottom

    top_header_y1_ratios: List[float] = []
    bottom_footer_y0_ratios: List[float] = []
    pages_checked = 0

    for pno in sample_pnos:
        page = doc[pno]
        page_h = page.rect.height
        if page_h <= 0:
            continue

        lines_y: List[Tuple[float, float, float, str]] = []
        td = page.get_text("dict")
        for b in td.get("blocks", []):
            if b.get("type") != 0:
                continue
            for l in b.get("lines", []):
                spans = l.get("spans", [])
                if not spans:
                    continue
                txt = "".join(s.get("text", "") for s in spans).strip()
                if not txt:
                    continue
                bb = l.get("bbox", (0, 0, 0, 0))
                sz = _line_dominant_size(l, dominant_size)
                lines_y.append((bb[1], bb[3], sz, txt))

        if len(lines_y) < 4:
            continue
        pages_checked += 1
        lines_y.sort(key=lambda item: item[0])

        # Inspect topmost band (within top 14% of page)
        top_y0 = lines_y[0][0]
        top_band = [item for item in lines_y if item[0] <= top_y0 + 6.0]
        body_after = [item for item in lines_y if item[0] > top_y0 + 6.0]
        if top_band and body_after:
            band_y1 = max(item[1] for item in top_band)
            next_y0 = body_after[0][0]
            band_max_sz = max(item[2] for item in top_band)
            is_small_or_num = (
                band_max_sz < dominant_size - 0.5
                or all(re.match(r"^\d{1,4}$", item[3]) or (len(item[3]) <= 70 and item[3] == item[3].upper()) for item in top_band)
            )
            if band_y1 <= page_h * 0.145 and is_small_or_num and (next_y0 - band_y1) >= dominant_size * 0.85:
                top_header_y1_ratios.append(band_y1 / page_h)

        # Inspect bottommost band (within bottom 12% of page)
        bot_y1 = max(item[1] for item in lines_y)
        bot_band = [item for item in lines_y if item[1] >= bot_y1 - 6.0]
        body_before = [item for item in lines_y if item[1] < bot_y1 - 6.0]
        if bot_band and body_before:
            band_y0 = min(item[0] for item in bot_band)
            prev_y1 = max(item[1] for item in body_before)
            is_page_num_or_footer = all(
                re.match(r"^(?:p\.?\s*)?\d{1,4}$", item[3], re.I)
                or (item[2] < dominant_size - 0.5 and len(item[3]) <= 60)
                for item in bot_band
            )
            # Never treat a real bottom footnote ("4. Ibíd...") as a running footer
            has_footnote_text = any(_match_footnote_start(item[3]) is not None for item in bot_band)
            if (
                band_y0 >= page_h * 0.88
                and is_page_num_or_footer
                and not has_footnote_text
                and (band_y0 - prev_y1) >= dominant_size * 0.85
            ):
                bottom_footer_y0_ratios.append(band_y0 / page_h)

    if pages_checked < 4:
        return default_top, default_bottom

    top_ratio = default_top
    if len(top_header_y1_ratios) >= max(3, int(pages_checked * 0.35)):
        top_header_y1_ratios.sort()
        med_top = top_header_y1_ratios[len(top_header_y1_ratios) // 2]
        top_ratio = max(default_top, min(0.15, med_top + 0.006))

    bottom_ratio = default_bottom
    if len(bottom_footer_y0_ratios) >= max(3, int(pages_checked * 0.35)):
        bottom_footer_y0_ratios.sort()
        med_bot = bottom_footer_y0_ratios[len(bottom_footer_y0_ratios) // 2]
        bottom_ratio = min(default_bottom, max(0.87, med_bot - 0.006))

    return top_ratio, bottom_ratio


def _find_and_parse_printed_toc(
    doc: pymupdf.Document,
    start_pno: int,
    top_ratio: float,
    bottom_ratio: float,
    pua_map: Optional[Dict[str, str]] = None,
) -> Tuple[set, List[Tuple[int, str, int]]]:
    """
    Scans front-matter pages for a printed Table of Contents ('Índice' / 'Contents'),
    even when preceded by short front-matter sections like 'Agradecimientos'.
    Returns (set_of_printed_toc_page_indices, parsed_synthetic_toc_entries) where each
    entry is `(level, title, estimated_pdf_page_1based)`.
    """
    total = len(doc)
    scan_end = min(start_pno + 20, total)
    toc_pnos: List[int] = []
    in_toc = False

    for pno in range(start_pno, scan_end):
        page = doc[pno]
        if is_printed_toc_page(page, pua_map):
            toc_pnos.append(pno)
            in_toc = True
        elif in_toc:
            # Allow a continuation TOC page with >= 2 dotted entries or blank page inside TOC
            raw_t = clean_pdf_text_artifacts(page.get_text("text"), pua_map).strip()
            dotted = sum(
                1
                for l in raw_t.splitlines()
                if re.search(r"(\.{3,}|\…|\.\s*\.\s*\.)", l)
            )
            if dotted >= 2:
                toc_pnos.append(pno)
            else:
                break

    if not toc_pnos:
        return set(), []

    # Parse entries from the printed TOC pages (skipping running headers/footers)
    raw_items: List[Tuple[str, str, Optional[int]]] = []  # (kind, title, printed_page)
    same_line_re = re.compile(r"^(.*?)\s*(?:\.{2,}|\.(?:\s+\.){2,}|…+)\s*(\d{1,4})\s*$")
    dots_only_re = re.compile(r"^(.*?)\s*(?:\.{2,}|\.(?:\s+\.){2,}|…+)\s*$")

    for pno in toc_pnos:
        page = doc[pno]
        page_h = page.rect.height
        t_m = page_h * top_ratio
        b_m = page_h * bottom_ratio
        td = page.get_text("dict")

        page_lines_ordered: List[Tuple[float, float, str]] = []
        for b in td.get("blocks", []):
            if b.get("type") != 0:
                continue
            bbox = b.get("bbox", (0, 0, 0, 0))
            if bbox[3] <= t_m or bbox[1] >= b_m:
                continue
            for l in b.get("lines", []):
                txt = clean_pdf_text_artifacts(
                    "".join(s.get("text", "") for s in l.get("spans", [])), pua_map
                ).strip()
                if txt:
                    lb = l.get("bbox", bbox)
                    page_lines_ordered.append((lb[1], lb[0], txt))

        page_lines_ordered.sort(key=lambda item: (round(item[0] / 3.0), item[1]))
        texts = [item[2] for item in page_lines_ordered]

        i = 0
        while i < len(texts):
            line_t = texts[i]
            # Skip TOC header label itself
            if re.match(r"^(?:contents|table\s+of\s+contents|[íi]ndice|tabla\s+de\s+contenido)$", line_t, re.I):
                i += 1
                continue

            if PART_REGEX.match(line_t) and not same_line_re.match(line_t) and not dots_only_re.match(line_t):
                raw_items.append(("part", line_t.strip(), None))
                i += 1
                continue

            m_same = same_line_re.match(line_t)
            if m_same:
                t_clean = m_same.group(1).strip(" .·…")
                pg_num = int(m_same.group(2))
                if t_clean and 1 <= pg_num <= total + 40:
                    raw_items.append(("entry", t_clean, pg_num))
                i += 1
                continue

            m_dots = dots_only_re.match(line_t)
            if m_dots and i + 1 < len(texts) and re.match(r"^\d{1,4}$", texts[i + 1]):
                t_clean = m_dots.group(1).strip(" .·…")
                pg_num = int(texts[i + 1])
                if t_clean and 1 <= pg_num <= total + 40:
                    raw_items.append(("entry", t_clean, pg_num))
                i += 2
                continue

            # Handle 2-line wrapped TOC entry (line 1 has title start, line 2 has rest + dots + page)
            if i + 1 < len(texts):
                m_next_same = same_line_re.match(texts[i + 1])
                m_next_dots = dots_only_re.match(texts[i + 1])
                if m_next_same and not re.match(r"^\d{1,4}$", line_t) and not PART_REGEX.match(line_t):
                    combined = _join_dehyphenated_lines([line_t, m_next_same.group(1).strip(" .·…")])
                    pg_num = int(m_next_same.group(2))
                    if combined and 1 <= pg_num <= total + 40:
                        raw_items.append(("entry", combined, pg_num))
                    i += 2
                    continue
                if (
                    m_next_dots
                    and i + 2 < len(texts)
                    and re.match(r"^\d{1,4}$", texts[i + 2])
                    and not re.match(r"^\d{1,4}$", line_t)
                    and not PART_REGEX.match(line_t)
                ):
                    combined = _join_dehyphenated_lines([line_t, m_next_dots.group(1).strip(" .·…")])
                    pg_num = int(texts[i + 2])
                    if combined and 1 <= pg_num <= total + 40:
                        raw_items.append(("entry", combined, pg_num))
                    i += 3
                    continue

            i += 1

    # Assign levels & fill Part page numbers from their first child entry
    structured_raw: List[Tuple[int, str, int]] = []
    in_part = False
    for idx_r, (kind, title_r, pr_pg) in enumerate(raw_items):
        if kind == "part":
            in_part = True
            # Borrow printed page number from the next entry
            next_pg = None
            for nxt_k, _nxt_t, nxt_p in raw_items[idx_r + 1 :]:
                if nxt_p is not None:
                    next_pg = nxt_p
                    break
            if next_pg is not None:
                structured_raw.append((1, title_r, next_pg))
        else:
            if pr_pg is None:
                continue
            if BACK_MATTER_TOC_RE.match(title_r):
                in_part = False
                lvl = 1
            elif PART_REGEX.match(title_r):
                in_part = True
                lvl = 1
            else:
                lvl = 2 if in_part else 1
            structured_raw.append((lvl, title_r, pr_pg))

    if len(structured_raw) < 3:
        return set(toc_pnos), []

    # Calibrate printed-page -> PDF-page offset by locating the first few entries in the PDF
    after_toc_pno = max(toc_pnos) + 1
    offsets: List[int] = []
    checked = 0
    for lvl, t_r, pr_pg in structured_raw:
        if checked >= 6:
            break
        norm_t = _normalize_heading_match(t_r)
        if len(norm_t) < 6:
            continue
        checked += 1
        # Search within [-12, +12] pages of pr_pg (bounded after TOC)
        low_p = max(after_toc_pno, pr_pg - 12 - 1)
        high_p = min(total, pr_pg + 12)
        for cand_pno in range(low_p, high_p):
            p_txt = _normalize_heading_match(clean_pdf_text_artifacts(doc[cand_pno].get_text("text"), pua_map))
            if norm_t in p_txt:
                offsets.append((cand_pno + 1) - pr_pg)
                break

    base_offset = Counter(offsets).most_common(1)[0][0] if offsets else 0

    calibrated: List[Tuple[int, str, int]] = []
    for lvl, t_r, pr_pg in structured_raw:
        est_pdf_pg = max(after_toc_pno + 1, min(total, pr_pg + base_offset))
        calibrated.append((lvl, t_r, est_pdf_pg))

    return set(toc_pnos), calibrated


def _resolve_page_margins(
    page: pymupdf.Page,
    top_margin: Optional[float] = None,
    bottom_margin: Optional[float] = None,
) -> Tuple[float, float]:
    """Computes proportional top/bottom margins for any page size (paperback, A4, Letter)."""
    page_h = page.rect.height
    t_margin = top_margin if top_margin is not None else page_h * 0.066
    b_margin = bottom_margin if bottom_margin is not None else page_h * 0.945
    return t_margin, b_margin


def detect_page_columns(
    page: pymupdf.Page,
    top_margin: Optional[float] = None,
    bottom_margin: Optional[float] = None,
) -> Tuple[int, float]:
    """
    Automatically detects 1-column vs 2-column layout by analyzing horizontal block distribution.
    Returns (num_columns, gutter_mid_x).
    """
    page_w = page.rect.width
    mid_x = page_w / 2.0
    t_margin, b_margin = _resolve_page_margins(page, top_margin, bottom_margin)

    blocks = page.get_text("blocks")
    useful_blocks = [
        b for b in blocks if b[4].strip() and b[3] > t_margin and b[1] < b_margin
    ]

    if not useful_blocks:
        return 1, mid_x

    left_count = 0
    right_count = 0
    gutter_left = mid_x - 30
    gutter_right = mid_x + 30

    for b in useful_blocks:
        x0, _y0, x1, _y1 = b[:4]
        if x0 < gutter_left and x1 > gutter_right:
            continue
        elif x1 <= mid_x + 15:
            left_count += 1
        elif x0 >= mid_x - 15:
            right_count += 1

    if left_count >= 1 and right_count >= 1:
        return 2, mid_x

    return 1, mid_x


def _line_dominant_size(line: Dict[str, Any], default_size: float = 11.0) -> float:
    """Computes the character-weighted dominant font size of a PyMuPDF line."""
    sizes: Dict[float, int] = {}
    for s in line.get("spans", []):
        txt = s.get("text", "").strip()
        if not txt:
            continue
        sz = round(s.get("size", default_size), 1)
        sizes[sz] = sizes.get(sz, 0) + len(txt)
    if not sizes:
        spans = line.get("spans", [])
        return round(spans[0].get("size", default_size), 1) if spans else default_size
    return max(sizes.keys(), key=lambda k: sizes[k])


def _match_footnote_start(line_text: str) -> Optional[Tuple[str, str, bool]]:
    """
    Checks if a line starts a numeric footnote ('1 Note...', '4. Note...') or symbol footnote
    ('* Note...', '*Note...', '** Note...', '† Note...', '‡ Note...').
    Returns (marker, body_without_marker, has_trailing_punct) or None.
    """
    m_num = NUMERIC_FOOTNOTE_START_RE.match(line_text)
    if m_num:
        return m_num.group(1), m_num.group(3).strip(), bool(m_num.group(2))

    m_sym = SYMBOL_FOOTNOTE_START_RE.match(line_text)
    if m_sym:
        marker = m_sym.group(1)
        body = m_sym.group(2).strip()
        # Guard against decorative asterisms (* * *) or punctuation-only lines
        alpha_count = sum(1 for ch in body if ch.isalpha())
        if alpha_count >= 3:
            return marker, body, False

    return None


def extract_block_footnotes(
    block: Dict[str, Any],
    dominant_size: float = 11.0,
    page_height: float = 842.0,
    page_num: int = 1,
    pua_map: Optional[Dict[str, str]] = None,
) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Inspects individual lines inside a PyMuPDF text block to isolate footnotes
    (numeric markers like '1 ...' or symbol markers like '* ...', '*...', '† ...'
    in smaller type or located in the lower band of the page).
    Prevents footnotes adjacent to signatures or short footers from leaking into body text,
    and avoids misclassifying date lines ('1 January, 1908.') in body font as footnotes.
    Returns (filtered_body_block_or_None, list_of_footnote_dicts).
    """
    lines = block.get("lines", [])
    if not lines:
        return None, []

    body_lines = []
    footnotes: List[Dict[str, Any]] = []
    curr_fn_marker: Optional[str] = None
    curr_fn_lines: List[str] = []

    def _flush_fn():
        nonlocal curr_fn_marker, curr_fn_lines
        if curr_fn_marker and curr_fn_lines:
            footnotes.append(
                {
                    "marker": curr_fn_marker,
                    "text": _join_dehyphenated_lines(curr_fn_lines),
                    "page": page_num,
                }
            )
        curr_fn_marker = None
        curr_fn_lines = []

    for l in lines:
        spans = l.get("spans", [])
        if not spans:
            continue
        line_t = clean_pdf_text_artifacts("".join(s["text"] for s in spans), pua_map).strip()
        if not line_t:
            continue

        sz = _line_dominant_size(l, dominant_size)
        y = l.get("bbox", (0, 0, 0, 0))[1]

        matched = _match_footnote_start(line_t)
        is_fn_start = False
        if matched is not None:
            marker_cand, body_cand, has_punct = matched
            is_smaller = sz < dominant_size - 0.7
            if is_smaller:
                if not has_punct or y > (page_height * 0.45):
                    is_fn_start = True
            elif y > (page_height * 0.60) and not has_punct:
                # At full body size, guard against date continuations like "1 January, 1908."
                # and numbered lists ("1. First item") by requiring no trailing dot/paren.
                if not (marker_cand.isdigit() and DATE_MONTH_AFTER_NUM_RE.match(body_cand)):
                    is_fn_start = True

        if is_fn_start and matched is not None:
            _flush_fn()
            curr_fn_marker, body_first, _ = matched
            curr_fn_lines = [body_first]
        elif curr_fn_marker is not None:
            # Continue footnote block while lines retain smaller font or lower vertical band
            if sz < dominant_size - 0.4 or y > (page_height * 0.65):
                curr_fn_lines.append(line_t)
            else:
                _flush_fn()
                body_lines.append(l)
        else:
            body_lines.append(l)

    _flush_fn()

    if not body_lines:
        return None, footnotes

    new_b = dict(block)
    new_b["lines"] = body_lines
    line_boxes = [l["bbox"] for l in body_lines if "bbox" in l]
    if line_boxes:
        new_b["bbox"] = (
            min(bx[0] for bx in line_boxes),
            min(bx[1] for bx in line_boxes),
            max(bx[2] for bx in line_boxes),
            max(bx[3] for bx in line_boxes),
        )
    return new_b, footnotes


def _render_pdf_content_image(page: pymupdf.Page, bbox: Tuple[float, float, float, float], max_width: int = 1400) -> Optional[bytes]:
    """Clips and optimizes a genuine embedded illustration/photograph from a PDF page as JPEG."""
    try:
        rect = pymupdf.Rect(bbox) & page.rect
        if rect.width < 60 or rect.height < 60:
            return None
        zoom = min(2.5, max(1.8, 900.0 / max(rect.width, 1.0)))
        pix = page.get_pixmap(clip=rect, matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        if pix.width < 80 or pix.height < 80:
            return None
        pil_img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        if pil_img.width > max_width:
            ratio = max_width / float(pil_img.width)
            pil_img = pil_img.resize((max_width, int(pil_img.height * ratio)), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        pil_img.save(buf, format="JPEG", quality=86, optimize=True)
        return buf.getvalue()
    except Exception:
        return None


def extract_page_elements(
    page: pymupdf.Page,
    col_mode: str = "auto",
    dominant_font: str = "TimesNewRoman",
    dominant_size: float = 11.0,
    top_margin: Optional[float] = None,
    bottom_margin: Optional[float] = None,
    page_num: int = 1,
    pua_map: Optional[Dict[str, str]] = None,
    image_collector: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Extracts page text blocks (and real non-OCR content images when `image_collector` is given)
    in natural reading order:
    - Excludes running headers and bottom margin page numbers using proportional margins.
    - Reads 2-column pages strictly column by column (left column first, then right column).
    - Separates detected numeric and symbol footnotes out of the narrative flow,
      including footnotes split across consecutive PyMuPDF blocks in the same column.
    """
    page_w = page.rect.width
    page_h = page.rect.height
    t_margin, b_margin = _resolve_page_margins(page, top_margin, bottom_margin)

    if col_mode == "auto":
        cols, mid_x = detect_page_columns(page, t_margin, b_margin)
    elif col_mode in ("2", "double"):
        cols, mid_x = 2, page_w / 2.0
    else:
        cols, mid_x = 1, page_w / 2.0

    text_dict = page.get_text("dict")
    raw_blocks = text_dict.get("blocks", [])

    # 1. Filter to text blocks inside the active page margins (and collect line boxes for OCR-scan detection)
    in_margin_blocks = []
    text_line_centers: List[Tuple[float, float, int]] = []
    for b in raw_blocks:
        if b.get("type") != 0:
            continue
        bbox = b.get("bbox", (0, 0, 0, 0))
        if bbox[3] <= t_margin or bbox[1] >= b_margin:
            continue
        in_margin_blocks.append(b)
        if image_collector is not None:
            for l in b.get("lines", []):
                lb = l.get("bbox", bbox)
                lt = "".join(s.get("text", "") for s in l.get("spans", [])).strip()
                if lt:
                    text_line_centers.append(((lb[0] + lb[2]) / 2.0, (lb[1] + lb[3]) / 2.0, len(lt)))

    # 1.1 Optionally extract genuine content illustrations/photographs (skipping OCR full-page scan layers)
    if image_collector is not None:
        for b in raw_blocks:
            if b.get("type") != 1:
                continue
            bbox = b.get("bbox", (0, 0, 0, 0))
            if bbox[3] <= t_margin or bbox[1] >= b_margin:
                continue
            bw = bbox[2] - bbox[0]
            bh = bbox[3] - bbox[1]
            if bw < 60 or bh < 60:
                continue
            # Reject OCR scan backgrounds where body text overlaps inside the image rectangle
            overlapping_chars = sum(
                nchars
                for (cx, cy, nchars) in text_line_centers
                if bbox[0] <= cx <= bbox[2] and bbox[1] <= cy <= bbox[3]
            )
            if overlapping_chars >= 40:
                continue
            img_bytes = _render_pdf_content_image(page, bbox)
            if not img_bytes:
                continue
            img_idx = len(image_collector) + 1
            item_id = f"pdf_img_{img_idx:03d}"
            filename = f"{item_id}.jpg"
            rel_path = f"images/{filename}"
            image_collector.append(
                {
                    "id": item_id,
                    "filename": filename,
                    "rel_path": rel_path,
                    "content": img_bytes,
                    "media_type": "image/jpeg",
                }
            )
            in_margin_blocks.append(
                {
                    "type": 1,
                    "bbox": bbox,
                    "_is_content_image": True,
                    "rel_path": rel_path,
                }
            )

    # 2. Group blocks into ordered column sections before footnote extraction
    # so footnotes split across consecutive PyMuPDF blocks in the same column stay joined.
    if cols == 1:
        in_margin_blocks.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
        for b in in_margin_blocks:
            b["_col"] = 0
        sections = [in_margin_blocks]
    else:
        col_left = []
        col_right = []
        spanning_top = []
        spanning_bottom = []
        gutter_left = mid_x - 30
        gutter_right = mid_x + 30

        for b in in_margin_blocks:
            x0, y0, x1, _y1 = b["bbox"]
            if x0 < gutter_left and x1 > gutter_right:
                b["_col"] = 0
                if y0 < page_h * 0.35:
                    spanning_top.append(b)
                else:
                    spanning_bottom.append(b)
            elif (x0 + x1) / 2.0 < mid_x:
                b["_col"] = 1
                col_left.append(b)
            else:
                b["_col"] = 2
                col_right.append(b)

        spanning_top.sort(key=lambda b: b["bbox"][1])
        col_left.sort(key=lambda b: b["bbox"][1])
        col_right.sort(key=lambda b: b["bbox"][1])
        spanning_bottom.sort(key=lambda b: b["bbox"][1])
        sections = [spanning_top, col_left, col_right, spanning_bottom]

    # 3. Extract footnotes sequentially per column section
    ordered_body_blocks: List[Dict[str, Any]] = []
    page_footnotes: List[Dict[str, Any]] = []

    for section in sections:
        active_fn: Optional[Dict[str, Any]] = None
        active_fn_y1: float = -1.0
        prev_img_y1: float = -9999.0

        for b in section:
            if b.get("_is_content_image"):
                active_fn = None
                active_fn_y1 = -1.0
                prev_img_y1 = b.get("bbox", (0, 0, 0, 0))[3]
                ordered_body_blocks.append(b)
                continue

            # Preserve short numbered figure captions immediately below an extracted image
            # so they are paired as <figcaption> instead of misclassified as footnotes.
            b_lines_check = b.get("lines", [])
            img_gap = b.get("bbox", (0, 0, 0, 0))[1] - prev_img_y1
            if 0.0 <= img_gap <= dominant_size * 4.0 and 1 <= len(b_lines_check) <= 3:
                active_fn = None
                active_fn_y1 = -1.0
                prev_img_y1 = -9999.0
                ordered_body_blocks.append(b)
                continue
            prev_img_y1 = -9999.0

            # Check if this entire block continues an active footnote from the previous block
            if active_fn is not None:
                b_lines = b.get("lines", [])
                first_line = b_lines[0] if b_lines else None
                if first_line:
                    first_txt = clean_pdf_text_artifacts(
                        "".join(s["text"] for s in first_line.get("spans", [])), pua_map
                    ).strip()
                    first_sz = _line_dominant_size(first_line, dominant_size)
                    gap = b["bbox"][1] - active_fn_y1
                    if (
                        first_txt
                        and _match_footnote_start(first_txt) is None
                        and first_sz < dominant_size - 0.7
                        and -4.0 <= gap <= dominant_size * 2.2
                    ):
                        cont_lines = []
                        remaining_lines = []
                        still_fn = True
                        for l in b_lines:
                            lt = clean_pdf_text_artifacts(
                                "".join(s["text"] for s in l.get("spans", [])), pua_map
                            ).strip()
                            if not lt:
                                continue
                            lsz = _line_dominant_size(l, dominant_size)
                            ly = l.get("bbox", (0, 0, 0, 0))[1]
                            if still_fn and _match_footnote_start(lt) is None and (
                                lsz < dominant_size - 0.4 or ly > (page_h * 0.65)
                            ):
                                cont_lines.append(lt)
                                active_fn_y1 = l.get("bbox", b["bbox"])[3]
                            else:
                                still_fn = False
                                remaining_lines.append(l)

                        if cont_lines:
                            active_fn["text"] = _join_dehyphenated_lines([active_fn["text"]] + cont_lines)
                        if not remaining_lines:
                            continue
                        b = dict(b)
                        b["lines"] = remaining_lines

            new_b, b_fns = extract_block_footnotes(
                b,
                dominant_size=dominant_size,
                page_height=page_h,
                page_num=page_num,
                pua_map=pua_map,
            )
            if b_fns:
                page_footnotes.extend(b_fns)
                active_fn = page_footnotes[-1]
                active_fn_y1 = b["bbox"][3]
            else:
                active_fn = None
                active_fn_y1 = -1.0

            if new_b is not None:
                ordered_body_blocks.append(new_b)

    return ordered_body_blocks, page_footnotes


def is_section_subtitle(text: str, prev_text: str = "", next_text: str = "") -> bool:
    """
    Detects standalone Roman numeral section dividers ('I', 'II', 'III', etc.)
    between paragraphs or prefaces.
    """
    t = text.strip()
    if not re.match(r"^[IVXLCDM]{1,6}\.?$", t):
        return False
    if not next_text or not re.match(r"^[A-ZÁÉÍÓÚÑ\"“]", next_text.strip()):
        return False
    if not prev_text:
        return True
    is_terminal = bool(re.search(r"[\.!?:\)\]\"”\x15]\s*$", prev_text.strip()))
    is_short = len(prev_text.strip()) < 50
    return is_terminal or is_short


def _is_centered_allcaps_heading(line_obj: Dict[str, Any], text: str) -> bool:
    """
    Detects centered ALL-CAPS section headings (such as essay subheadings like
    'LAW OF UNEVEN AND COMBINED DEVELOPMENT AND LATIN AMERICA*').
    """
    if not line_obj.get("is_centered", False):
        return False
    clean = text.strip()
    if not clean or len(clean) > 85:
        return False
    if clean.endswith("."):
        return False
    # Exclude pure Roman numerals (handled separately by is_section_subtitle)
    if re.match(r"^[IVXLCDM]{1,6}\.?$", clean):
        return False
    alpha_chars = [ch for ch in clean if ch.isalpha()]
    if len(alpha_chars) < 4:
        return False
    return clean == clean.upper()


def _reassemble_blocks_with_pages(lines_raw: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Reconstructs semantic blocks (paragraphs, section subtitles, asterisms) from raw lines,
    rejoining hyphenated words and tracking which PDF page(s) each block originates from.
    """
    blocks: List[Dict[str, Any]] = []
    current_para: List[str] = []
    current_pages: set = set()
    prev_line_obj: Optional[Dict[str, Any]] = None

    def _flush_para():
        nonlocal current_para, current_pages
        if current_para:
            blocks.append(
                {
                    "type": "p",
                    "text": " ".join(current_para),
                    "pages": set(current_pages),
                }
            )
            current_para = []
            current_pages = set()

    idx = 0
    total = len(lines_raw)
    while idx < total:
        line_obj = lines_raw[idx]
        page_num = line_obj.get("page")

        # 0. Explicit inline image block
        if line_obj.get("is_image"):
            _flush_para()
            blocks.append(
                {
                    "type": "image",
                    "rel_path": line_obj["rel_path"],
                    "text": "",
                    "pages": {page_num} if page_num is not None else set(),
                }
            )
            prev_line_obj = line_obj
            idx += 1
            continue

        # 0.1 Explicit subheading emitted by PDF TOC segmentation
        if line_obj.get("is_toc_subheading"):
            _flush_para()
            blocks.append(
                {
                    "type": "subtitle",
                    "text": line_obj["text"].strip(),
                    "pages": {page_num} if page_num is not None else set(),
                }
            )
            prev_line_obj = line_obj
            idx += 1
            continue

        text = clean_pdf_text_artifacts(line_obj["text"]).strip()
        if not text:
            idx += 1
            continue

        # 1. Centered ALL-CAPS multi-line section subheading
        if _is_centered_allcaps_heading(line_obj, text):
            _flush_para()
            heading_parts = [text]
            heading_pages = {page_num} if page_num is not None else set()
            j = idx + 1
            while j < total:
                nxt_obj = lines_raw[j]
                nxt_txt = clean_pdf_text_artifacts(nxt_obj["text"]).strip()
                if not nxt_txt:
                    j += 1
                    continue
                if nxt_obj.get("page") == page_num and _is_centered_allcaps_heading(nxt_obj, nxt_txt):
                    heading_parts.append(nxt_txt)
                    if nxt_obj.get("page") is not None:
                        heading_pages.add(nxt_obj["page"])
                    j += 1
                else:
                    break
            blocks.append(
                {
                    "type": "subtitle",
                    "text": _join_dehyphenated_lines(heading_parts),
                    "pages": heading_pages,
                }
            )
            prev_line_obj = lines_raw[j - 1]
            idx = j
            continue

        prev_text = current_para[-1] if current_para else (blocks[-1]["text"] if blocks else "")
        next_text = ""
        for next_idx in range(idx + 1, min(idx + 6, total)):
            cand = clean_pdf_text_artifacts(lines_raw[next_idx]["text"]).strip()
            if cand:
                next_text = cand
                break

        # 2. Standalone Roman numeral section subtitle (e.g., "I", "II", "III")
        if is_section_subtitle(text, prev_text, next_text):
            _flush_para()
            blocks.append(
                {
                    "type": "subtitle",
                    "text": text.rstrip("."),
                    "pages": {page_num} if page_num is not None else set(),
                }
            )
            prev_line_obj = line_obj
            idx += 1
            continue

        # 3. Ornamental separator / asterism
        if re.match(r"^(\*{3,}|—{3,}|_{3,}|\*\s+\*\s+\*)$", text):
            _flush_para()
            blocks.append(
                {
                    "type": "asterism",
                    "text": "* * *",
                    "pages": {page_num} if page_num is not None else set(),
                }
            )
            prev_line_obj = line_obj
            idx += 1
            continue

        if not current_para:
            current_para.append(text)
            if page_num is not None:
                current_pages.add(page_num)
            prev_line_obj = line_obj
            idx += 1
            continue

        prev_para_text = current_para[-1]

        # Dehyphenate split words across line breaks (preserving explicit dashes/hyphens)
        if prev_para_text.endswith("-") and not prev_para_text.endswith(("--", " -")):
            if text and (text[0].islower() or text[0] in "áéíóúñ"):
                current_para[-1] = prev_para_text[:-1] + text
            else:
                current_para[-1] = prev_para_text + text
            if page_num is not None:
                current_pages.add(page_num)
        else:
            is_prev_terminal = bool(re.search(r"[\.!?:\)\]\"”']\s*$", prev_para_text))
            is_curr_indented = line_obj.get("is_indented", False)
            is_curr_sig = bool(DATE_SIG_REGEX.match(text))

            # Detect generous vertical blank space between paragraphs on the same page/column
            has_vertical_gap = False
            if (
                prev_line_obj is not None
                and prev_line_obj.get("page") == page_num
                and prev_line_obj.get("col") == line_obj.get("col")
                and "y1" in prev_line_obj
                and "y0" in line_obj
            ):
                line_h = max(line_obj.get("size", 11.0), 10.0)
                if (line_obj["y0"] - prev_line_obj["y1"]) > line_h * 0.9:
                    has_vertical_gap = True

            if (is_prev_terminal and (is_curr_indented or has_vertical_gap or len(prev_para_text) < 45)) or is_curr_sig:
                _flush_para()
                current_para = [text]
                current_pages = {page_num} if page_num is not None else set()
            else:
                current_para.append(text)
                if page_num is not None:
                    current_pages.add(page_num)

        prev_line_obj = line_obj
        idx += 1

    _flush_para()
    return blocks


def reassemble_lines_and_dehyphenate(lines_raw: List[Dict[str, Any]]) -> List[str]:
    """
    Reconstructs clean paragraphs from raw lines and rejoins hyphenated words broken across lines.
    Marks internal section dividers (__SUBTITLE__) and asterisms (__ASTERISM__).
    """
    result: List[str] = []
    for blk in _reassemble_blocks_with_pages(lines_raw):
        if blk["type"] == "subtitle":
            result.append(f"__SUBTITLE__{blk['text']}")
        elif blk["type"] == "asterism":
            result.append("__ASTERISM__")
        else:
            result.append(blk["text"])
    return result


def _line_is_bold(line: Dict[str, Any]) -> bool:
    """Returns True if the majority of non-space characters in a PyMuPDF line are bold."""
    bold_chars = 0
    total_chars = 0
    for s in line.get("spans", []):
        txt = s.get("text", "").strip()
        if not txt:
            continue
        n = len(txt)
        total_chars += n
        font_low = (s.get("font") or "").lower()
        if "bold" in font_low or bool(s.get("flags", 0) & 16):
            bold_chars += n
    return total_chars > 0 and (bold_chars / total_chars) >= 0.5


def _infer_author_from_running_headers(
    doc: pymupdf.Document,
    start_pno: int,
    title: str,
    pua_map: Optional[Dict[str, str]] = None,
) -> str:
    """
    Fallback author detector when PDF metadata, filename, credits, and opening byline
    provide no author: inspects repeated top running headers (e.g., 'Guillermo Lora'
    in the top-left header of every page).
    """
    total = len(doc)
    narrative_pages = max(0, total - start_pno)
    if narrative_pages < 2:
        return ""

    step = max(1, narrative_pages // 15)
    sample_pnos = list(range(start_pno, total, step))[:15]
    header_counts: Counter = Counter()

    for pno in sample_pnos:
        page = doc[pno]
        t_margin, _ = _resolve_page_margins(page)
        seen_on_page = set()
        td = page.get_text("dict")
        for b in td.get("blocks", []):
            if b.get("type") != 0:
                continue
            bbox = b.get("bbox", (0, 0, 0, 0))
            if bbox[3] > t_margin:
                continue
            for l in b.get("lines", []):
                txt = clean_pdf_text_artifacts(
                    "".join(s.get("text", "") for s in l.get("spans", [])), pua_map
                ).strip()
                if txt and txt not in seen_on_page:
                    seen_on_page.add(txt)
                    header_counts[txt] += 1

    min_repeats = 3 if len(sample_pnos) >= 4 else 2
    norm_title = _normalize_heading_match(title)

    for cand, cnt in header_counts.most_common(10):
        if cnt < min_repeats:
            break
        if not _looks_like_person_name(cand):
            continue
        norm_cand = _normalize_heading_match(cand)
        if not norm_cand or (norm_title and norm_cand in norm_title):
            continue
        return cand
    return ""


def _merge_drop_caps_in_page_lines(
    page_lines: List[Dict[str, Any]],
    dominant_size: float,
    col_bounds: Dict[int, Tuple[float, float]],
    page_w: float,
) -> List[Dict[str, Any]]:
    """
    Detects ornamental drop-cap initial letters (e.g. a 50pt 'E' beside an 18pt opening
    line 'ste período...') and merges them cleanly back into the first word of the
    adjacent paragraph:
    - Preserves an explicit space when the drop-cap span ends with whitespace (e.g. 'A ' + 'un año'
      -> 'A un año') and joins directly otherwise ('E' + 'ste' -> 'Este', 'H' + 'asta' -> 'Hasta').
    - Clears false `is_indented` flags on lines wrapping beside the drop-cap box so an early
      sentence period never splits the opening paragraph.
    - Works regardless of whether PyMuPDF emits the drop cap before or after the adjacent line.
    """
    if len(page_lines) < 2:
        return page_lines

    consumed_drop_indices: set = set()

    for idx, drop in enumerate(page_lines):
        if drop.get("is_image") or idx in consumed_drop_indices:
            continue

        raw_drop = drop.get("raw_text", drop.get("text", ""))
        stripped_drop = raw_drop.strip()
        if not stripped_drop or len(stripped_drop) > 2:
            continue

        alpha_chars = [ch for ch in stripped_drop if ch.isalpha()]
        if len(alpha_chars) != 1:
            continue

        drop_sz = drop.get("size", dominant_size)
        if drop_sz < dominant_size * 1.55:
            continue

        c_id = drop.get("col", 0)
        col_left_x, _ = col_bounds.get(c_id, (0.0, page_w))
        drop_x0 = drop.get("x0", 0.0)
        drop_x1 = drop.get("x1", drop_x0)
        drop_y0 = drop.get("y0", 0.0)
        drop_y1 = drop.get("y1", drop_y0)

        # Drop caps sit at or very close to the column's left margin
        if drop_x0 > col_left_x + max(18.0, dominant_size * 1.1):
            continue

        # Find body lines on the same column that wrap to the right of the drop-cap box
        adjacent_idxs: List[int] = []
        for cand_idx, cand in enumerate(page_lines):
            if cand_idx == idx or cand_idx in consumed_drop_indices or cand.get("is_image"):
                continue
            if cand.get("col", 0) != c_id:
                continue
            cand_sz = cand.get("size", dominant_size)
            if cand_sz >= drop_sz * 0.75:
                continue
            cand_x0 = cand.get("x0", 0.0)
            cand_y0 = cand.get("y0", 0.0)
            # Horizontally to the right of the drop cap, vertically overlapping its height
            if (
                cand_x0 >= drop_x0 + 6.0
                and cand_x0 <= drop_x1 + dominant_size * 1.8
                and cand_y0 >= drop_y0 - dominant_size * 0.6
                and cand_y0 <= drop_y1 + dominant_size * 0.25
            ):
                adjacent_idxs.append(cand_idx)

        if not adjacent_idxs:
            continue

        # Topmost adjacent line starts the paragraph with this drop cap
        adjacent_idxs.sort(key=lambda j: (page_lines[j].get("y0", 0.0), page_lines[j].get("x0", 0.0)))
        first_idx = adjacent_idxs[0]
        first_line = page_lines[first_idx]

        raw_first = first_line.get("raw_text", first_line.get("text", ""))
        first_lstrip = raw_first.lstrip()
        if not first_lstrip:
            continue

        has_explicit_space = (raw_drop != raw_drop.rstrip()) or (raw_first != first_lstrip)
        wide_gap_single_word = (
            (first_line.get("x0", 0.0) - drop_x1) > (dominant_size * 0.55)
            and alpha_chars[0].upper() in {"A", "I", "O", "Y", "E", "U"}
        )
        sep = " " if (has_explicit_space or wide_gap_single_word) else ""

        merged_text = f"{stripped_drop}{sep}{first_lstrip}"
        first_line["text"] = merged_text
        first_line["raw_text"] = merged_text
        first_line["x0"] = drop_x0
        first_line["is_indented"] = False

        # Any remaining lines shifted right only to wrap around the drop cap are NOT paragraph indents
        for wrap_idx in adjacent_idxs[1:]:
            page_lines[wrap_idx]["is_indented"] = False

        consumed_drop_indices.add(idx)

    if not consumed_drop_indices:
        return page_lines

    return [line for i, line in enumerate(page_lines) if i not in consumed_drop_indices]


def is_heading_line(
    line_text: str,
    font_name: str,
    font_size: float,
    dominant_size: float,
    is_bold_flag: bool = False,
) -> bool:
    """Detects whether a line represents a chapter or major part heading."""
    clean_t = clean_pdf_text_artifacts(line_text).strip()
    if not clean_t or len(clean_t) > 95:
        return False

    # Ignore printed index lines containing dot leaders (e.g., "Preface ....... 1")
    if re.search(r"\.{3,}|\…|\.\s*\.\s*\.", clean_t):
        return False

    is_bold = is_bold_flag or "bold" in font_name.lower() or font_size >= dominant_size + 1.5
    if is_bold and HEADING_REGEX.search(clean_t):
        return True

    if (is_bold or clean_t.isupper()) and PART_REGEX.match(clean_t):
        return True

    return False


def _assign_chapter_footnote_uids(raw_footnotes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Assigns unique, XML-safe anchor IDs ('1', '2', '14', ...) to every footnote in a chapter
    while preserving each footnote's original printed marker ('*', '**', '†', '1', ...).
    Prevents ID collisions when multiple pages reuse '*' or restart numbering at '1'.
    """
    used_uids = set()
    assigned: List[Dict[str, Any]] = []
    next_seq = 1

    for fn in raw_footnotes:
        marker = str(fn["marker"]).strip()
        if marker.isdigit() and marker not in used_uids:
            uid = marker
        else:
            while str(next_seq) in used_uids:
                next_seq += 1
            uid = str(next_seq)
            next_seq += 1
        used_uids.add(uid)
        assigned.append(
            {
                "uid": uid,
                "marker": marker,
                "text": fn["text"],
                "page": fn.get("page"),
            }
        )
    return assigned


def _normalize_footnotes_arg(footnotes: Any) -> List[Dict[str, Any]]:
    """Accepts either List[Dict] (new structured format) or Dict[str, str] (legacy format)."""
    if isinstance(footnotes, list):
        if footnotes and "uid" in footnotes[0]:
            return footnotes
        return _assign_chapter_footnote_uids(footnotes)
    if isinstance(footnotes, dict):
        items = [{"marker": str(k), "text": str(v), "page": None} for k, v in footnotes.items()]
        return _assign_chapter_footnote_uids(items)
    return []


def _compile_marker_pattern(marker: str) -> re.Pattern:
    """Compiles a safe callout regex for either numeric ('1', '14') or symbol ('*', '**', '†') markers."""
    escaped = re.escape(marker)
    if marker.isdigit():
        return re.compile(
            rf"(?:\b|(?<=[a-zA-ZáéíóúÁÉÍÓÚñÑ,\.\)\"”’])){escaped}(?=[\s,\.;:\)\"”’]|$)",
            re.UNICODE,
        )
    # Symbol marker (e.g., *, **, †, ‡): match exact repetition count after text/punctuation
    first_ch = re.escape(marker[0])
    return re.compile(
        rf"(?<=[A-Za-z0-9ÁÉÍÓÚÑáéíóúñ,\.\)\"”’?!])(?<!{first_ch}){escaped}(?!{first_ch})(?=[\s,\.;:\)\"”’?!]|$)",
        re.UNICODE,
    )


def link_footnotes_in_text(
    text: str,
    footnotes: Any,
    linked_set: Optional[set] = None,
    pages: Optional[set] = None,
) -> str:
    """
    Converts numeric or symbol ('*', '**', '†', '‡') footnote callouts in text into
    EPUB3/ARIA popup anchors (epub:type="noteref" role="doc-noteref") for Kindle popups.
    When `pages` is supplied, matches footnotes from those exact page(s) first so
    repeated markers (like '*' on pages 1 and 19) always link to their own page's note.
    """
    fn_list = _normalize_footnotes_arg(footnotes)
    if not fn_list:
        return text

    # Filter to unlinked footnotes matching the paragraph's page scope when available
    candidates = [fn for fn in fn_list if linked_set is None or fn["uid"] not in linked_set]
    if pages:
        scoped = [fn for fn in candidates if fn.get("page") is None or fn.get("page") in pages]
        if scoped:
            candidates = scoped
        else:
            # Allow +/-1 page spillover when a paragraph crosses a page boundary
            near_pages = set()
            for p in pages:
                near_pages.update((p - 1, p, p + 1))
            candidates = [fn for fn in candidates if fn.get("page") in near_pages]

    # Sort longer markers first (e.g., '**' before '*', '14' before '1')
    def _sort_key(fn: Dict[str, Any]):
        m = fn["marker"]
        if m.isdigit():
            return (1, int(m), len(m))
        return (2, len(m), 0)

    placeholders: List[Tuple[str, str]] = []
    for fn in sorted(candidates, key=_sort_key, reverse=True):
        uid = fn["uid"]
        marker = fn["marker"]
        if linked_set is not None and uid in linked_set:
            continue
        pattern = _compile_marker_pattern(marker)
        if pattern.search(text):
            if linked_set is not None:
                linked_set.add(uid)
            safe_marker = html_escape(marker, quote=False)
            anchor_html = (
                f'<a href="#note-{uid}" id="ref-{uid}" class="footnote-ref" '
                f'epub:type="noteref" role="doc-noteref"><sup>{safe_marker}</sup></a>'
            )
            # Use an inert token during matching so later markers never match digits
            # inside already-inserted HTML attributes like href="#note-3"
            token = f"\x00FNREF_{len(placeholders)}\x00"
            placeholders.append((token, anchor_html))
            text = pattern.sub(lambda _m, tok=token: tok, text, count=1)

    for token, anchor_html in placeholders:
        text = text.replace(token, anchor_html, 1)
    return text


def build_footnotes_section_html(footnotes: Any, linked_set: Optional[set] = None) -> str:
    """
    Builds the EPUB3 chapter endnotes section using semantic <aside epub:type="footnote">
    elements so Amazon Kindle, Apple Books, and modern e-readers open them as inline popups.
    """
    fn_list = _normalize_footnotes_arg(footnotes)
    if not fn_list:
        return ""

    items_html = []

    def _display_sort_key(fn: Dict[str, Any]):
        page = fn.get("page") if fn.get("page") is not None else 0
        uid = fn["uid"]
        return (page, int(uid) if uid.isdigit() else 9999)

    for fn in sorted(fn_list, key=_display_sort_key):
        uid = fn["uid"]
        marker = fn["marker"]
        raw_text = fn["text"]
        # Strip duplicate leading marker if legacy dict format included it
        cleaned_text = re.sub(rf"^\s*{re.escape(marker)}\s+", "", raw_text).strip()
        safe_body = html_escape(cleaned_text, quote=False)
        label = f"{html_escape(marker, quote=False)}." if marker.isdigit() else html_escape(marker, quote=False)

        if linked_set is None or uid in linked_set:
            backlink = f'<a href="#ref-{uid}" class="footnote-backref" role="doc-backlink" title="Back to text">{label}</a> '
        else:
            backlink = f"<strong>{label}</strong> "

        items_html.append(
            f'<aside id="note-{uid}" class="footnote-item" epub:type="footnote" role="doc-footnote">\n'
            f"  <p>{backlink}<span>{safe_body}</span></p>\n"
            f"</aside>"
        )

    return f"""
    <section class="footnotes-section" epub:type="footnotes" role="doc-endnotes">
      <hr class="footnotes-divider" />
      <h4 class="footnotes-title">Notes</h4>
      {"".join(items_html)}
    </section>
"""


def _bbox_matches_any(bbox: Tuple[float, float, float, float], targets: List[Tuple[float, float, float, float]]) -> bool:
    """Returns True if `bbox` closely matches any bounding box in `targets`."""
    for tb in targets:
        if (
            abs(bbox[0] - tb[0]) <= 3.0
            and abs(bbox[1] - tb[1]) <= 3.0
            and abs(bbox[2] - tb[2]) <= 3.0
            and abs(bbox[3] - tb[3]) <= 3.0
        ):
            return True
    return False


def _normalize_heading_match(text: str) -> str:
    """Normalizes a heading string (accent-folded, lowercase alphanumeric) for TOC matching."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", stripped.lower()).strip()


def _segment_with_pdf_toc(
    toc_entries: List[Tuple[int, str, int]],
    raw_document_lines: List[Dict[str, Any]],
    dominant_size: float,
    make_chapter_entry,
    allow_rolling_offset: bool = False,
) -> List[Dict[str, Any]]:
    """
    Segments extracted document lines using a hierarchical TOC (either embedded PDF bookmarks
    from `doc.get_toc()` or parsed from printed TOC pages).
    Matches each TOC entry to its heading line(s) on the target page (supporting multi-line
    wrapped headings), tracks top-level Part banners, keeps same-page sub-sections under a
    parent chapter as <h2> subtitles, preserves narrative front-matter before the first TOC
    entry (e.g. 'Agradecimientos'), and avoids duplicating heading text in chapter bodies.
    """
    if not toc_entries or not raw_document_lines:
        return []

    # Build quick index: page_num -> list of indices in raw_document_lines
    page_to_idxs: Dict[int, List[int]] = {}
    for idx, lo in enumerate(raw_document_lines):
        p = lo.get("page")
        if p is not None:
            page_to_idxs.setdefault(p, []).append(idx)

    # Plan TOC boundaries in order: (start_line_idx, consume_end_idx, kind, title, in_part_section)
    events: List[Tuple[int, int, str, str, bool]] = []
    cursor = 0
    in_part_section = False
    rolling_offset = 0

    for entry_i, (lvl, title, pg) in enumerate(toc_entries):
        is_part = lvl == 1 and bool(PART_REGEX.match(title))
        has_l2_children = (
            entry_i + 1 < len(toc_entries) and toc_entries[entry_i + 1][0] >= 2
        )

        if lvl == 1:
            if is_part and has_l2_children:
                kind = "part"
                in_part_section = True
            else:
                kind = "chapter"
                in_part_section = False
        elif lvl == 2 and in_part_section:
            kind = "chapter"
        else:
            kind = "subheading"

        norm_target = _normalize_heading_match(title)
        matched_start: Optional[int] = None
        matched_end: Optional[int] = None
        matched_page: Optional[int] = None

        # Search target page (with wider rolling drift window for printed TOCs across photo plates/blanks)
        est_pg = pg + (rolling_offset if allow_rolling_offset else 0)
        if allow_rolling_offset:
            deltas = (0, -1, 1, -2, 2, -3, 3, -4, 4, -5, 5, -6, 6, -7, 7, -8, 8, -9, 9, -10, 10)
        else:
            deltas = (0, 1, -1)
        search_pages = [est_pg + d for d in deltas]

        for sp in search_pages:
            cand_idxs = [i for i in page_to_idxs.get(sp, []) if i >= cursor]
            if not cand_idxs:
                continue
            for pos, i in enumerate(cand_idxs):
                lo = raw_document_lines[i]
                if lo.get("is_image"):
                    continue
                # Try 1-, 2-, and 3-line combinations (for wrapped chapter titles or Part + subtitle)
                combined_parts = []
                for span_len in range(1, 4):
                    if pos + span_len - 1 >= len(cand_idxs):
                        break
                    j = cand_idxs[pos + span_len - 1]
                    if raw_document_lines[j].get("is_image"):
                        break
                    combined_parts.append(raw_document_lines[j]["text"].strip())
                    joined = _join_dehyphenated_lines(combined_parts)
                    norm_cand = _normalize_heading_match(joined)
                    if not norm_cand:
                        continue
                    is_exact = norm_cand == norm_target
                    is_styled_heading = (
                        lo.get("size", dominant_size) >= dominant_size * 1.15
                        or bool(lo.get("is_bold", False))
                    )
                    is_prefix = (
                        len(norm_target) >= 8
                        and (norm_cand.startswith(norm_target) or norm_target.startswith(norm_cand))
                        and abs(len(norm_cand) - len(norm_target)) <= 6
                        and is_styled_heading
                    )
                    is_fuzzy = (
                        is_styled_heading
                        and len(norm_target) >= 8
                        and abs(len(norm_cand) - len(norm_target)) <= 8
                        and SequenceMatcher(None, norm_cand, norm_target).ratio() >= 0.86
                    )
                    # Reject accidental matches inside normal body prose when printed TOC drift is wide
                    if is_exact and allow_rolling_offset and not is_styled_heading and len(lo["text"].strip()) > len(title) + 12:
                        continue
                    if is_exact or is_prefix or is_fuzzy:
                        matched_start = i
                        matched_end = j + 1
                        matched_page = sp
                        break
                if matched_start is not None:
                    break
            if matched_start is not None:
                break

        if matched_page is not None and allow_rolling_offset:
            rolling_offset = matched_page - pg

        if matched_start is None:
            # Fallback: anchor at the first line of `est_pg` at or after cursor
            cand_idxs = [i for i in page_to_idxs.get(est_pg, []) if i >= cursor]
            if cand_idxs:
                matched_start = cand_idxs[0]
                matched_end = matched_start
            else:
                continue

        events.append((matched_start, matched_end if matched_end is not None else matched_start, kind, title, in_part_section))
        cursor = max(cursor, matched_end if matched_end is not None else matched_start)

    if not events:
        return []

    chapters: List[Dict[str, Any]] = []
    chap_counter = 1

    # Preserve substantive front-matter narrative before the first TOC entry (e.g. 'Agradecimientos')
    first_ev_start = events[0][0]
    if first_ev_start > 0:
        pre_lines = raw_document_lines[:first_ev_start]
        pre_text_len = sum(len(l.get("text", "").strip()) for l in pre_lines if not l.get("is_image"))
        if pre_text_len >= 120:
            pre_title = "Front Matter"
            body_start = 0
            first_lo = next((l for l in pre_lines if not l.get("is_image") and l.get("text", "").strip()), None)
            if first_lo is not None:
                cand_pre = first_lo["text"].strip()
                if len(cand_pre) <= 75 and (
                    first_lo.get("size", dominant_size) >= dominant_size * 1.15 or first_lo.get("is_bold", False)
                ):
                    pre_title = cand_pre
                    body_start = pre_lines.index(first_lo) + 1
            if pre_lines[body_start:]:
                chapters.append(
                    make_chapter_entry(
                        f"chap_{chap_counter:03d}",
                        pre_title,
                        "",
                        pre_lines[body_start:],
                    )
                )
                chap_counter += 1

    current_part = ""
    current_title = ""
    current_lines: List[Dict[str, Any]] = []

    def _flush_chap():
        nonlocal chap_counter, current_lines
        if current_title and current_lines:
            chapters.append(
                make_chapter_entry(
                    f"chap_{chap_counter:03d}",
                    current_title,
                    current_part,
                    current_lines,
                )
            )
            chap_counter += 1
        current_lines = []

    # Walk events and slice raw_document_lines cleanly between boundaries
    for ev_i, (ev_start, ev_end, kind, ev_title, ev_in_part) in enumerate(events):
        next_start = events[ev_i + 1][0] if ev_i + 1 < len(events) else len(raw_document_lines)
        body_slice = raw_document_lines[ev_end:next_start]

        if kind == "part":
            _flush_chap()
            current_part = ev_title
            current_title = ""
            # Preserve any stray intro text on the Part page before the first chapter
            if body_slice:
                current_lines.extend(body_slice)
        elif kind == "subheading":
            if current_title:
                sub_page = raw_document_lines[ev_start].get("page") if ev_start < len(raw_document_lines) else None
                current_lines.append({"text": ev_title, "is_toc_subheading": True, "page": sub_page})
                current_lines.extend(body_slice)
            else:
                current_title = ev_title
                current_lines.extend(body_slice)
        else:  # chapter
            _flush_chap()
            if PART_REGEX.match(ev_title):
                current_part = ev_title
            elif not ev_in_part:
                current_part = ""
            current_title = ev_title
            current_lines = list(body_slice)

    _flush_chap()
    return chapters


def extract_structured_pdf(pdf_path: str, col_mode: str = "auto") -> Dict[str, Any]:
    """
    End-to-end PDF analysis and extraction pipeline:
    - Repairs Private Use Area (PUA) ligature glyphs (e.g. 'Th') and standard Unicode ligatures.
    - Extracts title and author prioritizing PDF content & embedded metadata over filename.
    - Detects real graphic covers, harvests multi-page credits, and skips printed TOC pages.
    - Uses embedded PDF outline (`doc.get_toc()`) for accurate chapter segmentation when available.
    - Extracts non-OCR embedded content images/photographs with captions into <figure> tags.
    - Computes adaptive proportional margins and per-column indentation baselines.
    - Isolates and links numeric and symbol (*, **, †, ‡) footnotes per page/chapter scope.
    """
    path_obj = Path(pdf_path)
    if not path_obj.exists():
        raise FileNotFoundError(f"File not found: {pdf_path}")

    with pymupdf.open(str(path_obj)) as doc:
        total_pages = len(doc)

        # 0. Detect Private Use Area (PUA) ligature substitutions (e.g. \ue053 -> 'Th')
        pua_map = detect_pua_ligature_map(doc)

        # 1. Inspect embedded PDF metadata vs filename fallback
        meta = doc.metadata or {}
        raw_title = clean_pdf_text_artifacts((meta.get("title") or "").strip(), pua_map)
        raw_author = clean_pdf_text_artifacts((meta.get("author") or "").strip(), pua_map)

        clean_meta_title = _strip_archive_suffixes(
            _strip_balanced_parens(raw_title, _is_junk_or_pub_parenthetical)
        )
        clean_meta_title = re.sub(r"\.pdf$", "", clean_meta_title, flags=re.IGNORECASE).strip()
        has_embedded_title = bool(not _is_junk_metadata_title(clean_meta_title))

        title, author = clean_title_and_author(raw_title, raw_author, filename=path_obj.name)
        has_content_title = has_embedded_title

        # 1.0 Fast initial body-font sample (skipping front matter when long) so typographic
        # title-page and adaptive header/footer detection know the true dominant font size.
        pre_start = min(8, total_pages // 4) if total_pages >= 16 else 0
        pre_step = max(1, (total_pages - pre_start) // 25)
        pre_sample_pnos = list(range(pre_start, total_pages, pre_step))[:25]
        pre_sizes: Dict[float, int] = {}
        for pno in pre_sample_pnos:
            pg_obj = doc[pno]
            t_m, b_m = _resolve_page_margins(pg_obj)
            for b in pg_obj.get_text("dict").get("blocks", []):
                if b.get("type") != 0:
                    continue
                bb = b.get("bbox", (0, 0, 0, 0))
                if bb[3] <= t_m or bb[1] >= b_m:
                    continue
                for l in b.get("lines", []):
                    for s in l.get("spans", []):
                        sz = round(s.get("size", 11.0), 1)
                        pre_sizes[sz] = pre_sizes.get(sz, 0) + len(s.get("text", ""))
        initial_dominant_size = max(pre_sizes.keys(), key=lambda k: pre_sizes[k]) if pre_sizes else 11.0

        # 1.1 Parse embedded PDF Table of Contents if present
        raw_toc = doc.get_toc() or []
        clean_toc_entries: List[Tuple[int, str, int]] = []
        for entry in raw_toc:
            if len(entry) < 3:
                continue
            lvl, raw_t, pg = int(entry[0]), str(entry[1]), int(entry[2])
            clean_t = clean_pdf_text_artifacts(raw_t, pua_map).strip()
            if not clean_t or not (1 <= pg <= total_pages):
                continue
            if clean_t.lower() in _TOC_SKIP_TITLES:
                continue
            clean_toc_entries.append((lvl, clean_t, pg))

        use_embedded_toc = len(clean_toc_entries) >= 3
        toc_from_printed = False

        # 1.2 Inspect opening pages for real graphic cover, typographic title page, and credits
        edition_parts: List[str] = []
        cover_image_bytes: Optional[bytes] = None
        cover_is_full = False
        start_pno = 0

        if total_pages > 1:
            detected_cover = extract_pdf_cover_image(doc[0])
            if detected_cover is not None:
                cover_image_bytes = detected_cover
                cover_is_full = True
                start_pno = 1

        # Harvest opening typographic title page(s) and publisher credits pages
        front_scan_limit = min(start_pno + 4, total_pages)
        if use_embedded_toc:
            first_toc_pno = clean_toc_entries[0][2] - 1
            front_scan_limit = min(front_scan_limit, first_toc_pno)

        while start_pno < front_scan_limit:
            cur_page = doc[start_pno]
            if is_title_credits_page(cur_page, pua_map):
                p1_title, p1_author, p1_credits = extract_p1_info(cur_page, pua_map)
                if p1_title and not has_content_title:
                    has_content_title = True
                    cleaned_p1_t, _ = clean_title_and_author(p1_title, author, filename=path_obj.name)
                    if cleaned_p1_t:
                        title = cleaned_p1_t
                elif p1_title and (not has_embedded_title or len(title) >= len(p1_title)) and not edition_parts:
                    has_content_title = True
                    cleaned_p1_t, _ = clean_title_and_author(p1_title, author, filename=path_obj.name)
                    if cleaned_p1_t:
                        title = cleaned_p1_t
                if p1_author and (not author or author == "Unknown Author"):
                    _, cleaned_p1_a = clean_title_and_author(title, p1_author, filename=path_obj.name)
                    if cleaned_p1_a:
                        author = cleaned_p1_a
                if p1_credits:
                    edition_parts.append(p1_credits)
                start_pno += 1
            elif (
                total_pages > 2
                and not has_content_title
                and not edition_parts
                and is_typographic_title_page(cur_page, initial_dominant_size, pua_map)
            ):
                tp_title, tp_author, tp_extra = extract_typographic_title_page(
                    cur_page, initial_dominant_size, pua_map
                )
                if tp_title:
                    has_content_title = True
                    if not has_embedded_title:
                        title = tp_title
                if tp_author and (not author or author == "Unknown Author" or not has_embedded_title):
                    author = tp_author
                if tp_extra:
                    edition_parts.append(tp_extra)
                start_pno += 1
            else:
                break

        edition_info = "".join(edition_parts)

        # 2. Sample pages across the narrative body to identify dominant font, size, columns,
        # and adaptive running-header/footer margins
        narrative_pages = max(1, total_pages - start_pno)
        sample_step = max(1, narrative_pages // 25)
        sample_pnos = list(range(start_pno, total_pages, sample_step))[:25]
        fonts_counter: Dict[str, int] = {}
        sizes_counter: Dict[float, int] = {}
        col_detections: List[int] = []

        for pno in sample_pnos:
            page = doc[pno]
            t_m, b_m = _resolve_page_margins(page)
            td = page.get_text("dict")
            for b in td.get("blocks", []):
                if b.get("type") != 0:
                    continue
                bbox = b.get("bbox", (0, 0, 0, 0))
                if bbox[3] <= t_m or bbox[1] >= b_m:
                    continue
                for l in b.get("lines", []):
                    for s in l.get("spans", []):
                        f = s.get("font", "")
                        sz = round(s.get("size", 11.0), 1)
                        if f:
                            fonts_counter[f] = fonts_counter.get(f, 0) + len(s.get("text", ""))
                        sizes_counter[sz] = sizes_counter.get(sz, 0) + len(s.get("text", ""))

        dominant_font = max(fonts_counter.keys(), key=lambda k: fonts_counter[k]) if fonts_counter else "TimesNewRoman"
        dominant_size = max(sizes_counter.keys(), key=lambda k: sizes_counter[k]) if sizes_counter else initial_dominant_size

        top_margin_ratio, bottom_margin_ratio = _detect_running_header_footer_margins(
            doc, sample_pnos, dominant_size
        )

        for pno in sample_pnos:
            page = doc[pno]
            page_h = page.rect.height
            cols, _ = detect_page_columns(page, page_h * top_margin_ratio, page_h * bottom_margin_ratio)
            col_detections.append(cols)
        dominant_cols = 2 if col_detections.count(2) > col_detections.count(1) else 1

        # 2.0 Detect and skip printed table-of-contents pages anywhere in the front matter
        # (and parse them into synthetic TOC entries when the PDF has no embedded outline)
        printed_toc_pnos: set = set()
        if use_embedded_toc:
            first_toc_pno = clean_toc_entries[0][2] - 1
            if first_toc_pno > start_pno:
                start_pno = first_toc_pno
        else:
            printed_toc_pnos, parsed_printed_toc = _find_and_parse_printed_toc(
                doc, start_pno, top_margin_ratio, bottom_margin_ratio, pua_map
            )
            if parsed_printed_toc:
                clean_toc_entries = parsed_printed_toc
                use_embedded_toc = True
                toc_from_printed = True
            while start_pno in printed_toc_pnos:
                start_pno += 1

        # 2.1 If title wasn't found in embedded PDF metadata or a title/credits page,
        # extract the visual title directly from the first narrative page's content.
        consumed_title_bboxes: List[Tuple[float, float, float, float]] = []
        if not has_content_title and start_pno < total_pages:
            first_pg_h = doc[start_pno].rect.height
            vis_title, vis_author, vis_bboxes = extract_opening_visual_title(
                doc[start_pno],
                dominant_size=dominant_size,
                top_margin=first_pg_h * top_margin_ratio,
                bottom_margin=first_pg_h * bottom_margin_ratio,
            )
            if vis_title and not PART_REGEX.match(vis_title):
                title = clean_pdf_text_artifacts(vis_title, pua_map)
                if not HEADING_REGEX.search(title):
                    consumed_title_bboxes = vis_bboxes
            if vis_author and author == "Unknown Author":
                author = clean_pdf_text_artifacts(vis_author, pua_map)

        # 2.2 If author is still unknown, inspect consistent top running headers (e.g. author name on every page)
        if author == "Unknown Author" and start_pno < total_pages:
            header_author = _infer_author_from_running_headers(doc, start_pno, title, pua_map)
            if header_author:
                author = header_author

        # 3. Extract narrative pages (text lines + embedded content illustrations)
        raw_document_lines: List[Dict[str, Any]] = []
        all_footnotes: List[Dict[str, Any]] = []
        page_footnotes_map: Dict[int, List[Dict[str, Any]]] = {}
        extracted_images: List[Dict[str, Any]] = []

        for pno in range(start_pno, total_pages):
            if pno in printed_toc_pnos:
                continue
            page = doc[pno]
            page_w = page.rect.width
            page_h = page.rect.height
            p_num = pno + 1

            ordered_blocks, page_fns = extract_page_elements(
                page,
                col_mode=col_mode,
                dominant_font=dominant_font,
                dominant_size=dominant_size,
                top_margin=page_h * top_margin_ratio,
                bottom_margin=page_h * bottom_margin_ratio,
                page_num=p_num,
                pua_map=pua_map,
                image_collector=extracted_images,
            )

            # Absorb cross-page footnote continuations (smaller-font lines in lower band
            # overflowing from the previous page's last footnote before this page's notes)
            prev_fns = page_footnotes_map.get(p_num - 1)
            if prev_fns and ordered_blocks:
                kept_blocks = []
                cont_lines: List[str] = []
                for b in ordered_blocks:
                    if b.get("_is_content_image"):
                        kept_blocks.append(b)
                        continue
                    b_lines = b.get("lines", [])
                    bb = b.get("bbox", (0, 0, 0, 0))
                    if (
                        bb[1] >= page_h * 0.55
                        and b_lines
                        and all(
                            _line_dominant_size(l, dominant_size) < dominant_size - 0.7
                            and not _line_is_bold(l)
                            for l in b_lines
                        )
                        and _match_footnote_start(
                            clean_pdf_text_artifacts(
                                "".join(s["text"] for s in b_lines[0].get("spans", [])), pua_map
                            ).strip()
                        )
                        is None
                    ):
                        for l in b_lines:
                            lt = clean_pdf_text_artifacts(
                                "".join(s["text"] for s in l.get("spans", [])), pua_map
                            ).strip()
                            if lt:
                                cont_lines.append(lt)
                    else:
                        kept_blocks.append(b)
                if cont_lines:
                    prev_fns[-1]["text"] = _join_dehyphenated_lines([prev_fns[-1]["text"]] + cont_lines)
                    ordered_blocks = kept_blocks

            page_footnotes_map[p_num] = page_fns
            all_footnotes.extend(page_fns)

            # Compute per-column left/right margin baselines on this page
            col_x0s: Dict[int, List[float]] = {}
            col_x1s: Dict[int, List[float]] = {}
            for b in ordered_blocks:
                if b.get("_is_content_image"):
                    continue
                c_id = b.get("_col", 0)
                for line in b.get("lines", []):
                    lbbox = line.get("bbox", (0, 0, 0, 0))
                    if lbbox[2] - lbbox[0] > 40:
                        col_x0s.setdefault(c_id, []).append(round(lbbox[0]))
                        col_x1s.setdefault(c_id, []).append(round(lbbox[2]))

            col_bounds: Dict[int, Tuple[float, float]] = {}
            for c_id, xs in col_x0s.items():
                counts = Counter(xs)
                top_val, top_cnt = counts.most_common(1)[0]
                left_base = float(top_val) if top_cnt >= 2 else float(min(xs))
                right_base = float(max(col_x1s.get(c_id, [page_w])))
                col_bounds[c_id] = (left_base, right_base)

            page_lines: List[Dict[str, Any]] = []
            for b in ordered_blocks:
                if b.get("_is_content_image"):
                    bbox = b.get("bbox", (0, 0, 0, 0))
                    page_lines.append(
                        {
                            "is_image": True,
                            "rel_path": b["rel_path"],
                            "text": "",
                            "page": p_num,
                            "col": b.get("_col", 0),
                            "x0": bbox[0],
                            "x1": bbox[2],
                            "y0": bbox[1],
                            "y1": bbox[3],
                        }
                    )
                    continue

                c_id = b.get("_col", 0)
                col_left_x, col_right_x = col_bounds.get(c_id, (0.0, page_w))
                col_w = max(col_right_x - col_left_x, page_w * 0.4)
                col_mid_x = (col_left_x + col_right_x) / 2.0

                for line in b.get("lines", []):
                    spans = line.get("spans", [])
                    if not spans:
                        continue
                    bbox = line.get("bbox", (0, 0, 0, 0))

                    # Skip consumed visual title lines on the opening page so title isn't duplicated
                    if pno == start_pno and consumed_title_bboxes and _bbox_matches_any(bbox, consumed_title_bboxes):
                        continue

                    line_text = clean_pdf_text_artifacts("".join(s["text"] for s in spans), pua_map)
                    first_span = spans[0]
                    font_name = first_span.get("font", "")
                    font_size = _line_dominant_size(line, dominant_size)
                    is_bold = _line_is_bold(line)

                    x0, y0, x1, y1 = bbox
                    line_w = x1 - x0
                    line_mid_x = (x0 + x1) / 2.0

                    is_indented = (x0 - col_left_x) > 6.0
                    is_centered = (
                        line_w < col_w * 0.94
                        and abs(line_mid_x - col_mid_x) < col_w * 0.12
                        and (x0 - col_left_x) > 6.0
                        and (col_right_x - x1) > 6.0
                    )

                    page_lines.append(
                        {
                            "text": line_text,
                            "raw_text": line_text,
                            "font": font_name,
                            "size": font_size,
                            "is_bold": is_bold,
                            "is_indented": is_indented,
                            "is_centered": is_centered,
                            "page": p_num,
                            "col": c_id,
                            "x0": x0,
                            "x1": x1,
                            "y0": y0,
                            "y1": y1,
                        }
                    )

            page_lines = _merge_drop_caps_in_page_lines(page_lines, dominant_size, col_bounds, page_w)
            raw_document_lines.extend(page_lines)

    language = detect_pdf_language(raw_document_lines)

    # 4. Segment document into chapters (preferring embedded PDF TOC when available)
    used_footnote_pages: set = set()

    def make_chapter_entry(cid: str, ctitle: str, cpart: str, clines: List[Dict[str, Any]]) -> Dict[str, Any]:
        blocks = _reassemble_blocks_with_pages(clines)
        cpages = {l["page"] for l in clines if "page" in l}
        cfns: List[Dict[str, Any]] = []
        for p in sorted(cpages):
            if p in page_footnotes_map and p not in used_footnote_pages:
                cfns.extend(page_footnotes_map[p])
                used_footnote_pages.add(p)
        return {
            "id": cid,
            "title": ctitle,
            "part": cpart,
            "blocks": blocks,
            "footnotes": cfns,
        }

    chapters: List[Dict[str, Any]] = []
    if use_embedded_toc:
        chapters = _segment_with_pdf_toc(
            clean_toc_entries,
            raw_document_lines,
            dominant_size,
            make_chapter_entry,
            allow_rolling_offset=toc_from_printed,
        )

    if not chapters:
        current_chap_title = ""
        current_part_title = ""
        current_chap_lines: List[Dict[str, Any]] = []
        chap_counter = 1
        line_idx = 0
        total_doc_lines = len(raw_document_lines)

        while line_idx < total_doc_lines:
            line_obj = raw_document_lines[line_idx]
            if line_obj.get("is_image"):
                current_chap_lines.append(line_obj)
                line_idx += 1
                continue
            t = line_obj["text"].strip()
            f = line_obj["font"]
            sz = line_obj["size"]
            bold_flag = bool(line_obj.get("is_bold", False))

            if is_heading_line(t, f, sz, dominant_size, is_bold_flag=bold_flag):
                heading_parts = [clean_pdf_text_artifacts(t, pua_map).strip()]
                last_head_y1 = line_obj.get("y1", 0.0)
                j = line_idx + 1

                # Merge wrapped continuation lines of the same heading (e.g. long bold chapter titles)
                while j < total_doc_lines and len(heading_parts) < 3:
                    nxt = raw_document_lines[j]
                    if nxt.get("is_image"):
                        break
                    if nxt.get("page") != line_obj.get("page") or nxt.get("col") != line_obj.get("col"):
                        break
                    nxt_t = clean_pdf_text_artifacts(nxt["text"], pua_map).strip()
                    if not nxt_t or len(nxt_t) > 85:
                        break
                    nxt_sz = nxt.get("size", dominant_size)
                    nxt_bold = bool(nxt.get("is_bold", False))
                    v_gap = nxt.get("y0", 0.0) - last_head_y1
                    if (
                        nxt_bold == bold_flag
                        and abs(nxt_sz - sz) <= 1.2
                        and v_gap <= max(sz, dominant_size) * 0.65
                        and not is_heading_line(nxt_t, nxt.get("font", ""), nxt_sz, dominant_size, is_bold_flag=nxt_bold)
                        and not nxt_t.endswith(".")
                        and not re.search(r"\.\s+[A-ZÁÉÍÓÚÑ]", nxt_t)
                    ):
                        heading_parts.append(nxt_t)
                        last_head_y1 = nxt.get("y1", last_head_y1)
                        j += 1
                    else:
                        break

                clean_head = _join_dehyphenated_lines(heading_parts)
                line_idx = j

                # Top-level Part banner (e.g., "PART ONE. PHILOSOPHY")
                if PART_REGEX.match(clean_head):
                    if current_chap_lines:
                        if current_chap_title:
                            chapters.append(
                                make_chapter_entry(
                                    f"chap_{chap_counter:02d}",
                                    current_chap_title,
                                    current_part_title,
                                    current_chap_lines,
                                )
                            )
                            chap_counter += 1
                        current_chap_lines = []
                    current_part_title = clean_head
                    current_chap_title = ""
                    continue

                if current_chap_lines:
                    if current_chap_title:
                        chapters.append(
                            make_chapter_entry(
                                f"chap_{chap_counter:02d}",
                                current_chap_title,
                                current_part_title,
                                current_chap_lines,
                            )
                        )
                        chap_counter += 1
                    else:
                        check_paras = reassemble_lines_and_dehyphenate(current_chap_lines)
                        if check_paras and len(" ".join(check_paras).strip()) > 120:
                            chapters.append(
                                make_chapter_entry(
                                    f"chap_{chap_counter:02d}",
                                    "Prologue",
                                    current_part_title,
                                    current_chap_lines,
                                )
                            )
                            chap_counter += 1
                    current_chap_lines = []

                current_chap_title = clean_head
            else:
                current_chap_lines.append(line_obj)
                line_idx += 1

        if current_chap_lines:
            if current_chap_title:
                trailing_title = current_chap_title
            elif not chapters:
                trailing_title = title
            elif current_part_title:
                trailing_title = current_part_title
            else:
                trailing_title = title

            chapters.append(
                make_chapter_entry(
                    f"chap_{chap_counter:02d}",
                    trailing_title,
                    current_part_title,
                    current_chap_lines,
                )
            )

    if not chapters:
        chapters.append(make_chapter_entry("chap_01", title, "", raw_document_lines))

    # 5. Format chapter XHTML bodies (with inline <figure> images and linked footnotes)
    caption_re = re.compile(r"^(?:\d{1,3}\.\s+|(?:Fig(?:ure)?|Plate|Photo|Illustration)\s*\d*[\.:]\s*)", re.I)
    structured_chapters = []
    total_footnotes_linked = 0

    for chap in chapters:
        paras_html = []
        chap_fns = _assign_chapter_footnote_uids(chap.get("footnotes", []))
        chap_linked_refs: set = set()
        chap_subheadings: List[Dict[str, str]] = []
        sub_counter = 0
        need_no_indent = True
        chap_blocks = chap["blocks"]
        b_idx = 0

        while b_idx < len(chap_blocks):
            blk = chap_blocks[b_idx]
            b_type = blk["type"]
            b_text = blk["text"]
            b_pages = blk.get("pages") or set()

            if b_type == "image":
                rel_path = html_escape(blk["rel_path"], quote=True)
                caption_html = ""
                alt_text = ""
                # Pair immediately following short numbered caption with the figure
                if b_idx + 1 < len(chap_blocks) and chap_blocks[b_idx + 1]["type"] == "p":
                    cand_cap = chap_blocks[b_idx + 1]["text"].strip()
                    if len(cand_cap) <= 240 and caption_re.match(cand_cap):
                        safe_cap = html_escape(cand_cap, quote=False)
                        alt_text = html_escape(cand_cap, quote=True)
                        caption_html = f"\n  <figcaption>{safe_cap}</figcaption>"
                        b_idx += 1
                paras_html.append(f'<figure>\n  <img src="{rel_path}" alt="{alt_text}" />{caption_html}\n</figure>')
                need_no_indent = True
                b_idx += 1
                continue

            if b_type == "subtitle":
                escaped_sub = html_escape(b_text, quote=False)
                linked_sub = link_footnotes_in_text(
                    escaped_sub, chap_fns, linked_set=chap_linked_refs, pages=b_pages
                )
                clean_toc_sub = re.sub(r"[\*†‡§]+$", "", b_text).strip()
                is_roman_only = bool(re.match(r"^[IVXLCDM]{1,6}\.?$", clean_toc_sub))
                if not is_roman_only and len(clean_toc_sub) >= 3:
                    sub_counter += 1
                    sub_id = f"sub-{sub_counter}"
                    chap_subheadings.append({"id": sub_id, "title": clean_toc_sub})
                    paras_html.append(f'<h2 id="{sub_id}" class="section-subtitle">{linked_sub}</h2>')
                else:
                    paras_html.append(f'<h2 class="section-subtitle">{linked_sub}</h2>')
                need_no_indent = True
                b_idx += 1
                continue

            if b_type == "asterism":
                paras_html.append('<p class="asterism">* * *</p>')
                need_no_indent = True
                b_idx += 1
                continue

            escaped_p = html_escape(b_text, quote=False)
            linked_p = link_footnotes_in_text(
                escaped_p, chap_fns, linked_set=chap_linked_refs, pages=b_pages
            )

            if need_no_indent or b_idx == 0:
                p_class = ' class="no-indent"'
                need_no_indent = False
            elif DATE_SIG_REGEX.match(b_text):
                p_class = ' class="signature-date"'
            elif b_text.startswith(("(", "[")) and len(b_text) < 40:
                p_class = ' class="signature-note"'
            else:
                p_class = ""

            paras_html.append(f"<p{p_class}>{linked_p}</p>")
            b_idx += 1

        total_footnotes_linked += len(chap_fns)

        footnotes_html = build_footnotes_section_html(chap_fns, linked_set=chap_linked_refs)
        full_chap_body = "\n".join(paras_html) + footnotes_html

        structured_chapters.append(
            {
                "id": chap["id"],
                "title": chap["title"],
                "part": chap.get("part", ""),
                "subheadings": chap_subheadings,
                "html_body": full_chap_body,
                "footnotes_count": len(chap_fns),
            }
        )

    # Append any unassigned residual footnotes only when not using structured multi-part TOC
    residual_fns = [fn for fn in all_footnotes if fn.get("page") not in used_footnote_pages]
    if residual_fns and structured_chapters and not use_embedded_toc:
        assigned_res = _assign_chapter_footnote_uids(residual_fns)
        residual_html = build_footnotes_section_html(assigned_res)
        structured_chapters[-1]["html_body"] += residual_html
        structured_chapters[-1]["footnotes_count"] += len(assigned_res)
        total_footnotes_linked += len(assigned_res)

    return {
        "title": title,
        "author": author,
        "language": language,
        "edition_info": edition_info,
        "total_pages": total_pages,
        "detected_col_mode": f"{dominant_cols} column{'s' if dominant_cols > 1 else ''}",
        "dominant_cols": dominant_cols,
        "chapters_count": len(structured_chapters),
        "total_footnotes": total_footnotes_linked,
        "images": extracted_images,
        "images_count": len(extracted_images),
        "chapters": structured_chapters,
        "cover_image_bytes": cover_image_bytes,
        "cover_is_full": cover_is_full,
        "has_cover_image": cover_image_bytes is not None,
    }
