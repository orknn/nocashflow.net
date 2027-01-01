#!/usr/bin/env python3
"""
NoCashFlow · static site builder (bilingual)

Single source of truth for the shared chrome (head, ticker, nav, footer,
scripts). Per-page pieces live in content/:

    content/<lang>/<page>.html   body (between nav and footer)        [required]
    content/foot/<page>.html     page-specific tail scripts           [optional, lang-shared]
    content/head/<page>.html     page-specific extra <head> (e.g. <style>)  [optional]

English is emitted at the site root; Turkish under /tr/. A language's page is
built only when its body partial exists, so the live site is never broken
mid-migration.

    python3 build.py            # build everything that has a content partial
    python3 build.py --clean    # remove the generated /tr/ tree first

This builder changes structure (templating + i18n + a normalized head), never
the visual design — page bodies are reproduced byte-for-byte.
"""
import json
import math
import os
import re
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import quote as _uq
from html import escape as html_escape

ROOT = Path(__file__).parent
CONTENT = ROOT / "content"
SITE_URL = "https://nocashflow.net"
LANGS = ("en", "tr")

# Cloudflare Web Analytics is enabled via Cloudflare's Automatic Setup (the site
# is proxied through Cloudflare, which injects the beacon at the edge). No manual
# snippet here — adding one would double-count page views.

# One consolidated Google Fonts request (Fraunces display · Newsreader body ·
# IBM Plex Mono data) — replaces the extra render-blocking @import in site.css.
FONTS_URL = ("https://fonts.googleapis.com/css2"
             "?family=Fraunces:ital,opsz,SOFT,WONK,wght@0,9..144,0..100,0..1,300..900;1,9..144,0..100,0..1,300..900"
             "&family=Newsreader:ital,opsz,wght@0,6..72,300..600;1,6..72,300..500"
             "&family=Libre+Caslon+Display"
             "&family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,500;0,8..60,600;1,8..60,400"
             "&family=IBM+Plex+Mono:wght@400;500;600&display=swap")

# ── "Liquid" redesign (feat-liquid, LIQUID-REDESIGN-PLAN.md) ─────────────────
# Faz 5 (text pages) and Faz 3 (home) are on; data pages follow in Faz 6.
# Pages opt in one at a time: PAGES[key]["design"] = "liquid", or DESIGN_KINDS
# for the page families rendered outside PAGES (articles, FE essays, /now/).
# Broadsheet stays the default and its output is byte-identical to the
# pre-Liquid build; Liquid is applied as a post-pass in _apply_design().
# Preview without touching the registry:  NCF_LIQUID=index,article python3 build.py
#                                     or  NCF_LIQUID=all python3 build.py
LIQUID_FONTS_URL = ("https://fonts.googleapis.com/css2"
                    "?family=Bricolage+Grotesque:opsz,wght@12..96,300..700"
                    "&family=Geist+Mono:wght@400;500"
                    "&family=Instrument+Serif:ital@0;1&display=swap")
LIQUID_ASSET_V = "13"   # bump to bust caches when liquid.css / liquid.js change
DESIGN_KINDS = {"article": "liquid", "fe-essay": "liquid", "indicator": "liquid"}


def _design(kind):
    """'liquid' or 'broadsheet' for a PAGES key or a DESIGN_KINDS family."""
    env = {s.strip() for s in os.environ.get("NCF_LIQUID", "").split(",") if s.strip()}
    if "all" in env or kind in env:
        return "liquid"
    if kind in PAGES and PAGES[kind].get("design"):
        return PAGES[kind]["design"]
    return DESIGN_KINDS.get(kind, "broadsheet")


_BROADSHEET_ONLY = re.compile(
    r'<link rel="stylesheet" href="/(?:site|components|broadsheet)\.css"/>\n'
    r'|<div class="press-line"></div>')


def _apply_design(html, kind):
    """Swap the Broadsheet asset stack for Liquid on opted-in pages.

    Works on the finished document so the four head() variants (pages,
    articles, FE essays, indicators) need no Liquid branches of their own.
    Page-specific stylesheets (macro.css, dashboard.css, finance-eng.css …)
    are kept; Faz 6 replaces them.
    """
    if _design(kind) != "liquid":
        return html
    html = _lq_page_head(html)
    if '<html lang="tr">' in html:
        html = re.sub(r'(data-chg="fg"\s*>)([^<]+)<', lambda m: m[1] + _trl(m[2], "tr") + "<", html)
        html = _trnum_html(html)
        # English names inside uppercase labels: without lang="en" the Turkish
        # casing rule turns i into İ (ENGLİSH, BİTCOİN, LİNKEDİN)
        for dom_id in ("dsh-instruments", "dsh-wl-tabs"):
            html = html.replace(f'id="{dom_id}"', f'id="{dom_id}" lang="en"')
        html = html.replace('<div class="ic-k">BTC Funding Rate</div>', '<div class="ic-k" lang="en">BTC Funding Rate</div>')
        # FE code-exhibit captions are file / function names
        html = re.sub(r'<div class="cap">(<span>[^<]*(?:<b>[^<]*</b>)?[^<]*</span><span>exhibit</span>)',
                      r'<div class="cap" lang="en">\1', html)
    # legacy data tables → the Liquid table (calendar, macro "This week")
    html = re.sub(r'<table class="dtable([^"]*)">(.*?)</table>',
                  r'<div class="dt-wrap rv"><table class="dt dtable\1">\2</table></div>', html, flags=re.S)
    html = html.replace(f'<link href="{FONTS_URL}" rel="stylesheet"/>',
                        f'<link href="{LIQUID_FONTS_URL}" rel="stylesheet"/>\n'
                        f'<link rel="stylesheet" href="/liquid.css?v={LIQUID_ASSET_V}"/>', 1)
    html = _BROADSHEET_ONLY.sub("", html)
    # macro.css was retired in Faz 7 (liquid.css covers the macro page);
    # dashboard.css stays — the tape keeps its own layout on the variable bridge
    # JS present → let liquid.css hide entrance states (content stays visible without JS)
    html = html.replace('<meta charset="UTF-8"/>',
                        '<meta charset="UTF-8"/>\n'
                        "<script>document.documentElement.classList.add('js')</script>", 1)
    html = re.sub(r'<meta name="theme-color" content="[^"]*"/>',
                  '<meta name="theme-color" content="#ECEAE3"/>', html, count=1)
    # Finance Engineering keeps its Machine Room theme (decision #2): finance-eng.css
    # is scoped to body.bs.fe-matrix, so those pages keep .bs next to .lq and
    # liquid.css re-maps its own tokens for the room (nav/footer follow).
    if re.search(r'<body[^>]*\bclass="bs fe-matrix"', html):
        html = re.sub(r'(<body[^>]*\bclass=")bs fe-matrix', r"\1lq bs fe-matrix", html, count=1)
    else:
        html = re.sub(r'(<body[^>]*\bclass=")bs\b', r"\1lq", html, count=1)
    # app.js learned to stand down on body.lq — make sure Liquid pages never get a cached copy
    html = html.replace('<script src="/app.js?v=mx2"></script>', f'<script src="/app.js?v=lq{LIQUID_ASSET_V}"></script>', 1)
    html = html.replace("</body>", f'<script src="/liquid.js?v={LIQUID_ASSET_V}"></script>\n</body>', 1)
    return html


# After Hours theme — pre-paint decision (no flash): stored preference wins;
# otherwise dark between 21:00–07:00 local. ?theme=dark|light overrides + persists.
THEME_SCRIPT = (
    "<script>(function(){var d=document.documentElement;try{"
    "var q=new URLSearchParams(location.search).get('theme');"
    "if(q==='dark'||q==='light'){try{localStorage.setItem('ncf_theme',q);}catch(e){}}"
    "var t=null;try{t=localStorage.getItem('ncf_theme');}catch(e){}"
    "if(!t){var h=new Date().getHours();t=(h>=21||h<7)?'dark':'light';}"
    "if(t==='dark')d.setAttribute('data-theme','dark');}catch(e){}})();</script>"
)


def _mood():
    """Market mood from the VIX snapshot (equities): under 20 calm, 20-30 uneasy, over 30 stressed."""
    v = _vix_value()
    if v is None:
        return "neutral"
    return "calm" if v < 20 else ("neutral" if v <= 30 else "stress")


def _vix_value():
    try:
        return float(str(MARKET["instruments"]["vix"]["px"]).replace(",", ""))
    except Exception:
        return None


def _fg_value():
    try:
        d = MARKET["instruments"]["fg"]
        return int(d["px"]), d.get("chg", "")
    except Exception:
        return None, ""


MOOD_LABEL = {
    "en": {"stress": "stressed", "neutral": "uneasy", "calm": "calm"},
    "tr": {"stress": "stresli", "neutral": "tedirgin", "calm": "sakin"},
}


def _mood_line(lang):
    """One honest sentence in the footer: how the market feels today (real VIX)."""
    v = _vix_value()
    if v is None:
        return ""
    m = _mood()
    if lang == "en":
        txt = f"Today the market is {MOOD_LABEL['en'][m]} — VIX {v:.1f}."
    else:
        txt = f"Bugün piyasa {MOOD_LABEL['tr'][m]} — VIX {_trnum(f'{v:.1f}')}."
    return f'<div class="mood-line"><span class="mood-dot"></span>{txt}</div>'


def _mood_pill(lang):
    """Compact badge above the hero title — real VIX, mood-coloured."""
    v = _vix_value()
    if v is None:
        return ""
    m = _mood()
    head = "Market mood" if lang == "en" else "Piyasa modu"
    word = MOOD_LABEL[lang][m]
    return (f'<div class="mood-pill" data-m="{m}"><span class="mp-dot"></span>'
            f'<span class="mp-k">{head}</span>'
            f'<span class="mp-w">{word}</span>'
            f'<span class="mp-v">VIX {v:.1f}</span></div>')


# ── generative hero frieze: the real US yield curve, redrawn on every build ──
def hero_frieze(lang):
    curve = MACRO.get("curve") or []
    if len(curve) < 4:
        return ""
    # sized for the front-page graphic slot (~490px wide) so the SVG keeps its
    # aspect ratio and the mono labels render unsquashed at ~10px effective
    W, H, PAD = 560, 240, 40
    vals = [p["v"] for p in curve]
    mn, mx = min(vals), max(vals)
    rng = (mx - mn) or 1.0
    pts = []
    for i, p in enumerate(curve):
        x = PAD + i * (W - 2 * PAD) / (len(curve) - 1)
        y = H - 34 - ((p["v"] - mn) / rng) * (H - 70)
        pts.append((x, y, p["l"], p["v"]))

    # smooth path (Catmull-Rom → cubic bézier)
    def path_d(points):
        if len(points) < 3:
            return "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y, *_ in points)
        d = f"M{points[0][0]:.1f},{points[0][1]:.1f}"
        for i in range(len(points) - 1):
            p0 = points[max(i - 1, 0)]; p1 = points[i]
            p2 = points[i + 1]; p3 = points[min(i + 2, len(points) - 1)]
            c1x = p1[0] + (p2[0] - p0[0]) / 6; c1y = p1[1] + (p2[1] - p0[1]) / 6
            c2x = p2[0] - (p3[0] - p1[0]) / 6; c2y = p2[1] - (p3[1] - p1[1]) / 6
            d += f" C{c1x:.1f},{c1y:.1f} {c2x:.1f},{c2y:.1f} {p2[0]:.1f},{p2[1]:.1f}"
        return d

    d = path_d(pts)
    area = d + f" L{pts[-1][0]:.1f},{H - 26} L{pts[0][0]:.1f},{H - 26} Z"
    ticks = "".join(
        f'<g><circle cx="{x:.1f}" cy="{y:.1f}" r="2.6" class="hf-pt"/>'
        f'<text x="{x:.1f}" y="{H - 10}" class="hf-lbl">{l}</text>'
        f'<text x="{x:.1f}" y="{y - 9:.1f}" class="hf-val">{v:.2f}</text></g>'
        for x, y, l, v in pts)
    date = MACRO.get("us10y", {}).get("date", "")
    cap = (f"US Treasury yield curve · drawn {date} · FRED" if lang == "en"
           else f"ABD Hazine getiri eğrisi · {date} çizimi · FRED")
    return f"""
<!-- HERO FRIEZE — generated from data/macro.json at build time; the site redraws itself daily -->
<div class="hero-frieze" aria-hidden="true">
  <svg viewBox="0 0 {W} {H}" preserveAspectRatio="xMidYMid meet">
    <line x1="{PAD}" y1="{H - 26}" x2="{W - PAD}" y2="{H - 26}" class="hf-base"/>
    <path d="{area}" class="hf-area"/>
    <path d="{d}" class="hf-line"/>
    {ticks}
  </svg>
  <div class="hf-cap">{cap}</div>
</div>
"""


# ── article masthead frieze: same real yield-curve series as the hero, drawn
#   as a faint unlabeled line (no ticks/values) behind the article dateline ──
def mini_frieze():
    curve = MACRO.get("curve") or []
    if len(curve) < 4:
        return ""
    W, H, PAD = 800, 60, 8
    vals = [p["v"] for p in curve]
    mn, mx = min(vals), max(vals)
    rng = (mx - mn) or 1.0
    pts = [(PAD + i * (W - 2 * PAD) / (len(curve) - 1),
            H - 14 - ((p["v"] - mn) / rng) * (H - 24))
           for i, p in enumerate(curve)]
    d = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    return (f'<svg class="frieze-svg" viewBox="0 0 {W} {H}" preserveAspectRatio="none" aria-hidden="true">'
            f'<path d="{d}" fill="none" stroke="var(--amber)" stroke-width="1.6"/></svg>')


# ── Market Pulse signature chart: the real yield curve with proper axes ──────
def pulse_chart(lang):
    """Analytical yield-curve chart for the Market Pulse board (home, Broadsheet).
    Real data from data/macro.json; redrawn on every build. No fabricated series."""
    curve = MACRO.get("curve") or []
    if len(curve) < 4:
        return ""
    W, H = 1000, 300
    PL, PR, PT, PB = 52, 20, 26, 40
    vals = [p["v"] for p in curve]
    lo = math.floor(min(vals) * 4) / 4 - 0.05
    hi = math.ceil(max(vals) * 4) / 4 + 0.05
    rng = (hi - lo) or 1.0
    xs = lambda i: PL + i * (W - PL - PR) / (len(curve) - 1)
    ys = lambda v: PT + (hi - v) / rng * (H - PT - PB)
    # y gridlines / ticks
    grid = []
    steps = 4
    for k in range(steps + 1):
        v = lo + (hi - lo) * k / steps
        y = ys(v)
        grid.append(f'<line class="pc-grid" x1="{PL}" x2="{W-PR}" y1="{y:.1f}" y2="{y:.1f}"/>'
                    f'<text class="pc-yl" x="{PL-10}" y="{y+3:.1f}">{v:.2f}</text>')
    # line + points + tenor labels
    d = "M" + " L".join(f"{xs(i):.1f} {ys(p['v']):.1f}" for i, p in enumerate(curve))
    pts, last = [], len(curve) - 1
    for i, p in enumerate(curve):
        emph = ' pc-pt-last' if i == last else ''
        pts.append(f'<circle class="pc-pt{emph}" cx="{xs(i):.1f}" cy="{ys(p["v"]):.1f}" r="{3.6 if i==last else 2.8:.1f}"/>'
                   f'<text class="pc-xl" x="{xs(i):.1f}" y="{H-PB+20}">{p["l"]}</text>')
    # 2s10s spread annotation, computed from the real curve
    by_l = {p["l"]: p["v"] for p in curve}
    spr_txt = ""
    if "2Y" in by_l and "10Y" in by_l:
        bps = round((by_l["10Y"] - by_l["2Y"]) * 100)
        sign = "+" if bps >= 0 else ""
        word = ("steepening at the long end" if bps >= 0 else "still inverted")
        if lang != "en":
            word = ("uzun vadede dikleşiyor" if bps >= 0 else "hâlâ ters")
        lab = "2s10s spread" if lang == "en" else "2s10s farkı"
        spr_txt = (f'<div class="pc-annot"><span class="pc-annot-v">{sign}{bps} bps</span>'
                   f'<span class="pc-annot-k">{lab} · {word}</span></div>')
    date = MACRO.get("us10y", {}).get("date", "")
    title = "US Treasury yield curve" if lang == "en" else "ABD Hazine getiri eğrisi"
    src = (f"Source: FRED · drawn {date}" if lang == "en" else f"Kaynak: FRED · {date} çizimi")
    return f"""
<figure class="pc-fig">
  <figcaption class="pc-head">
    <span class="pc-title">{title}</span>
    <span class="pc-src">{src}</span>
  </figcaption>
  <svg class="pc-svg" viewBox="0 0 {W} {H}" preserveAspectRatio="xMidYMid meet" role="img" aria-label="{title}">
    {''.join(grid)}
    <path class="pc-line" d="{d}" fill="none"/>
    {''.join(pts)}
  </svg>
  {spr_txt}
</figure>"""


# ── bulletin-page aside: next high-impact events from the real calendar ─────
def inject_cal_brief(html, lang):
    if "<!--NCF:CAL_BRIEF-->" not in html:
        return html
    evs = [e for e in CALENDAR.get("events", []) if e.get("impact") == "high"][:3]
    if len(evs) < 3:
        evs += [e for e in CALENDAR.get("events", []) if e.get("impact") == "medium"][: 3 - len(evs)]
    items = []
    imp_lbl = {"high": ("High impact ⭐", "Yüksek etki ⭐"), "medium": ("Medium", "Orta")}
    for e in evs:
        wd = WEEKDAYS[lang][e["wd"]] if 0 <= e.get("wd", -1) <= 6 else ""
        imp = imp_lbl.get(e.get("impact"), ("", ""))[0 if lang == "en" else 1]
        sub = ""
        if e.get("prev", "—") != "—" or e.get("est", "—") != "—":
            pv = "Prev" if lang == "en" else "Önceki"
            cs = "Cons" if lang == "en" else "Beklenti"
            nf = _trnum if lang == "tr" else (lambda x: x)
            sub = f'<p>{pv} {nf(str(e.get("prev", "—")))} · {cs} {nf(str(e.get("est", "—")))}</p>'
        items.append(f'<div class="brief-item"><div class="t">{wd} {e.get("time", "")} · {imp}</div>'
                     f'<h4>{e.get("event", "")}</h4>{sub}</div>')
    return html.replace("<!--NCF:CAL_BRIEF-->", "\n          ".join(items))


# ── bulletin-page sample: honest auto note from the snapshot ─────────────────
def inject_snapshot_note(html, lang):
    if "<!--NCF:SNAP_NOTE-->" not in html:
        return html
    v = _vix_value() or 0
    stamp = _fmt_stamp(MARKET.get("asof", ""), lang)
    if lang == "en":
        txt = (f"Live snapshot as of {stamp}. VIX at {v:.1f}. "
               f'The full picture — calendar, Fed watch and the desk note — is in '
               f'<a href="/bulletins/daily/latest.en.html" target="_blank" rel="noopener">today\'s issue →</a>')
    else:
        txt = (f"Canlı görüntü, {stamp} itibarıyla. VIX {_trnum(f'{v:.1f}')}. "
               f'Tam resim — takvim, Fed takibi ve masa notu — '
               f'<a href="/bulletins/daily/latest.tr.html" target="_blank" rel="noopener">bugünkü sayıda →</a>')
    return html.replace("<!--NCF:SNAP_NOTE-->", txt)


# ── bulletin archive: every dated issue the pipeline has pushed ──────────────
def inject_archive(html, lang):
    if "<!--NCF:ARCHIVE-->" not in html:
        return html
    import glob as _g
    out = []
    for kind, title_en, title_tr in (("weekly", "Weekly Deep Dive", "Haftalık Derin Analiz"),
                                     ("daily", "Daily Pulse", "Günlük Nabız")):
        files = sorted(_g.glob(str(ROOT / "bulletins" / kind / "*.[et][nr].html")), reverse=True)
        dates = sorted({Path(f).name.rsplit(".", 2)[0] for f in files
                        if not Path(f).name.startswith("latest")}, reverse=True)
        if not dates:
            continue
        rows = []
        for ds in dates:
            other = "en" if lang == "tr" else "tr"
            rows.append(
                f'<li class="arch-row"><span class="arch-date">{ds}</span>'
                f'<span class="arch-links"><a href="/bulletins/{kind}/{ds}.{lang}.html" target="_blank" rel="noopener">'
                f'{"Read" if lang == "en" else "Oku"} →</a>'
                f'<a class="arch-alt" href="/bulletins/{kind}/{ds}.{other}.html" target="_blank" rel="noopener">{other.upper()}</a></span></li>')
        t = title_en if lang == "en" else title_tr
        out.append(f'<div class="section-header" style="margin-top:40px"><div class="section-title" style="font-size:22px">{t}</div>'
                   f'<div class="section-meta">{len(dates)} {"issues" if lang == "en" else "sayı"}</div></div>'
                   f'<ul class="arch-list">{"".join(rows)}</ul>')
    if not out:
        msg = "The archive starts filling up as issues are published." if lang == "en" \
            else "Arşiv, sayılar yayımlandıkça dolmaya başlayacak."
        out.append(f'<p class="muted" style="font-family:var(--mono);font-size:13px">{msg}</p>')
    return html.replace("<!--NCF:ARCHIVE-->", "\n".join(out))


# ── glossary tooltips: terms from sozluk, dotted-underlined in article prose ─
def _glossary_terms(lang):
    src = _read(f"{lang}/sozluk.html")
    return re.findall(r'<h3>(.*?)</h3><p>(.*?)</p>', src)


def gloss_wrap(prose, lang):
    """Wrap the first plain-text occurrence of each glossary term in a CSS-tooltip
    span. Operates on text tokens only (never inside tags/attributes/links)."""
    terms = sorted(_glossary_terms(lang), key=lambda t: -len(t[0]))
    if not terms:
        return prose
    tokens = re.split(r'(<[^>]+>)', prose)
    in_skip = 0
    done = set()
    for i, tok in enumerate(tokens):
        if tok.startswith("<"):
            low = tok.lower()
            if re.match(r'<(a|h\d|code)[\s>]', low):
                in_skip += 1
            elif re.match(r'</(a|h\d|code)>', low):
                in_skip = max(0, in_skip - 1)
            continue
        if in_skip or not tok.strip():
            continue
        for term, desc in terms:
            t_plain = re.sub(r'&amp;', '&', term)
            if t_plain in done:
                continue
            pat = re.compile(r'(?<![\w&])(' + re.escape(t_plain) + r')(?![\w;])')
            if pat.search(tok):
                d_attr = re.sub(r'<[^>]+>', '', desc).replace('"', '&quot;')
                tokens[i] = pat.sub(
                    lambda m: f'<span class="gloss" tabindex="0" data-gd="{d_attr}">{m.group(1)}</span>',
                    tok, count=1)
                tok = tokens[i]
                done.add(t_plain)
    return "".join(tokens)

# ── shared navigation (key, label_en, label_tr, href_en, href_tr) ────────────
NAV = [
    ("home",      "Home",      "Ana Sayfa", "/",                   "/tr/"),
    ("finance-eng", "Finance Engineering", "Finance Engineering", "/finance-engineering.html", "/tr/finance-engineering.html"),
    ("articles",  "Articles",  "Yazılar",   "/articles.html",      "/tr/yazilar.html"),
    ("macro",     "Macro",     "Makro",     "/macro.html",         "/tr/macro.html"),
    ("calendar",  "Calendar",  "Takvim",    "/calendar.html",      "/tr/takvim.html"),
    # not linked here: the dashboard (demo data) and the bulletin (on hold; Subscribe still points to its page)
    ("about",     "About",     "Hakkında",  "/about.html",         "/tr/hakkinda.html"),
]

SUBSCRIBE = {"en": ("Subscribe", "/bulletin_page.html"),
             "tr": ("Abone Ol",  "/tr/bulletin_page.html")}

