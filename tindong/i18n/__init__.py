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

LANGS = (("vi", "Tiếng Việt"), ("en", "English"), ("es", "Español"), ("fr", "Français"), ("pt", "Português"),
         ("zh", "中文（简体）"))
CODES = tuple(c for c, _n in LANGS)
FALLBACK = "en"
P = "tdo_"                       # Qt property prefix: original (Vietnamese) text of a widget part
HERE = os.path.dirname(os.path.abspath(__file__))
_SUFFIX = re.compile(r"(\s*(?:…|\.\.\.|:|：|▾|▸)\s*)$")
_PREFIX = re.compile(r"^(\s*(?:[✔✖✓✗•▸▶►·★☆⚠●○■□▪\-–]\s+)?)")
_VI = re.compile(r"[À-ỹĐđ]")
_VI_LAT = re.compile(r"[ăđơưĂĐƠƯĩũĨŨ\u1EA0-\u1EF9]")     # letters only Vietnamese uses (é, ç, ñ, â, ê, ô… are es/fr/pt too)


def _vi_left(text: str, chain: tuple) -> list:
    """Vietnamese letters left in a translation — for es / fr / pt only the letters no other language uses."""
    rx = _VI_LAT if chain and chain[0] in ("es", "fr", "pt") else _VI
    return rx.findall(text.replace("Forest and Parcel Toolkit", ""))
_LETTER = re.compile(r"[A-Za-zÀ-ỹĐđ]")
_EDGE = re.compile(r"^[\s,;·—–，；、]+|[\s,;·—–…:，；、：]+$")   # also full-width marks of zh translations
_EDGE_T = re.compile(r"^[\s,;·—–，；、]+|[\s,;·—–，；、]+$")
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
    base = loc.split("_")[0]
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
    for w in list(_tracked):
        try:
            retranslate(w)
        except RuntimeError:
            pass
        except Exception as e:  # noqa: BLE001
            _note("i18n:set_lang/retranslate", e)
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
    if pm and pm.group(1) and len(pm.group(1)) < len(core):          # "★ Năm trồng (NAMTR)": mark kept as is
        r = _template(core[len(pm.group(1)):], chain, depth)
        if r is not None:
            return lead + pm.group(1) + r + trail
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
        return None
    _last_n[0] = best[1]
    return lead + best[0] + trail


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


def _fill(m, out: str, short: bool, chain: tuple, depth: int):
    vals = {}
    for k, v in m.groupdict().items():
        if v and _VI.search(v):
            if _SEG1.search(v.strip()) and _moved_tail(m, k, out):
                return None                 # the value runs on into the next sentence: not this template
            tv = None
            if depth < 4:
                tv = _one(v, chain, depth + 1)
                if tv is None and depth < 3 and (_SEG.search(v) or ", " in v) and (not short or len(v) <= 40):
                    tv = _pieces(v, chain, depth + 1)
                    if tv is not None and short and _vi_left(tv, chain):
                        tv = None                   # a short template needs its parts fully known
            if tv is not None and tv.strip() == v.strip():
                tv = None                           # "translated" to itself: nothing was known about it
            if tv is None and short:
                return None                 # "Lô {0}" against “Lô thử” (a layer name): not this template
            v = tv if tv is not None else v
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
    if out is None and "\n" in text:
        lines = text.split("\n")
        tl = [(_line(x, chain) if x.strip() and _VI.search(x) else x) for x in lines]
        if any(t is not None for t in tl):
            out = "\n".join(t if t is not None else x for t, x in zip(tl, lines))
    if out is None:
        out = _line(text, chain)
    if out is None:
        out = text
    if len(_cache) > 20000:
        _cache.clear()
    _cache[key] = out
    return out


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
def _orig(obj, key: str, cur):
    """Original (Vietnamese) text of a widget part: stored property, or the current text when the code changed it."""
    prop = P + key
    orig = obj.property(prop)
    if not isinstance(orig, str) or (cur != orig and all(cur != tr(orig, lg) for lg in CODES)):
        orig = cur
        obj.setProperty(prop, orig)
    return orig


def _swap(obj, key: str, getter, setter, lang: str) -> None:
    try:
        cur = getter()
    except RuntimeError:
        return
    if not isinstance(cur, str) or not cur.strip():
        return
    orig = _orig(obj, key, cur)
    new = orig if lang == "vi" else tr(orig, lang)
    if new != cur:
        setter(new)


def _wrap_setter(obj, name: str, key: str) -> None:
    """Translate future calls of obj.<name>(text, …) made from Python (dynamic labels, buttons, titles)."""
    try:
        base = getattr(type(obj), name)
    except AttributeError:
        return
    if getattr(obj, "_td_" + name, False):
        return

    def setter(*a, _o=obj, _m=base, _k=key, **kw):
        if a and isinstance(a[0], str):
            try:
                _o.setProperty(P + _k, a[0])
            except RuntimeError:
                return None
            a = (tr(a[0]),) + a[1:]
        return _m(_o, *a, **kw)

    try:
        setattr(obj, name, setter)
        setattr(obj, "_td_" + name, True)
    except (AttributeError, TypeError, RuntimeError):
        pass


