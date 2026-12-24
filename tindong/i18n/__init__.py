"""Multi-language user interface of Forest and Parcel Toolkit.

The source text in the code is Vietnamese. Catalogs i18n/<lang>.json map each Vietnamese text to the other languages:
  "cau": {Vietnamese text: translation}            exact texts
  "mau": [[Vietnamese template, translation], ...]  texts built at run time; {0}, {1}… stand for the variable parts
Text is translated where it is shown (menus, toolbars, dialogs, message boxes, message bar, task names), so values the
code works with (field names, keywords, settings) are never changed.

Language: Settings ▸ Language, or the Language menu. "auto" follows the language of QGIS; a language the plugin does
not have falls back to English. A text that has no translation in the chosen language is shown in English, and only
when English is missing too, in Vietnamese."""
from __future__ import annotations

import json
import os
import re
import weakref

from ..core.log import note as _note

LANGS = (("vi", "Tiếng Việt"), ("en", "English"), ("id", "Bahasa Indonesia"), ("ms", "Bahasa Melayu"),
         ("de", "Deutsch"), ("es", "Español"), ("fil", "Filipino"), ("fr", "Français"), ("it", "Italiano"),
         ("nl", "Nederlands"), ("pt", "Português"), ("th", "ไทย"), ("km", "ខ្មែរ"), ("lo", "ລາວ"), ("my", "မြန်မာ"),
         ("zh", "中文（简体）"))
# QGIS / system locale codes that name the same language under another code
ALIAS = {"tl": "fil", "fil": "fil", "in": "id", "ind": "id", "zsm": "ms", "msa": "ms", "khm": "km", "lao": "lo",
         "mya": "my", "bur": "my", "tha": "th", "nld": "nl", "dut": "nl", "deu": "de", "ger": "de", "ita": "it",
         "gsw": "de", "rm": "de", "lb": "de", "fy": "nl", "af": "nl"}
CODES = tuple(c for c, _n in LANGS)
FALLBACK = "en"
PARTIAL = ("km", "lo", "my")      # catalogs that cover the menus and main dialogs; English for the rest
P = "tdo_"                       # Qt property prefix: original (Vietnamese) text of a widget part
HERE = os.path.dirname(os.path.abspath(__file__))
_SUFFIX = re.compile(r"(\s*(?:…|\.\.\.|:|：|▾|▸)\s*)$")
_PREFIX = re.compile(r"^(\s*(?:[✔✖✓✗•▸▶►·★☆⚠●○■□▪\-–]\s+)?)")
# letters (and, in decomposed text, marks) of Vietnamese — not a code-point range: À-ỹ also holds Thai, Lao,
# Khmer and Myanmar letters, which made translations into those scripts look untranslated
_VI = re.compile("[ÀÁÂÃÈÉÊÌÍÒÓÔÕÙÚÝàáâãèéêìíòóôõùúýĂăĐđĨĩŨũƠơƯư\u0300\u0301\u0302\u0303\u0306\u0309\u031b\u0323"
                 "\u1ea0-\u1ef9]")
_VI_LAT = re.compile(r"[ăđơưĂĐƠƯĩũĨŨ\u1EA0-\u1EF9]")     # letters only Vietnamese uses (é, ç, ñ, â, ê, ô… are es/fr/pt too)


ACCENTED = ("es", "fr", "pt", "de", "nl", "it", "fil")    # languages whose own letters carry accents


def _vi_left(text: str, chain: tuple) -> list:
    """Vietnamese letters left in a translation — for es / fr / pt only the letters no other language uses."""
    rx = _VI_LAT if chain and chain[0] in ACCENTED else _VI
    return rx.findall(text.replace("Forest and Parcel Toolkit", ""))
_LETTER = re.compile(r"[A-Za-zÀ-ỹĐđ]")
_EDGE = re.compile(r"^[\s,;·—–，；、]+|[\s,;·—–…:，；、：]+$")   # also full-width marks of zh translations
_EDGE_T = re.compile(r"^[\s,;·—–，；、]+|[\s,;·—–…:，；、：]+$")   # như _EDGE: mẫu bỏ “…”, “:” ở cuối thì chữ cũng bỏ
_SHORT = 5                       # templates with fewer fixed letters ("Lô {0}") only match when the parts translate too
# pieces of a long text that are translated one by one when the whole text is not in the catalog
_SEG1 = re.compile(r"(\s*<br\s*/?>\s*|;\s+|(?<=[.!?…])\s+(?=[^\s\d]))")          # sentences
_SEG2 = re.compile(r"(\s+[—–·|/]\s+|(?<=\S):\s+|\s*→\s*)")                         # parts of a sentence
_SEG = re.compile(_SEG1.pattern[:-1] + "|" + _SEG2.pattern[1:])
_TAG = re.compile(r"(<[^<>]+>)")
_cats: dict = {}
_cache: dict = {}
_lang: str | None = None
_listeners: list = []
_tracked = weakref.WeakSet() if hasattr(weakref, "WeakSet") else set()


# ------------------------------------------------------------------------------------------------ language choice
def qgis_locale() -> str:
    """Language QGIS shows its own menus in (Settings ▸ Options ▸ General ▸ Override system locale)."""
    try:
        from qgis.core import QgsSettings
        from qgis.PyQt.QtCore import QLocale

        st = QgsSettings()
        ov = st.value("locale/overrideFlag", False)
        if str(ov).lower() in ("true", "1"):
            v = str(st.value("locale/userLocale", "") or "")
            if v:
                return v
        v = str(st.value("locale/userLocale", "") or "")
        return v or QLocale().name()
    except Exception as e:  # noqa: BLE001 — no QGIS (core tests)
        _note("i18n:qgis_locale", e)
        return "en"


def resolve(code: str | None) -> str:
    code = (code or "auto").strip()
    if code in CODES:
        return code
    loc = qgis_locale().replace("-", "_").lower()
    base = loc.split("_")[0].split(".")[0].split("@")[0]
    base = ALIAS.get(base, base)
    return base if base in CODES else FALLBACK


def chosen() -> str:
    """Setting as stored: "auto" or a language code."""
    try:
        from .. import settings as S

        v = str(S.opt("ui_lang") or "auto")
    except Exception as e:  # noqa: BLE001
        _note("i18n:chosen", e)
        v = "auto"
    return v if v in CODES or v == "auto" else "auto"