FOOTER = {
    "en": {
        "brand_desc": "Finance engineering, costs and markets, by a finance controller. Sourced data, no fabrication.",
        "col_pages": "Pages", "col_content": "Content", "col_social": "Social",
        "l_home": "Home", "l_articles": "Articles", "l_macro": "Macro", "l_dashboard": "Dashboard",
        "l_bulletin": "Bulletin", "l_about": "About", "l_glossary": "Glossary",
        "l_email": "Email", "bottom_about": "About", "bottom_subscribe": "Subscribe",
        "l_privacy": "Privacy", "l_legal": "Legal Notice", "l_disclaimer": "Disclaimer",
        "l_archive": "Archive", "l_rss": "RSS", "l_indicators": "Live Indicators",
        "l_calendar": "Economic Calendar", "l_lab": "Numbers Lab", "l_widget": "Embed Widget",
        "disclaimer": "For information only, not investment advice. A personal, independent project, not affiliated with any employer.",
    },
    "tr": {
        "brand_desc": "Bir finansal kontrolörden finance engineering, maliyet ve piyasalar. Kaynaklı veri, uydurma yok.",
        "col_pages": "Sayfalar", "col_content": "İçerik", "col_social": "Sosyal",
        "l_home": "Ana Sayfa", "l_articles": "Yazılar", "l_macro": "Makro", "l_dashboard": "Panel",
        "l_bulletin": "Bülten", "l_about": "Hakkında", "l_glossary": "Sözlük",
        "l_email": "E-posta", "bottom_about": "Hakkında", "bottom_subscribe": "Abone Ol",
        "l_privacy": "Gizlilik", "l_legal": "Yasal Bildirim", "l_disclaimer": "Feragatname",
        "l_archive": "Arşiv", "l_rss": "RSS", "l_indicators": "Canlı Göstergeler",
        "l_calendar": "Ekonomik Takvim", "l_lab": "Rakam Laboratuvarı", "l_widget": "Widget Göm",
        "disclaimer": "Yalnızca bilgi amaçlıdır, yatırım tavsiyesi değildir. Kişisel ve bağımsız bir projedir, hiçbir işverenle bağlantısı yoktur.",
    },
}

def _flink(lang, en_href, tr_href):
    return en_href if lang == "en" else tr_href

# ── page registry ─────────────────────────────────────────────────────────────
# title/desc are reproduced verbatim from each live page. hakkinda & sozluk are
# still Turkish at root; the translation phase produces proper EN root + TR /tr/.
PAGES = {
    "index": {
        "nav_key": "home", "splash": True, "cursor": True, "design": "liquid",
        "paths": {"en": "/", "tr": "/tr/"},
        "out":   {"en": "index.html", "tr": "tr/index.html"},
        "title": {"en": "NoCashFlow — Finance Engineering &amp; Markets | Orkun Biçen",
                  "tr": "NoCashFlow — Finance Engineering &amp; Piyasalar | Orkun Biçen"},
        "desc":  {"en": "A finance controller in Barcelona writes about AI in finance teams, what things really cost, and the tools he builds. Plus macro and markets from primary data.",
                  "tr": "Barcelona'da bir finansal kontrolörden: finans ekiplerinde yapay zekâ, gerçek maliyetler ve kendi kurduğu araçlar. Yanında birincil veriden makro ve piyasalar."},
        "og_desc": {"en": "AI in finance teams, real costs and self-built tools, by a finance controller. Plus macro and markets from primary data.",
                    "tr": "Finans ekiplerinde yapay zekâ, gerçek maliyetler ve kendi kurduğum araçlar. Yanında birincil veriden makro ve piyasalar."},
    },
    "macro": {
        "nav_key": "macro", "design": "liquid",
        "paths": {"en": "/macro.html", "tr": "/tr/macro.html"},
        "out":   {"en": "macro.html", "tr": "tr/macro.html"},
        "title": {"en": "Macro — NoCashFlow | Global Macro Indicators",
                  "tr": "Makro — NoCashFlow | Küresel Makro Göstergeler"},
        "desc":  {"en": "Live global macro dashboard — VIX, DXY, US yields, the yield curve, commodities and the economic calendar.",
                  "tr": "Canlı küresel makro panosu — VIX, DXY, ABD getirileri, getiri eğrisi, emtia ve ekonomik takvim."},
    },
    "calendar": {
        "nav_key": "calendar", "design": "liquid",
        "paths": {"en": "/calendar.html", "tr": "/tr/takvim.html"},
        "out":   {"en": "calendar.html", "tr": "tr/takvim.html"},
        "title": {"en": "Economic Calendar This Week — NoCashFlow | CPI, Fed, Jobs",
                  "tr": "Bu Hafta Ekonomik Takvim — NoCashFlow | TÜFE, Fed, İstihdam"},
        "desc":  {"en": "This week's economic calendar — every key US and euro-area release with date, time (CET), previous and consensus. High-impact events flagged.",
                  "tr": "Bu haftanın ekonomik takvimi — her önemli ABD ve euro bölgesi verisi; tarih, saat (CET), önceki ve beklenti ile. Yüksek etkili olaylar işaretli."},
    },
    "embed": {
        "nav_key": None,  # utility/tools page — footer only, not under Macro
        "design": "liquid",
        "paths": {"en": "/embed.html", "tr": "/tr/embed.html"},
        "out":   {"en": "embed.html", "tr": "tr/embed.html"},
        "title": {"en": "Free Market Data Widget — NoCashFlow | Embed Live Macro",
                  "tr": "Ücretsiz Piyasa Verisi Widget'ı — NoCashFlow | Canlı Makro Göm"},
        "desc":  {"en": "Embed a free live market widget on your site — Crypto Fear & Greed, Bitcoin, gold and US yields, updated daily. One line of HTML.",
                  "tr": "Sitene ücretsiz canlı piyasa widget'ı göm — Kripto Korku & Açgözlülük, Bitcoin, altın ve ABD getirileri, her gün güncel. Tek satır HTML."},
    },
    "yazilar": {
        "nav_key": "articles", "design": "liquid",
        "paths": {"en": "/articles.html", "tr": "/tr/yazilar.html"},
        "out":   {"en": "articles.html", "tr": "tr/yazilar.html"},
        "title": {"en": "Articles — NoCashFlow | Macro &amp; Market Essays",
                  "tr": "Yazılar — NoCashFlow | Makro &amp; Piyasa Yazıları"},
        "desc":  {"en": "Macro analysis essays — oil, copper, nuclear energy, Fed policy, smart money. Sharp macro &amp; market takes, published regularly.",
                  "tr": "Makro analiz yazıları — petrol, bakır, nükleer enerji, Fed politikası, akıllı para. Keskin makro &amp; piyasa yorumları, düzenli yayımlanır."},
        "og_desc": {"en": "Data-driven macro analysis essays. Sharp macro &amp; market takes, published regularly.",
                    "tr": "Veri odaklı makro analiz yazıları. Keskin makro &amp; piyasa yorumları, düzenli yayımlanır."},
    },
    "dashboard": {
        "nav_key": "dashboard", "design": "liquid",
        "paths": {"en": "/dashboard.html", "tr": "/tr/dashboard.html"},
        "out":   {"en": "dashboard.html", "tr": "tr/dashboard.html"},
        # the page renders prototype content: no "live", no "refreshed
        # automatically", nothing that promises a freshness it does not have
        "title": {"en": "Dashboard — NoCashFlow | Markets in One View",
                  "tr": "Panel — NoCashFlow | Piyasalar Tek Ekranda"},
        "desc":  {"en": "The market dashboard — macro backdrop, indices, themes, sector rotation, watchlists, crypto, commodities and FX in one view.",
                  "tr": "Piyasa paneli — makro arka plan, endeksler, temalar, sektör rotasyonu, izleme listeleri, kripto, emtia ve döviz tek ekranda."},
    },
    "bulletin_page": {
        "nav_key": "bulletin", "design": "liquid",
        "paths": {"en": "/bulletin_page.html", "tr": "/tr/bulletin_page.html"},
        "out":   {"en": "bulletin_page.html", "tr": "tr/bulletin_page.html"},
        "title": {"en": "Subscribe — NoCashFlow | New articles by email",
                  "tr": "Abone Ol — NoCashFlow | Yeni yazılar e-postanda"},
        "desc":  {"en": "New NoCashFlow articles by email: finance engineering, costs and markets. Free, no spam.",
                  "tr": "Yeni NoCashFlow yazıları e-postanda: finance engineering, maliyetler ve piyasalar. Ücretsiz, spam yok."},
    },
    "hakkinda": {
        "nav_key": "about", "design": "liquid",
        "paths": {"en": "/about.html", "tr": "/tr/hakkinda.html"},
        "out":   {"en": "about.html", "tr": "tr/hakkinda.html"},
        "title": {"en": "About — NoCashFlow | Orkun Biçen",
                  "tr": "Hakkında — NoCashFlow | Orkun Biçen"},
        "desc":  {"en": "Orkun Biçen, finance controller in Barcelona. FP&amp;A, controlling and self-built finance tools. Founder of NoCashFlow.",
                  "tr": "Orkun Biçen, Barcelona'da finansal kontrolör. FP&amp;A, controlling ve kendi kurduğu finans araçları. NoCashFlow'un kurucusu."},
    },
    "sozluk": {
        "nav_key": None, "design": "liquid",  # glossary lives in the footer, not the primary nav
        "paths": {"en": "/glossary.html", "tr": "/tr/sozluk.html"},
        "out":   {"en": "glossary.html", "tr": "tr/sozluk.html"},
        "title": {"en": "Glossary — NoCashFlow | Financial Terms",
                  "tr": "Sözlük — NoCashFlow | Finansal Terimler"},
        "desc":  {"en": "Plain explanations of macro, market and crypto terms — the NoCashFlow financial glossary.",
                  "tr": "Makro ekonomi, piyasa ve kripto terimlerinin sade açıklamaları — NoCashFlow finansal sözlüğü."},
    },
    "finance-eng": {
        "nav_key": "finance-eng", "design": "liquid",
        "paths": {"en": "/finance-engineering.html", "tr": "/tr/finance-engineering.html"},
        "out":   {"en": "finance-engineering.html", "tr": "tr/finance-engineering.html"},
        "title": {"en": "Finance Engineering — NoCashFlow | How this is built",
                  "tr": "Finance Engineering — NoCashFlow | Nasıl kuruldu"},
        "desc":  {"en": "How NoCashFlow is engineered — the data pipeline, the automation, and the rule that every number is sourced, never fabricated.",
                  "tr": "NoCashFlow nasıl mühendislik edildi — veri pipeline'ı, otomasyon ve her rakamın kaynaklı, asla uydurma olmaması ilkesi."},
    },
    "lab": {
        "nav_key": "finance-eng", "design": "liquid",
        "paths": {"en": "/lab.html", "tr": "/tr/laboratuvar.html"},
        "out":   {"en": "lab.html", "tr": "tr/laboratuvar.html"},
        "title": {"en": "Numbers Lab — NoCashFlow | Interactive finance models",
                  "tr": "Rakam Laboratuvarı — NoCashFlow | Etkileşimli finans modelleri"},
        "desc":  {"en": "Interactive finance models by a controller: the cost of waiting for power, price and quantity variance, and where the money in a data center goes. Excel included.",
                  "tr": "Bir kontrolörden etkileşimli finans modelleri: elektriği beklemenin maliyeti, fiyat ve miktar sapması, data center'da paranın gittiği yer. Excel dosyasıyla."},
    },
    "disclaimer": {
        "nav_key": None, "design": "liquid",
        "paths": {"en": "/disclaimer.html", "tr": "/tr/disclaimer.html"},
        "out":   {"en": "disclaimer.html", "tr": "tr/disclaimer.html"},
        "title": {"en": "Disclaimer — NoCashFlow", "tr": "Feragatname — NoCashFlow"},
        "desc":  {"en": "NoCashFlow is for information only and does not provide investment advice.",
                  "tr": "NoCashFlow yalnızca bilgilendirme amaçlıdır ve yatırım tavsiyesi içermez."},
    },
    "privacy": {
        "nav_key": None, "design": "liquid",
        "paths": {"en": "/privacy.html", "tr": "/tr/privacy.html"},
        "out":   {"en": "privacy.html", "tr": "tr/privacy.html"},
        "title": {"en": "Privacy Policy — NoCashFlow", "tr": "Gizlilik Politikası — NoCashFlow"},
        "desc":  {"en": "How NoCashFlow handles your data, in line with the EU GDPR.",
                  "tr": "NoCashFlow verilerini AB GDPR'ına uygun olarak nasıl işler."},
    },
    "legal": {
        "nav_key": None, "design": "liquid",
        "paths": {"en": "/legal.html", "tr": "/tr/legal.html"},
        "out":   {"en": "legal.html", "tr": "tr/legal.html"},
        "title": {"en": "Legal Notice — NoCashFlow", "tr": "Yasal Bildirim — NoCashFlow"},
        "desc":  {"en": "Aviso Legal — site ownership and terms of use.",
                  "tr": "Aviso Legal — site sahipliği ve kullanım koşulları."},
    },
    "archive": {
        "nav_key": "bulletin", "design": "liquid",
        "paths": {"en": "/archive.html", "tr": "/tr/arsiv.html"},
        "out":   {"en": "archive.html", "tr": "tr/arsiv.html"},
        "title": {"en": "Archive — NoCashFlow Bulletins", "tr": "Arşiv — NoCashFlow Bültenleri"},
        "desc":  {"en": "Every published issue of the NoCashFlow daily and weekly bulletins, in chronological order.",
                  "tr": "NoCashFlow günlük ve haftalık bültenlerinin yayımlanmış tüm sayıları, kronolojik sırayla."},
    },
}

# ── helpers ──────────────────────────────────────────────────────────────────
UNLISTED = {"dashboard", "embed"}   # built, but out of the nav, sitemap and search while it shows demo data


def _exists(lang, page):
    return (CONTENT / lang / f"{page}.html").exists()

def _read(rel):
    p = CONTENT / rel
    return p.read_text(encoding="utf-8").rstrip("\n") if p.exists() else ""


# ── data snapshots (written by scripts/fetch_data.py) ────────────────────────
def _load_data(name):
    p = ROOT / "data" / name
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}

MARKET = _load_data("market.json")
CALENDAR = _load_data("calendar.json")
MACRO = _load_data("macro.json")
MARKETS = _load_data("markets.json")        # dashboard "the tape" feed (Phase 1)
MACRO2 = _load_data("macro2.json")           # macro "the regime" page feed (Phase 2)
for _c in (MACRO2 or {}).get("regime_tape", []):   # the feed's last cell is a crypto index; show the VIX instead
    if "F&" in _c.get("k", ""):
        _c.update(k="VIX", v=MARKET.get("instruments", {}).get("vix", {}).get("px", "—"), d="", dir="neu")
MACRO_NOTES = _load_data("macro-notes.json")  # human-authored read/notes (Phase 2)
WATCHLISTS = _load_data("watchlists.json")   # curated lists + movers (dashboard §06/§07)
CHARTS = _load_data("charts.json")           # main-chart series (kept for the live feed)
DASH_MOCK = _load_data("dashboard-mock.json")  # prototype dashboard content
NEWS = _load_data("news.json")               # retrieved stories (scripts/fetch_news.py)

WEEKDAYS = {"en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
            "tr": ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"]}
MONTHS = {"en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
          "tr": ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]}

# ── TR wording for short data labels (Faz 6b, decision #7) ───────────────────
# The data snapshots (macro2.json, market.json, alternative.me) carry English
# labels; TR pages translate them at render time. Short, known phrases only —
# anything unrecognised passes through unchanged.
TR_FG = {"Extreme Fear": "Aşırı Korku", "Fear": "Korku", "Neutral": "Nötr",
         "Greed": "Açgözlülük", "Extreme Greed": "Aşırı Açgözlülük"}
_TR_LABEL = [
    (r"^Fed Funds$", "Fed faizi"), (r"^Next FOMC$", "Sonraki FOMC"), (r"^Core CPI$", "Çekirdek TÜFE"),
    (r"^US 10Y$", "ABD 10Y"), (r"^Cut odds\b", "İndirim olasılığı"),
    (r"\bheld (\d+) mtgs\b", r"\1 toplantıdır sabit"), (r"\bQT ongoing\b", "QT sürüyor"),
    (r"\bdraining\b", "eriyor"), (r"\bmedian\b", "medyanı"),
    # Metric abbreviations (YoY, MoM, 3m, YTD, 1W…) stay in English on TR pages
    # too — user decision 2026-11-16: they are the standard market notation.
    (r"\bcalm\b", "sakin"), (r"\bfrom\b", "önceki"),
    (r"\bsteepening\b", "dikleşiyor"), (r"\bflattening\b", "yassılaşıyor"), (r"\binverted\b", "ters"),
    (r"\bheld\b", "sabit"), (r"^core$", "çekirdek"), (r"\bimplied\b", "ima edilen"), (r"^(\d+)d$", r"\1 gün"),
]


_NUM_TOK = re.compile(r"(?<![\w.,])([+\-−]?)(\$?)(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(%?)(?![\d])")


def _trnum(text):
    """English-formatted data numbers → Turkish: 5,183.42 → 5.183,42 · +2.87% → +%2,87.
    Only for data strings (never prose): a Turkish-formatted number fed back in
    would be read as English."""
    def f(m):
        sign, cur, intp, dec, pct = m.groups()
        if not (dec or pct or "," in intp):
            return m[0]
        return f"{sign}{'%' if pct else ''}{cur}{intp.replace(',', '.')}{',' + dec[1:] if dec else ''}"
    return _NUM_TOK.sub(f, text)


# data-bearing leaf elements on Liquid pages (class tokens / attributes)
_TRNUM_CLASSES = {"yl", "vl", "v", "c", "p", "big", "sub", "mv", "val", "d", "s", "pf", "pc", "num",
                  "ic-v", "ind-value", "cap", "px", "chg"}
_TRNUM_LEAF = re.compile(r"<(span|div|td|b|text)\b([^>]*)>([^<]*\d[^<]*)</\1>")


def _trnum_html(html):
    """Apply _trnum to the data leaves of a TR page (prose, tables in articles,
    code and scripts are left alone)."""
    def f(m):
        tag, attrs, txt = m.groups()
        cls = re.search(r'class="([^"]*)"', attrs)
        tokens = set(cls.group(1).split()) if cls else set()
        hit = (tokens & _TRNUM_CLASSES or re.search(r"\bdata-(?:px|chg|scr|live-px|live-chg|fed|metric)\b", attrs)
               or tag == "text" or (tag == "td" and "mono" in tokens))
        if not hit or 'data-chg="fg"' in attrs:
            return m[0]
        return f"<{tag}{attrs}>{_trnum(txt)}</{tag}>"
    head, sep, body = html.partition("<body")
    parts = re.split(r"(<script\b.*?</script>|<pre\b.*?</pre>|<article\b.*?</article>)", body, flags=re.S)
    return head + sep + "".join(x if i % 2 else _TRNUM_LEAF.sub(f, x) for i, x in enumerate(parts))


def _trl(text, lang):
    """English data label → Turkish on TR pages (F&G classes, regime tape, stat subs, months)."""
    if lang != "tr" or not text:
        return text
    t = str(text)
    if t in TR_FG:
        return TR_FG[t]
    for pat, rep_ in _TR_LABEL:
        t = re.sub(pat, rep_, t)
    # "Dec 9" → "9 Ara" (Turkish puts the day first)
    return re.sub(r"\b(" + "|".join(MONTHS["en"]) + r") (\d{1,2})\b",
                  lambda m: f'{m[2]} {MONTHS["tr"][MONTHS["en"].index(m[1])]}', t)


COUNTRY = {
    "US": ("🇺🇸", "USD"), "EA": ("🇪🇺", "EUR"), "EU": ("🇪🇺", "EUR"),
    "DE": ("🇩🇪", "EUR"), "FR": ("🇫🇷", "EUR"), "IT": ("🇮🇹", "EUR"),
    "ES": ("🇪🇸", "EUR"), "NL": ("🇳🇱", "EUR"), "BE": ("🇧🇪", "EUR"),
    "AT": ("🇦🇹", "EUR"), "PT": ("🇵🇹", "EUR"), "IE": ("🇮🇪", "EUR"),
    "FI": ("🇫🇮", "EUR"), "GR": ("🇬🇷", "EUR"),
}
CAL_STALE = {"en": "Calendar data is more than 48 hours old — refresh pending.",
             "tr": "Takvim verisi 48 saatten eski — güncelleme bekleniyor."}
CAL_MAX_ROWS = 12  # keep the table readable; calendar.json keeps the full set


def inject_market(html):
    """Fill data-px / data-chg placeholders with the build-time snapshot so the
    page is never blank if client-side JS or live APIs fail. app.js refreshes."""
    for key, d in MARKET.get("instruments", {}).items():
        px, chg, dirc = d.get("px", "—"), d.get("chg", "—"), d.get("dir", "neu")
        html = re.sub(r'(data-px="' + re.escape(key) + r'"\s*>)—',
                      lambda m, px=px: m.group(1) + px, html)
        html = re.sub(r'class="([^"]*?) neu"(\s+data-chg="' + re.escape(key) + r'"\s*>)—',
                      lambda m, chg=chg, dirc=dirc: f'class="{m.group(1)} {dirc}"{m.group(2)}{chg}',
                      html)
    # Fed funds target (real, FRED DFEDTARU) — fills the data-fed cell on Articles
    fed = MACRO.get("fed_rate", {}).get("value")
    if fed is not None:
        html = re.sub(r'(data-fed\s*>)[^<]*',
                      lambda m, fed=fed: m.group(1) + f"{fed:.2f}%", html)
    # Funding rate (real, Deribit) — build-time fill of the dashboard card
    fund = MACRO.get("funding", {}).get("value")
    if fund is not None:
        html = re.sub(r'(id="funding"[^>]*>)—',
                      lambda m, fund=fund: m.group(1) + f'{"+" if fund >= 0 else ""}{fund:.4f}%', html)
    return html


def _set_id(html, id_, text):
    return re.sub(r'(\sid="' + re.escape(id_) + r'"[^>]*>)[^<]*(<)',
                  lambda m, text=text: m.group(1) + text + m.group(2), html, count=1)


def _set_chg_id(html, id_, text, dirc):
    return re.sub(r'class="([^"]*?) neu"([^>]*\sid="' + re.escape(id_) + r'"[^>]*>)[^<]*(<)',
                  lambda m, text=text, dirc=dirc: f'class="{m.group(1)} {dirc}"{m.group(2)}{text}{m.group(3)}',
                  html, count=1)


def inject_macro(html, lang):
    """Build-time fill of the macro page's id-based KPIs (so no-JS / failed-API
    still shows real numbers). loadSnapshot()/loadLive() then refresh them."""
    if 'id="yield-chart"' not in html:
        return html
    inst = MARKET.get("instruments", {})
    if "vix" in inst:
        html = _set_id(html, "m-vix", inst["vix"]["px"])
        html = _set_chg_id(html, "m-vix-c", inst["vix"]["chg"], inst["vix"]["dir"])
    if "dxy" in inst:
        html = _set_id(html, "m-dxy", inst["dxy"]["px"])
        html = _set_chg_id(html, "m-dxy-c", inst["dxy"]["chg"], inst["dxy"]["dir"])
        html = _set_id(html, "sb-dxy", inst["dxy"]["px"])
    if "fg" in inst:
        html = _set_id(html, "m-fg", inst["fg"]["px"])
    if MACRO.get("us2y"):
        html = _set_id(html, "m-2y", f'{MACRO["us2y"]["value"]:.2f}%')
        html = _set_chg_id(html, "m-2y-c", MACRO["us2y"]["chg"], MACRO["us2y"]["dir"])
    if MACRO.get("us10y"):
        html = _set_id(html, "m-10y", f'{MACRO["us10y"]["value"]:.2f}%')
        html = _set_chg_id(html, "m-10y-c", MACRO["us10y"]["chg"], MACRO["us10y"]["dir"])
    if MACRO.get("spread") is not None:
        sp = MACRO["spread"]
        lbl = ("Normal curve" if lang == "en" else "Normal eğri") if sp >= 0 \
            else ("Inverted ⚠" if lang == "en" else "Ters ⚠")
        html = _set_id(html, "m-spread", f'{"+" if sp >= 0 else ""}{sp:.2f}%')
        html = _set_chg_id(html, "m-spread-c", lbl, "up" if sp >= 0 else "dn")
    if MACRO.get("m2"):
        html = _set_id(html, "sb-m2", f'${MACRO["m2"]["value"]:.1f}T')
    if MACRO.get("mfg"):
        v = MACRO["mfg"]["value"]
        html = _set_id(html, "sb-pmi", f"{v:.1f}")
        lbl = ("Expansion" if lang == "en" else "Genişleme") if v >= 0 \
            else ("Contraction" if lang == "en" else "Daralma")
        html = _set_id(html, "sb-pmi-c", lbl)
    return html


