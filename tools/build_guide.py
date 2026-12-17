"""User guide: guide-src/<lang>.txt → tindong/docs/guide_<lang>.html (one self-contained page per language).

Source format (UTF-8):
  % Title                      first "%" line
  % Subtitle                   second "%" line
  @anchor                      id of the next heading (the plugin's F1 buttons open guide_<lang>.html#anchor)
  ## Heading
  plain line                   one paragraph
  - item                       bullet (consecutive bullets form one list)
  **bold**, *italic*           inline marks

Every language must have the same anchors in the same order (checked).
"""
from __future__ import annotations

import html
import os
import re
import sys

LANGS = ["vi", "en", "es", "fr", "pt", "zh"]
NAMES = {"vi": "Tiếng Việt", "en": "English", "es": "Español", "fr": "Français", "pt": "Português", "zh": "中文"}
HTML_LANG = {"vi": "vi", "en": "en", "es": "es", "fr": "fr", "pt": "pt", "zh": "zh-Hans"}
WORDS = {
    "vi": ("Mục lục", "Về đầu trang", "Phiên bản", "Ngôn ngữ"),
    "en": ("Contents", "Back to top", "Version", "Language"),
    "es": ("Contenido", "Volver arriba", "Versión", "Idioma"),
    "fr": ("Sommaire", "Haut de page", "Version", "Langue"),
    "pt": ("Sumário", "Voltar ao topo", "Versão", "Idioma"),
    "zh": ("目录", "返回顶部", "版本", "语言"),
}

CSS = """
:root{--bg:#fbfaf6;--fg:#1d2a22;--mut:#5b6b60;--acc:#1f6b3a;--acc2:#c96a12;--line:#dde3da;--card:#ffffff}
@media (prefers-color-scheme:dark){:root{--bg:#141a16;--fg:#e4ebe5;--mut:#9fb0a4;--acc:#6fc48c;--acc2:#f0a04b;
--line:#2c3830;--card:#1b231e}}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.6 "Segoe UI",system-ui,-apple-system,"Noto Sans",
"Helvetica Neue",Arial,"Microsoft YaHei","PingFang SC",sans-serif}
header{border-bottom:3px solid var(--acc);background:var(--card)}
.wrap{max-width:900px;margin:0 auto;padding:0 20px}
header .wrap{padding-top:18px;padding-bottom:14px}
h1{margin:0 0 4px;font-size:1.7em;color:var(--acc)}
.sub{margin:0;color:var(--mut)}
nav.langs{margin-top:10px;font-size:.92em}
nav.langs a,nav.langs b{display:inline-block;margin:2px 10px 2px 0}
nav.langs b{color:var(--acc2)}
a{color:var(--acc)}
a:hover{color:var(--acc2)}
.toc{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 18px;margin:22px 0}
.toc h2{margin:0 0 6px;font-size:1.05em;border:0;padding:0}
.toc ol{margin:0;padding-left:1.4em;columns:2;column-gap:28px}
.toc li{break-inside:avoid;margin:1px 0}
section{padding-top:6px}
h2{font-size:1.28em;margin:28px 0 8px;padding-bottom:4px;border-bottom:1px solid var(--line)}
p{margin:8px 0}
ul{margin:8px 0;padding-left:1.3em}
li{margin:4px 0}
.top{font-size:.85em;text-align:right;margin:6px 0 0}
footer{margin:36px 0 28px;padding-top:12px;border-top:1px solid var(--line);color:var(--mut);font-size:.9em}
@media (max-width:640px){.toc ol{columns:1}}
@media print{.toc,.top,nav.langs{display:none}body{background:#fff;color:#000}section{break-inside:avoid-page}}
"""


def inline(text: str) -> str:
    s = html.escape(text, quote=False)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", s)
    return s