def ui_lang() -> str:
    global _lang
    if _lang is None:
        _lang = resolve(chosen())
    return _lang


def set_lang(code: str) -> str:
    """Store the choice ("auto" or a code), translate everything that is open, tell listeners. Returns the language."""
    global _lang
    try:
        from .. import settings as S

        S.set_opt("ui_lang", code if code in CODES else "auto")
    except Exception as e:  # noqa: BLE001
        _note("i18n:set_lang", e)
    _lang = resolve(code)
    _cache.clear()
    _one_cache.clear()
    _SWITCHING[0] += 1
    try:
        for w in list(_tracked):
            try:
                retranslate(w)
            except RuntimeError:
                pass
            except Exception as e:  # noqa: BLE001
                _note("i18n:set_lang/retranslate", e)
    finally:
        _SWITCHING[0] -= 1
    for fn in list(_listeners):
        try:
            fn(_lang)
        except Exception as e:  # noqa: BLE001
            _note("i18n:set_lang/listener", e)
    return _lang


def on_change(fn) -> None:
    if fn not in _listeners:
        _listeners.append(fn)


def off_change(fn) -> None:
    if fn in _listeners:
        _listeners.remove(fn)


def lang_name(code: str) -> str:
    return dict(LANGS).get(code, code)


# --------------------------------------------------------------------------------------------------------- numbers
# Number style of each interface language: (decimal mark, thousands mark). Digits stay 0-9 in every language.
NUM = {"vi": (",", "."), "en": (".", ","), "es": (",", "."), "fr": (",", "\u202f"), "pt": (",", "."),
       "zh": (".", ","), "de": (",", "."), "nl": (",", "."), "it": (",", "."), "id": (",", "."), "ms": (".", ","),
       "fil": (".", ","), "th": (".", ","), "km": (",", "."), "lo": (",", "."), "my": (".", ",")}
# Language argument of the QGIS expression format_number(): a locale that writes the marks above with digits 0-9
NUM_LOCALE = {"vi": "vi", "en": "en", "es": "es", "fr": "fr", "pt": "pt", "zh": "zh", "de": "de", "nl": "nl",
              "it": "it", "id": "id", "ms": "ms", "fil": "en", "th": "en", "km": "de", "lo": "de", "my": "en"}


def num_marks(lang: str | None = None) -> tuple:
    return NUM.get(lang or ui_lang(), (".", ","))


def comma_decimal(lang: str | None = None) -> bool:
    """The interface language writes decimals with a comma (1.234,5)."""
    return num_marks(lang)[0] == ","


def num_locale(lang: str | None = None) -> str:
    return NUM_LOCALE.get(lang or ui_lang(), "en")


def num(x, d: int = 0, group: bool = True, lang: str | None = None, strip: bool = False) -> str:
    """Number in the interface language's style: 1.234,5 (vi, de, es…) · 1,234.5 (en, zh, th…) · 1 234,5 (fr).
    strip: drop trailing zeros of the decimals (and the mark when nothing is left)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return str(x)
    dec, grp = num_marks(lang)
    s = f"{v:,.{max(0, int(d))}f}" if group else f"{v:.{max(0, int(d))}f}"
    if strip and "." in s:
        s = s.rstrip("0").rstrip(".")
    return s.replace(",", "\x00").replace(".", dec).replace("\x00", grp)


# Numbers in the plugin's source texts are written the Vietnamese way (1.234,5). Shown in another language they are
# rewritten in that language's style — only numbers written that way: "1.0.3", "18/12/2026", "105°30'" stay as they are.
_VI_NUM = re.compile(r"(?<![\w.,])(-?\d{1,3}(?:\.\d{3})+(?:,\d+)?|-?\d+,\d+)(?![\w]|[.,]\d)")


def loc_nums(text, lang: str | None = None):
    """Vietnamese-style numbers of a text (1.234,5) in the interface language's style (1,234.5 in English)."""
    if not isinstance(text, str) or not any(c.isdigit() for c in text):
        return text
    dec, grp = num_marks(lang)
    if (dec, grp) == (",", "."):
        return text

    def conv(m):
        t = m.group(1)
        ip, _c, fp = t.partition(",")
        ip = ip.replace(".", "\x00")
        return ip.replace("\x00", grp) + (dec + fp if fp else "")

    return _VI_NUM.sub(conv, text)