def _wrap_getter(obj, name: str, key: str) -> None:
    """obj.<name>() called from Python returns the original text, so code comparing texts keeps working."""
    try:
        base = getattr(type(obj), name)
    except AttributeError:
        return
    if getattr(obj, "_td_g_" + name, False):
        return

    def getter(*a, _o=obj, _m=base, _k=key):
        cur = _m(_o, *a)
        try:
            orig = _o.property(P + _k)
        except RuntimeError:
            return cur
        if isinstance(orig, str) and isinstance(cur, str) and cur != orig and cur == tr(orig):
            return orig
        return cur

    try:
        setattr(obj, name, getter)
        setattr(obj, "_td_g_" + name, True)
    except (AttributeError, TypeError, RuntimeError):
        pass


def keep(obj) -> None:
    """Never translate this widget / action / combo (language names, user data)."""
    obj.setProperty(P + "keep", True)


def apply_action(a, lang: str | None = None) -> None:
    lang = lang or ui_lang()
    if a is None or a.isSeparator() or a.property(P + "keep"):
        return
    if lang == "vi" and a.property(P + "text") is None:
        return
    _swap(a, "text", a.text, a.setText, lang)
    _swap(a, "tip", a.toolTip, a.setToolTip, lang)
    _swap(a, "status", a.statusTip, a.setStatusTip, lang)
    m = a.menu()
    if m is not None:
        apply_menu(m, lang)
        hook_menu(m)


def apply_menu(menu, lang: str | None = None) -> None:
    lang = lang or ui_lang()
    if menu is None:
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


def _combo(cb, lang: str) -> None:
    """Translate the items of a combo box; Python code still reads the original texts (currentText, itemText…)."""
    from qgis.PyQt.QtCore import Qt

    if cb.isEditable() or cb.property(P + "keep"):
        return
    role = int(Qt.ItemDataRole.UserRole) + 1729
    base = type(cb)
    for i in range(cb.count()):
        cur = base.itemText(cb, i)
        orig = cb.itemData(i, role)
        if not isinstance(orig, str):
            orig = cur
            cb.setItemData(i, orig, role)
        new = orig if lang == "vi" else tr(orig, lang)
        if new != cur:
            base.setItemText(cb, i, new)
    if getattr(cb, "_td_combo", False):
        return
    cb._td_combo = True

    def orig_of(i, _cb=cb):
        v = _cb.itemData(i, role)
        return v if isinstance(v, str) else base.itemText(_cb, i)

    def add_item(*a, _cb=cb, **kw):
        # addItem(text, data=None) | addItem(icon, text, data=None)
        a = list(a)
        ti = 1 if a and not isinstance(a[0], str) else 0
        text = a[ti] if len(a) > ti else ""
        if isinstance(text, str):
            a[ti] = tr(text)
        base.addItem(_cb, *a, **kw)
        _cb.setItemData(_cb.count() - 1, text, role)

    def add_items(items, _cb=cb):
        for t in items:
            add_item(t)

    def insert_item(index, *a, _cb=cb, **kw):
        a = list(a)
        ti = 1 if a and not isinstance(a[0], str) else 0
        text = a[ti] if len(a) > ti else ""
        if isinstance(text, str):
            a[ti] = tr(text)
        base.insertItem(_cb, index, *a, **kw)
        idx = index if 0 <= index <= _cb.count() - 1 else _cb.count() - 1
        _cb.setItemData(idx, text, role)

    def set_item_text(i, text, _cb=cb):
        _cb.setItemData(i, text, role)
        base.setItemText(_cb, i, tr(text))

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


def apply_widget(w, lang: str | None = None) -> None:
    """Translate a dialog / dock / widget and every child; later text changes made by the code are translated too."""
    from qgis.PyQt.QtWidgets import (QAbstractButton, QAbstractSpinBox, QComboBox, QDockWidget, QGroupBox, QLabel,
                                     QLineEdit, QMenu, QTableWidget, QTabWidget, QToolButton, QTreeWidget, QWidget)

    lang = lang or ui_lang()
    if w is None:
        return
    if lang == "vi" and w.property(P + "done") is None:
        return
    w.setProperty(P + "done", True)
    try:
        _tracked.add(w)
    except TypeError:
        pass
    todo = [w] + list(w.findChildren(QWidget))
    for x in todo:
        try:
            if x.property(P + "keep"):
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
            if isinstance(x, QTableWidget):
                for c in range(x.columnCount()):
                    it = x.horizontalHeaderItem(c)
                    if it is not None:
                        _swap(x, f"hh{c}", it.text, it.setText, lang)
                        _swap(x, f"ht{c}", it.toolTip, it.setToolTip, lang)
                _wrap_setter(x, "setHorizontalHeaderLabels", "hhl")
                _patch_header_labels(x)
            if isinstance(x, QTreeWidget):
                hi = x.headerItem()
                if hi is not None:
                    for c in range(x.columnCount()):
                        _swap(x, f"th{c}", (lambda c=c, _h=hi: _h.text(c)), (lambda t, c=c, _h=hi: _h.setText(c, t)),
                              lang)
                _patch_header_labels(x, "setHeaderLabels")
            for a in x.actions():
                apply_action(a, lang)
        except RuntimeError:
            continue
        except Exception as e:  # noqa: BLE001 — translation must never break a dialog
            _note("i18n:apply_widget", e)
            continue


def _patch_header_labels(x, name: str = "setHorizontalHeaderLabels") -> None:
    if getattr(x, "_td_hdr_" + name, False):
        return
    base = getattr(type(x), name, None)
    if base is None:
        return

    def setter(labels, _x=x, _m=base):
        return _m(_x, [tr(t) if isinstance(t, str) else t for t in labels])

    try:
        setattr(x, name, setter)
        setattr(x, "_td_hdr_" + name, True)
    except (AttributeError, TypeError):
        pass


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