def parse(path: str):
    """→ (title, subtitle, [(anchor, heading, [blocks])]); block = ("p", text) | ("ul", [items])."""
    title = sub = ""
    sections = []
    anchor = None
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.startswith("% "):
            if not title:
                title = line[2:].strip()
            else:
                sub = line[2:].strip()
        elif line.startswith("@"):
            anchor = line[1:].strip()
        elif line.startswith("## "):
            if not anchor:
                raise ValueError(f"{path}: heading without @anchor: {line}")
            sections.append((anchor, line[3:].strip(), []))
            anchor = None
        elif not sections:
            raise ValueError(f"{path}: text before the first heading: {line}")
        elif line.startswith("- "):
            blocks = sections[-1][2]
            if blocks and blocks[-1][0] == "ul":
                blocks[-1][1].append(line[2:].strip())
            else:
                blocks.append(("ul", [line[2:].strip()]))
        else:
            sections[-1][2].append(("p", line.strip()))
    return title, sub, sections


def render(lang: str, title: str, sub: str, sections, version: str) -> str:
    toc_t, top_t, ver_t, lang_t = WORDS[lang]
    langs = []
    for code in LANGS:
        if code == lang:
            langs.append(f"<b>{html.escape(NAMES[code])}</b>")
        else:
            langs.append(f'<a href="guide_{code}.html" hreflang="{HTML_LANG[code]}">{html.escape(NAMES[code])}</a>')
    out = [
        "<!DOCTYPE html>",
        f'<html lang="{HTML_LANG[lang]}">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{html.escape(title)}</title>",
        f"<style>{CSS.strip()}</style>",
        "</head>",
        '<body id="top">',
        '<header><div class="wrap">',
        f"<h1>{html.escape(title)}</h1>",
        f'<p class="sub">{inline(sub)}</p>' if sub else "",
        f'<nav class="langs" aria-label="{html.escape(lang_t)}">{" ".join(langs)}</nav>',
        "</div></header>",
        '<main class="wrap">',
        f'<div class="toc"><h2>{html.escape(toc_t)}</h2><ol>',
    ]
    for anchor, heading, _b in sections:
        out.append(f'<li><a href="#{anchor}">{html.escape(heading)}</a></li>')
    out.append("</ol></div>")
    for anchor, heading, blocks in sections:
        out.append(f'<section id="{anchor}">')
        out.append(f"<h2>{html.escape(heading)}</h2>")
        for kind, val in blocks:
            if kind == "p":
                out.append(f"<p>{inline(val)}</p>")
            else:
                out.append("<ul>" + "".join(f"<li>{inline(i)}</li>" for i in val) + "</ul>")
        out.append(f'<p class="top"><a href="#top">↑ {html.escape(top_t)}</a></p>')
        out.append("</section>")
    out.append(f"<footer>Forest and Parcel Toolkit · {html.escape(ver_t)} {html.escape(version)}</footer>")
    out.append("</main>")
    out.append("</body>")
    out.append("</html>")
    return "\n".join(x for x in out if x) + "\n"


def build(src_dir: str, out_dir: str, version: str) -> list:
    """Write docs/guide_<lang>.html for every language; returns the list of written paths."""
    parsed = {lang: parse(os.path.join(src_dir, f"{lang}.txt")) for lang in LANGS}
    ref = [a for a, _h, _b in parsed["en"][2]]
    for lang, (_t, _s, secs) in parsed.items():
        got = [a for a, _h, _b in secs]
        if got != ref:
            missing = [a for a in ref if a not in got]
            extra = [a for a in got if a not in ref]
            raise ValueError(f"guide {lang}: anchors differ from en (missing {missing}, extra {extra})")
    os.makedirs(out_dir, exist_ok=True)
    written = []
    for lang, (t, s, secs) in parsed.items():
        p = os.path.join(out_dir, f"guide_{lang}.html")
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(render(lang, t, s, secs, version))
        written.append(p)
    return written


def anchors(src_dir: str) -> list:
    return [a for a, _h, _b in parse(os.path.join(src_dir, "en.txt"))[2]]


if __name__ == "__main__":
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(here, "tindong", "metadata.txt"), encoding="utf-8") as fh:
        ver = re.search(r"^version\s*=\s*(\S+)", fh.read(), re.M).group(1)
    for path in build(os.path.join(here, "guide-src"), os.path.join(here, "tindong", "docs"), ver):
        print(path, os.path.getsize(path))