# ------------------------------------------------------------------------------------------------------- catalogs
def _load(lang: str) -> dict:
    if lang in _cats:
        return _cats[lang]
    cau, mau = {}, []
    for path in (os.path.join(HERE, f"{lang}.json"),):
        try:
            with open(path, encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            continue
        for k, v in (d.get("cau") or {}).items():
            if isinstance(v, str) and v.strip():
                cau[k] = v
        for item in d.get("mau") or []:
            if isinstance(item, list) and len(item) == 2 and all(isinstance(x, str) for x in item):
                # outer spaces and joining marks (", ", " · ") belong to the sentence the piece is added to
                src, dst = _EDGE.sub("", item[0]), _EDGE.sub("", item[1])
                rx = _template_rx(src)
                if rx is not None and dst:
                    fixed = re.split(r"\{\d+\}", src)
                    anchor = max(fixed, key=len)
                    letters = len(_LETTER.findall("".join(fixed)))
                    mau.append((rx, dst, len("".join(fixed)), letters, anchor))
    cau_n = {}
    for k, v in cau.items():
        kn = _EDGE.sub("", k)
        if kn and kn != k and kn not in cau and _VI.search(kn):
            cau_n.setdefault(kn, _EDGE.sub("", v))
    mau.sort(key=lambda t: -t[2])
    _cats[lang] = {"cau": cau, "cau_n": cau_n, "mau": mau}
    return _cats[lang]


def _template_rx(t: str):
    parts = re.split(r"(\{\d+\})", t)
    if len(parts) == 1:
        return None
    out, seen = [], set()
    for p in parts:
        m = re.fullmatch(r"\{(\d+)\}", p)
        if m:
            g = f"g{m.group(1)}"
            out.append(f"(?P={g})" if g in seen else f"(?P<{g}>.*?)")
            seen.add(g)
        elif p:
            out.append(re.escape(p))
    try:
        return re.compile("^" + "".join(out) + "$", re.S)
    except re.error:
        return None


def catalog(lang: str | None = None) -> dict:
    return _load(lang or ui_lang())["cau"]


def reload() -> None:
    _cats.clear()
    _cache.clear()
    _one_cache.clear()


# --------------------------------------------------------------------------------------------------- translating
def _exact1(text: str, cat: dict):
    cau = cat["cau"]
    hit = cau.get(text)
    if hit is not None:
        return hit
    amp = text.replace("&&", "&")
    if amp != text and amp in cau:
        return cau[amp].replace("&", "&&")
    m1, m2 = _PREFIX.match(text), _SUFFIX.search(text)
    pre = m1.group(1) if m1 else ""
    suf = m2.group(1) if m2 else ""
    core = text[len(pre): len(text) - len(suf) if suf else None]
    if core and core != text:
        hit = cau.get(core) or cau.get(core.strip())
        if hit is not None:
            return pre + hit + suf
    core = _EDGE.sub("", text)
    if core:
        hit = cat["cau_n"].get(core)
        if hit is not None:
            i = text.find(core)
            return text[:i] + hit + text[i + len(core):]
    return None


def _exact(text: str, cat: dict):
    """Catalog text; also with the first letter in the other case ("xanh lá…" written inside a sentence)."""
    hit = _exact1(text, cat)
    if hit is not None or not text[:1].isalpha():
        return hit
    if text[:1].islower():
        hit = _exact1(text[:1].upper() + text[1:], cat)
        if hit is not None and hit[:1].isupper() and not hit[:2].isupper():
            return hit[:1].lower() + hit[1:]
        return hit
    if not text[:2].isupper():
        hit = _exact1(text[:1].lower() + text[1:], cat)
        if hit is not None:
            return hit[:1].upper() + hit[1:]
    return None


def _chain(lang: str) -> tuple:
    return (lang,) if lang == FALLBACK else (lang, FALLBACK)


_one_cache: dict = {}


def _one(text: str, chain, depth: int = 0):
    """Exact catalog text, else a template whose variable parts are translated in turn (user data stays)."""
    if isinstance(chain, str):
        chain = _chain(chain)
    key = (chain, text, depth)
    if key in _one_cache:
        return _one_cache[key]
    res = None
    for lg in chain:
        res = _exact(text, _load(lg))
        if res is not None:
            break
    if res is None:
        res = _template(text, chain, depth)
    if len(_one_cache) > 20000:
        _one_cache.clear()
    _one_cache[key] = res
    return res


def _template(text: str, chain: tuple, depth: int):
    core = _EDGE_T.sub("", text)
    if not core:
        return None
    i = text.find(core)
    lead, trail = text[:i], text[i + len(core):]
    pm = _PREFIX.match(core)
    pre = None
    if pm and pm.group(1) and len(pm.group(1)) < len(core):          # "★ Năm trồng (NAMTR)": mark kept as is
        r = _template(core[len(pm.group(1)):], chain, depth)
        if r is not None:
            pre = lead + pm.group(1) + r + trail
            if not _vi_left(r, chain):
                return pre
            # "⚠ Trường {0} kiểu số: …" is a template of its own, with the mark: a part-match without it may be worse
    best = _template1(core, chain, depth)
    if core[:1].isupper() and not core[:2].isupper():
        r = _template1(core[:1].lower() + core[1:], chain, depth)       # "Đủ dòng…" written from "đủ dòng…"
        if r is not None and (best is None or r[1] > best[1]):
            best = (r[0][:1].upper() + r[0][1:], r[1])
    if core.endswith(".") and not core.endswith(".."):                  # full stop added after the template
        r = _template(core[:-1], chain, depth)
        if r is not None:
            n = _last_n[0]
            if best is None or n > best[1]:
                best = (r.rstrip() + ".", n)
    if best is None:
        return pre
    full = lead + best[0] + trail
    if pre is not None and len(_vi_left(pre, chain)) <= len(_vi_left(full, chain)):
        return pre
    _last_n[0] = best[1]
    return full


_last_n = [0]


def _template1(text: str, chain: tuple, depth: int):
    """(translation, length of the template's fixed text) of the template that fits best — the one that leaves the
    least Vietnamese, then the most specific — or None."""
    for lg in chain:
        best = None
        for rx, out, nfix, letters, anchor in _load(lg)["mau"]:
            if anchor and anchor not in text:
                continue
            if best is not None and best[2] == 0 and nfix < best[1]:
                break                               # sorted by fixed length: nothing better can follow
            m = rx.match(text)
            if m is None:
                continue
            res = _fill(m, out, letters < _SHORT, chain, depth)
            if res is None:
                continue
            left = len(_vi_left(res, chain))
            if best is None or (left, -nfix) < (best[2], -best[1]):
                best = (res, nfix, left)
        if best is not None:
            return best[0], best[1]
    return None


def _moved_tail(m, k: str, out: str) -> bool:
    """The value of {k} ends the source text, but the translation puts {k} before other words (zh: “比 {0} 更近时…”)."""
    if m.string[m.end(k):].strip(" .,;:!?…)\"'”’»"):
        return False
    return re.search(r"\{" + re.escape(k[1:]) + r"\}[\s.,;:!?…。，；：！？）)”’»]*$", out) is None


_QUOTES = {"“": "”", "«": "»", "‘": "’", '"': '"', "'": "'"}


_WORD = re.compile(r"[^\W\d_]+")
_VI_PLAIN = frozenset(("theo", "trong", "cho", "khi", "sau", "hoac"))    # common words with no Vietnamese mark


def _kept(src: str, out: str) -> int:
    """Words of the Vietnamese text still in a rendering of it — to choose between two renderings of one text. Counted
    from the source, so the accents of es / fr / nl… translations and English fallback pieces do not count; names the
    text quotes (layers, fields) stay in every rendering alike."""
    if src is out or src == out:
        return len(_WORD.findall(src))
    words = {w.lower() for w in _WORD.findall(src) if _VI.search(w) or w.lower() in _VI_PLAIN}
    if not words:
        return 0
    return sum(1 for w in _WORD.findall(out) if w.lower() in words)


def _quoted(m, k: str) -> bool:
    """{k} stands between quotes in the text (“{0}”, «{0}»): a name the user gave (layer, field, file) — data that
    stays as written, so even a short template (Đã tô “{0}” {1}.) may keep it untranslated."""
    s, a, b = m.string, m.start(k), m.end(k)
    return 0 < a and b < len(s) and _QUOTES.get(s[a - 1]) == s[b]


def _fill(m, out: str, short: bool, chain: tuple, depth: int):
    vals = {}
    for k, v in m.groupdict().items():
        if v and _VI.search(v):
            if _SEG1.search(v.strip()) and _moved_tail(m, k, out):
                return None                 # the value runs on into the next sentence: not this template
            tv = None
            if depth < 4:
                tv = _one(v, chain, depth + 1)
                if (tv is None or _kept(v, tv)) and depth < 3 and (_SEG.search(v) or ", " in v) \
                        and (not short or len(v) <= 40):
                    # several catalog texts joined ("“A” theo …; “B” theo …; 2 lớp khác tô viền"): piece by
                    # piece, when that leaves less Vietnamese than a template that swallowed the rest
                    tp = _pieces(v, chain, depth + 1)
                    if tp is not None and short and _vi_left(tp, chain):
                        tp = None                   # a short template needs its parts fully known
                    if tp is not None and (tv is None or _kept(v, tp) < _kept(v, tv)):
                        tv = tp
            if tv is not None and tv.strip() == v.strip():
                tv = None                           # "translated" to itself: nothing was known about it
            if tv is None and short and not _quoted(m, k):
                return None                 # "Lô {0}" against “Lô thử” (a layer name): not this template
            v = tv if tv is not None else v
        elif v:
            v = loc_nums(v, chain[0])       # a count, area, length… written the Vietnamese way
        vals[k[1:]] = v
    try:
        return re.sub(r"\{(\d+)\}", lambda mm: vals.get(mm.group(1), mm.group(0)), out)
    except re.error:
        return None


_SEG3 = re.compile(r"(,\s+)")


def _pieces(text: str, chain: tuple, depth: int = 0, level: int = 1):
    """Long text made of several catalog texts: translate the longest runs of sentences (". ", "; ", "<br>") that
    the catalog knows; a sentence it does not know part by part (" — ", " · ", " / ", ": "), and those parts clause by
    clause (", ": only when every clause is known). Pieces without a translation stay as written."""
    rx = (_SEG1, _SEG2, _SEG3)[level - 1]
    parts = rx.split(text)
    if len(parts) < 3:
        return _pieces(text, chain, depth, level + 1) if level < 3 else None
    segs, seps = parts[0::2], parts[1::2]
    out, changed, i, n = [], False, 0, len(segs)
    while i < n:
        got = None
        for j in range(n - 1, i, -1):                      # a run of pieces that is one catalog text
            chunk = segs[i] + "".join(seps[k] + segs[k + 1] for k in range(i, j))
            if (i, j) != (0, n - 1) and _VI.search(chunk):
                t = _one(chunk, chain[:1], depth + 1)       # a run: only in the chosen language (no English mix)
                if t is not None and not _vi_left(t, chain):
                    got = (j, t)                            # only a run translated through and through
                    break
        if got is None:
            p = segs[i]
            t = None
            if p.strip() and _VI.search(p):
                t = _one(p, chain, depth + 1)
                if t is None and level < 3:
                    t = _pieces(p, chain, depth + 1, level + 1)
                if t is None and "<" in p and depth < 2:
                    t = _markup(p, chain, depth + 1)
                if t is None and level == 3:
                    return None                             # a clause is unknown: leave the sentence whole
            got = (i, t)
        j, t = got
        orig = segs[i] + "".join(seps[k] + segs[k + 1] for k in range(i, j))
        if t is not None and t != orig:
            changed = True
            out.append(t)
        else:
            out.append(orig)
        if j < n - 1:
            out.append(seps[j])
        i = j + 1
    return "".join(out) if changed else None


def _markup(text: str, chain: tuple, depth: int = 0):
    """Rich text: translate the text between the tags."""
    parts = _TAG.split(text)
    if len(parts) < 3:
        return None
    out, changed = [], False
    for i, p in enumerate(parts):
        if i % 2 == 1 or not p.strip() or not _VI.search(p):
            out.append(p)
            continue
        lead = p[: len(p) - len(p.lstrip())]
        tail = p[len(p.rstrip()):]
        core = p.strip()
        t = _one(core, chain, depth + 1)
        if t is None and depth < 2:
            t = _pieces(core, chain, depth + 1)
        if t is not None:
            changed = True
            out.append(lead + t + tail)
        else:
            out.append(p)
    return "".join(out) if changed else None


def _line(text: str, chain: tuple):
    out = _one(text, chain)
    if out is None:
        out = _pieces(text, chain)
    if out is None and "<" in text:
        out = _markup(text, chain)
    return out


def _parts(text: str, chain: tuple):
    """A text the catalog does not hold whole: line by line, else piece by piece (rich text: between the tags)."""
    if "\n" in text:
        lines = text.split("\n")
        tl = [(_line(x, chain) if x.strip() and _VI.search(x) else x) for x in lines]
        if any(t is not None for t in tl):
            return "\n".join(t if t is not None else x for t, x in zip(tl, lines))
    out = _pieces(text, chain)
    if out is None and "<" in text:
        out = _markup(text, chain)
    return out


def tr(text, lang: str | None = None):
    """Text in the user's language: exact catalog text → template → line by line → piece by piece; a piece the
    chosen language lacks is shown in English, and only when English lacks it too, as written (Vietnamese)."""
    if not isinstance(text, str) or not text.strip():
        return text
    lang = lang or ui_lang()
    if lang == "vi" or not _VI.search(text):
        return text
    key = (lang, text)
    if key in _cache:
        return _cache[key]
    chain = _chain(lang)
    out = _one(text, chain)
    if out is None:
        out = _parts(text, chain)
    elif _kept(text, out):
        # a template caught the text but left words of it in Vietnamese ("Đối tượng {0}" against a sentence that
        # has its own templates piece by piece): line by line / piece by piece, when that leaves fewer
        alt = _parts(text, chain)
        if alt is not None and _kept(text, alt) < _kept(text, out):
            out = alt
    if out is None:
        out = text
    if lang in PARTIAL and lang != FALLBACK:
        # a language that covers the menus and main dialogs only: a text it knows in part is shown in English as a
        # whole when English knows more of it — no sentence of mixed scripts and Vietnamese
        k = _kept(text, out)
        if k:
            en = tr(text, FALLBACK)
            if _kept(text, en) < k:
                out = en
    if len(_cache) > 20000:
        _cache.clear()
    _cache[key] = out
    return out


def tr_label(text, lang: str | None = None):
    """A short label of the plugin's own that has no Vietnamese letter to be recognised by ("TK", "K"): its exact
    catalog text in the user's language, else in English, else as written. Labels with Vietnamese letters go
    through tr(). Not for user data: a value that happens to equal a catalog text would be translated."""
    if not isinstance(text, str) or not text.strip():
        return text
    lang = lang or ui_lang()
    if lang == "vi":
        return text
    if _VI.search(text):
        return tr(text, lang)
    for lg in _chain(lang):
        hit = _load(lg)["cau"].get(text)
        if hit is not None:
            return hit
    return text


def tr_filter(flt: str) -> str:
    """File-dialog filter "Bảng Excel (*.xlsx);;Mọi tệp (*)" → descriptions translated, patterns kept."""
    if not isinstance(flt, str) or not flt:
        return flt
    out = []
    for part in flt.split(";;"):
        m = re.match(r"^(.*?)(\s*\([^()]*\))\s*$", part)
        out.append(tr(m.group(1)) + m.group(2) if m else tr(part))
    return ";;".join(out)


def tr_report(text, lang: str | None = None):
    """Text in a report the plugin writes (Excel sheets of fixed reports): same language as the interface."""
    return tr(text, lang)


def report_sheets(sheets: list, lang: str | None = None) -> list:
    """Sheet names, column headers and catalog cells of fixed report sheets (core.xlsxw.Sheet) in the UI language."""
    lang = lang or ui_lang()
    if lang == "vi":
        return sheets
    from ..core import xlsxw as X

    out = []
    for sh in sheets:
        cols = [X.Col(tr(c.header, lang), c.kind, c.decimals, c.width) for c in sh.cols]
        rows = [[tr(v, lang) if isinstance(v, str) and _VI.search(v) else v for v in r] for r in sh.rows]
        out.append(X.Sheet(tr(sh.name, lang)[:31], cols, rows, sh.filter, list(getattr(sh, "images", []) or [])))
    return out


# --------------------------------------------------------------------------------------------- widgets, menus
# Every widget part the plugin translates keeps two Qt properties:
#   tdo_<part>    the original (Vietnamese) text the code set
#   tdo_s_<part>  the text the plugin last showed for it (the translation)
# A translation is never taken for an original: the translator sets texts while _SWAP is raised, and wrapped setters
# only store what the code itself passes. So switching vi → en → pt → zh → … always starts again from the original.
SHOWN = P + "s_"
_SWAP = [0]                      # > 0 while the translator (not the code) puts a text on a widget
_SWITCHING = [0]                 # > 0 while set_lang retranslates open windows (item views are redone only then)
_ROLE = []                       # item data roles: original text of an item, user-data prefix length


def _roles() -> tuple:
    if not _ROLE:
        from qgis.PyQt.QtCore import Qt

        base = int(Qt.ItemDataRole.UserRole)
        _ROLE.extend((base + 1729, base + 1730, base + 1731))
    return tuple(_ROLE)


def _is_tr(cur, orig) -> bool:
    """cur is what the plugin shows for the original text orig in one of the languages used in this session."""
    if not isinstance(cur, str) or not isinstance(orig, str):
        return False
    if cur == orig:
        return True
    if not _VI.search(orig):
        return False
    for lg in list(_cats):
        if lg != "vi" and cur == tr(orig, lg):
            return True
    return False


def _prop(obj, name):
    try:
        return obj.property(name)
    except RuntimeError:
        return None


def note_set(obj, key: str, t):
    """The code (or, while _SWAP is raised, the translator) shows text t on part `key` of obj: remember the original
    and return the text to show in the user's language."""
    if not isinstance(t, str):
        return t
    try:
        if _SWAP[0]:
            obj.setProperty(SHOWN + key, t)
            return t
        shown = tr(t)
        obj.setProperty(P + key, t)
        obj.setProperty(SHOWN + key, shown)
        return shown
    except RuntimeError:
        return t


def note_get(obj, key: str, cur):
    """Text as the code set it, when cur is what the plugin shows for it (code comparing texts keeps working)."""
    orig = _prop(obj, P + key)
    if isinstance(orig, str) and isinstance(cur, str) and cur != orig and \
            (cur == _prop(obj, SHOWN + key) or _is_tr(cur, orig)):
        return orig
    return cur


def _orig(obj, key: str, cur):
    """Original (Vietnamese) text of a widget part: the stored one while the widget shows it or one of its
    translations; else the code changed the text directly (Qt setter) and the shown text is the new original."""
    orig = _prop(obj, P + key)
    if isinstance(orig, str) and (cur == orig or cur == _prop(obj, SHOWN + key) or _is_tr(cur, orig)):
        return orig
    try:
        obj.setProperty(P + key, cur)
    except RuntimeError:
        pass
    return cur


def _swap(obj, key: str, getter, setter, lang: str) -> None:
    try:
        cur = getter()
    except RuntimeError:
        return
    if not isinstance(cur, str) or not cur.strip():
        return
    shown = _prop(obj, SHOWN + key)
    orig = _orig(obj, key, cur)
    new = orig if lang == "vi" else tr(orig, lang)
    if new == cur and (not isinstance(shown, str) or shown == new):
        return
    _SWAP[0] += 1
    try:
        setter(new)
    except RuntimeError:
        return
    finally:
        _SWAP[0] -= 1
    try:
        obj.setProperty(SHOWN + key, new)
    except RuntimeError:
        pass


def _shimmed(obj, name: str) -> bool:
    """The widget's own class already translates this method (i18n.qtx classes)."""
    return bool(getattr(getattr(type(obj), name, None), "_td_shim", False))


def _wrap_setter(obj, name: str, key: str) -> None:
    """Translate future calls of obj.<name>(text, …) made from Python (dynamic labels, buttons, titles)."""
    if getattr(obj, "_td_" + name, False) or _shimmed(obj, name):
        return
    base = getattr(type(obj), name, None)
    if base is None:
        return

    def setter(*a, _o=obj, _m=base, _k=key, **kw):
        if a and isinstance(a[0], str):
            a = (note_set(_o, _k, a[0]),) + a[1:]
        return _m(_o, *a, **kw)

    try:
        setattr(obj, name, setter)
        setattr(obj, "_td_" + name, True)
    except (AttributeError, TypeError, RuntimeError):
        pass


def _wrap_getter(obj, name: str, key: str) -> None:
    """obj.<name>() called from Python returns the original text, so code comparing texts keeps working."""
    if getattr(obj, "_td_g_" + name, False) or _shimmed(obj, name):
        return
    base = getattr(type(obj), name, None)
    if base is None:
        return

    def getter(*a, _o=obj, _m=base, _k=key):
        return note_get(_o, _k, _m(_o, *a))

    try:
        setattr(obj, name, getter)
        setattr(obj, "_td_g_" + name, True)
    except (AttributeError, TypeError, RuntimeError):
        pass


def keep(obj) -> None:
    """Never translate this widget / action / combo (language names, user data)."""
    obj.setProperty(P + "keep", True)


def _tip_from_text(a) -> bool:
    """The action shows the tooltip Qt makes from its text, which follows the text by itself. Stored as a tooltip of its own,
    a menu would show it, and draw a tag in a layer or field name as HTML."""
    from qgis.PyQt.QtWidgets import QAction

    return QAction.toolTip(a) == QAction(QAction.text(a), None).toolTip()


def apply_action(a, lang: str | None = None) -> None:
    lang = lang or ui_lang()
    if a is None or a.isSeparator() or a.property(P + "keep"):
        return
    if lang == "vi" and a.property(P + "text") is None:
        return
    _swap(a, "text", a.text, a.setText, lang)
    if not _tip_from_text(a):
        _swap(a, "tip", a.toolTip, a.setToolTip, lang)
    _swap(a, "status", a.statusTip, a.setStatusTip, lang)
    m = a.menu()
    if m is not None:
        apply_menu(m, lang)
        hook_menu(m)


def apply_menu(menu, lang: str | None = None) -> None:
    lang = lang or ui_lang()
    if menu is None or menu.property(P + "keep"):
        return
    if lang != "vi" or menu.property(P + "title") is not None:
        _swap(menu, "title", menu.title, menu.setTitle, lang)
    for a in menu.actions():
        if not a.isSeparator():
            apply_action(a, lang)


def hook_menu(menu) -> None:
    """Translate the menu every time it opens (items built on the fly are covered too)."""
    if menu is None or menu.property(P + "hooked"):
        return
    menu.setProperty(P + "hooked", True)
    menu.aboutToShow.connect(lambda m=menu: apply_menu(m))


# ------------------------------------------------------------------------------------ user data in lists and combos
def _layer_id(v) -> bool:
    if not isinstance(v, str) or not v:
        return False
    try:
        from qgis.core import QgsProject

        return QgsProject.instance().mapLayer(v) is not None
    except Exception as e:  # noqa: BLE001
        _note("i18n:_layer_id", e)
        return False


def _user_prefix(text, data) -> int:
    """How many leading characters of a list entry are user data (layer, field, value): -1 = all of it, 0 = none.
    The plugin lists layers as (name, layer id) and fields as (name, name); "XA (dữ liệu cá nhân)" with data "XA"
    keeps the name and translates the rest."""
    if not isinstance(text, str) or not isinstance(data, str) or not data:
        return 0
    if data == text or _layer_id(data):
        return -1
    if text.startswith(data) and not data[-1:].isspace():
        return len(data)
    return 0


def _tr_kept(orig: str, kept: int, lang: str) -> str:
    if lang == "vi" or kept < 0:
        return orig
    if kept > 0:
        return orig[:kept] + tr(orig[kept:], lang)
    return tr(orig, lang)


def _combo(cb, lang: str) -> None:
    """Translate the items of a combo box; Python code still reads the original texts (currentText, itemText…).
    Items holding user data (layers, fields, values) stay as they are."""
    if cb.isEditable() or cb.property(P + "keep") or type(cb).__name__.startswith("Qgs"):
        return
    r_orig, r_kept, _r3 = _roles()
    base = type(cb)
    for i in range(cb.count()):
        cur = base.itemText(cb, i)
        orig = cb.itemData(i, r_orig)
        kept = cb.itemData(i, r_kept)
        if not isinstance(orig, str):
            orig = cur
            kept = _user_prefix(cur, cb.itemData(i))
            cb.setItemData(i, orig, r_orig)
            cb.setItemData(i, kept, r_kept)
        new = _tr_kept(orig, int(kept or 0), lang)
        if new != cur:
            base.setItemText(cb, i, new)
    if getattr(cb, "_td_combo", False):
        return
    cb._td_combo = True

    def orig_of(i, _cb=cb):
        v = _cb.itemData(i, r_orig)
        return v if isinstance(v, str) else base.itemText(_cb, i)

    def _mark(i, text, data, _cb=cb):
        _cb.setItemData(i, text, r_orig)
        _cb.setItemData(i, _user_prefix(text, data), r_kept)

    def add_item(*a, _cb=cb, **kw):
        # addItem(text, data=None) | addItem(icon, text, data=None)
        a = list(a)
        ti = 1 if a and not isinstance(a[0], str) else 0
        text = a[ti] if len(a) > ti else ""
        data = a[ti + 1] if len(a) > ti + 1 else kw.get("userData")
        if isinstance(text, str):
            a[ti] = _tr_kept(text, _user_prefix(text, data), ui_lang())
        base.addItem(_cb, *a, **kw)
        if isinstance(text, str):
            _mark(_cb.count() - 1, text, data)

    def add_items(items, _cb=cb):
        for t in items:
            add_item(t)

    def insert_item(index, *a, _cb=cb, **kw):
        a = list(a)
        ti = 1 if a and not isinstance(a[0], str) else 0
        text = a[ti] if len(a) > ti else ""
        data = a[ti + 1] if len(a) > ti + 1 else kw.get("userData")
        if isinstance(text, str):
            a[ti] = _tr_kept(text, _user_prefix(text, data), ui_lang())
        base.insertItem(_cb, index, *a, **kw)
        idx = index if 0 <= index <= _cb.count() - 1 else _cb.count() - 1
        if isinstance(text, str):
            _mark(idx, text, data)

    def set_item_text(i, text, _cb=cb):
        data = _cb.itemData(i)
        _mark(i, text, data)
        base.setItemText(_cb, i, _tr_kept(text, _user_prefix(text, data), ui_lang()))

    def current_text(_cb=cb):
        i = _cb.currentIndex()
        return orig_of(i) if i >= 0 else base.currentText(_cb)

    def item_text(i, _cb=cb):
        return orig_of(i) if 0 <= i < _cb.count() else base.itemText(_cb, i)

    def find_text(text, *a, _cb=cb):
        for i in range(_cb.count()):
            if orig_of(i) == text:
                return i
        return base.findText(_cb, text, *a)

    def set_current_text(text, _cb=cb):
        i = find_text(text)
        if i >= 0:
            _cb.setCurrentIndex(i)
        else:
            base.setCurrentText(_cb, text)

    for name, fn in (("addItem", add_item), ("addItems", add_items), ("insertItem", insert_item),
                     ("setItemText", set_item_text), ("currentText", current_text), ("itemText", item_text),
                     ("findText", find_text), ("setCurrentText", set_current_text)):
        try:
            setattr(cb, name, fn)
        except (AttributeError, TypeError):
            pass


# -------------------------------------------------------------------------------------------- tree / table / list
def uitem(item, cols=None, keep_prefix: int = 0):
    """Mark the text of a tree / table / list item as interface text: shown in the user's language now and translated
    again when the language changes. Items the code does not mark (layer names, field values…) are never touched.
    cols: columns of a tree item (default all). keep_prefix: leading characters that are user data."""
    if item is None:
        return item
    r_orig, r_kept, _r3 = _roles()
    lang = ui_lang()
    try:
        if hasattr(item, "columnCount"):                     # QTreeWidgetItem
            for c in (cols if cols is not None else range(item.columnCount())):
                t = item.text(c)
                if isinstance(t, str) and t:
                    item.setData(c, r_orig, t)
                    item.setData(c, r_kept, keep_prefix)
                    item.setText(c, _tr_kept(t, keep_prefix, lang))
        else:                                                # QTableWidgetItem / QListWidgetItem
            t = item.text()
            if isinstance(t, str) and t:
                item.setData(r_orig, t)
                item.setData(r_kept, keep_prefix)
                item.setText(_tr_kept(t, keep_prefix, lang))
    except RuntimeError:
        pass
    return item


def uitem_text(item, col=None):
    """Original text of an item marked with uitem (its shown text otherwise)."""
    r_orig = _roles()[0]
    try:
        v = item.data(col, r_orig) if col is not None else item.data(r_orig)
        if isinstance(v, str):
            return v
        return item.text(col) if col is not None else item.text()
    except RuntimeError:
        return ""


def _redo_item(item, lang: str, col=None) -> None:
    r_orig, r_kept, _r3 = _roles()
    v = item.data(col, r_orig) if col is not None else item.data(r_orig)
    if not isinstance(v, str):
        return
    k = item.data(col, r_kept) if col is not None else item.data(r_kept)
    new = _tr_kept(v, int(k or 0), lang)
    cur = item.text(col) if col is not None else item.text()
    if new != cur:
        if col is not None:
            item.setText(col, new)
        else:
            item.setText(new)


def _items(x, lang: str) -> None:
    """Translate again the marked items of a tree / table / list widget (and its header items)."""
    from qgis.PyQt.QtWidgets import QListWidget, QTableWidget, QTreeWidget, QTreeWidgetItemIterator

    if isinstance(x, QTreeWidget):
        hi = x.headerItem()
        if hi is not None:
            for c in range(hi.columnCount()):
                _redo_item(hi, lang, c)
        it = QTreeWidgetItemIterator(x)
        while it.value() is not None:
            node = it.value()
            for c in range(node.columnCount()):
                _redo_item(node, lang, c)
            it += 1
    elif isinstance(x, QTableWidget):
        for c in range(x.columnCount()):
            h = x.horizontalHeaderItem(c)
            if h is not None:
                _redo_item(h, lang)
        for r in range(x.rowCount()):
            h = x.verticalHeaderItem(r)
            if h is not None:
                _redo_item(h, lang)
            for c in range(x.columnCount()):
                cell = x.item(r, c)
                if cell is not None:
                    _redo_item(cell, lang)
    elif isinstance(x, QListWidget):
        for i in range(x.count()):
            _redo_item(x.item(i), lang)


def _ui_headers(x) -> None:
    """Header labels the plugin sets are interface text (column titles)."""
    from qgis.PyQt.QtWidgets import QTableWidget, QTreeWidget

    if isinstance(x, QTableWidget):
        for c in range(x.columnCount()):
            h = x.horizontalHeaderItem(c)
            if h is not None and not isinstance(h.data(_roles()[0]), str):
                uitem(h)
    elif isinstance(x, QTreeWidget):
        hi = x.headerItem()
        if hi is not None:
            uitem(hi)


def _patch_headers(x) -> None:
    """setHorizontalHeaderLabels / setHeaderLabels / setHorizontalHeaderItem of the code: originals kept on the items."""
    from qgis.PyQt.QtWidgets import QTableWidget, QTreeWidget

    names = ("setHorizontalHeaderLabels", "setHorizontalHeaderItem") if isinstance(x, QTableWidget) else \
        ("setHeaderLabels", "setHeaderLabel") if isinstance(x, QTreeWidget) else ()
    for name in names:
        if getattr(x, "_td_hdr_" + name, False):
            continue
        base = getattr(type(x), name, None)
        if base is None:
            continue
        if name == "setHorizontalHeaderItem":
            def setter(col, item, _x=x, _m=base):
                if item is not None and not isinstance(item.data(_roles()[0]), str):
                    uitem(item)
                return _m(_x, col, item)
        else:
            def setter(labels, _x=x, _m=base):
                r = _m(_x, labels)
                for c in range(_x.columnCount()):
                    h = _x.horizontalHeaderItem(c) if isinstance(_x, QTableWidget) else None
                    if h is not None:
                        uitem(h)
                if isinstance(_x, QTreeWidget) and _x.headerItem() is not None:
                    uitem(_x.headerItem())
                return r
        try:
            setattr(x, name, setter)
            setattr(x, "_td_hdr_" + name, True)
        except (AttributeError, TypeError):
            pass


def apply_widget(w, lang: str | None = None) -> None:
    """Translate a dialog / dock / widget and every child; later text changes made by the code are translated too."""
    from qgis.PyQt.QtWidgets import (QAbstractButton, QAbstractSpinBox, QComboBox, QDockWidget, QGroupBox, QLabel,
                                     QLineEdit, QListWidget, QMenu, QTableWidget, QTabWidget, QToolButton,
                                     QTreeWidget, QWidget)

    lang = lang or ui_lang()
    if w is None:
        return
    if lang == "vi" and w.property(P + "done") is None:
        return
    first = w.property(P + "done") is None
    w.setProperty(P + "done", True)
    try:
        _tracked.add(w)
    except TypeError:
        pass
    todo = [w] + list(w.findChildren(QWidget))
    kept = set()
    for x in todo:
        try:
            if x.property(P + "keep"):
                kept.add(id(x))
                continue
            p = x.parentWidget()
            if p is not None and id(p) in kept:             # inside a kept widget (user data panel)
                kept.add(id(x))
                continue
            if x.isWindow() or isinstance(x, QDockWidget):
                _swap(x, "title", x.windowTitle, x.setWindowTitle, lang)
                _wrap_setter(x, "setWindowTitle", "title")
            _swap(x, "tip", x.toolTip, x.setToolTip, lang)
            _wrap_setter(x, "setToolTip", "tip")
            if isinstance(x, QLabel):
                _swap(x, "text", x.text, x.setText, lang)
                _wrap_setter(x, "setText", "text")
                _wrap_getter(x, "text", "text")
            elif isinstance(x, QAbstractButton):
                _swap(x, "text", x.text, x.setText, lang)
                _wrap_setter(x, "setText", "text")
                _wrap_getter(x, "text", "text")
                if isinstance(x, QToolButton) and x.menu() is not None:
                    apply_menu(x.menu(), lang)
                    hook_menu(x.menu())
                if isinstance(x, QToolButton) and x.defaultAction() is not None:
                    apply_action(x.defaultAction(), lang)
            elif isinstance(x, QGroupBox):
                _swap(x, "title", x.title, x.setTitle, lang)
                _wrap_setter(x, "setTitle", "title")
                _wrap_getter(x, "title", "title")
            elif isinstance(x, QLineEdit):
                _swap(x, "ph", x.placeholderText, x.setPlaceholderText, lang)
                _wrap_setter(x, "setPlaceholderText", "ph")
            elif isinstance(x, QAbstractSpinBox) and hasattr(x, "suffix"):
                _swap(x, "suf", x.suffix, x.setSuffix, lang)
                _wrap_setter(x, "setSuffix", "suf")
                _swap(x, "pre", x.prefix, x.setPrefix, lang)
                _wrap_setter(x, "setPrefix", "pre")
                _swap(x, "spec", x.specialValueText, x.setSpecialValueText, lang)
                _wrap_setter(x, "setSpecialValueText", "spec")
            elif isinstance(x, QComboBox):
                _combo(x, lang)
            elif isinstance(x, QMenu):
                apply_menu(x, lang)
                hook_menu(x)
            if isinstance(x, QTabWidget):
                for i in range(x.count()):
                    _swap(x, f"tab{i}", (lambda i=i, _x=x: _x.tabText(i)), (lambda t, i=i, _x=x: _x.setTabText(i, t)),
                          lang)
                    _swap(x, f"tabtip{i}", (lambda i=i, _x=x: _x.tabToolTip(i)),
                          (lambda t, i=i, _x=x: _x.setTabToolTip(i, t)), lang)
            if isinstance(x, (QTableWidget, QTreeWidget)):
                if first or x.property(P + "hdr") is None:
                    x.setProperty(P + "hdr", True)
                    _ui_headers(x)
                    _patch_headers(x)
            if isinstance(x, (QTableWidget, QTreeWidget, QListWidget)) and (_SWITCHING[0] or first):
                _items(x, lang)
            for a in x.actions():
                apply_action(a, lang)
        except RuntimeError:
            continue
        except Exception as e:  # noqa: BLE001 — translation must never break a dialog
            _note("i18n:apply_widget", e)
            continue


def retranslate(w) -> None:
    from qgis.PyQt.QtWidgets import QMenu, QWidget

    if isinstance(w, QMenu):
        apply_menu(w)
    elif isinstance(w, QWidget):
        apply_widget(w)
    elif hasattr(w, "isSeparator"):        # QAction
        apply_action(w)


def track(obj) -> None:
    """Keep translating this widget / menu when the language changes."""
    try:
        _tracked.add(obj)
    except TypeError:
        pass


# ------------------------------------------------------------------------------------------------- coverage, tools
def coverage(strings: list, lang: str) -> tuple[int, int, list]:
    """(texts with a translation, total, [texts without one]) — tests and the build use it."""
    miss = []
    for s in strings:
        if not isinstance(s, str) or not _VI.search(s):
            continue
        if _one(s, (lang,)) is None:
            miss.append(s)
    n = len([s for s in strings if isinstance(s, str) and _VI.search(s)])
    return n - len(miss), n, miss


def strings_of_widget(w) -> list:
    """Every static text of a dialog (for coverage checks)."""
    from qgis.PyQt.QtWidgets import QAbstractButton, QGroupBox, QLabel, QLineEdit, QTableWidget, QTabWidget, QWidget

    out = []
    for x in [w] + list(w.findChildren(QWidget)):
        vals = [x.windowTitle() if x.isWindow() else "", x.toolTip()]
        if isinstance(x, (QLabel, QAbstractButton)):
            vals.append(x.property(P + "text") or x.text())
        if isinstance(x, QGroupBox):
            vals.append(x.property(P + "title") or x.title())
        if isinstance(x, QLineEdit):
            vals.append(x.placeholderText())
        if isinstance(x, QTabWidget):
            vals += [x.tabText(i) for i in range(x.count())]
        if isinstance(x, QTableWidget):
            vals += [x.horizontalHeaderItem(c).text() for c in range(x.columnCount()) if x.horizontalHeaderItem(c)]
        out += [v for v in vals if isinstance(v, str) and v.strip() and _VI.search(v)]
    return list(dict.fromkeys(out))