def _fmt_stamp(iso, lang):
    try:
        dt = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except Exception:
        return "—"
    try:
        from zoneinfo import ZoneInfo
        dt = dt.astimezone(ZoneInfo("Europe/Berlin"))
    except Exception:
        dt = dt.astimezone(timezone(timedelta(hours=1)))
    return f"{dt.day} {MONTHS[lang][dt.month - 1]} {dt.year}, {dt:%H:%M} CET"


def _is_stale(iso, hours=48):
    try:
        dt = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except Exception:
        return False
    return (datetime.now(timezone.utc) - dt) > timedelta(hours=hours)


def _cal_day_label(cet_date, lang):
    """'2026-06-10' -> 'Tue · Jun 10' / 'Sal · 10 Haz'."""
    try:
        y, m, d = (int(x) for x in cet_date.split("-"))
        wd = datetime(y, m, d).weekday()
        mon = MONTHS[lang][m - 1]
        wlabel = WEEKDAYS[lang][wd]
        return f"{wlabel} · {mon} {d}" if lang == "en" else f"{wlabel} · {d} {mon}"
    except Exception:
        return cet_date


def inject_calendar_full(html, lang):
    """Standalone /calendar page: the full week, grouped by day, nothing capped."""
    if "<!--NCF:CAL_FULL-->" not in html:
        return html
    events = CALENDAR.get("events", [])
    high_n = sum(1 for e in events if e.get("impact") == "high")
    groups = {}
    order = []
    for e in events:
        k = e.get("cet_date", "")
        if k not in groups:
            groups[k] = []
            order.append(k)
        groups[k].append(e)

    blocks = []
    for day in order:
        rows = []
        for e in groups[day]:
            flag, ccy = COUNTRY.get(e.get("country", ""), ("🏳️", e.get("country", "")))
            name = e.get("event", "")
            if e.get("impact") == "high":
                ev = f'<span class="impact high"></span><strong>{name} ⭐</strong>'
            else:
                ev = f'<span class="impact med"></span>{name}'
            act = e.get("act", "—")
            act_cell = (f'<td class="mono cal-actual"><strong>{act}</strong></td>'
                        if act != "—" else '<td class="mono">—</td>')
            rows.append(
                f'<tr class="cal-row"><td class="mono">{e.get("time", "")}</td>'
                f'<td>{ev}</td><td>{flag} {ccy}</td>'
                f'<td class="mono">{e.get("prev", "—")}</td>'
                f'<td class="mono">{e.get("est", "—")}</td>'
                f'{act_cell}</tr>')
        blocks.append(
            f'<div class="cal-day">'
            f'<div class="cal-day-head">{_cal_day_label(day, lang)}</div>'
            f'<table class="dtable cal-full">'
            f'<thead><tr><th>{"Time (CET)" if lang == "en" else "Saat (CET)"}</th>'
            f'<th>{"Event" if lang == "en" else "Veri"}</th>'
            f'<th>{"Country" if lang == "en" else "Ülke"}</th>'
            f'<th>{"Prev." if lang == "en" else "Önceki"}</th>'
            f'<th>{"Cons." if lang == "en" else "Beklenti"}</th>'
            f'<th>{"Actual" if lang == "en" else "Gerçekleşen"}</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')
    body = "\n".join(blocks) or \
        f'<p class="muted" style="text-align:center;padding:30px">{"No releases scheduled." if lang == "en" else "Planlı veri yok."}</p>'

    asof = CALENDAR.get("asof")
    stamp = _fmt_stamp(asof, lang) if asof else "—"
    stale = ""
    if asof and _is_stale(asof):
        stale = (f'<div class="callout" style="border-left-color:var(--red);margin-bottom:20px">'
                 f'<p style="font-family:var(--mono);font-size:12px;color:var(--red)">⚠ {CAL_STALE[lang]}</p></div>')
    summary = (f"{len(events)} releases this week · {high_n} high-impact ⭐"
               if lang == "en" else
               f"Bu hafta {len(events)} veri · {high_n} yüksek etkili ⭐")

    html = html.replace("<!--NCF:CAL_FULL-->", body)
    html = html.replace("<!--NCF:CAL_UPDATED-->", stamp)
    html = html.replace("<!--NCF:CAL_STALE-->", stale)
    html = html.replace("<!--NCF:CAL_SUMMARY-->", summary)
    return html


def inject_calendar(html, lang):
    if "<!--NCF:CALENDAR-->" not in html:
        return html
    events = CALENDAR.get("events", [])[:CAL_MAX_ROWS]
    rows = []
    for e in events:
        wd = WEEKDAYS[lang][e["wd"]] if 0 <= e.get("wd", -1) <= 6 else ""
        flag, ccy = COUNTRY.get(e.get("country", ""), ("🏳️", e.get("country", "")))
        name = e.get("event", "")
        if e.get("impact") == "high":
            ev = f'<span class="impact high"></span><strong>{name} ⭐</strong>'
        else:
            ev = f'<span class="impact med"></span>{name}'
        act = e.get("act", "—")
        act_cell = (f'<td class="mono cal-actual"><strong>{act}</strong></td>'
                    if act != "—" else '<td class="mono">—</td>')
        rows.append(
            f'<tr class="cal-row"><td class="mono">{wd}</td>'
            f'<td class="mono">{e.get("time", "")}</td><td>{ev}</td>'
            f'<td>{flag} {ccy}</td><td class="mono">{e.get("prev", "—")}</td>'
            f'<td class="mono">{e.get("est", "—")}</td>{act_cell}</tr>')
    body = "\n      ".join(rows) or \
        '<tr><td colspan="7" class="muted" style="text-align:center;padding:20px">—</td></tr>'

    asof = CALENDAR.get("asof")
    stamp = _fmt_stamp(asof, lang) if asof else "—"
    stale = ""
    if asof and _is_stale(asof):
        stale = (f'<div class="callout" style="border-left-color:var(--red);margin-bottom:16px">'
                 f'<p style="font-family:var(--mono);font-size:12px;color:var(--red)">⚠ {CAL_STALE[lang]}</p></div>')

    html = html.replace("<!--NCF:CALENDAR-->", body)
    html = html.replace("<!--NCF:CAL_UPDATED-->", stamp)
    html = html.replace("<!--NCF:CAL_STALE-->", stale)
    return html

# ── chrome fragments ─────────────────────────────────────────────────────────
def head(page, lang):
    p = PAGES[page]
    canonical = SITE_URL + p["paths"][lang]
    alt_en = SITE_URL + p["paths"]["en"]
    alt_tr = SITE_URL + p["paths"]["tr"]

    alts = [f'<link rel="alternate" hreflang="en" href="{alt_en}"/>']
    if _exists("tr", page):  # only advertise tr once it actually exists
        alts.append(f'<link rel="alternate" hreflang="tr" href="{alt_tr}"/>')
    alts.append(f'<link rel="alternate" hreflang="x-default" href="{alt_en}"/>')
    alt_html = "\n".join(alts)

    og_desc = p.get("og_desc", p["desc"])[lang]
    feed = "/feed-en.xml" if lang == "en" else "/feed-tr.xml"
    head_extra = _read(f"head/{page}.html")
    head_extra = (head_extra + "\n") if head_extra else ""
    if page == "hakkinda":
        site_schema = json.dumps({
            "@context": "https://schema.org", "@type": "Person", "name": "Orkun Biçen",
            "url": canonical, "jobTitle": "Finance Controller",
            "worksFor": {"@type": "Organization", "name": "NoCashFlow", "url": SITE_URL},
            "sameAs": ["https://twitter.com/No_CashFlow", "https://www.linkedin.com/in/orkunbicen/"],
        }, ensure_ascii=False)
    else:
        site_schema = json.dumps({
            "@context": "https://schema.org", "@type": "WebSite", "name": "NoCashFlow",
            "url": SITE_URL, "inLanguage": lang,
            "publisher": {"@type": "Organization", "name": "NoCashFlow", "url": SITE_URL},
        }, ensure_ascii=False)
    splash_css = '<link rel="stylesheet" href="/splash.css"/>\n' if (p.get("splash") and lang == "en") else ""
    early = _early_script(page, lang) if (p.get("splash") or lang == "tr") else ""
    # Broadsheet redesign — now applied site-wide
    bs_css = '<link rel="stylesheet" href="/broadsheet.css"/>\n'
    # Finance Engineering lives in the dark "machine room" theme
    body_cls = ' class="bs fe-matrix"' if page == "finance-eng" else ' class="bs"'
    theme_color = "#040A06" if page == "finance-eng" else "#ffffff"
    # masthead ambient tint (home only — that's the only page with .bs-mast)
    daypart_script = (
        "\n<script>(function(){var h=new Date().getHours();"
        "document.body.setAttribute('data-daypart',"
        "h<7?'night':h<11?'morning':h<18?'midday':h<21?'evening':'night');})();</script>"
    ) if page == "index" else ""

    return f"""<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<title>{p["title"][lang]}</title>
<meta name="description" content="{p["desc"][lang]}"/>
<meta name="robots" content="{"noindex, follow" if page in UNLISTED else "max-image-preview:large"}"/>
<link rel="canonical" href="{canonical}"/>
{alt_html}
<meta property="og:title" content="{p["title"][lang]}"/>
<meta property="og:description" content="{og_desc}"/>
<meta property="og:type" content="website"/>
<meta property="og:url" content="{canonical}"/>
<meta property="og:image" content="{OG_IMAGE}"/>
<meta property="og:site_name" content="NoCashFlow"/>
<meta name="twitter:card" content="summary_large_image"/>
<meta name="twitter:image" content="{OG_IMAGE}"/>
<meta name="twitter:site" content="@No_CashFlow"/>
<link rel="icon" href="/favicon.svg?v=4" type="image/svg+xml"/>
<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32.png?v=4"/>
<link rel="icon" type="image/png" sizes="16x16" href="/favicon-16.png?v=4"/>
<link rel="apple-touch-icon" href="/apple-touch-icon.png?v=4"/>
<link rel="shortcut icon" href="/favicon.ico?v=4"/>
<link rel="alternate" type="application/rss+xml" title="NoCashFlow" href="{feed}"/>
<link rel="preconnect" href="https://fonts.googleapis.com"/>
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin/>
<meta name="theme-color" content="{theme_color}"/>
{THEME_SCRIPT}
<link href="{FONTS_URL}" rel="stylesheet"/>
<link rel="stylesheet" href="/site.css"/>
<link rel="stylesheet" href="/components.css"/>
<script type="application/ld+json">{site_schema}</script>
{head_extra}{splash_css}{bs_css}{early}</head>
<body data-mood="{_mood()}"{body_cls}>
<div class="press-line"></div>{daypart_script}"""


def _early_script(page, lang):
    if lang == "en":  # root splash page
        return (
            "<script>(function(){var d=document.documentElement;try{"
            "var q=new URLSearchParams(location.search).get('lang');"
            "if(q==='tr'||q==='en'){try{localStorage.setItem('ncf_lang',q);}catch(e){}"
            "if(q==='tr'){location.replace('/tr/');return;}return;}"
            "var p=null;try{p=localStorage.getItem('ncf_lang');}catch(e){}"
            "if(p==='tr'){location.replace('/tr/');return;}if(p==='en'){return;}"
            "d.setAttribute('data-ncf-splash','on');}"
            "catch(e){d.setAttribute('data-ncf-splash','on');}})();</script>\n"
        )
    return (
        "<script>(function(){try{"
        "var q=new URLSearchParams(location.search).get('lang');"
        "if(q==='en'){try{localStorage.setItem('ncf_lang','en');}catch(e){}location.replace('/');return;}"
        "if(q==='tr'){try{localStorage.setItem('ncf_lang','tr');}catch(e){}return;}"
        "var p=null;try{p=localStorage.getItem('ncf_lang');}catch(e){}"
        "if(p==='en'){location.replace('/');return;}}catch(e){}})();</script>\n"
    )


def splash_overlay():
    return """<!-- LANGUAGE GATE (hidden unless the head script reveals it) -->
<div id="ncf-splash" role="dialog" aria-label="Language / Dil">
  <a href="?lang=en" class="ncf-splash-skip">Skip &rarr;</a>
  <div class="ncf-splash-word" dir="ltr">Hoş geldiniz</div>
  <div class="ncf-splash-choices">
    <button type="button" class="ncf-splash-btn" data-lang="tr">Türkçe</button>
    <button type="button" class="ncf-splash-btn" data-lang="en">English</button>
  </div>
</div>
"""


CURSOR_HTML = ('<div class="cursor-ring"><span class="c-label">Read</span></div>\n'
               '<div class="cursor-dot"></div>\n\n')

MONTHS_LONG = {"en": ["January", "February", "March", "April", "May", "June", "July",
                      "August", "September", "October", "November", "December"],
               "tr": ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz",
                      "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]}
WEEKDAYS_LONG = {"en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
                 "tr": ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]}


def masthead(page, lang):
    """Broadsheet nameplate on the home page; thin dateline elsewhere.
    Re-typeset on every build (the dateline is the live build date)."""
    try:
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("Europe/Madrid"))
    except Exception:
        now = datetime.now()
    wd = WEEKDAYS_LONG[lang][now.weekday()]
    mo = MONTHS_LONG[lang][now.month - 1]
    if lang == "en":
        datestr = f"{wd}, {mo} {now.day}, {now.year}"
        edition = "Morning Edition"
        kicker = "Macro &amp; Markets, every morning"
        tagline = "Make sense of the macro. Start your morning with data."
    else:
        datestr = f"{wd}, {now.day} {mo} {now.year}"
        edition = "Sabah Baskısı"
        kicker = "Makro &amp; Piyasalar, her sabah"
        tagline = "Makroyu anlamlandır. Gününe veriyle başla."
    home = "/" if lang == "en" else "/tr/"
    if page == "index":
        return (f'\n<div class="bs-mast">'
                f'<div class="bs-mast-top"><span>{edition}</span>'
                f'<span class="bs-mast-mid">{kicker}</span>'
                f'<span>Barcelona · {datestr}</span></div>'
                f'<a class="bs-wordmark" href="{home}">NoCashFlow</a>'
                f'<div class="bs-mast-tag">{tagline}</div>'
                f'</div>\n')
    return (f'\n<div class="masthead"><div class="masthead-inner">'
            f'<span>{edition}</span><span class="mh-date">{datestr}</span>'
            f'<span>Barcelona</span></div></div>\n')


# Global ticker — dark bar, mounted directly under the header (demo position).
# Data source unchanged: app.js fills #ticker-track from the existing feed.
# The label said "Live". The track is filled client-side through a CORS-proxy
# chain and falls back to the shipped data/market.json snapshot whenever that
# chain does not deliver — which is what a reader sees today, so the badge was
# promising a freshness the page could not guarantee. "Market board" is true in
# both states. The data path itself is unchanged.
TICKER_LABEL = {"en": "Market board", "tr": "Piyasa panosu"}


def ticker_html(lang="en"):
    return ('<!-- TICKER -->\n<div class="ticker">\n'
            f'  <div class="ticker-label"><span class="dot"></span> {TICKER_LABEL.get(lang, TICKER_LABEL["en"])}</div>\n'
            '  <div class="ticker-track" id="ticker-track"></div>\n</div>\n')


def chrome_top(page=None):
    return CURSOR_HTML + '<div id="page-sweep"></div>\n'


def _nav_html(active_key, lang, sw_href):
    home_href = "/" if lang == "en" else "/tr/"
    links = []
    for key, en_l, tr_l, en_h, tr_h in NAV:
        label = en_l if lang == "en" else tr_l
        href = en_h if lang == "en" else tr_h
        cls = ' class="active"' if key == active_key else ""
        links.append(f'      <a href="{href}"{cls}>{label}</a>')
    links_html = "\n".join(links)
    sub_label, sub_href = SUBSCRIBE[lang]
    if lang == "en":
        sw_label, sw_set, sw_aria = "TR", "tr", "Türkçe'ye geç"
    else:
        sw_label, sw_set, sw_aria = "EN", "en", "Switch to English"
    return f"""
<!-- NAV -->
<nav class="nav">
  <div class="nav-inner">
    <a href="{home_href}" class="logo">NO<span class="slash">/</span>CASHFLOW<span class="tag">MACRO × MARKETS</span></a>
    <div class="nav-links" id="nav-links">
{links_html}
    </div>
    <div class="nav-right">
      <a class="lang-switch" href="{sw_href}" data-set-lang="{sw_set}" aria-label="{sw_aria}">{sw_label}</a>
      <button class="nav-btn theme-toggle" data-theme-toggle aria-label="After Hours" title="After Hours">◐</button>
      <a href="{sub_href}" class="subscribe">{sub_label}</a>
      <button class="menu-toggle" id="menu-toggle" aria-label="Open menu"><span></span></button>
    </div>
  </div>
</nav>
"""


def nav(page, lang):
    p = PAGES[page]
    sw_href = p["paths"]["tr"] if lang == "en" else p["paths"]["en"]
    return _nav_html(p["nav_key"], lang, sw_href)


def footer(lang):
    f = FOOTER[lang]
    fl = lambda en_h, tr_h: _flink(lang, en_h, tr_h)
    return f"""
<!-- FOOTER -->
<footer>
  <div class="footer-inner">
    <div class="footer-top">
      <div>
        <div class="footer-brand-title">NO<span style="color:var(--amber)">/</span>CASHFLOW</div>
        <p class="footer-brand-desc">{f['brand_desc']}</p>
      </div>
      <div class="footer-col">
        <h4>{f['col_pages']}</h4>
        <ul>
          <li><a href="{fl('/', '/tr/')}">{f['l_home']}</a></li>
          <li><a href="{fl('/articles.html', '/tr/yazilar.html')}">{f['l_articles']}</a></li>
          <li><a href="{fl('/macro.html', '/tr/macro.html')}">{f['l_macro']}</a></li>
          <li><a href="{fl('/now/', '/tr/simdi/')}">{f['l_indicators']}</a></li>
          <li><a href="{fl('/calendar.html', '/tr/takvim.html')}">{f['l_calendar']}</a></li>
          <li><a href="{fl('/dashboard.html', '/tr/dashboard.html')}">{f['l_dashboard']}</a></li>
        </ul>
      </div>
      <div class="footer-col">
        <h4>{f['col_content']}</h4>
        <ul>
          <li><a href="{fl('/bulletin_page.html', '/tr/bulletin_page.html')}">{f['l_bulletin']}</a></li>
          <li><a href="{fl('/archive.html', '/tr/arsiv.html')}">{f['l_archive']}</a></li>
          <li><a href="{fl('/embed.html', '/tr/embed.html')}">{f['l_widget']}</a></li>
          <li><a href="{fl('/about.html', '/tr/hakkinda.html')}">{f['l_about']}</a></li>
          <li><a href="{fl('/glossary.html', '/tr/sozluk.html')}">{f['l_glossary']}</a></li>
        </ul>
      </div>
      <div class="footer-col">
        <h4>{f['col_social']}</h4>
        <ul>
          <li><a href="https://twitter.com/No_CashFlow" target="_blank" rel="noopener">Twitter / X</a></li>
          <li><a href="https://www.linkedin.com/in/orkunbicen/" target="_blank" rel="noopener">LinkedIn</a></li>
          <li><a href="{fl('/feed-en.xml', '/feed-tr.xml')}">{f['l_rss']}</a></li>
          <li><a href="mailto:orkun@nocashflow.net">{f['l_email']}</a></li>
        </ul>
      </div>
    </div>
    <div class="footer-bot">
      <span>© <span data-year>2026</span> NoCashFlow.net · Barcelona</span>
      <span><a href="{fl('/about.html', '/tr/hakkinda.html')}">{f['bottom_about']}</a> · <a href="{fl('/bulletin_page.html', '/tr/bulletin_page.html')}">{f['bottom_subscribe']}</a></span>
    </div>
    {_mood_line(lang)}
    <div class="disclaimer">
      {f['disclaimer']}<br/>
      <a href="{fl('/privacy.html', '/tr/privacy.html')}">{f['l_privacy']}</a> · <a href="{fl('/legal.html', '/tr/legal.html')}">{f['l_legal']}</a> · <a href="{fl('/disclaimer.html', '/tr/disclaimer.html')}">{f['l_disclaimer']}</a>
    </div>
  </div>
</footer>
"""


# ── Liquid chrome (Faz 2) ─────────────────────────────────────────────────────
# Same links, same targets as the Broadsheet chrome above — only the markup
# changes. Each _chrome_* wrapper returns the Broadsheet string untouched
# unless _design(kind) == "liquid", so Broadsheet output stays byte-identical.
LQ_UI = {
    "en": {"menu": "Menu", "close": "Close", "nav": "Main", "sw": "TR", "sw_long": "Türkçe",
           "sw_aria": "TR — Türkçe'ye geç", "board": "Market board", "home": "Home"},
    "tr": {"menu": "Menü", "close": "Kapat", "nav": "Ana menü", "sw": "EN", "sw_long": "English",
           "sw_aria": "EN — Switch to English", "board": "Piyasa panosu", "home": "Ana Sayfa"},
}
# thin market line on inner pages (decision #3 default: no dark ticker bar)
LQ_TAPE = [("spx", "S&amp;P 500"), ("gold", "Gold"), ("us10y", "US 10Y"), ("dxy", "DXY"),
           ("vix", "VIX"), ("brent", "Brent"), ("eurusd", "EUR/USD")]


