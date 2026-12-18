"""Parsing numbers as financial statements print them, and finding numbers in prose."""
from __future__ import annotations

import re

DASHES = {"—", "–", "-", "−", "‒", "―"}
# A statement cell: optional $, optional (, digits with thousands separators, optional decimals, optional ), optional %
CELL_RE = re.compile(r"^\(?\$?\(?-?\d{1,3}(?:,\d{3})*(?:\.\d+)?\)?%?\)?$|^\(?\$?\(?-?\d+(?:\.\d+)?\)?%?\)?$")
YEAR_RE = re.compile(r"^(19|20)\d{2}$")

SCALE_PATTERNS = [
    (re.compile(r"\bin\s+billions\b|\(billions\b|\bbillions\b", re.I), 1e9),
    (re.compile(r"\bin\s+millions\b|\(millions\b|\bmillions\b|\$\s*in\s+millions", re.I), 1e6),
    (re.compile(r"\bin\s+thousands\b|\(thousands\b|\bthousands\b|\$000s?\b", re.I), 1e3),
]

WORD_SCALE = {"thousand": 1e3, "k": 1e3, "million": 1e6, "mn": 1e6, "m": 1e6, "mm": 1e6,
              "billion": 1e9, "bn": 1e9, "b": 1e9, "trillion": 1e12}


def is_dash(tok: str) -> bool:
    return tok.strip() in DASHES


def parse_cell(tok: str) -> float | None:
    """'34,229' -> 34229; '(2,724)' -> -2724; '$' -> None; '—' -> 0.0 (a dash in a statement means nil)."""
    t = tok.strip()
    if is_dash(t):
        return 0.0
    if not CELL_RE.match(t) or not re.search(r"\d", t):
        return None
    neg = t.startswith("(") or t.endswith(")") or "-" in t.lstrip("($")[:1]
    num = re.sub(r"[^\d.]", "", t)
    if num.count(".") > 1 or not num:
        return None
    v = float(num)
    return -v if neg else v


def detect_scale(text: str) -> float:
    """Scale stated in a statement header: 'In millions, except per share data' -> 1e6."""
    for pat, s in SCALE_PATTERNS:
        if pat.search(text):
            return s
    return 1.0


# Amounts in prose: "$34.2 billion", "$1,234 million", "34,229", "12.5%", "(2,724)"
PROSE_NUM_RE = re.compile(
    r"(?P<neg>\()?(?P<cur>\$|USD\s?|€|£)?\s?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s?(?P<pct>%|percent\b|per cent\b)|\s?(?P<scale>trillion|billion|million|thousand|bn|mn|mm|[kmb])\b)?(?P<close>\))?",
    re.I)


def numbers_in_text(text: str, default_scale: float = 1.0) -> list[dict]:
    """
    Every number in a piece of prose with its scale and kind. Years (1900-2099 without
    currency or scale) and footnote-like single digits are tagged so they can be skipped.
    """
    out = []
    for m in PROSE_NUM_RE.finditer(text):
        st = m.start() + (len(m.group(0)) - len(m.group(0).lstrip()))
        before = text[st - 1] if st > 0 else " "
        sc0 = m.group("scale")
        if sc0 and len(sc0) == 1 and not m.group("cur"):
            continue                     # "3M", "5k": a single-letter scale needs a currency sign ("$3M")
        after = text[m.end()] if m.end() < len(text) else " "
        # part of a word or code: "3M", "10-K", "Q4", "FY22", "S&P 500" index names, footnote markers like "(1)"
        if before.isalpha() or (after.isalnum() and not m.group("scale") and not m.group("pct")) or \
                (before == "-" and st > 1 and text[st - 2].isalnum()) or \
                (after == "-" and m.end() + 1 < len(text) and text[m.end() + 1].isalpha()):
            continue
        raw = m.group(0).strip()
        num = float(m.group("num").replace(",", ""))
        is_pct = bool(m.group("pct"))
        sc = m.group("scale")
        scale = WORD_SCALE.get(sc.lower(), 1.0) if sc else 1.0
        neg = bool(m.group("neg") and m.group("close"))
        is_year = (not is_pct and not sc and not m.group("cur") and "," not in m.group("num")
                   and "." not in m.group("num") and 1900 <= num <= 2099)
        out.append({"raw": raw, "value": (-num if neg else num) * scale, "number": num, "scale": scale,
                    "percent": is_pct, "currency": bool(m.group("cur")), "year": is_year,
                    "start": m.start(), "end": m.end()})
    return out