def _lq_nav(active_key, lang, sw_href):
    ui = LQ_UI[lang]
    home_href = "/" if lang == "en" else "/tr/"
    sw_set = "tr" if lang == "en" else "en"
    sub_label, sub_href = SUBSCRIBE[lang]
    links, menu = [], []
    for i, (key, en_l, tr_l, en_h, tr_h) in enumerate(NAV):
        label, href = (en_l, en_h) if lang == "en" else (tr_l, tr_h)
        cur = ' aria-current="page"' if key == active_key else ""
        if key != "home":                     # the logo is Home on the pill
            links.append(f'    <a href="{href}"{cur}><span>{label}</span></a>')
        menu.append(f'      <li><a href="{href}"{cur} style="--i:{i}">'
                    f'<span class="n mono">{i + 1:02d}</span><span class="t">{label}</span></a></li>')
    home_cur = ' aria-current="page"' if active_key == "home" else ""
    return f"""
<!-- NAV -->
<nav class="nav" aria-label="{ui['nav']}">
  <a class="logo" href="{home_href}"{home_cur} aria-label="NO/CASHFLOW — {ui['home']}"><svg class="mark" viewBox="0 12 64 40" aria-hidden="true" focusable="false"><path d="M6.00 32.00L6.50 30.30L7.00 28.73L7.50 27.29L8.00 26.01L8.50 24.88L9.00 23.93L9.50 23.14L10.00 22.52L10.50 22.08L11.00 21.80L11.50 21.68L12.00 21.71L12.50 21.89L13.00 22.20L13.50 22.64L14.00 23.18L14.50 23.81L15.00 24.52L15.50 25.29L16.00 26.12L16.50 26.98L17.00 27.86L17.50 28.74L18.00 29.62L18.50 30.48L19.00 31.31L19.50 32.10L20.00 32.83L20.50 33.51L21.00 34.13L21.50 34.68L22.00 35.15L22.50 35.55L23.00 35.87L23.50 36.12L24.00 36.29L24.50 36.38L25.00 36.41L25.50 36.37L26.00 36.26L26.50 36.11L27.00 35.90L27.50 35.64L28.00 35.36L28.50 35.04L29.00 34.70L29.50 34.34L30.00 33.98L30.50 33.61L31.00 33.24L31.50 32.89L32.00 32.55L32.50 32.23L33.00 31.93L33.50 31.66L34.00 31.41L34.50 31.20L35.00 31.02L35.50 30.87L36.00 30.75L36.50 30.67L37.00 30.62L37.50 30.60L38.00 30.60L38.50 30.63L39.00 30.68L39.50 30.75L40.00 30.84L40.50 30.93L41.00 31.04L41.50 31.15L42.00 31.27L42.50 31.38L43.00 31.49L43.50 31.60L44.00 31.70L44.50 31.79L45.00 31.86L45.50 31.93L46.00 31.98L46.50 32.01L47.00 32.03L47.50 32.04L48.00 32.04L48.50 32.03L49.00 32.00L55.0 32.0" fill="none" stroke="currentColor" stroke-width="7.0" stroke-linecap="round" stroke-linejoin="round"/><circle class="dot" cx="55.0" cy="32.0" r="6.4" fill="#FF4B26"/></svg><span>NO<i>/</i>CASHFLOW</span></a>
  <div class="nav-links">
{chr(10).join(links)}
  </div>
  <span class="clock mono" data-lq-clock>—</span>
  <a class="nav-lang mono" href="{sw_href}" data-set-lang="{sw_set}" aria-label="{ui['sw_aria']}">{ui['sw']}</a>
  <button class="nav-theme" type="button" data-theme-toggle aria-label="After Hours" title="After Hours"><i aria-hidden="true"></i></button>
  <a class="btn" href="{sub_href}" data-magnet><span>{sub_label}</span><span class="ar" aria-hidden="true">→</span></a>
  <button class="nav-menu mono" type="button" aria-expanded="false" aria-controls="lq-menu" data-open="{ui['menu']}" data-close="{ui['close']}">{ui['menu']}</button>
</nav>
<div class="lq-menu" id="lq-menu" hidden>
  <nav aria-label="{ui['nav']}">
    <ol>
{chr(10).join(menu)}
    </ol>
  </nav>
  <div class="lq-menu-foot mono">
    <a href="{sw_href}" data-set-lang="{sw_set}" aria-label="{ui['sw_aria']}" lang="{sw_set}">{ui['sw_long']} →</a>
    <span data-lq-clock>—</span>
  </div>
</div>
"""


def _lq_tape(lang):
    items = "\n".join(
        f'  <span class="lq-tape-i"><b>{lbl}</b><span data-px="{k}">—</span>'
        f'<span class="c neu" data-chg="{k}">—</span></span>' for k, lbl in LQ_TAPE)
    return (f'\n<div class="lq-tape mono" role="region" aria-label="{LQ_UI[lang]["board"]}">\n'
            f'  <span class="lq-tape-k"><b class="dot"></b>{LQ_UI[lang]["board"]}</span>\n'
            f'{items}\n</div>\n')


def _lq_footer(lang):
    f = FOOTER[lang]
    fl = lambda en_h, tr_h: _flink(lang, en_h, tr_h)
    col = lambda title, rows: (f'    <div class="lq-fcol"><h2 class="mono">{title}</h2><ul>\n'
                               + "\n".join(f'      <li><a href="{h}"{x}>{t}</a></li>' for t, h, x in rows)
                               + '\n    </ul></div>')
    ext = ' target="_blank" rel="noopener"'
    wm = "".join(f'<span style="--i:{i}"{" class=s" if c == "/" else ""}>{c}</span>'
                 for i, c in enumerate("NO/CASHFLOW"))
    return f"""
<!-- FOOTER -->
<footer class="lq-foot">
  <div class="lq-fgrid">
    <div class="lq-fbrand">
      <p>{f['brand_desc']}</p>
      {_mood_line(lang)}
    </div>
{col(f['col_pages'], [(f['l_home'], fl('/', '/tr/'), ''), ('Finance Engineering', fl('/finance-engineering.html', '/tr/finance-engineering.html'), ''), (f['l_lab'], fl('/lab.html', '/tr/laboratuvar.html'), ''), (f['l_articles'], fl('/articles.html', '/tr/yazilar.html'), ''),
                      (f['l_macro'], fl('/macro.html', '/tr/macro.html'), ''), (f['l_indicators'], fl('/now/', '/tr/simdi/'), ''),
                      (f['l_calendar'], fl('/calendar.html', '/tr/takvim.html'), '')])}
{col(f['col_content'], [(f['l_bulletin'], fl('/bulletin_page.html', '/tr/bulletin_page.html'), ''), (f['l_archive'], fl('/archive.html', '/tr/arsiv.html'), ''),
                        (f['l_about'], fl('/about.html', '/tr/hakkinda.html'), ''),
                        (f['l_glossary'], fl('/glossary.html', '/tr/sozluk.html'), '')])}
{col(f['col_social'], [('Twitter / X', 'https://twitter.com/No_CashFlow', ext), ('LinkedIn', 'https://www.linkedin.com/in/orkunbicen/', ext),
                       (f['l_rss'], fl('/feed-en.xml', '/feed-tr.xml'), ''), (f['l_email'], 'mailto:orkun@nocashflow.net', '')])}
  </div>
  <div class="wm rv" aria-hidden="true">{wm}</div>
  <div class="foot mono">
    <span>© <span data-year>2026</span> NoCashFlow.net · Barcelona · {f['disclaimer']}</span>
    <span><a href="{fl('/privacy.html', '/tr/privacy.html')}">{f['l_privacy']}</a> · <a href="{fl('/legal.html', '/tr/legal.html')}">{f['l_legal']}</a> · <a href="{fl('/disclaimer.html', '/tr/disclaimer.html')}">{f['l_disclaimer']}</a></span>
  </div>
</footer>
"""


def _lq(kind):
    return _design(kind) == "liquid"


def _chrome_top(kind, broadsheet_html):
    """Cursor/sweep/read-progress overlays → Liquid's single progress line."""
    return '<div class="progress" aria-hidden="true"></div>\n' if _lq(kind) else broadsheet_html


def _chrome_nav(kind, active_key, lang, sw_href):
    return _lq_nav(active_key, lang, sw_href) if _lq(kind) else _nav_html(active_key, lang, sw_href)


def _chrome_ticker(kind, lang):
    return "" if _lq(kind) else ticker_html(lang)


def _chrome_mast(kind, mast_page, lang):
    """Home: the hero carries the dateline. Inner pages: thin market line."""
    if not _lq(kind):
        return masthead(mast_page, lang)
    return "" if mast_page == "index" else _lq_tape(lang)


def _chrome_foot(kind, lang):
    return _lq_footer(lang) if _lq(kind) else footer(lang)


# ── Liquid inner-page head (Faz 5) ───────────────────────────────────────────
def _lq_title(t):
    """Article titles: 'A — B' → A in sans, B serif italic on its own line.
    Titles that already carry <em> (page heads) keep their own emphasis."""
    if " — " in t and "<" not in t:
        a, b = t.split(" — ", 1)
        return (f'<span class="ln"><span>{a} —</span></span>'
                f'<span class="ln" style="--i:1"><span><em>{b}</em></span></span>')
    return f'<span class="ln"><span>{t}</span></span>'


def _lq_hero(meta_k, meta_rest, title_html, dek, aside=""):
    k = f"<span><b>{meta_k}</b>{meta_rest}</span>" if meta_k else ""
    aside = f'<div class="p-aside mono fade" style="--i:5">{aside}</div>' if aside else ""
    return (f'<header class="p-hero rv" data-rv-now>\n'
            f'  <div class="p-meta mono fade">{k}</div>\n'
            f'  <h1 class="p-title">{title_html}</h1>\n'
            f'  <div class="p-sub"><p class="p-dek fade" style="--i:4">{dek}</p>{aside}</div>\n'
            f'</header>')


_PAGE_HEAD = re.compile(
    r'<header class="page-head"(?P<attr>[^>]*)>\s*'
    r'<div class="page-eyebrow">(?P<k>.*?)(?P<rest>\s*<span class="divider"></span>.*?)?</div>\s*'
    r'<h1 class="page-title">(?P<t>.*?)</h1>\s*'
    r'<p class="page-dek">(?P<d>.*?)</p>(?P<x>.*?)</header>', re.S)
_DIVIDER = re.compile(r'\s*<span class="divider"></span>\s*')


def _lq_page_head(html):
    """Rewrite the shared Broadsheet page head (content/<lang>/<page>.html,
    indicator pages) into the Liquid hero. Same strings, new markup — content
    files stay single-source. Extra head content (forms, notices) follows the
    dek; an id on the header (anchors like #subscribe) is kept."""
    def sub(m):
        aside = _DIVIDER.sub("<br/>", (m["rest"] or "").strip()).removeprefix("<br/>")
        hero = _lq_hero(m["k"].strip(), "", _lq_title(m["t"].strip()), m["d"].strip(), aside.strip())
        idm = re.search(r'\bid="[^"]+"', m["attr"] or "")
        if idm:
            hero = hero.replace('<header class="p-hero rv"', f'<header {idm.group(0)} class="p-hero rv"', 1)
        x = m["x"].strip()
        if x:
            hero = hero.replace("\n</header>", f'\n  <div class="p-extra fade" style="--i:5">{x}</div>\n</header>', 1)
        return hero
    return _PAGE_HEAD.sub(sub, html, count=1)


def scripts(page, lang):
    p = PAGES[page]
    out = ['<script src="/app.js?v=mx2"></script>']
    foot = _read(f"foot/{page}.html")          # page-specific NCF.init + JS (verbatim)
    if foot:
        out.append(foot)
    else:                                       # default ticker init (e.g. legal pages)
        out.append("<script>window.NCF.init({ ticker: ['spx','gold','dxy','us10y','vix','brent','eurusd'] });</script>")
    out.append(
        "<script>document.querySelectorAll('[data-set-lang]').forEach(function(a){"
        "a.addEventListener('click',function(){try{localStorage.setItem('ncf_lang',"
        "a.getAttribute('data-set-lang'));}catch(e){}});});</script>"
    )
    if p.get("splash") and lang == "en":       # splash lives only on the en root
        out.append('<script src="/splash.js"></script>')
    return "\n".join(out)


# ── assembly ─────────────────────────────────────────────────────────────────
def inject_article_list(html, lang, liquid=False):
    """Replace the placeholder in yazilar with teaser cards generated from the
    ARTICLES registry, each linking to its own article page."""
    if "<!--NCF:ARTICLE_LIST-->" not in html:
        return html
    if liquid:   # same rows as the Liquid home: whole row is the link
        rows = []
        for slug in ARTICLE_ORDER:
            a = ARTICLES[slug]
            rows.append(
                f'<a class="row lq-art" href="{article_path(slug, lang)}" data-cur-label="{"Read" if lang == "en" else "Oku"}">'
                f'<span class="n">{a["num"]}</span>'
                f'<span class="b"><h4>{a["title"][lang]}</h4><p>{a["dek"][lang]}</p></span>'
                f'<span class="meta mono">{a["cat"][lang]}<br/>{a["date_disp"][lang]} · {a["read"][lang]}</span>'
                f'<span class="ar" aria-hidden="true">→</span></a>')
        return html.replace("<!--NCF:ARTICLE_LIST-->", '<div class="rows">' + "".join(rows) + "</div>")
    rows = []
    for slug in ARTICLE_ORDER:
        a = ARTICLES[slug]
        rows.append(
            '    <div class="art-row">\n'
            f'      <div class="n">{a["num"]}</div>\n'
            '      <div class="body">\n'
            f'        <div class="tag-line">{a["cat"][lang]} · {a["date_disp"][lang]} · {a["read"][lang]}</div>\n'
            f'        <h3><a href="{article_path(slug, lang)}">{a["title"][lang]}</a></h3>\n'
            f'        <p>{a["dek"][lang]}</p>\n'
            '      </div>\n'
            '      <div class="arrow">→</div>\n'
            '    </div>')
    list_html = '<div class="art-list">\n' + "\n".join(rows) + "\n  </div>"
    return html.replace("<!--NCF:ARTICLE_LIST-->", list_html)


# ── dashboard shell (data/dashboard-mock.json → build-time render) ───────────
# PROTOTYPE STAGE. Every figure the dashboard renders is mock content from
# data/dashboard-mock.json and is labelled as demo data on the page. The
# renderers below own the component structure; connecting a real feed later
# means changing what fills these dicts, not the markup they produce.
#
# scripts/fetch_markets.py and scripts/fetch_watchlists.py still run in CI and
# still write data/markets.json, watchlists.json and charts.json — they are the
# feed this shell is designed to accept, kept warm for that day.
DASH_MODE = "mock"          # "mock" → dashboard-mock.json (current stage)


def _L(v, lang):
    """Mock values are either a plain string or {"en": …, "tr": …}."""
    if isinstance(v, dict):
        return v.get(lang, v.get("en", ""))
    return v


def _dir_of(txt):
    """Direction from a printed change string — the sign on screen wins."""
    t = str(txt).strip()
    if t.startswith("−") or t.startswith("-"):
        return "down"
    if t.startswith("+"):
        return "up"
    return "neu"


def _pc_cell(txt):
    """Perf cell: the site's tinted percentage, keyed off the printed sign."""
    if txt in (None, "", "—"):
        return '<td class="pc">—</td>'
    d = _dir_of(txt)
    if d == "neu":
        return f'<td class="pc" style="color:var(--text-mute)">{txt}</td>'
    try:
        av = abs(float(str(txt).replace("−", "-").rstrip("%").replace(",", "")))
    except ValueError:
        av = 1.0
    a = min(0.24, 0.045 + av * 0.017)
    rgb, color = (("26,127,60", "var(--green)") if d == "up" else ("179,18,43", "var(--red)"))
    return f'<td class="pc" style="color:{color};background:rgba({rgb},{a:.3f})">{txt}</td>'


def _spark_svg(vals, up, cls="dsh-spark", w=264, h=40):
    if not vals:
        return ""
    lo, hi = min(vals), max(vals)
    rng = (hi - lo) or 1.0
    n, pad = len(vals), 3
    pts = " ".join(
        f"{round(i * w / (n - 1), 1)},{round(h - pad - (v - lo) / rng * (h - 2 * pad), 1)}"
        for i, v in enumerate(vals))
    stroke = "var(--green)" if up else "var(--red)"
    return (f'<svg class="{cls}" viewBox="0 0 {w} {h}" aria-hidden="true"><polyline fill="none" '
            f'stroke="{stroke}" stroke-width="1.4" points="{pts}"/></svg>')


def _plot_svg(pts):
    """Main chart line — same idiom as the macro page's curve/liquidity SVGs."""
    if not pts or len(pts) < 2:
        return ""
    lo, hi = min(pts), max(pts)
    rng = (hi - lo) or 1.0
    x0, x1, y0, y1 = 52, 706, 18, 214
    n = len(pts)

    def yy(v):
        return round(y1 - (v - lo) / rng * (y1 - y0), 1)

    xs = [round(x0 + i * (x1 - x0) / (n - 1), 1) for i in range(n)]
    poly = " ".join(f"{xs[i]},{yy(v)}" for i, v in enumerate(pts))
    g1, g2, g3 = hi, (hi + lo) / 2, lo
    return (f'<svg viewBox="0 0 720 232" role="img" aria-label="price series">'
            f'<line x1="{x0}" y1="{y0}" x2="{x0}" y2="{y1}" stroke="var(--border)"/>'
            f'<line x1="{x0}" y1="{y1}" x2="{x1}" y2="{y1}" stroke="var(--border)"/>'
            f'<g class="mono" font-size="10" fill="var(--text-mute)">'
            f'<text x="6" y="{yy(g1)+4}">{g1:,.0f}</text>'
            f'<text x="6" y="{yy(g2)+4}">{g2:,.0f}</text>'
            f'<text x="6" y="{yy(g3)+4}">{g3:,.0f}</text></g>'
            f'<polyline fill="none" stroke="var(--amber)" stroke-width="2.5" '
            f'stroke-linejoin="round" points="{poly}"/>'
            f'<circle cx="{xs[-1]}" cy="{yy(pts[-1])}" r="3.5" fill="var(--amber)"/></svg>')


DASH_UI = {
    "en": {"watch": "On list", "unwatch": "—", "research": "Research →",
           "states": ["Editorial", "No content yet", "Major event"],
           "empty": "No story cleared the relevance bar in the latest run. This "
                    "section only shows stories retrieved from a named publisher "
                    "and linked back to it — when nothing qualifies it stays "
                    "empty rather than filled with generated text.",
           "news_meta": "{n} stories · retrieved &amp; ranked · each links to its publisher · {stamp}",
           "news_none": "No story cleared the relevance bar in the latest run · {stamp}",
           "listcount": "{n} lists · {t} instruments",
           "meta": "Curated thematic lists. Structure and columns are final; the "
                   "figures are demo data.",
           "mcap": "Mkt cap", "rev": "Revenue", "eps": "Earnings", "rel": "Rel. perf",
           "theme": "Theme", "list": "List", "name": "Company"},
    "tr": {"watch": "Listede", "unwatch": "—", "research": "Araştırma →",
           "states": ["Editoryal", "Henüz içerik yok", "Büyük olay"],
           "empty": "Son çalıştırmada hiçbir haber alaka eşiğini geçmedi. Bu bölüm "
                    "yalnızca adı belli bir yayıncıdan derlenen ve kaynağına "
                    "bağlanan haberleri gösterir — uygun haber yoksa üretilmiş "
                    "metinle doldurulmaz, boş kalır.",
           "news_meta": "{n} haber · derlendi &amp; sıralandı · her biri kaynağına bağlanır · {stamp}",
           "news_none": "Son çalıştırmada hiçbir haber alaka eşiğini geçmedi · {stamp}",
           "listcount": "{n} liste · {t} enstrüman",
           "meta": "Küratör tematik listeleri. Yapı ve sütunlar nihai; değerler "
                   "demo veridir.",
           "mcap": "Piyasa değeri", "rev": "Gelir", "eps": "Kâr", "rel": "Gör. perf.",
           "theme": "Tema", "list": "Liste", "name": "Şirket"},
}


def inject_dashboard(html, lang):
    if "<!--NCF:DASH_OVERVIEW-->" not in html:
        return html
    M = DASH_MOCK or {}
    U = DASH_UI[lang]
    lab = M.get("labels", {})

    def T(key):
        return _L(lab.get(key, ""), lang)

    # ── header labelling: this page must never read as live ──────────────────
    html = html.replace("<!--NCF:DASH_EDITION-->", T("edition"))
    html = html.replace("<!--NCF:DASH_STATUS-->", T("status"))
    html = html.replace("<!--NCF:DASH_PENDING-->", T("pending"))
    html = html.replace("<!--NCF:DASH_NOTICE-->",
                        f'<div class="dsh-notice"><b>{T("mode")}</b>'
                        f'<span>{T("notice")}</span></div>')

    # ── §01 market overview ──────────────────────────────────────────────────
    # Cards carry data-live-px / data-live-chg — deliberately NOT data-px, which
    # the shared app.js snapshot painter owns and would overwrite; the
    # build-time mock value is what shows until the first response lands, and
    # what stays (marked stale) if the endpoint is unreachable.
    LIVE_KEY = {"SPX": "sp500", "NDX": "nasdaq100", "DJI": "dowjones",
                "RUT": "russell2000", "VIX": "vix", "US10Y": "us10y",
                "DXY": "dxy", "BTC": "bitcoin"}
    html = html.replace("<!--NCF:DASH_OVERVIEW-->", "".join(
        f'<div class="dsh-ovc" data-inst="{LIVE_KEY.get(o["sym"], "")}">'
        f'<div class="top"><span class="sym">{o["sym"]}</span>'
        f'<span class="dsh-tag">{_L(o["status"], lang)}</span></div>'
        f'<div class="name">{_L(o["name"], lang)}</div>'
        f'<div class="v" data-live-px="{LIVE_KEY.get(o["sym"], "")}">{o["value"]}</div>'
        f'<div class="d {o["dir"]}" data-live-chg="{LIVE_KEY.get(o["sym"], "")}">{o["chg"]}</div>'
        f'{_spark_svg(o["spark"], o["dir"] == "up", "", 240, 34)}</div>'
        for o in M.get("overview", [])))

    # ── §02 the chart ────────────────────────────────────────────────────────
    html = inject_dash_chart(html, lang)

    # ── §03 what's moving markets (three states, switchable) ─────────────────
    html = inject_dash_news(html, lang)

    # ── §04 themes ───────────────────────────────────────────────────────────
    html = html.replace("<!--NCF:DASH_THEMES-->", "".join(
        f'<div class="dsh-th"><div class="nm">{_L(t["name"], lang)}</div>'
        f'<div class="ds">{_L(t["desc"], lang)}</div>'
        f'<div class="pf {t["dir"]}">{t["perf"]}</div>'
        f'<div class="mo"><i class="{"" if t["dir"] == "up" else "neg"}" '
        f'style="width:{t["momentum"]}%"></i></div>'
        f'<div class="as">' + "".join(f'<span class="dsh-tag">{a}</span>' for a in t["assets"]) +
        f'</div><div class="lk">{_L(t["status"], lang)} · {U["research"]}</div></div>'
        for t in M.get("themes", [])))

    # ── §05 sector rotation ──────────────────────────────────────────────────
    def rot_row(s):
        lag = s["state"] in ("lag", "neutral")
        return ('<tr><td class="nm">' + s["sym"] +
                f'<div class="full">{_L(s["name"], lang)}</div></td>'
                + _pc_cell(s["d1"]) + _pc_cell(s["d7"]) + _pc_cell(s["d30"]) +
                f'<td><span class="dsh-rs"><span class="track">'
                f'<i class="fill{" lag" if lag else ""}" style="width:{s["rs"]}%"></i>'
                f'</span><b>{s["rs"]}</b></span></td>'
                f'<td><span class="dsh-tag {"up" if s["state"] == "lead" else ("down" if s["state"] == "lag" else "")}">'
                f'{_L(s["rotation"], lang)}</span></td></tr>')
    html = html.replace("<!--NCF:DASH_ROTATION-->",
                        "".join(rot_row(s) for s in M.get("sectors", [])))

    # ── §06 top movers ───────────────────────────────────────────────────────
    on_list = f'<span class="dsh-tag amber">{U["watch"]}</span>'

    def mover_row(m):
        return ('<tr><td class="nm">' + m["sym"] +
                f'<div class="full">{m["name"]}</div></td>'
                f'<td><span class="dsh-tag">{_L(m["theme"], lang)}</span></td>'
                f'<td class="num">{m["price"]}</td>' + _pc_cell(m["chg"]) +
                f'<td class="num">{m["vol"]}</td><td class="num">{m["rvol"]}</td>'
                f'<td class="num">{m["mcap"]}</td>'
                f'<td>{_L(m["catalyst"], lang)}</td>'
                '<td>' + (on_list if m["watch"] else U["unwatch"]) + '</td></tr>')
    html = html.replace("<!--NCF:DASH_MOVERS-->",
                        "".join(mover_row(m) for m in M.get("movers", [])))

    # ── §07 watchlists ───────────────────────────────────────────────────────
    html = inject_dash_lists(html, lang)

    # ── §08 crypto board ─────────────────────────────────────────────────────
    html = html.replace("<!--NCF:DASH_CRYPTO-->", "".join(
        f'<div class="dsh-crc"><div class="sym">{c["sym"]}</div>'
        f'<div class="name">{c["name"]}</div><div class="v">{c["price"]}</div>'
        f'<div class="d {c["dir"]}">{c["chg"]}</div>'
        f'<div class="kv"><span>{U["mcap"]}</span><span>{c["mcap"]}</span></div>'
        f'<div class="kv"><span>Dom.</span><span>{c["dom"]}</span></div>'
        f'{_spark_svg(c["spark"], c["dir"] == "up", "", 220, 30)}'
        f'<div class="tg"><span class="dsh-tag">{_L(c["tag"], lang)}</span></div></div>'
        for c in M.get("crypto", [])))
    html = html.replace("<!--NCF:DASH_CRYPTO_STATS-->", "".join(
        f'<div class="dsh-mini"><div class="k">{_L(s["k"], lang)}</div>'
        f'<div class="v">{s["v"]}</div>'
        f'<div class="d {s["dir"]}" style="font-family:var(--mono);font-size:12px;'
        f'margin-top:3px">{_L(s["d"], lang)}</div></div>'
        for s in M.get("crypto_stats", [])))

    # ── §09 market leaders, grouped ──────────────────────────────────────────
    groups = []
    for g in M.get("leaders", []):
        rows = "".join(
            '<tr><td class="nm">' + r["sym"] + f'<div class="full">{r["name"]}</div></td>'
            f'<td class="num">{r["mcap"]}</td>'
            + _pc_cell(r["rev"]) + _pc_cell(r["eps"]) + _pc_cell(r["rel"]) +
            f'<td><span class="dsh-tag">{_L(r["theme"], lang)}</span></td>'
            '<td>' + (on_list if r["watch"] else U["unwatch"]) + '</td></tr>'
            for r in g["rows"])
        groups.append(
            f'<div class="dsh-grp"><h5>{_L(g["group"], lang)}</h5><div class="dsh-scroll">'
            f'<table class="dsh-table" style="min-width:660px"><thead><tr>'
            f'<th>{U["name"]}</th><th class="num">{U["mcap"]}</th>'
            f'<th class="pc">{U["rev"]}</th><th class="pc">{U["eps"]}</th>'
            f'<th class="pc">{U["rel"]}</th><th>{U["theme"]}</th><th>{U["list"]}</th>'
            f'</tr></thead><tbody>{rows}</tbody></table></div></div>')
    html = html.replace("<!--NCF:DASH_LEADERS-->", "".join(groups))

    # ── §10 commodities & FX ─────────────────────────────────────────────────
    def quote_row(q):
        return ('<tr><td class="nm">' + q["sym"] +
                f'<div class="full">{_L(q["name"], lang)}</div></td>'
                f'<td class="num">{q["price"]}</td>' + _pc_cell(q["chg"]) + '</tr>')
    html = html.replace("<!--NCF:DASH_COMMODITIES-->",
                        "".join(quote_row(q) for q in M.get("commodities", [])))
    html = html.replace("<!--NCF:DASH_FX-->",
                        "".join(quote_row(q) for q in M.get("fx", [])))

    # ── §11 macro snapshot (compact — the full read lives on macro.html) ─────
    html = html.replace("<!--NCF:DASH_MACROSNAP-->", "".join(
        f'<div class="dsh-mc"><div class="k">{_L(m["label"], lang)}</div>'
        f'<div class="v">{_L(m["value"], lang)}</div>'
        f'<div class="s {m["dir"]}">{_L(m["sub"], lang)}</div></div>'
        for m in M.get("macro", [])))
    return html


def inject_dash_chart(html, lang):
    """§02 — first view rendered server-side, every other view a client redraw."""
    C = (DASH_MOCK or {}).get("chart", {})
    insts = C.get("instruments", [])
    if not insts:
        return html
    ranges = C.get("ranges", [])
    axis = C.get("axis", {})
    first, r0 = insts[0], ("1Y" if "1Y" in ranges else ranges[0])

    payload = {"instruments": {}, "first": first["key"], "range": r0,
               "axis": {k: _L(v, lang) for k, v in axis.items()}}
    for i in insts:
        payload["instruments"][i["key"]] = {
            "label": i["label"], "sym": i["sym"],
            "metrics": [_L(m, lang) for m in i["metrics"]],
            "values": i["values"], "ranges": i["ranges"]}

    rr = first["ranges"][r0]
    ax = _L(axis.get(r0, []), lang)
    html = html.replace("<!--NCF:DASH_CHART_TITLE-->", first["label"])
    html = html.replace("<!--NCF:DASH_CHART_CAP-->", f'{first["sym"]} · {r0} {rr["chg"]}')
    html = html.replace("<!--NCF:DASH_CHART_RANGES-->", "".join(
        f'<button type="button" class="filter-btn{" active" if r == r0 else ""}" '
        f'data-range="{r}">{r}</button>' for r in ranges))
    html = html.replace("<!--NCF:DASH_CHART_INSTRUMENTS-->", "".join(
        f'<button type="button" class="filter-btn{" active" if i is first else ""}" '
        f'data-inst="{i["key"]}">{i["label"]}</button>' for i in insts))
    html = html.replace("<!--NCF:DASH_CHART_TYPES-->", "".join(
        f'<button type="button" class="filter-btn{" active" if n == 0 else ""}" '
        f'data-type="{n}">{t}</button>'
        for n, t in enumerate(_L(C.get("types", {"en": []}), lang))))
    html = html.replace("<!--NCF:DASH_CHART_COMPARE-->",
                        "+ " + _L(C.get("compare", ""), lang))
    html = html.replace("<!--NCF:DASH_CHART_LEGEND-->",
                        f'<i></i><span id="dsh-legend-a">{first["sym"]}</span>')
    html = html.replace("<!--NCF:DASH_CHART_SVG-->", _plot_svg(rr["p"]))
    html = html.replace("<!--NCF:DASH_CHART_AXIS-->",
                        "".join(f"<span>{a}</span>" for a in ax))
    html = html.replace("<!--NCF:DASH_CHART_METRICS-->", "".join(
        f'<div class="dsh-mini"><div class="k">{_L(m, lang)}</div>'
        f'<div class="v" data-metric="{n}">{first["values"][n]}</div></div>'
        for n, m in enumerate(first["metrics"])))
    return html.replace("<!--NCF:DASH_CHART_DATA-->",
                        json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def _news_when(iso, lang):
    """Relative age from the publisher's own timestamp — never invented."""
    if not iso:
        return ""
    try:
        dt = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except Exception:
        return ""
    h = (datetime.now(timezone.utc) - dt).total_seconds() / 3600
    if h < 1:
        return "just now" if lang == "en" else "az önce"
    if h < 24:
        return f"{int(h)}h ago" if lang == "en" else f"{int(h)} sa önce"
    d = int(h // 24)
    return f"{d}d ago" if lang == "en" else f"{d} gün önce"


NEWS_CATS = {
    "rates":      {"en": "Rates", "tr": "Faiz"},
    "energy":     {"en": "Energy", "tr": "Enerji"},
    "crypto":     {"en": "Crypto", "tr": "Kripto"},
    "fx":         {"en": "FX", "tr": "Döviz"},
    "technology": {"en": "Technology", "tr": "Teknoloji"},
    "policy":     {"en": "Policy", "tr": "Politika"},
    "equities":   {"en": "Equities", "tr": "Hisse"},
    "markets":    {"en": "Markets", "tr": "Piyasa"},
}


def inject_dash_news(html, lang):
    """§03 — retrieved stories, or the authored empty state. Never both, and
    never a fabricated headline: every item below came off a publisher's feed
    and links back to it."""
    U = DASH_UI[lang]
    stories = (NEWS or {}).get("stories") or []
    ev = (DASH_MOCK or {}).get("news_event", {})

    def item(i, n):
        cat = _L(NEWS_CATS.get(n.get("category", "markets"), {"en": "Markets", "tr": "Piyasa"}), lang)
        chips = "".join(f'<span class="dsh-tag">{a}</span>' for a in n.get("assets", []))
        when = _news_when(n.get("published"), lang)
        src = n.get("source", "")
        meta = f"{src} · {when}" if when else src
        summary = (f'<div class="b">{n["summary"]}</div>' if n.get("summary") else "")
        return (f'<div class="dsh-item"><div class="n">{i:02d}</div><div>'
                f'<div class="h"><a href="{n["url"]}" target="_blank" rel="noopener noreferrer">'
                f'{n["headline"]}</a></div>{summary}'
                f'<div class="meta"><span class="dsh-tag amber">{cat}</span>{chips}'
                f'<span class="src">{meta}</span></div></div>'
                f'<div class="dsh-imp {n.get("importance", "low")}"><i></i><i></i><i></i></div></div>')

    listing = ("".join(item(i, n) for i, n in enumerate(stories, 1)))
    empty = f'<div class="dsh-empty" data-state="1"{"" if not stories else " hidden"}>{U["empty"]}</div>'
    event = (f'<div class="dsh-event" data-state="2" hidden>'
             f'<span class="dsh-tag solid">{_L(ev.get("tag", ""), lang)}</span>'
             f'<div class="h">{_L(ev.get("h", ""), lang)}</div>'
             f'<div class="b">{_L(ev.get("b", ""), lang)}</div></div>')

    blocks, buttons = "", []
    if stories:
        blocks = f'<div class="dsh-news" data-state="0">{listing}</div>'
        buttons.append((0, U["states"][0]))
    buttons.append((1, U["states"][1]))
    buttons.append((2, U["states"][2]))
    switch = ('<div class="filters dsh-tabs" id="dsh-news-states">' + "".join(
        f'<button type="button" class="filter-btn{" active" if n == buttons[0][0] else ""}" '
        f'data-news-state="{n}">{label}</button>' for n, label in buttons) + "</div>")

    stamp = _fmt_stamp((NEWS or {}).get("updated", ""), lang) if (NEWS or {}).get("updated") else "—"
    meta = (U["news_meta"].format(n=len(stories), stamp=stamp) if stories
            else U["news_none"].format(stamp=stamp))
    html = html.replace("<!--NCF:DASH_NEWS_META-->", meta)
    return html.replace("<!--NCF:DASH_NEWS-->", switch + blocks + empty + event)


def inject_dash_lists(html, lang):
    """§07 — the twelve thematic lists, every table rendered at build time."""
    W = (DASH_MOCK or {}).get("watchlists", {})
    U = DASH_UI[lang]
    lists, quotes = W.get("lists", []), W.get("quotes", {})
    if not lists:
        return html
    html = html.replace("<!--NCF:DASH_WL_TABS-->", "".join(
        f'<button type="button" class="filter-btn{" active" if i == 0 else ""}" '
        f'data-list="{l["key"]}">{l["name"]}</button>' for i, l in enumerate(lists)))

    def row(q):
        return ('<tr><td class="nm">' + q["sym"] +
                f'<div class="full">{q["name"]}</div></td>'
                f'<td class="num">{q["price"]}</td>'
                + "".join(_pc_cell(q[k]) for k in ("d1", "d7", "d30", "ytd", "y1")) +
                f'<td class="sk">{_spark_svg(q["spark"], _dir_of(q["d1"]) != "down", "dsh-spark", 220, 34)}</td></tr>')

    html = html.replace("<!--NCF:DASH_WL_TABLE-->", "".join(
        f'<tbody data-list="{l["key"]}"{"" if i == 0 else " hidden"}>'
        + "".join(row(quotes[t]) for t in l["tickers"] if t in quotes) + "</tbody>"
        for i, l in enumerate(lists)))
    html = html.replace("<!--NCF:DASH_WL_COUNT-->",
                        U["listcount"].format(n=len(lists), t=len(quotes)))
    return html.replace("<!--NCF:DASH_WL_META-->", U["meta"])


# ── macro "the regime" (data/macro2.json + human macro-notes.json) ───────────
MACRO2_LABELS = {
    "inflation": {"en": ["Headline CPI · YoY", "Core CPI · YoY", "Core PCE · YoY", "5y5y Breakeven"],
                  "tr": ["Manşet TÜFE · YoY", "Çekirdek TÜFE · YoY", "Çekirdek PCE · YoY", "5y5y Başabaş"]},
    "fed": {"en": ["Target range", "Balance sheet", "Reverse repo", "Dot plot '26"],
            "tr": ["Hedef aralık", "Bilanço", "Ters repo", "Nokta grafik '26"]},
    "liquidity": {"en": ["M2 supply", "Net liquidity", "Stablecoin supply"],
                  "tr": ["M2 arzı", "Net likidite", "Stablecoin arzı"]},
    "growth": {"en": ["Empire State Mfg", "Nonfarm payrolls", "Jobless claims", "GDPNow · Q2"],
               "tr": ["Empire State İmalat", "Tarım dışı istihdam", "İşsizlik başvuruları", "GDPNow · Ç2"]},
    "rates": {"en": ["US 2Y", "US 10Y", "2s10s spread", "HY spread"],
              "tr": ["ABD 2Y", "ABD 10Y", "2s10s farkı", "HY farkı"]},
}


def _mstat(label, s, note=""):
    sub = s.get("sub", "")
    sub_html = f'<div class="sub {s.get("dir", "neu")}">{sub}</div>' if sub else ""
    note_html = f'<div class="note">{note}</div>' if note else ""
    return (f'<div class="mcr-stat"><div class="lab">{label}</div>'
            f'<div class="big">{s.get("v", "—")}</div>{sub_html}{note_html}</div>')


def _mstats(section, lang):
    labels = MACRO2_LABELS[section][lang]
    stats = MACRO2.get(section) if section in ("inflation", "growth") else MACRO2.get(section, {}).get("stats", [])
    notes = (MACRO_NOTES.get("stat_notes", {}) or {}).get(section, [])
    out = []
    for i, s in enumerate(stats):
        note = notes[i] if i < len(notes) else ""
        out.append(_mstat(labels[i] if i < len(labels) else "", s, note))
    return "".join(out)


def _mread(key):
    note = (MACRO_NOTES.get("notes", {}) or {}).get(key, {}) or {}
    body = note.get("body", "")
    if not body:
        return ""
    by = note.get("by", "")
    by_html = f'<div class="by">{by}</div>' if by else ""
    return (f'<div class="mcr-read"><div class="tag">{note.get("tag", "The read")}</div>'
            f'<p>{body}</p>{by_html}</div>')


def _curve_svg(curve):
    if not curve:
        return ""
    ys = [c["y"] for c in curve]
    lo, hi = min(ys) - 0.3, max(ys) + 0.3
    n = len(curve)
    xs = [70, 134, 198, 304, 370, 440, 524] if n == 7 else \
         [round(44 + i * 504 / (n - 1)) for i in range(n)]

    def yy(v):
        return round(24 + (hi - v) / (hi - lo) * 164, 1)

    pts = " ".join(f"{xs[i]},{yy(c['y'])}" for i, c in enumerate(curve))
    circles = "".join(f'<circle cx="{xs[i]}" cy="{yy(c["y"])}" r="3"/>' for i, c in enumerate(curve))
    tlabels = "".join(f'<text x="{xs[i]}" y="204">{c["tenor"]}</text>' for i, c in enumerate(curve))
    g1, g2, g3 = hi, (hi + lo) / 2, lo
    return (f'<svg viewBox="0 0 560 230" role="img" aria-label="US Treasury yield curve">'
            f'<line x1="44" y1="24" x2="44" y2="188" stroke="var(--border)"/>'
            f'<line x1="44" y1="188" x2="548" y2="188" stroke="var(--border)"/>'
            f'<g class="mono" font-size="10" fill="var(--text-mute)">'
            f'<text x="8" y="{yy(g1)+4}">{g1:.1f}</text><text x="8" y="{yy(g2)+4}">{g2:.1f}</text>'
            f'<text x="8" y="{yy(g3)+4}">{g3:.1f}</text></g>'
            f'<polyline fill="none" stroke="var(--amber)" stroke-width="2.5" points="{pts}"/>'
            f'<g fill="var(--amber)">{circles}</g>'
            f'<g class="mono" font-size="9.5" fill="var(--text-mute)" text-anchor="middle">{tlabels}</g>'
            f'</svg>')


def _liq_svg(series, ymin, ymax):
    if not series:
        return ""
    n = len(series)
    ymin = ymin if ymin is not None else min(series)
    ymax = ymax if ymax is not None else max(series)
    rng = (ymax - ymin) or 1.0

    def yy(v):
        return round(186 - (v - ymin) / rng * 166, 1)

    xs = [round(44 + i * 504 / (n - 1)) for i in range(n)]
    pts = " ".join(f"{xs[i]},{yy(v)}" for i, v in enumerate(series))
    lx, ly = xs[-1], yy(series[-1])
    g1, g2, g3 = ymax, (ymax + ymin) / 2, ymin
    return (f'<svg viewBox="0 0 560 220" role="img" aria-label="Net liquidity">'
            f'<line x1="44" y1="20" x2="44" y2="186" stroke="var(--border)"/>'
            f'<line x1="44" y1="186" x2="548" y2="186" stroke="var(--border)"/>'
            f'<g class="mono" font-size="10" fill="var(--text-mute)">'
            f'<text x="8" y="{yy(g1)+4}">{g1:.1f}</text><text x="8" y="{yy(g2)+4}">{g2:.1f}</text>'
            f'<text x="8" y="{yy(g3)+4}">{g3:.1f}</text></g>'
            f'<polyline fill="none" stroke="var(--amber)" stroke-width="2.5" points="{pts}"/>'
            f'<circle cx="{lx}" cy="{ly}" r="3.5" fill="var(--amber)"/></svg>')


# ── Liquid charts (Faz 6): terrain canvas (liquid.js) + plain SVG line chart
# fallback for no-JS. Markup reference: demos/d-liquid/gen.py chart()/terrain().
def _lq_smooth(pts):
    d = f"M{pts[0][0]:.2f} {pts[0][1]:.2f}"
    for i in range(len(pts) - 1):
        p0, p1, p2, p3 = pts[max(0, i - 1)], pts[i], pts[i + 1], pts[min(len(pts) - 1, i + 2)]
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        d += f" C{c1[0]:.2f} {c1[1]:.2f} {c2[0]:.2f} {c2[1]:.2f} {p2[0]:.2f} {p2[1]:.2f}"
    return d


def _lq_chart(vals, lo, hi, yfmt, xlabels=None, label_all=False, vfmt="{:.2f}", smooth=False):
    n = len(vals)
    if n < 2 or hi == lo:
        return ""
    pts = [(i / (n - 1) * 100, (1 - (v - lo) / (hi - lo)) * 100) for i, v in enumerate(vals)]
    line = _lq_smooth(pts) if smooth else "M" + " L".join(f"{x:.2f} {y:.2f}" for x, y in pts)
    grid = "".join(f'<line class="grid" x1="0" x2="100" y1="{y}" y2="{y}"/>' for y in (0, 50, 100))
    yl = "".join(f'<span class="yl" style="top:{y}%">{yfmt.format(hi - (hi - lo) * y / 100)}</span>' for y in (0, 50, 100))
    xl = "".join(f'<span class="xl" style="left:{pts[i][0]:.2f}%">{t}</span>' for i, t in enumerate(xlabels or []))
    dots = ""
    for i, (x, y) in enumerate(pts):
        last = i == n - 1
        if label_all or last:
            dots += (f'<span class="pt{" last" if last else ""}" style="left:{x:.2f}%;top:{y:.2f}%"></span>'
                     f'<span class="vl{" alt" if (label_all and i % 2 and not last) else ""}" style="left:{x:.2f}%;top:{y:.2f}%">{vfmt.format(vals[i])}</span>')
    return (f'<div class="ch"><svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">'
            '<defs><linearGradient id="lq-area" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="rgba(255,75,38,.28)"/>'
            '<stop offset="1" stop-color="rgba(255,75,38,0)"/></linearGradient></defs>'
            f'{grid}<path class="area" d="{line} L100 100 L0 100 Z"/><path class="line" pathLength="1" d="{line}"/></svg>'
            f'{yl}{xl}{dots}</div>')


def _lq_terrain(vals, labels, fallback, pre="", suf="%", dec=2, key=False, aria=""):
    pts = html_escape(json.dumps([{"l": l, "v": v} for l, v in zip(labels, vals)], separators=(",", ":")), quote=True)
    lab = ' data-labels="key"' if key else ""
    aria_attr = f' role="img" aria-label="{aria}"' if aria else ' aria-hidden="true"'
    return (f'<div class="tr"><canvas data-curve="{pts}" data-pre="{pre}" data-suf="{suf}" data-dec="{dec}"'
            f'{lab}{aria_attr}></canvas>{fallback}</div>')


def _lq_macro_stats(section, lang):
    labels = MACRO2_LABELS[section][lang]
    stats = MACRO2.get(section) if section in ("inflation", "growth") else MACRO2.get(section, {}).get("stats", [])
    notes = (MACRO_NOTES.get("stat_notes", {}) or {}).get(section, [])
    out = []
    for i, st in enumerate(stats):
        sub = st.get("sub", "")
        note = notes[i] if i < len(notes) else ""
        out.append(f'<div class="kpi fade" style="--i:{i}"><div class="lab">{labels[i] if i < len(labels) else ""}</div>'
                   f'<div><div class="big" data-scr>{st.get("v", "—")}</div>'
                   + (f'<div class="sub {st.get("dir", "neu")}">{_trl(sub, lang)}</div>' if sub else "")
                   + (f'<div class="note">{note}</div>' if note else "") + "</div></div>")
    return "".join(out)


def _lq_macro2(html, lang):
    """Liquid layout of the same macro page: containers renamed, generators swapped."""
    M = MACRO2 or {}
    html = re.sub(r'<div class="section-header"(?: style="[^"]*")?><div class="section-title"><span class="num">§ (\d+)</span>(.*?)</div>'
                  r'<div class="section-meta">(.*?)</div></div>',
                  lambda m: (f'<div class="sec-h sm rv"><span class="mono">§ {m[1]}</span>'
                             f'<h2><span class="ln"><span>{m[2]}</span></span></h2><span class="meta mono">{m[3]}</span></div>'),
                  html)
    for a, b in (('<div class="mcr-tape"><div class="mcr-tape-grid">', '<div class="sec tight nt mcr-tape"><div class="regime rv">'),
                 ('<div class="mcr-grid mcr-g4">', '<div class="kpis rv">'),
                 ('<div class="mcr-grid mcr-g2" style="align-content:start">', '<div class="kpis c2">'),
                 ('<div class="mcr-layout2">', '<div class="split rv">'),
                 ('<div class="mcr-chartwrap">', '<div class="panel">'),
                 ('<div class="mcr-odds">', '<div class="odds">')):
        html = html.replace(a, b)
    html = html.replace("<!--NCF:MACRO2_TAPE-->", "".join(
        f'<div class="rg fade" style="--i:{i}"><span class="k mono">{_trl(c["k"], lang)}</span><div><div class="v" data-scr>{_trl(c["v"], lang)}</div>'
        f'<div class="d mono {c.get("dir", "neu")}">{_trl(c.get("d"), lang) or "&nbsp;"}</div></div></div>'
        for i, c in enumerate(M.get("regime_tape", []))))
    for key, sec in (("INFLATION", "inflation"), ("FED_STATS", "fed"), ("LIQ_STATS", "liquidity"),
                     ("GROWTH", "growth"), ("RATES_STATS", "rates")):
        html = html.replace(f"<!--NCF:MACRO2_{key}-->", _lq_macro_stats(sec, lang))
    odds = _lq_upcoming_odds(M.get("fed", {}).get("cut_odds", []), M.get("updated", ""))
    if odds:
        html = html.replace("<!--NCF:MACRO2_FED_ODDS-->", "".join(
            f'<div class="odd"><span class="mono">{_trl(o["m"], lang)}</span><span class="bar"><i data-w="{min(max(o["p"], 0), 100):.1f}" style="--w:{min(max(o["p"], 0), 100):.1f}%"></i></span>'
            f'<span class="p">{o["p"]}%</span><span class="mv">{_trl(o["d"], lang) if o.get("d") and o["d"] != "implied" else ""}</span></div>'
            for o in odds))
    liq = M.get("liquidity", {})
    ls = liq.get("net_liq_series") or []
    if len(ls) > 1:
        lo = liq.get("y_min") if liq.get("y_min") is not None else min(ls)
        hi = liq.get("y_max") if liq.get("y_max") is not None else max(ls)
        html = html.replace("<!--NCF:MACRO2_LIQ_CHART-->", _lq_terrain(
            ls, [""] * len(ls), _lq_chart(ls, lo, hi, "${:.1f}T", vfmt="${:.2f}T"), pre="$", suf="T", key=True,
            aria="Net liquidity" if lang == "en" else "Net likidite"))
    cv = M.get("rates", {}).get("curve") or []
    if len(cv) > 1:
        ys = [c["y"] for c in cv]
        html = html.replace("<!--NCF:MACRO2_RATES_CHART-->", _lq_terrain(
            ys, [c["tenor"] for c in cv],
            _lq_chart(ys, min(ys) - .2, max(ys) + .2, "{:.1f}%", [c["tenor"] for c in cv], True, "{:.2f}", True),
            aria="US Treasury yield curve" if lang == "en" else "ABD Hazine getiri eğrisi"))
    return html


def inject_macro2(html, lang, liquid=False):
    if "<!--NCF:MACRO2_TAPE-->" not in html:
        return html
    M = MACRO2 or {}
    if liquid:
        html = _lq_macro2(html, lang)

    html = html.replace("<!--NCF:MACRO2_UPD-->",
                        _fmt_stamp(M.get("updated", ""), lang) if M.get("updated") else "—")

    rr = (MACRO_NOTES.get("regime_read", "") or "")
    regime = (f'<div class="mcr-regime">{"Current read:" if lang == "en" else "Mevcut okuma:"} '
              f'<b>{rr}</b></div>') if rr else ""
    html = html.replace("<!--NCF:MACRO2_REGIME-->", regime)

    html = html.replace("<!--NCF:MACRO2_TAPE-->", "".join(
        f'<div class="mcr-tcell"><div class="k">{c["k"]}</div><div class="v">{c["v"]}</div>'
        f'<div class="d {c.get("dir", "neu")}">{c.get("d", "")}</div></div>'
        for c in M.get("regime_tape", [])))

    html = html.replace("<!--NCF:MACRO2_INFLATION-->", _mstats("inflation", lang))
    html = html.replace("<!--NCF:MACRO2_FED_STATS-->", _mstats("fed", lang))
    html = html.replace("<!--NCF:MACRO2_LIQ_STATS-->", _mstats("liquidity", lang))
    html = html.replace("<!--NCF:MACRO2_GROWTH-->", _mstats("growth", lang))
    html = html.replace("<!--NCF:MACRO2_RATES_STATS-->", _mstats("rates", lang))

    odds_rows = "".join(
        f'<div class="row"><span class="lbl">{o["m"]}</span>'
        f'<span class="track"><span class="fill" style="width:{o["p"]}%"></span></span>'
        f'<span class="pct">{o["p"]}%</span>'
        + (f'<span class="mv">{o["d"]}</span>' if o.get("d") and o["d"] != "implied" else '')
        + '</div>'
        for o in M.get("fed", {}).get("cut_odds", []))
    odds_empty = ('<div class="mcr-odds-empty"><b>—</b>'
                  '<span>The odds feed is quiet this morning. Nothing is printed here '
                  'from memory — until it answers, the dot plot on the right is the '
                  'desk’s read.</span></div>'
                  if lang == "en" else
                  '<div class="mcr-odds-empty"><b>—</b>'
                  '<span>Olasılık kaynağı bu sabah sessiz. Buraya hafızadan hiçbir şey '
                  'yazılmaz — kaynak cevap verene dek masanın okuması sağdaki '
                  'dot plot.</span></div>')
    html = html.replace("<!--NCF:MACRO2_FED_ODDS-->", odds_rows or odds_empty)

    liq = M.get("liquidity", {})
    html = html.replace("<!--NCF:MACRO2_LIQ_CHART-->", _liq_svg(liq.get("net_liq_series"), liq.get("y_min"), liq.get("y_max")))
    html = html.replace("<!--NCF:MACRO2_RATES_CHART-->", _curve_svg(M.get("rates", {}).get("curve")))

    for key in ("inflation", "fed", "liquidity", "growth", "rates", "calendar"):
        html = html.replace(f"<!--NCF:MACRO2_READ_{key}-->", _mread(key))

    wr = (MACRO_NOTES.get("weekly_read", "") or "")
    closing = (f'<div class="mcr-closing"><div class="page-eyebrow">'
               f'{"The week’s read" if lang == "en" else "Haftanın okuması"}</div>'
               f'<p>{wr}</p><div class="sign">NoCashFlow · Macro desk · Barcelona</div></div>') if wr else ""
    html = html.replace("<!--NCF:MACRO2_CLOSING-->", closing)
    return html


# ── Liquid front page (Faz 3): build-time fill of content/<lang>/index.liquid.html
LQ_HOME = {
    "en": {"snap": "Snapshot", "mood": "Market mood", "lead": "Lead story", "read": "Read the piece",
           "read_cur": "Read",
           "names": {"btc": "Bitcoin", "eth": "Ether", "spx": "S&amp;P 500", "gold": "Gold", "brent": "Brent",
                     "dxy": "DXY", "vix": "VIX", "eurusd": "EUR/USD", "us10y": "US 10Y"}},
    "tr": {"snap": "Anlık görüntü", "mood": "Piyasa modu", "lead": "Manşet", "read": "Yazıyı oku",
           "read_cur": "Oku",
           "names": {"btc": "Bitcoin", "eth": "Ether", "spx": "S&amp;P 500", "gold": "Altın", "brent": "Brent",
                     "dxy": "DXY", "vix": "VIX", "eurusd": "EUR/USD", "us10y": "ABD 10Y"}},
}
LQ_CHIPS = ["spx", "us10y", "gold", "brent", "eurusd"]
LQ_MARQUEE = ["spx", "us10y", "gold", "brent", "dxy", "vix", "eurusd"]
LQ_STATS = ["us10y", "dxy", "eurusd"]
LQ_HOME_SKIP = {"circle", "smart-money"}   # crypto pieces: in the archive, not on the front page
LQ_ROWS = 4                      # article rows under the lead (demo shows four)


def _lq_date(iso, lang, with_time=False):
    """'2026-11-15T12:35:44Z' → 'Sun, 15 Nov 2026 · 12:35 UTC' / 'Paz, 15 Kas 2026 · 12:35 UTC'."""
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except Exception:
        return "—"
    s = f"{dt.day} {MONTHS[lang][dt.month - 1]} {dt.year}"
    if with_time:
        s = f"{WEEKDAYS[lang][dt.weekday()]}, {s} · {dt:%H:%M} UTC"
    return s


def _lq_upcoming_odds(odds, asof_iso):
    """Drop meetings already behind the snapshot date ('Oct 28' with no year)."""
    try:
        ref = datetime.fromisoformat(str(asof_iso).replace("Z", "+00:00")).date()
    except Exception:
        return odds
    keep = []
    for o in odds:
        try:
            mon, day = o["m"].split()
            m = MONTHS["en"].index(mon[:3]) + 1
            yr = ref.year + (1 if m < ref.month - 6 else 0)     # Jan seen in Nov → next year
            if datetime(yr, m, int(day)).date() < ref:
                continue
        except Exception:
            pass                                                 # unparseable → keep, never hide data
        keep.append(o)
    return keep


def inject_liquid_home(html, lang):
    if "<!--LQ:" not in html:
        return html
    T = LQ_HOME[lang]
    inst = MARKET.get("instruments", {})
    px = lambda k: (f'<span class="v" data-scr data-px="{k}">—</span>'
                    f'<span class="c neu" data-chg="{k}">—</span>')
    fill = {}

    fill["ASOF"] = f'{T["snap"]} · {_lq_date(MARKET.get("asof"), lang, True)}'
    vix = _vix_value()
    nf = _trnum if lang == "tr" else (lambda x: x)
    vix_s = nf(f"{vix:.1f}") if vix is not None else "—"
    mood_w = MOOD_LABEL[lang][_mood()].capitalize() if vix is not None else "—"
    fill["MOOD"] = f'{T["mood"]} · {mood_w} · VIX {vix_s}'

    curve = [{"l": c["l"], "v": c["v"]} for c in (MACRO.get("curve") or []) if c.get("v") is not None]
    fill["CURVE"] = "data-curve='" + json.dumps(curve, separators=(",", ":")) + "'" if len(curve) >= 2 else ""
    # no-JS fallback: the same curve as a plain line chart (hidden once JS runs)
    ys = [c["v"] for c in curve]
    fill["CURVEFB"] = (_lq_chart(ys, min(ys) - .2, max(ys) + .2, "{:.1f}%", [c["l"] for c in curve], True, "{:.2f}", True)
                       if len(curve) >= 2 else "")
    fill["CURVEDATE"] = _lq_date(MACRO.get("us10y", {}).get("date", ""), lang)
    sp = MACRO.get("spread")
    fill["SPREAD"] = f'{"+" if sp >= 0 else "−"}{abs(round(sp * 100))} bp' if isinstance(sp, (int, float)) else "—"

    fill["CHIPS"] = "".join(f'<div class="chip"><span class="k mono" lang="en">{T["names"][k]}</span>{px(k)}</div>'
                            for k in LQ_CHIPS if k in inst)
    mq = "".join(f'<span class="mq-i"><span class="n">{T["names"][k]}</span>{px(k)}</span>'
                 for k in LQ_MARQUEE if k in inst)
    fill["MARQUEE"] = mq + mq                                   # two copies → seamless loop

    en_attr = ' lang="en"' if lang == "en" else ""
    fill["REGIME"] = "".join(
        f'<div class="rg fade" style="--i:{i}"{en_attr}><span class="k mono">{_trl(c["k"], lang)}</span>'
        f'<div><div class="v" data-scr>{_trl(c["v"], lang)}</div><div class="d mono">{_trl(c.get("d"), lang) or "&nbsp;"}</div></div></div>'
        for i, c in enumerate((MACRO2 or {}).get("regime_tape", [])))

    # Finance Engineering leads the front page: newest essay as the lead, the rest as rows
    fe = sorted((k for k in FE_ESSAYS if (CONTENT / "fe" / k / f"{lang}.html").exists()),
                key=lambda k: FE_ESSAYS[k]["date"], reverse=True)
    if fe:
        a = FE_ESSAYS[fe[0]]
        l1, l2 = (a.get("lead") or {}).get(lang) or (a["title"][lang], "")
        title = (f'<span class="ln"><span>{l1}</span></span>'
                 + (f'<span class="ln" style="--i:1"><span><em>{l2}</em></span></span>' if l2 else ""))
        fill["FELEAD"] = (
            f'<div class="lead rv"><h3><a href="{fe_path(fe[0], lang)}">{title}</a></h3>'
            f'<div class="fade" style="--i:3"><span class="mono">{a["cat"][lang]} · {a["date_disp"][lang]} · {a["read"][lang]}</span>'
            f'<p>{a["dek"][lang]}</p><a class="btn" href="{fe_path(fe[0], lang)}" data-magnet>'
            f'<span>{T["read"]}</span><span class="ar" aria-hidden="true">→</span></a></div></div>')
        fill["FEROWS"] = "".join(
            f'<a class="row" href="{fe_path(k, lang)}" data-cur-label="{T["read_cur"]}">'
            f'<span class="n">{FE_ESSAYS[k]["num"]}</span><h4>{FE_ESSAYS[k]["title"][lang]}</h4>'
            f'<span class="meta mono">{FE_ESSAYS[k]["cat"][lang]} · {FE_ESSAYS[k]["date_disp"][lang]}</span>'
            f'<span class="ar" aria-hidden="true">→</span></a>' for k in fe[1:])

    order = [s for s in ARTICLE_ORDER if s in ARTICLES and s not in LQ_HOME_SKIP and (CONTENT / "articles" / s / f"{lang}.html").exists()]
    if order:
        a = ARTICLES[order[0]]
        l1, l2 = (a.get("lead") or {}).get(lang) or (a["title"][lang], "")
        title = (f'<span class="ln"><span>{l1}</span></span>'
                 + (f'<span class="ln" style="--i:1"><span><em>{l2}</em></span></span>' if l2 else ""))
        fill["LEAD"] = (
            f'<div class="lead rv"><h3><a href="{article_path(order[0], lang)}">{title}</a></h3>'
            f'<div class="fade" style="--i:3"><span class="mono">{T["lead"]} · {a["num"]} · {a["cat"][lang]} · {a["date_disp"][lang]}</span>'
            f'<p>{a["dek"][lang]}</p><a class="btn" href="{article_path(order[0], lang)}" data-magnet>'
            f'<span>{T["read"]}</span><span class="ar" aria-hidden="true">→</span></a></div></div>')
        fill["ROWS"] = "".join(
            f'<a class="row" href="{article_path(s, lang)}" data-cur-label="{T["read_cur"]}">'
            f'<span class="n">{ARTICLES[s]["num"]}</span><h4>{ARTICLES[s]["title"][lang]}</h4>'
            f'<span class="meta mono">{ARTICLES[s]["cat"][lang]} · {ARTICLES[s]["date_disp"][lang]}</span>'
            f'<span class="ar" aria-hidden="true">→</span></a>'
            for s in order[1:1 + LQ_ROWS])

    # gauge: VIX 10 → far left (calm), VIX 40 → far right (stressed)
    v = max(0, min(100, round((vix - 10) / 30 * 100))) if vix is not None else None
    ticks = "".join(
        f'<line x1="{200 + 188 * math.cos(math.pi * (1 - i / 20)):.1f}" y1="{200 - 188 * math.sin(math.pi * (1 - i / 20)):.1f}" '
        f'x2="{200 + (200 if i % 5 == 0 else 193) * math.cos(math.pi * (1 - i / 20)):.1f}" '
        f'y2="{200 - (200 if i % 5 == 0 else 193) * math.sin(math.pi * (1 - i / 20)):.1f}"/>'
        for i in range(21))
    fill["GAUGE"] = (
        f'<div class="gauge" data-value="{v if v is not None else 0}" role="img" aria-label="VIX {vix_s}">'
        '<svg viewBox="0 0 400 215" aria-hidden="true"><defs><linearGradient id="lq-gg" x1="0" x2="1">'
        '<stop offset="0" stop-color="#6FB2FF"/><stop offset=".5" stop-color="#ECEAE3"/><stop offset="1" stop-color="#FF4B26"/></linearGradient></defs>'
        '<path class="arc" d="M20 200 A180 180 0 0 1 380 200" stroke="rgba(236,234,227,.12)"/>'
        f'<path class="arc arc-val" d="M20 200 A180 180 0 0 1 380 200" stroke="url(#lq-gg)" pathLength="100" stroke-dasharray="{v if v is not None else 0} 100"/>'
        f'<g stroke="rgba(236,234,227,.3)">{ticks}</g>'
        f'<g class="needle" style="--deg:{-90 + (v or 0) * 1.8}deg"><line x1="200" y1="200" x2="200" y2="34" stroke="#FF4B26" stroke-width="2"/>'
        '<circle cx="200" cy="34" r="5" fill="#FF4B26"/></g></svg>'
        f'<div class="num"><b data-scr>{vix_s}</b><em>{mood_w}</em></div></div>')

    odds = _lq_upcoming_odds((MACRO2 or {}).get("fed", {}).get("cut_odds", []), (MACRO2 or {}).get("updated", ""))
    if odds:
        fill["ODDS"] = "".join(
            f'<div class="odd"><span class="mono">{_trl(o["m"], lang)}</span><span class="bar"><i data-w="{min(max(o["p"], 0), 100):.1f}" '
            f'style="--w:{min(max(o["p"], 0), 100):.1f}%"></i></span><span class="p">{o["p"]}%</span></div>' for o in odds)
    else:   # same honest empty state as the macro page — nothing printed from memory
        fill["ODDS"] = ('<p class="mono dim">—</p>')
    fill["STATS"] = "".join(f'<div class="stat"><h3 lang="en">{T["names"][k]}</h3><b data-scr data-px="{k}">—</b>'
                            f'<span class="c neu" data-chg="{k}">—</span></div>' for k in LQ_STATS if k in inst)

    for k, val in fill.items():
        html = html.replace(f"<!--LQ:{k}-->", val)
    return html


def render(page, lang):
    p = PAGES[page]
    body = _read(f"{lang}/{page}.html")
    if _lq(page) and (CONTENT / lang / f"{page}.liquid.html").exists():
        body = _read(f"{lang}/{page}.liquid.html")
    splash_html = splash_overlay() if (p.get("splash") and lang == "en") else ""
    html = "\n".join([
        head(page, lang),
        splash_html + _chrome_top(page, chrome_top(page)),
        _chrome_nav(page, p["nav_key"], lang, p["paths"]["tr"] if lang == "en" else p["paths"]["en"]),
        _chrome_ticker(page, lang),
        _chrome_mast(page, page, lang),
        body,
        _chrome_foot(page, lang),
        scripts(page, lang),
        "</body>",
        "</html>",
        "",
    ])
    # fill build-time snapshots (market values + macro KPIs + economic calendar)
    fed = next((c["v"] for c in (MACRO2 or {}).get("regime_tape", []) if c.get("k") == "Fed Funds"), "—")
    html = html.replace("<!--NCF:FEDRATE-->", fed)
    html = html.replace("<!--NCF:HERO-->", hero_frieze(lang))
    html = html.replace("<!--NCF:MOOD-->", _mood_pill(lang))
    html = html.replace("<!--NCF:PULSECHART-->", pulse_chart(lang))
    html = inject_calendar(html, lang)
    html = inject_calendar_full(html, lang)
    html = inject_cal_brief(html, lang)
    html = inject_snapshot_note(html, lang)
    html = inject_archive(html, lang)
    html = inject_macro(html, lang)
    html = inject_macro2(html, lang, liquid=_lq(page))
    html = inject_article_list(html, lang, liquid=_lq(page))
    html = inject_dashboard(html, lang)
    html = inject_liquid_home(html, lang)   # before inject_market: it emits data-px/data-chg slots
    html = inject_market(html)
    return html


# ── articles (own pages: /articles/<slug>.html en, /tr/yazilar/<slug>.html tr) ─
OG_IMAGE = SITE_URL + "/og.png"

# ── article structured data (NewsArticle) ────────────────────────────────────
try:
    from zoneinfo import ZoneInfo
    _TZ = ZoneInfo("Europe/Madrid")
except Exception:
    _TZ = None

PUBLISHER = {
    "@type": "Organization", "name": "NoCashFlow", "url": SITE_URL + "/",
    "logo": {"@type": "ImageObject", "url": SITE_URL + "/logo.png", "width": 512, "height": 512},
}
AUTHOR_BASE = {"@type": "Person", "name": "Orkun Biçen",
               "sameAs": ["https://www.linkedin.com/in/orkunbicen/"]}
ABOUT_URL = {"en": SITE_URL + "/about.html", "tr": SITE_URL + "/tr/hakkinda.html"}
def article_card_url(slug, lang):
    """Each article's generated social card (assets/cards/) — also its og:image."""
    return f"{SITE_URL}/assets/cards/{slug}-{lang}.png"


def _iso(date_str, hour=8):
    dt = datetime.strptime(date_str, "%Y-%m-%d").replace(hour=hour)
    if _TZ:
        return dt.replace(tzinfo=_TZ).isoformat()
    return f"{date_str}T{hour:02d}:00:00+02:00"


def article_jsonld(meta, lang, canonical, slug):
    data = {
        "@context": "https://schema.org", "@type": "NewsArticle",
        "headline": meta["title"][lang], "description": meta["dek"][lang],
        "image": [article_card_url(slug, lang)],
        "datePublished": _iso(meta["date"]),
        "dateModified": _iso(meta.get("updated", meta["date"])),
        "author": dict(AUTHOR_BASE, url=ABOUT_URL[lang]),
        "publisher": PUBLISHER,
        "mainEntityOfPage": {"@type": "WebPage", "@id": canonical},
        "articleSection": meta["cat"][lang], "inLanguage": lang,
    }
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e")
    return f'<script type="application/ld+json">{payload}</script>'

ARTICLES = {
    "cekirdek": {
        "num": "#09", "date": "2026-07-14",
        "cat": {"en": "Macro", "tr": "Makro"},
        "date_disp": {"en": "Jul 14, 2026", "tr": "14 Tem 2026"},
        "read": {"en": "4 min read", "tr": "4 dk okuma"},
        "lead": {"en": ("The core", "cracked."), "tr": ("Çekirdek", "çöktü.")},   # Liquid front-page headline (2 lines)
        "title": {"en": "The Core Cracked — And Almost Nobody Called It.",
                  "tr": "Çekirdek Çöktü — Neredeyse Kimse Öngörmedi."},
        "dek": {"en": "Headline fell the most since April 2020 — but the real break was core at 0.0%, and it just took the Warsh hike off the table.",
                "tr": "Manşet Nisan 2020'den beri en sert düşüşünü yaptı — ama asıl kırılma %0,0'daki çekirdekti ve bu, Warsh'ın faiz artışını masadan kaldırdı."},
    },
    "enflasyon": {
        "num": "#08", "date": "2026-06-28",
        "cat": {"en": "Macro", "tr": "Makro"},
        "date_disp": {"en": "Jun 28, 2026", "tr": "28 Haz 2026"},
        "read": {"en": "6 min read", "tr": "6 dk okuma"},
        "title": {"en": "Warsh Raised the Bar.",
                  "tr": "Warsh Çıtayı Yükseltti."},
        "dek": {"en": "A hawkish first meeting, inflation at a three-year high, and the July prints that decide everything — along a single line of tension.",
                "tr": "Şahin bir ilk toplantı, üç yılın zirvesindeki enflasyon ve her şeyi belirleyecek Temmuz verisi — tek bir gerilim hattında."},
    },
    "warsh": {
        "num": "#07", "date": "2026-06-22",
        "cat": {"en": "Macro", "tr": "Makro"},
        "date_disp": {"en": "Jun 22, 2026", "tr": "22 Haz 2026"},
        "read": {"en": "8 min read", "tr": "8 dk okuma"},
        "title": {"en": "Powell Left. The Dots Went Up.",
                  "tr": "Powell Gitti. Noktalar Yükseldi."},
        "dek": {"en": "The June meeting wasn't about the hold. A new chair, a shorter statement, and a dot plot that quietly priced out this year's cuts.",
                "tr": "Haziran toplantısı faizin sabit tutulmasıyla ilgili değildi. Yeni bir başkan, daha kısa bir metin ve bu yılın indirimlerini sessizce fiyatlardan çıkaran bir dot plot."},
    },
    "hormuz": {
        "num": "#06", "date": "2026-06-21",
        "cat": {"en": "Commodities", "tr": "Emtia"},
        "date_disp": {"en": "Jun 21, 2026", "tr": "21 Haz 2026"},
        "read": {"en": "9 min read", "tr": "9 dk okuma"},
        "title": {"en": "Closed, and Still Flowing",
                  "tr": "Kapalı, Ama Hâlâ Akıyor"},
        "dek": {"en": "In March we argued the 1970s oil analogy was misleading. Three months on, Iran calls the Strait of Hormuz closed again — and the crude is still moving. Time for the scorecard.",
                "tr": "Mart'ta 1970'ler petrol analojisinin yanıltıcı olduğunu savunmuştuk. Üç ay sonra İran Hürmüz Boğazı'nı yine kapalı ilan ediyor — ve ham petrol hâlâ akıyor. Karne zamanı."},
    },
    "circle": {
        "num": "#05", "date": "2026-06-18",
        "cat": {"en": "Crypto", "tr": "Kripto"},
        "date_disp": {"en": "Jun 18, 2026", "tr": "18 Haz 2026"},
        "read": {"en": "7 min read", "tr": "7 dk okuma"},
        "title": {"en": "Circle Keeps Half. Coinbase Takes the Rest.",
                  "tr": "Circle Yarısını Tutuyor. Gerisini Coinbase Alıyor."},
        "dek": {"en": "USDC is a $77B business. Circle only keeps the half its distributors let it. The most important number at Circle isn't circulation — it's the split.",
                "tr": "USDC 77 milyar dolarlık bir iş. Circle yalnızca dağıtımcılarının bıraktığı yarıyı elinde tutuyor. Circle'da en önemli rakam dolaşım değil — paylaşım."},
    },
    "smart-money": {
        "num": "#04", "date": "2026-04-06",
        "cat": {"en": "Smart Money", "tr": "Smart Money"},
        "date_disp": {"en": "Apr 6, 2026", "tr": "6 Nis 2026"},
        "read": {"en": "9 min read", "tr": "9 dk okuma"},
        "title": {"en": "What Is Smart Money, and Where Is It Going?",
                  "tr": "Smart Money Nedir ve Nereye Gidiyor?"},
        "dek": {"en": "JPMorgan said institutions would dominate 2026 crypto flows. Q1 came in at one-third of the estimate.",
                "tr": "JPMorgan kurumların 2026 kripto akışlarını domine edeceğini söyledi. Q1 tahminin üçte biri geldi."},
    },
    "nukleer": {
        "num": "#03", "date": "2026-03-30",
        "cat": {"en": "Energy", "tr": "Enerji"},
        "date_disp": {"en": "Mar 30, 2026", "tr": "30 Mar 2026"},
        "read": {"en": "6 min read", "tr": "6 dk okuma"},
        "title": {"en": "AI Needs Electricity — The Answer Is Nuclear",
                  "tr": "Yapay Zekânın Elektriğe İhtiyacı Var — Cevap Nükleer"},
        "dek": {"en": "Data centers will consume 945 TWh by 2030 — equal to Japan's entire annual electricity use.",
                "tr": "Veri merkezleri 2030'a kadar 945 TWh tüketecek — Japonya'nın tüm yıllık elektrik kullanımına eşit."},
    },
    "bakir": {
        "num": "#02", "date": "2026-03-23",
        "cat": {"en": "Commodities", "tr": "Emtia"},
        "date_disp": {"en": "Mar 23, 2026", "tr": "23 Mar 2026"},
        "read": {"en": "6 min read", "tr": "6 dk okuma"},
        "title": {"en": "Dr. Copper — Wrong Diagnosis?", "tr": "Dr. Bakır — Yanlış Teşhis mi?"},
        "dek": {"en": "Copper as a recession indicator is broken — AI data centers, EVs and renewables all demand it at once.",
                "tr": "Resesyon göstergesi olarak bakır bozuldu — yapay zekâ, elektrikli araçlar ve yenilenebilir enerji onu aynı anda talep ediyor."},
    },
    "petrol": {
        "num": "#01", "date": "2026-03-16",
        "cat": {"en": "Macro", "tr": "Makro"},
        "date_disp": {"en": "Mar 16, 2026", "tr": "16 Mar 2026"},
        "read": {"en": "7 min read", "tr": "7 dk okuma"},
        "title": {"en": "Why the 1970s Comparison Is Misleading", "tr": "1970'ler Karşılaştırması Neden Yanıltıcı"},
        "dek": {"en": "Brent up 40%, Hormuz closed — but oil intensity has more than halved since 1973.",
                "tr": "Brent %40 yukarıda, Hürmüz kapalı — ama petrol yoğunluğu 1973'ten beri yarıdan fazla düştü."},
    },
}
ARTICLE_ORDER = ["cekirdek", "enflasyon", "warsh", "hormuz", "circle", "smart-money", "nukleer", "bakir", "petrol"]  # newest first


# EN-side slug overrides — keep the registry key (and content dir + TR URL) in
# Turkish, but publish the English page under an English slug. TR URLs are never
# touched. Anything not listed keeps its key as the slug in both languages.
EN_ARTICLE_SLUG = {
    "cekirdek":  "core-inflation",
    "enflasyon": "inflation",
    "nukleer":   "nuclear",
    "bakir":     "copper",
    "petrol":    "oil",
}


def _en_slug(slug):
    return EN_ARTICLE_SLUG.get(slug, slug)


def article_path(slug, lang):
    return f"/articles/{_en_slug(slug)}.html" if lang == "en" else f"/tr/yazilar/{slug}.html"


def article_out(slug, lang):
    return f"articles/{_en_slug(slug)}.html" if lang == "en" else f"tr/yazilar/{slug}.html"


def article_subscribe(lang):
    """Subscribe box at the end of every article — the reader who finished a
    piece is the likeliest subscriber. Same contract as the home form
    (data-newsletter, lang radios, .nl-hp honeypot; app.js initForms)."""
    tr = lang == "tr"
    k = "Yeni yazılar" if tr else "New articles"
    h = "Bir sonrakini <em>kaçırma.</em>" if tr else "Don't miss <em>the next one.</em>"
    p = ("Yeni bir yazı çıktığında tek e-posta. Ücretsiz, spam yok, istediğinde çık."
         if tr else
         "One email when a new article is out. Free, no spam, leave any time.")
    btn = "Abone Ol" if tr else "Subscribe"
    aria = "E-posta" if tr else "Email"
    return f"""
    <section class="a-sub">
      <div class="a-sub-t"><span class="mono">{k}</span><h3>{h}</h3><p>{p}</p></div>
      <form class="lq-nl" data-newsletter data-lang="{lang}">
        <div class="form">
          <input type="email" name="email" placeholder="you@email.com" autocomplete="email" required aria-label="{aria}"/>
          <button class="btn" type="submit"><span>{btn}</span><span class="ar" aria-hidden="true">→</span></button>
        </div>
        <fieldset class="nl-lang mono" aria-label="Bulletin language / Bülten dili">
          <label><input type="radio" name="lang" value="en"{'' if tr else ' checked'}/><span lang="en">English</span></label>
          <label><input type="radio" name="lang" value="tr"{' checked' if tr else ''}/><span lang="tr">Türkçe</span></label>
        </fieldset>
        <input class="nl-hp" type="text" name="hp" tabindex="-1" autocomplete="off" aria-hidden="true"/>
      </form>
      <div class="note mono" data-newsletter-msg aria-live="polite"></div>
    </section>"""


IN_SHORT = json.loads((CONTENT / "in-short.json").read_text(encoding="utf-8"))


def in_short(slug, lang):
    """Three-sentence summary box at the top of the longer pieces (content/in-short.json)."""
    t = IN_SHORT.get(slug, {}).get(lang)
    if not t:
        return ""
    k = "In short" if lang == "en" else "Kısaca"
    return f'<div class="in-short"><p class="k">{k}</p><p>{t}</p></div>\n'


def render_article(slug, lang):
    a = ARTICLES[slug]
    title, dek = a["title"][lang], a["dek"][lang]
    canonical = SITE_URL + article_path(slug, lang)
    alt_en, alt_tr = SITE_URL + article_path(slug, "en"), SITE_URL + article_path(slug, "tr")
    prose = _read(f"articles/{slug}/{lang}.html")
    feed = "/feed-en.xml" if lang == "en" else "/feed-tr.xml"
    yazilar_url = "/articles.html" if lang == "en" else "/tr/yazilar.html"
    back = "← All articles" if lang == "en" else "← Tüm yazılar"
    sw_href = article_path(slug, "tr") if lang == "en" else article_path(slug, "en")

    # NewsArticle JSON-LD (per-article image, ISO dates) — built inline below.

    head_html = f"""<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<title>{title} — NoCashFlow</title>
<meta name="description" content="{dek}"/>
<meta name="robots" content="max-image-preview:large"/>
<link rel="canonical" href="{canonical}"/>
<link rel="alternate" hreflang="en" href="{alt_en}"/>
<link rel="alternate" hreflang="tr" href="{alt_tr}"/>
<link rel="alternate" hreflang="x-default" href="{alt_en}"/>
<meta property="og:title" content="{title}"/>
<meta property="og:description" content="{dek}"/>
<meta property="og:type" content="article"/>
<meta property="og:url" content="{canonical}"/>
<meta property="og:image" content="{article_card_url(slug, lang)}"/>
<meta name="twitter:card" content="summary_large_image"/>
<meta name="twitter:image" content="{article_card_url(slug, lang)}"/>
<link rel="icon" href="/favicon.svg?v=4" type="image/svg+xml"/>
<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32.png?v=4"/>
<link rel="icon" type="image/png" sizes="16x16" href="/favicon-16.png?v=4"/>
<link rel="apple-touch-icon" href="/apple-touch-icon.png?v=4"/>
<link rel="shortcut icon" href="/favicon.ico?v=4"/>
<link rel="alternate" type="application/rss+xml" title="NoCashFlow" href="{feed}"/>
<link rel="preconnect" href="https://fonts.googleapis.com"/>
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin/>
<meta name="theme-color" content="#ffffff"/>
{THEME_SCRIPT}
<link href="{FONTS_URL}" rel="stylesheet"/>
<link rel="stylesheet" href="/site.css"/>
<link rel="stylesheet" href="/components.css"/>
<link rel="stylesheet" href="/broadsheet.css"/>
{article_jsonld(a, lang, canonical, slug)}
</head>
<body data-mood="{_mood()}" class="bs">
<div class="press-line"></div>"""

    overlays = (CURSOR_HTML +
                '<div id="page-sweep"></div>\n'
                '<div id="read-progress" aria-hidden="true"></div>\n')

    # glossary tooltips (terms from sozluk, defined per language)
    prose = in_short(slug, lang) + gloss_wrap(prose, lang)

    # prev / next within the series (ARTICLE_ORDER is newest-first)
    idx = ARTICLE_ORDER.index(slug)
    newer = ARTICLE_ORDER[idx - 1] if idx > 0 else None
    older = ARTICLE_ORDER[idx + 1] if idx < len(ARTICLE_ORDER) - 1 else None
    lbl_new = "Newer" if lang == "en" else "Yeni"
    lbl_old = "Older" if lang == "en" else "Eski"

    def _pn_card(s, label, arrow_left):
        if not s:
            return '<div class="pn-card pn-empty"></div>'
        t = ARTICLES[s]["title"][lang]
        arr = "←" if arrow_left else "→"
        inner = (f'<span class="pn-k">{arr} {label}</span><span class="pn-t">{t}</span>'
                 if arrow_left else
                 f'<span class="pn-k">{label} {arr}</span><span class="pn-t">{t}</span>')
        return f'<a class="pn-card{"" if arrow_left else " pn-right"}" href="{article_path(s, lang)}">{inner}</a>'

    share_lbl = "Share" if lang == "en" else "Paylaş"
    copy_lbl = "Copy link" if lang == "en" else "Bağlantıyı kopyala"
    share_html = f"""
  <div class="share-row">
    <span class="share-k">{share_lbl}</span>
    <a href="https://twitter.com/intent/tweet?text={_uq(title)}&url={_uq(canonical)}" target="_blank" rel="noopener" lang="en">X / Twitter</a>
    <a href="https://www.linkedin.com/sharing/share-offsite/?url={_uq(canonical)}" target="_blank" rel="noopener" lang="en">LinkedIn</a>
    <button type="button" data-copy="{canonical}">{copy_lbl}</button>
  </div>"""

    body = f"""
<header class="page-head" data-read>
  {mini_frieze()}
  <div class="page-eyebrow">{a['cat'][lang]} · {a['num']} <span class="divider"></span> <span class="muted">{a['date_disp'][lang]} · {a['read'][lang]}</span></div>
  <h1 class="page-title">{title}</h1>
  <p class="page-dek">{dek}</p>
</header>
<div class="section">
  <div class="prose article-prose" style="max-width:760px">
{prose}
  </div>
{share_html}
  <div class="pn-grid">
    {_pn_card(newer, lbl_new, True)}
    {_pn_card(older, lbl_old, False)}
  </div>
  <a href="{yazilar_url}" class="section-link" style="display:inline-block;margin-top:28px">{back}</a>
</div>
"""
    if _lq("article"):   # Faz 5: demos/d-liquid/gen.py article() is the reference
        body = f"""
{_lq_hero(a['cat'][lang], f" · {a['num']}</span><span>{a['date_disp'][lang]} · {a['read'][lang]}", _lq_title(title), dek)}
<div class="a-wrap">
  <aside class="a-rail mono" data-lq-read aria-hidden="true">
    <span class="pct"><span data-read-pct>0</span><sup>%</sup></span>
    <span class="track"><i></i></span>
    <span>{a['read'][lang]}</span>
  </aside>
  <div class="a-main">
    <div class="prose article-prose">
{prose}
    </div>
{share_html}
{article_subscribe(lang)}
    <div class="pn-grid">
      {_pn_card(newer, lbl_new, True)}
      {_pn_card(older, lbl_old, False)}
    </div>
    <a href="{yazilar_url}" class="lk a-back">{back}</a>
  </div>
</div>
"""

    scripts_html = (
        '<script src="/app.js?v=mx2"></script>\n'
        "<script>window.NCF.init({ ticker: ['spx','gold','dxy','us10y','vix','brent','eurusd'] });</script>\n"
        "<script>document.querySelectorAll('[data-set-lang]').forEach(function(a){"
        "a.addEventListener('click',function(){try{localStorage.setItem('ncf_lang',"
        "a.getAttribute('data-set-lang'));}catch(e){}});});</script>"
    )

    html = "\n".join([head_html, _chrome_top("article", overlays), _chrome_nav("article", "articles", lang, sw_href),
                      _chrome_ticker("article", lang), _chrome_mast("article", "article", lang), body,
                      _chrome_foot("article", lang), scripts_html,
                      "</body>", "</html>", ""])
    return inject_market(html)


# ── Finance Engineering essays (own section; bodies in content/fe/<key>/) ──────
FE_ESSAYS = {
    "sifir-uydurma-veri": {
        "num": "04", "date": "2026-08-09", "en_slug": "zero-fabricated-data",
        "cat": {"en": "Teardown", "tr": "Teardown"},
        "date_disp": {"en": "Aug 9, 2026", "tr": "9 Ağu 2026"},
        "read": {"en": "10 min read", "tr": "10 dk okuma"},
        "lead": {"en": ("Zero fake", "numbers."), "tr": ("Sıfır uydurma", "veri.")},
        "title": {"en": "Zero Fabricated Data — Except the Ones I Wrote Myself",
                  "tr": "Sıfır Uydurma Veri — Kendi Yazdıklarım Hariç"},
        "dek": {"en": "I built an equity research pipeline so a language model could never invent a number. It worked. Then I found three fabricated numbers in it. All of them were mine.",
                "tr": "Bir dil modeli asla rakam uyduramasın diye bir hisse araştırma hattı kurdum. İşe yaradı. Sonra içinde üç uydurma rakam buldum. Üçü de benimdi."},
    },

    "veri-yalan-soyleyince": {
        "num": "02", "date": "2026-06-27", "en_slug": "when-data-lies",
        "cat": {"en": "Teardown", "tr": "Teardown"},
        "date_disp": {"en": "Jun 27, 2026", "tr": "27 Haz 2026"},
        "read": {"en": "6 min read", "tr": "6 dk okuma"},
        "title": {"en": "When the Data Lied", "tr": "Veri Yalan Söyleyince"},
        "dek": {"en": "Every morning a bulletin went out to confirmed subscribers. Because of one line of code, the ETF-flow figures inside it weren't real. Not estimates — fabricated.",
                "tr": "Her sabah doğrulanmış abonelere bir bülten gidiyordu. Bir satır kod yüzünden içindeki ETF akış rakamları gerçek değildi. Tahmin değil — uydurma."},
    },
    "finans-ai-manzarasi-2026": {
        "num": "03", "date": "2026-06-29", "en_slug": "finance-ai-landscape-2026",
        "cat": {"en": "Tooling Radar", "tr": "Araç Radarı"},
        "date_disp": {"en": "Jun 29, 2026", "tr": "29 Haz 2026"},
        "read": {"en": "6 min read", "tr": "6 dk okuma"},
        "title": {"en": "The 2026 Finance-AI Landscape", "tr": "2026 Finans-AI Manzarası"},
        "dek": {"en": "Finance is six-to-twelve months behind coding, and on the same road. Where Claude, Gemini, OpenAI and specialist agents fit — read as architecture, not a vendor pitch.",
                "tr": "Finans, kodlamadan altı ay-bir yıl geride; aynı yola giriyor. Claude, Gemini, OpenAI ve uzman ajanlar nereye oturuyor — vendor değil, mimari gözüyle."},
    },
    "mesele-hiz-degildi": {
        "num": "01", "date": "2026-06-24", "en_slug": "not-about-speed",
        "cat": {"en": "Teardown", "tr": "Teardown"},
        "date_disp": {"en": "Jun 24, 2026", "tr": "24 Haz 2026"},
        "read": {"en": "5 min read", "tr": "5 dk okuma"},
        "title": {"en": "It Was Never About Speed", "tr": "Mesele Hız Değildi"},
        "dek": {"en": "I built a stock-analysis tool. Everyone assumes it's about speed — but speed was never the problem. The real problem was comparison: a raw ratio says nothing without the right peer set.",
                "tr": "Bir hisse analiz tool'u kurdum. Herkes bunu hız sanıyor — oysa hız hiçbir zaman problem değildi. Asıl mesele kıyastı: ham bir oran, doğru peer set olmadan hiçbir şey söylemez."},
    },
}


def fe_path(key, lang):
    return (f"/finance-engineering/{FE_ESSAYS[key]['en_slug']}.html" if lang == "en"
            else f"/tr/finance-engineering/{key}.html")


def fe_out(key, lang):
    return (f"finance-engineering/{FE_ESSAYS[key]['en_slug']}.html" if lang == "en"
            else f"tr/finance-engineering/{key}.html")


def render_fe_essay(key, lang):
    a = FE_ESSAYS[key]
    title, dek = a["title"][lang], a["dek"][lang]
    canonical = SITE_URL + fe_path(key, lang)
    alt_en, alt_tr = SITE_URL + fe_path(key, "en"), SITE_URL + fe_path(key, "tr")
    prose = gloss_wrap(_read(f"fe/{key}/{lang}.html"), lang)
    prose = re.sub(r'(<div class="byline">.*?</div>\n)', lambda m: m.group(1) + in_short(key, lang), prose, count=1, flags=re.S)
    feed = "/feed-en.xml" if lang == "en" else "/feed-tr.xml"
    hub = "/finance-engineering.html" if lang == "en" else "/tr/finance-engineering.html"
    back = "← Finance Engineering"
    sw_href = fe_path(key, "tr") if lang == "en" else fe_path(key, "en")
    card = article_card_url(key, lang)

    head_html = f"""<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<title>{title} — Finance Engineering — NoCashFlow</title>
<meta name="description" content="{dek}"/>
<meta name="robots" content="max-image-preview:large"/>
<link rel="canonical" href="{canonical}"/>
<link rel="alternate" hreflang="en" href="{alt_en}"/>
<link rel="alternate" hreflang="tr" href="{alt_tr}"/>
<link rel="alternate" hreflang="x-default" href="{alt_en}"/>
<meta property="og:title" content="{title}"/>
<meta property="og:description" content="{dek}"/>
<meta property="og:type" content="article"/>
<meta property="og:url" content="{canonical}"/>
<meta property="og:image" content="{card}"/>
<meta name="twitter:card" content="summary_large_image"/>
<meta name="twitter:image" content="{card}"/>
<link rel="icon" href="/favicon.svg?v=4" type="image/svg+xml"/>
<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32.png?v=4"/>
<link rel="apple-touch-icon" href="/apple-touch-icon.png?v=4"/>
<link rel="shortcut icon" href="/favicon.ico?v=4"/>
<link rel="alternate" type="application/rss+xml" title="NoCashFlow" href="{feed}"/>
<link rel="preconnect" href="https://fonts.googleapis.com"/>
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin/>
<meta name="theme-color" content="#040A06"/>
{THEME_SCRIPT}
<link href="{FONTS_URL}" rel="stylesheet"/>
<link rel="stylesheet" href="/site.css"/>
<link rel="stylesheet" href="/components.css"/>
<link rel="stylesheet" href="/broadsheet.css"/>
<link rel="stylesheet" href="/finance-eng.css?v=mx2"/>
{article_jsonld(a, lang, canonical, key)}
</head>
<body data-mood="{_mood()}" class="bs fe-matrix">
<div class="press-line"></div>"""

    overlays = (CURSOR_HTML +
                '<div id="page-sweep"></div>\n'
                '<div id="read-progress" aria-hidden="true"></div>\n')

    body = f"""
<article class="fe-essay">
{prose}
  <a class="fe-back" href="{hub}">{back}</a>
</article>
"""

    scripts_html = (
        '<script src="/app.js?v=mx2"></script>\n'
        "<script>window.NCF.init({ ticker: ['spx','gold','dxy','us10y','vix','brent','eurusd'] });</script>\n"
        "<script>document.querySelectorAll('[data-set-lang]').forEach(function(a){"
        "a.addEventListener('click',function(){try{localStorage.setItem('ncf_lang',"
        "a.getAttribute('data-set-lang'));}catch(e){}});});</script>"
    )

    html = "\n".join([head_html, _chrome_top("fe-essay", overlays), _chrome_nav("fe-essay", "finance-eng", lang, sw_href),
                      _chrome_ticker("fe-essay", lang), _chrome_mast("fe-essay", "article", lang), body,
                      _chrome_foot("fe-essay", lang), scripts_html,
                      "</body>", "</html>", ""])
    return inject_market(html)


# ── SEO artefacts: sitemap, RSS feeds, robots ────────────────────────────────
def _xml_escape(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def _indexable_pairs():
    """(en_url, tr_url) for every indexable page + article + indicator."""
    out = [(SITE_URL + p["paths"]["en"], SITE_URL + p["paths"]["tr"]) for k, p in PAGES.items() if k not in UNLISTED]
    out += [(SITE_URL + article_path(s, "en"), SITE_URL + article_path(s, "tr")) for s in ARTICLE_ORDER]
    out += [(SITE_URL + fe_path(k, "en"), SITE_URL + fe_path(k, "tr")) for k in FE_ESSAYS]
    out += [(SITE_URL + "/now/", SITE_URL + "/tr/simdi/")]
    out += [(SITE_URL + indicator_path(s, "en"), SITE_URL + indicator_path(s, "tr")) for s in INDICATOR_LISTED]
    return out


def generate_sitemap():
    rows = []
    for en_url, tr_url in _indexable_pairs():
        alts = (f'    <xhtml:link rel="alternate" hreflang="en" href="{en_url}"/>\n'
                f'    <xhtml:link rel="alternate" hreflang="tr" href="{tr_url}"/>\n'
                f'    <xhtml:link rel="alternate" hreflang="x-default" href="{en_url}"/>')
        for url in (en_url, tr_url):
            rows.append(f"  <url>\n    <loc>{url}</loc>\n{alts}\n  </url>")
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
           'xmlns:xhtml="http://www.w3.org/1999/xhtml">\n' + "\n".join(rows) + "\n</urlset>\n")
    (ROOT / "sitemap.xml").write_text(xml, encoding="utf-8")


def _rfc822(date_str):
    try:
        return datetime.strptime(date_str, "%Y-%m-%d").strftime("%a, %d %b %Y 08:00:00 +0000")
    except Exception:
        return ""


def generate_feeds():
    for lang, fname, title, desc in (
        ("en", "feed-en.xml", "NoCashFlow — Articles", "Finance engineering, costs and markets from nocashflow.net"),
        ("tr", "feed-tr.xml", "NoCashFlow — Yazılar", "nocashflow.net'ten finance engineering, maliyet ve piyasa yazıları"),
    ):
        items = []
        for slug in ARTICLE_ORDER:
            a = ARTICLES[slug]
            link = SITE_URL + article_path(slug, lang)
            items.append(
                "    <item>\n"
                f"      <title>{_xml_escape(a['title'][lang])}</title>\n"
                f"      <link>{link}</link>\n      <guid>{link}</guid>\n"
                f"      <pubDate>{_rfc822(a['date'])}</pubDate>\n"
                f"      <description>{_xml_escape(a['dek'][lang])}</description>\n    </item>")
        self_url = f"{SITE_URL}/{fname}"
        home = SITE_URL + ("/" if lang == "en" else "/tr/")
        xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
               '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">\n  <channel>\n'
               f"    <title>{title}</title>\n    <link>{home}</link>\n"
               f"    <description>{desc}</description>\n    <language>{lang}</language>\n"
               f'    <atom:link href="{self_url}" rel="self" type="application/rss+xml"/>\n'
               + "\n".join(items) + "\n  </channel>\n</rss>\n")
        (ROOT / fname).write_text(xml, encoding="utf-8")


def generate_robots():
    (ROOT / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\n\nSitemap: {SITE_URL}/sitemap.xml\n", encoding="utf-8")


# ── programmatic SEO: live single-indicator pages (/now/, /tr/simdi/) ────────
INDICATORS = {
    "crypto-fear-greed": {
        "tr_slug": "kripto-korku-acgozluluk-endeksi", "src": ("market", "fg"),
        "short": {"en": "Crypto Fear &amp; Greed", "tr": "Kripto Korku &amp; Açgözlülük"},
        "title": {"en": "Crypto Fear &amp; Greed Index — Today",
                  "tr": "Kripto Korku &amp; Açgözlülük Endeksi — Bugün"},
        "lead": {"en": "The live Crypto Fear &amp; Greed Index — what the number is right now and what it means.",
                 "tr": "Canlı Kripto Korku &amp; Açgözlülük Endeksi — sayı şu an kaç ve ne anlama geliyor."},
        "explain": {
            "en": ["The Fear &amp; Greed Index scores crypto-market sentiment on a 0–100 scale. 0–25 is extreme fear, 25–45 fear, 45–55 neutral, 55–75 greed and 75–100 extreme greed.",
                   "It blends volatility, momentum, social signals and Bitcoin dominance into a single reading. Many investors treat it as a contrarian gauge — deep fear can mark capitulation lows, extreme greed can flag froth."],
            "tr": ["Korku &amp; Açgözlülük Endeksi, kripto piyasası duyarlılığını 0–100 ölçeğinde puanlar. 0–25 aşırı korku, 25–45 korku, 45–55 nötr, 55–75 açgözlülük, 75–100 aşırı açgözlülük.",
                   "Volatilite, momentum, sosyal sinyaller ve Bitcoin dominansını tek bir okumada birleştirir. Çoğu yatırımcı bunu tersine bir gösterge olarak kullanır — derin korku dip, aşırı açgözlülük köpük işareti olabilir."]},
    },
    "vix-volatility-index": {
        "tr_slug": "vix-volatilite-endeksi", "src": ("market", "vix"),
        "short": {"en": "VIX · Volatility", "tr": "VIX · Volatilite"},
        "title": {"en": "VIX — Volatility Index Today", "tr": "VIX — Volatilite Endeksi Bugün"},
        "lead": {"en": "The CBOE VIX, the market's 30-day expected volatility — live, with what today's level signals.",
                 "tr": "CBOE VIX, piyasanın 30 günlük beklenen volatilitesi — canlı, bugünkü seviyenin anlamıyla."},
        "explain": {
            "en": ["VIX measures the 30-day expected volatility of the S&amp;P 500, derived from options prices. It is widely called the market's 'fear gauge'.",
                   "Below 15 is calm, 15–25 is normal, 25–35 is elevated stress and above 35 signals serious risk-off. Spikes usually coincide with sharp equity sell-offs."],
            "tr": ["VIX, S&amp;P 500'ün opsiyon fiyatlarından türetilen 30 günlük beklenen volatilitesini ölçer. Yaygın olarak piyasanın 'korku göstergesi' denir.",
                   "15 altı sakin, 15–25 normal, 25–35 yükselen stres, 35 üstü ciddi risk-off demektir. Ani sıçramalar genelde sert hisse satışlarıyla çakışır."]},
    },
    "dxy-dollar-index": {
        "tr_slug": "dxy-dolar-endeksi", "src": ("market", "dxy"),
        "short": {"en": "DXY · Dollar Index", "tr": "DXY · Dolar Endeksi"},
        "title": {"en": "DXY — US Dollar Index Today", "tr": "DXY — Dolar Endeksi Bugün"},
        "lead": {"en": "The US Dollar Index (DXY) live — the dollar against six major currencies, and why it matters.",
                 "tr": "ABD Dolar Endeksi (DXY) canlı — doların altı büyük para birimine karşı seviyesi ve neden önemli."},
        "explain": {
            "en": ["DXY tracks the US dollar against a basket of six major currencies (euro, yen, pound, Canadian dollar, krona, franc).",
                   "A strong dollar (104+) tends to pressure commodities, emerging-market assets and risk markets; a soft dollar (below 100) eases that pressure. It's one of the cleanest read-throughs for global liquidity."],
            "tr": ["DXY, ABD dolarını altı büyük para biriminden oluşan bir sepete (euro, yen, sterlin, Kanada doları, kron, frank) karşı izler.",
                   "Güçlü dolar (104+) emtia, gelişen piyasa varlıkları ve risk piyasaları üzerinde baskı kurar; zayıf dolar (100 altı) bu baskıyı hafifletir. Küresel likidite için en net okumalardan biridir."]},
    },
    "us-10y-2y-yield-spread": {
        "tr_slug": "abd-10y-2y-getiri-farki", "src": ("spread", None),
        "short": {"en": "10Y–2Y Spread", "tr": "10Y–2Y Farkı"},
        "title": {"en": "US 10Y–2Y Yield Spread Today (Curve Inversion)",
                  "tr": "ABD 10Y–2Y Getiri Farkı Bugün (Eğri Tersine Dönmesi)"},
        "lead": {"en": "The US Treasury 10-year minus 2-year spread — the classic recession signal, live from FRED.",
                 "tr": "ABD Hazinesi 10 yıllık eksi 2 yıllık farkı — klasik resesyon sinyali, FRED'den canlı."},
        "explain": {
            "en": ["The spread is the 10-year Treasury yield minus the 2-year. When it is positive the curve is normal; when it turns negative the curve is 'inverted'.",
                   "An inverted 10Y–2Y has preceded every US recession of the last half-century, usually by 6–18 months, which is why markets watch it so closely. Source: FRED (DGS10, DGS2)."],
            "tr": ["Fark, 10 yıllık Hazine getirisi eksi 2 yıllıktır. Pozitifken eğri normaldir; negatife dönünce eğri 'tersine dönmüş' olur.",
                   "Tersine dönmüş 10Y–2Y, son yarım yüzyıldaki her ABD resesyonunu (genelde 6–18 ay önceden) öncelemiştir; bu yüzden piyasalar yakından izler. Kaynak: FRED (DGS10, DGS2)."]},
    },
    "btc-funding-rate": {
        "tr_slug": "btc-funding-rate", "src": ("funding", None),
        "short": {"en": "BTC Funding Rate", "tr": "BTC Funding Rate"},
        "title": {"en": "Bitcoin Funding Rate Today", "tr": "Bitcoin Funding Rate Bugün"},
        "lead": {"en": "The live BTC perpetual funding rate (Deribit) — what leverage is paying right now.",
                 "tr": "Canlı BTC perpetual funding rate (Deribit) — kaldıracın şu an ne ödediği."},
        "explain": {
            "en": ["Funding rate is the periodic payment exchanged between long and short positions on perpetual futures, keeping the contract tethered to spot.",
                   "Positive funding means longs pay shorts — leveraged traders are net bullish; negative means shorts pay longs. Persistently high funding often precedes long squeezes. Source: Deribit BTC-PERPETUAL (8h)."],
            "tr": ["Funding rate, perpetual vadelilerde long ve short pozisyonlar arasında dönemsel olarak el değiştiren ödemedir; sözleşmeyi spota bağlı tutar.",
                   "Pozitif funding, long'ların short'lara ödediği — kaldıraçlı işlemciler net yükseliş yönlü; negatif ise short'lar öder. Sürekli yüksek funding genelde long squeeze öncesidir. Kaynak: Deribit BTC-PERPETUAL (8s)."]},
    },
    "fed-funds-rate": {
        "tr_slug": "fed-faiz-orani", "src": ("fed", None),
        "short": {"en": "Fed Funds Rate", "tr": "Fed Faiz Oranı"},
        "title": {"en": "Fed Funds Rate Today", "tr": "Fed Faiz Oranı Bugün"},
        "lead": {"en": "The current Federal Reserve target rate (upper bound), live from FRED.",
                 "tr": "Güncel Fed politika faizi (üst bant), FRED'den canlı."},
        "explain": {
            "en": ["This is the upper bound of the Federal Funds target range set by the FOMC — the policy rate that anchors short-term US interest rates.",
                   "It drives borrowing costs across the economy and is the single most-watched number for risk assets, the dollar and the yield curve. Source: FRED (DFEDTARU)."],
            "tr": ["Bu, FOMC tarafından belirlenen Federal Fon hedef aralığının üst bandıdır — kısa vadeli ABD faizlerini çıpalayan politika faizi.",
                   "Ekonomi genelinde borçlanma maliyetlerini belirler ve risk varlıkları, dolar ve getiri eğrisi için en çok izlenen tek rakamdır. Kaynak: FRED (DFEDTARU)."]},
    },
}
# crypto indicators keep their URLs but are out of the hub and the sitemap
INDICATOR_LISTED = [s for s in INDICATORS if s not in ("btc-funding-rate", "crypto-fear-greed")]
INDICATOR_ORDER = list(INDICATORS.keys())


def indicator_path(slug, lang):
    return f"/now/{slug}.html" if lang == "en" else f"/tr/simdi/{INDICATORS[slug]['tr_slug']}.html"


def indicator_out(slug, lang):
    return f"now/{slug}.html" if lang == "en" else f"tr/simdi/{INDICATORS[slug]['tr_slug']}.html"


def _ind_reading(slug, lang):
    """(value, interpretation, dir, data-px-key-or-None) from the snapshot."""
    kind, key = INDICATORS[slug]["src"]
    inst = MARKET.get("instruments", {})
    if kind == "market" and key in inst:
        d = inst[key]
        val, dirc = d["px"], d.get("dir", "neu")
        if key == "vix":
            v = float(val)
            interp = ("Calm" if v < 15 else "Normal" if v < 25 else "Elevated" if v < 35 else "High stress") if lang == "en" \
                else ("Sakin" if v < 15 else "Normal" if v < 25 else "Yüksek" if v < 35 else "Ciddi stres")
        elif key == "dxy":
            v = float(val)
            interp = ("Strong dollar" if v >= 104 else "Neutral" if v >= 100 else "Soft dollar") if lang == "en" \
                else ("Güçlü dolar" if v >= 104 else "Nötr" if v >= 100 else "Zayıf dolar")
        else:
            interp = _trl(d.get("chg", ""), lang)
        return val, interp, dirc, key
    if kind == "spread":
        sp = MACRO.get("spread")
        if sp is None:
            return "—", "", "neu", None
        val = f'{"+" if sp >= 0 else ""}{sp:.2f}%'
        interp = ("Normal curve" if sp >= 0 else "Inverted ⚠") if lang == "en" else ("Normal eğri" if sp >= 0 else "Ters ⚠")
        return val, interp, ("up" if sp >= 0 else "dn"), None
    if kind == "funding":
        f = MACRO.get("funding", {}).get("value")
        if f is None:
            return "—", "", "neu", None
        val = f'{"+" if f >= 0 else ""}{f:.4f}%'
        interp = ("Longs pay" if f > 0 else "Shorts pay" if f < 0 else "Flat") if lang == "en" \
            else ("Long'lar öder" if f > 0 else "Short'lar öder" if f < 0 else "Düz")
        return val, interp, ("up" if f > 0 else "dn" if f < 0 else "neu"), None
    if kind == "fed":
        v = MACRO.get("fed_rate", {}).get("value")
        return (f"{v:.2f}%" if v is not None else "—"), ("Target upper bound" if lang == "en" else "Hedef üst bant"), "neu", None
    return "—", "", "neu", None


def _ind_head(lang, title, desc, canonical, alt_en, alt_tr, schema):
    feed = "/feed-en.xml" if lang == "en" else "/feed-tr.xml"
    return f"""<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<title>{title} — NoCashFlow</title>
<meta name="description" content="{desc}"/>
<link rel="canonical" href="{canonical}"/>
<link rel="alternate" hreflang="en" href="{alt_en}"/>
<link rel="alternate" hreflang="tr" href="{alt_tr}"/>
<link rel="alternate" hreflang="x-default" href="{alt_en}"/>
<meta property="og:title" content="{title}"/>
<meta property="og:description" content="{desc}"/>
<meta property="og:type" content="website"/>
<meta property="og:url" content="{canonical}"/>
<meta property="og:image" content="{OG_IMAGE}"/>
<meta name="twitter:card" content="summary_large_image"/>
<meta name="twitter:image" content="{OG_IMAGE}"/>
<meta name="twitter:site" content="@No_CashFlow"/>
<link rel="icon" href="/favicon.svg?v=4" type="image/svg+xml"/>
<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32.png?v=4"/>
<link rel="icon" type="image/png" sizes="16x16" href="/favicon-16.png?v=4"/>
<link rel="apple-touch-icon" href="/apple-touch-icon.png?v=4"/>
<link rel="shortcut icon" href="/favicon.ico?v=4"/>
<link rel="alternate" type="application/rss+xml" title="NoCashFlow" href="{feed}"/>
<link rel="preconnect" href="https://fonts.googleapis.com"/>
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin/>
<meta name="theme-color" content="#ffffff"/>
{THEME_SCRIPT}
<link href="{FONTS_URL}" rel="stylesheet"/>
<link rel="stylesheet" href="/site.css"/>
<link rel="stylesheet" href="/components.css"/>
<link rel="stylesheet" href="/broadsheet.css"/>
<script type="application/ld+json">{schema}</script>
</head>
<body data-mood="{_mood()}" class="bs">
<div class="press-line"></div>"""


def _ind_chrome_ticker():
    return CURSOR_HTML + '<div id="page-sweep"></div>\n'


def _ind_scripts():
    return (
        '<script src="/app.js?v=mx2"></script>\n'
        "<script>window.NCF.init({ ticker: ['spx','gold','dxy','us10y','vix','brent','eurusd'] });</script>\n"
        "<script>document.querySelectorAll('[data-set-lang]').forEach(function(a){"
        "a.addEventListener('click',function(){try{localStorage.setItem('ncf_lang',"
        "a.getAttribute('data-set-lang'));}catch(e){}});});</script>"
    )


def render_indicator(slug, lang):
    ind = INDICATORS[slug]
    title, lead = ind["title"][lang], ind["lead"][lang]
    canonical = SITE_URL + indicator_path(slug, lang)
    alt_en, alt_tr = SITE_URL + indicator_path(slug, "en"), SITE_URL + indicator_path(slug, "tr")
    sw_href = indicator_path(slug, "tr") if lang == "en" else indicator_path(slug, "en")
    plain_title = re.sub(r"&amp;", "&", re.sub(r"<[^>]+>", "", title))
    plain_lead = re.sub(r"&amp;", "&", re.sub(r"<[^>]+>", "", lead))
    val, interp, dirc, px = _ind_reading(slug, lang)
    stamp = _fmt_stamp(MARKET.get("asof", "") or MACRO.get("asof", ""), lang)
    hub = "/now/" if lang == "en" else "/tr/simdi/"
    hub_lbl = "All indicators" if lang == "en" else "Tüm göstergeler"
    upd = "Updated" if lang == "en" else "Güncellendi"
    src_lbl = "Live indicator" if lang == "en" else "Canlı gösterge"
    explain = "".join(f"<p>{para}</p>\n" for para in ind["explain"][lang])
    px_attr = f' data-px="{px}"' if px else ""
    schema = json.dumps({"@context": "https://schema.org", "@type": "WebPage", "name": plain_title,
                         "description": plain_lead, "url": canonical, "inLanguage": lang,
                         "dateModified": (MARKET.get("asof") or ""),
                         "isPartOf": {"@type": "WebSite", "name": "NoCashFlow", "url": SITE_URL}}, ensure_ascii=False)
    head_html = _ind_head(lang, plain_title, plain_lead, canonical, alt_en, alt_tr, schema)
    vcls = f" {dirc}" if dirc in ("up", "dn") else ""
    body = f"""
<header class="page-head" data-read>
  <div class="page-eyebrow">{src_lbl} <span class="divider"></span> <span class="muted">{upd}: {stamp}</span></div>
  <h1 class="page-title">{title}</h1>
  <p class="page-dek">{lead}</p>
</header>
<div class="section">
  <div class="ind-now">
    <div class="ind-value{vcls}"{px_attr}>{val}</div>
    <div class="ind-interp">{interp}</div>
  </div>
  <div class="prose" style="max-width:720px">
{explain}  </div>
  <a href="{hub}" class="section-link" style="display:inline-block;margin-top:30px">{hub_lbl} →</a>
</div>
"""
    html = "\n".join([head_html, _chrome_top("indicator", _ind_chrome_ticker()),
                      _chrome_nav("indicator", None, lang, sw_href), _chrome_ticker("indicator", lang),
                      _chrome_mast("indicator", "indicator", lang), body, _chrome_foot("indicator", lang), _ind_scripts(),
                      "</body>", "</html>", ""])
    return inject_market(html)


def render_indicator_hub(lang):
    canonical = SITE_URL + ("/now/" if lang == "en" else "/tr/simdi/")
    alt_en, alt_tr = SITE_URL + "/now/", SITE_URL + "/tr/simdi/"
    sw_href = "/tr/simdi/" if lang == "en" else "/now/"
    title = "Live Market Indicators" if lang == "en" else "Canlı Piyasa Göstergeleri"
    lead = ("Key macro indicators, updated every day from primary sources — each with a plain explanation."
            if lang == "en" else
            "Önemli makro göstergeler, her gün birincil kaynaklardan güncellenir — her biri sade açıklamayla.")
    cards = []
    for s in INDICATOR_LISTED:
        val, interp, dirc, _ = _ind_reading(s, lang)
        t = INDICATORS[s].get("short", {}).get(lang) or re.sub(r"\s—.*$", "", INDICATORS[s]["title"][lang])
        cls = f" {dirc}" if dirc in ("up", "dn") else ""
        cards.append(f'<a class="ind-card" href="{indicator_path(s, lang)}">'
                     f'<div class="ic-k">{t}</div><div class="ic-v{cls}">{val}</div>'
                     f'<div class="ic-i">{interp}</div></a>')
    grid = '<div class="ind-grid">' + "".join(cards) + "</div>"
    schema = json.dumps({"@context": "https://schema.org", "@type": "CollectionPage",
                         "name": title, "url": canonical, "inLanguage": lang}, ensure_ascii=False)
    head_html = _ind_head(lang, title, re.sub(r"&amp;", "&", re.sub(r"<[^>]+>", "", lead)),
                          canonical, alt_en, alt_tr, schema)
    body = f"""
<header class="page-head" data-read>
  <div class="page-eyebrow">{'Live data' if lang == 'en' else 'Canlı veri'} <span class="divider"></span> <span class="muted">{'Updated daily' if lang == 'en' else 'Her gün güncellenir'}</span></div>
  <h1 class="page-title">{title}</h1>
  <p class="page-dek">{lead}</p>
</header>
<div class="section">
  {grid}
</div>
"""
    html = "\n".join([head_html, _chrome_top("indicator", _ind_chrome_ticker()),
                      _chrome_nav("indicator", None, lang, sw_href), _chrome_ticker("indicator", lang),
                      _chrome_mast("indicator", "indicator", lang), body, _chrome_foot("indicator", lang), _ind_scripts(),
                      "</body>", "</html>", ""])
    return inject_market(html)


def build():
    written = []
    for page, p in PAGES.items():
        for lang in LANGS:
            if not _exists(lang, page):
                continue
            out_path = ROOT / p["out"][lang]
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(_apply_design(render(page, lang), page), encoding="utf-8")
            written.append(p["out"][lang])
            print(f"  build {p['out'][lang]:28} [{lang}]")
    for slug in ARTICLES:
        for lang in LANGS:
            if not (CONTENT / "articles" / slug / f"{lang}.html").exists():
                continue
            out_path = ROOT / article_out(slug, lang)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(_apply_design(render_article(slug, lang), "article"), encoding="utf-8")
            written.append(article_out(slug, lang))
            print(f"  build {article_out(slug, lang):28} [{lang}]")
    for key in FE_ESSAYS:                               # Finance Engineering essays
        for lang in LANGS:
            if not (CONTENT / "fe" / key / f"{lang}.html").exists():
                continue
            out_path = ROOT / fe_out(key, lang)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(_apply_design(render_fe_essay(key, lang), "fe-essay"), encoding="utf-8")
            written.append(fe_out(key, lang))
            print(f"  build {fe_out(key, lang):28} [{lang}]")
    for lang in LANGS:                                  # live indicator hub + pages
        hub_out = "now/index.html" if lang == "en" else "tr/simdi/index.html"
        (ROOT / hub_out).parent.mkdir(parents=True, exist_ok=True)
        (ROOT / hub_out).write_text(_apply_design(render_indicator_hub(lang), "indicator"), encoding="utf-8")
        written.append(hub_out)
        for slug in INDICATOR_ORDER:
            op = ROOT / indicator_out(slug, lang)
            op.parent.mkdir(parents=True, exist_ok=True)
            op.write_text(_apply_design(render_indicator(slug, lang), "indicator"), encoding="utf-8")
            written.append(indicator_out(slug, lang))
        print(f"  build now/ hub + {len(INDICATOR_ORDER)} indicators   [{lang}]")
    generate_sitemap()
    generate_feeds()
    generate_robots()
    print("  + sitemap.xml · feed-en.xml · feed-tr.xml · robots.txt")
    # JSONP snapshot for the embeddable widget (cross-origin friendly)
    (ROOT / "data" / "market.js").write_text(
        "window.NCFMarket&&window.NCFMarket(" + json.dumps(MARKET, ensure_ascii=False) + ");",
        encoding="utf-8")
    print("  + data/market.js (widget JSONP)")
    _render_share_image()
    _render_article_cards()
    print(f"\n✓ {len(written)} page(s) + SEO artefacts written.")


def _render_share_image():
    """Refresh the daily share card. Guarded: a missing Pillow never breaks build."""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "make_share_image", ROOT / "scripts" / "make_share_image.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.build_card()
    except Exception as e:
        print(f"  (share image skipped: {e})")


def _render_article_cards():
    """One branded social card per article × language (also each article's og:image)."""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "make_article_card", ROOT / "scripts" / "make_article_card.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        out = ROOT / "assets" / "cards"
        out.mkdir(parents=True, exist_ok=True)
        n = 0
        for slug, a in ARTICLES.items():
            for lang in ("en", "tr"):
                mod.build_article_card(a["title"][lang], a["dek"][lang],
                                       a["cat"][lang], a["date_disp"][lang],
                                       out / f"{slug}-{lang}.png", lang=lang)
                n += 1
        for key, a in FE_ESSAYS.items():
            for lang in ("en", "tr"):
                mod.build_article_card(a["title"][lang], a["dek"][lang],
                                       "Finance Engineering", a["date_disp"][lang],
                                       out / f"{key}-{lang}.png", lang=lang)
                n += 1
        print(f"  + {n} article social cards (assets/cards/)")
    except Exception as e:
        print(f"  (article cards skipped: {e})")


if __name__ == "__main__":
    if "--clean" in sys.argv:
        tr = ROOT / "tr"
        if tr.exists():
            import shutil
            shutil.rmtree(tr)
            print("cleaned /tr/")
    build()
