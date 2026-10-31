"""Render result / schedule tables to PNG (Playwright + Chromium).

Logos come from ./logos (map.json). Unknown teams get an initials circle.
"""
import base64
import html
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
LOGO_DIR = os.path.join(HERE, "logos") if os.path.isdir(os.path.join(HERE, "logos")) else HERE  # works with a flat upload too


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _load_map() -> dict:
    try:
        return json.load(open(os.path.join(LOGO_DIR, "map.json"), encoding="utf-8"))
    except Exception:
        return {}


MISSING: set = set()  # teams drawn without a logo in this run (the bot prints them at the end)
_INDEX: dict | None = None
_EXTS = (".png", ".webp", ".jpg", ".jpeg")


def _build_index() -> dict:
    """Every image under the logo folder (sub-folders too) -> {name key: {"file", "glow"}}.
    File name = team name. Several names: "Team A__TA.png". Dark logo: "Team A-glow.png".
    Dark-mode version: "Team A-dark.png" (preferred over the normal file when both exist)."""
    idx: dict = {}
    for root, _dirs, files in os.walk(LOGO_DIR):
        if os.path.abspath(root) != os.path.abspath(LOGO_DIR) and ".git" in root:
            continue
        for fn in sorted(files):
            stem, ext = os.path.splitext(fn)
            if ext.lower() not in _EXTS:
                continue
            dark = bool(re.search(r"[-_ ]dark$", stem, re.I))
            stem = re.sub(r"[-_ ]dark$", "", stem, flags=re.I)
            glow = bool(re.search(r"[-_ ]glow$", stem, re.I))
            stem = re.sub(r"[-_ ]glow$", "", stem, flags=re.I)
            rel = os.path.relpath(os.path.join(root, fn), LOGO_DIR)
            for part in re.split(r"__|\+", stem):
                k = _key(part)
                if k and (k not in idx or (dark and not idx[k].get("dark"))):
                    idx[k] = {"file": rel, "glow": glow, "dark": dark}
    return idx


def _find_by_filename(team: str):
    global _INDEX
    if _INDEX is None:
        _INDEX = _build_index()
    want = _key(team)
    if want in _INDEX:
        return _INDEX[want]
    # loose match: one name starts with the other (min 4 letters), e.g. "victory" ~ "victorynolimitsgaming"
    for k, v in _INDEX.items():
        if len(k) >= 4 and len(want) >= 4 and (want.startswith(k) or k.startswith(want)):
            return v
    return None


_ABBR: dict | None = None


def _akey(name: str) -> str:
    return _key(name) or name.strip().lower()  # names without Latin letters (Korean) keep their own text


def _abbr_table() -> dict:
    """abbr.json (repo root): {team key: short letters}. Made so that no two known teams share the same letters."""
    global _ABBR
    if _ABBR is None:
        try:
            _ABBR = json.load(open(os.path.join(HERE, "abbr.json"), encoding="utf-8"))
        except Exception:
            _ABBR = {}
    return _ABBR


_ABBR: dict | None = None


def _abbr_map() -> dict:
    """abbr.json = {team name: label up to 4 chars, unique per team}; made by tools/make_abbr.py."""
    global _ABBR
    if _ABBR is None:
        _ABBR = {}
        try:
            for name, lab in json.load(open(os.path.join(HERE, "abbr.json"), encoding="utf-8")).items():
                _ABBR[_akey(name)] = lab
                _ABBR.setdefault(_akey(re.sub(r"\(.*?\)", "", name)), lab)  # "Natus Vincere (NAVI)" also as "Natus Vincere"
        except Exception:
            pass
    return _ABBR


def _initials(team: str) -> str:
    """Letters shown in the circle when a team has no logo (max 4). Fixed unique labels come from abbr.json;
    unknown teams: one word -> its first 4 letters ("Gen.G" -> "GenG"), several words -> their first letters."""
    lab = _abbr_map().get(_akey(team))
    if lab:
        return lab
    words = [re.sub(r"[\W_]", "", w) for w in team.split()]
    words = [w for w in words if w]
    if not words:
        return "?"
    if len(words) == 1:
        return words[0][:4]
    return "".join(w[0] for w in words[:4]).upper()


_PH_ICON = None


def _ph_icon() -> str:
    """Valorant "V" placeholder shown above the short tag when a team has no logo (assets/valorant-placeholder.png)."""
    global _PH_ICON
    if _PH_ICON is None:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "valorant-placeholder.png")
        try:
            b64 = base64.b64encode(open(p, "rb").read()).decode()
            _PH_ICON = f'<img src="data:image/png;base64,{b64}" style="width:36px;height:30px;object-fit:contain">'
        except OSError:
            _PH_ICON = ""
    return _PH_ICON


def _logo_html(team: str, lmap: dict) -> str:
    e = lmap.get(_key(team)) or _find_by_filename(team)
    if e:
        p = os.path.join(LOGO_DIR, e["file"])
        if os.path.exists(p):
            b64 = base64.b64encode(open(p, "rb").read()).decode()
            mime = "image/webp" if p.lower().endswith(".webp") else ("image/jpeg" if p.lower().endswith((".jpg", ".jpeg")) else "image/png")
            glow = "filter:drop-shadow(0 0 1px #f2f4f7) drop-shadow(0 0 1px #f2f4f7);" if e.get("glow") else ""
            return (f'<div class="lg"><img src="data:{mime};base64,{b64}" '
                    f'style="max-width:60px;max-height:60px;object-fit:contain;{glow}"></div>')
    if team and team.upper() != "TBD":
        MISSING.add(team)
    ini = _initials(team)
    size = {1: 22, 2: 22, 3: 20, 4: 18}.get(len(ini), 16)
    return f'<div class="ph">{_ph_icon()}<span style="font-size:{size}px">{html.escape(ini)}</span></div>'


CSS = """
body{margin:0;width:1200px;background:#0f1419;color:#f2f4f7;font-family:'Noto Sans CJK JP','Noto Sans JP',sans-serif;box-sizing:border-box;padding:48px 56px;display:flex;flex-direction:column;gap:28px}
.kicker{font-size:20px;font-weight:700;letter-spacing:.12em;color:#ff6b78}
h1{margin:6px 0 0;font-size:56px;font-weight:900}
.hrow{display:flex;justify-content:space-between;align-items:flex-end;gap:20px}
.sub{font-size:20px;color:#a3adb8;margin:0 0 8px;text-align:right}
.rows{display:flex;flex-direction:column;gap:14px}
.row{height:128px;background:#171d24;border-radius:14px;display:flex;align-items:center;padding:0 28px;gap:20px;box-sizing:border-box}
.time{width:110px;font-size:34px;font-weight:900;display:flex;flex-direction:column;line-height:1}
.time span{font-size:14px;color:#a3adb8;margin-top:6px;font-weight:500}
.side{flex:1;display:flex;align-items:center;gap:16px;font-size:24px;font-weight:700}
.side.right{justify-content:flex-end;text-align:right}
.side.lose{opacity:.45}
.score{width:150px;text-align:center;font-size:44px;font-weight:900;color:#ff6b78}
.score.pending{font-size:20px;color:#a3adb8}
.lg{width:76px;height:76px;border-radius:14px;background:#26303b;display:flex;align-items:center;justify-content:center;flex-shrink:0;overflow:hidden}
.ph{width:76px;height:76px;border-radius:14px;background:#26303b;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:2px;font-weight:900;flex-shrink:0;line-height:1}
.sec{font-size:22px;font-weight:700;letter-spacing:.06em;color:#ff6b78;margin-top:10px}
.foot{font-size:16px;color:#a3adb8;margin-top:8px;text-align:right}
"""


def _density_css(spec: dict) -> str:
    """Many matches in one image -> shrink the row height (and the logo / text with it) so the picture stays short.
    Up to 5 matches: normal size (row 128px). More: row = 850px budget / matches, never below 60px."""
    n = sum(1 for m in spec["rows"] if "section" not in m)
    secs = sum(1 for m in spec["rows"] if "section" in m)
    units = n + 0.4 * secs
    if units <= 5:
        return ""
    rowh = max(60, min(128, int(850 / units) - 12))
    f = rowh / 128
    gap = max(8, round(14 * f))
    logo = max(0.62, min(1.0, (rowh - 16) / 76))
    return (f".rows{{gap:{gap}px}}.row{{height:{rowh}px;padding:0 24px}}"
            f".time{{font-size:{max(22, round(34 * f))}px}}.time span{{font-size:12px;margin-top:3px}}"
            f".side{{font-size:{max(18, round(24 * f))}px}}"
            f".score{{font-size:{max(28, round(44 * f))}px}}.score.pending{{font-size:{max(16, round(20 * f))}px}}"
            f".lg,.ph{{zoom:{logo:.3f}}}.sec{{margin-top:2px}}")


def build_html(spec: dict) -> str:
    """spec: kicker,title,sub,foot,pending_label, rows=[{time,a,b,sa,sb}]"""
    lmap = _load_map()
    rows = ""
    for m in spec["rows"]:
        if "section" in m:
            rows += f'<div class="sec">{html.escape(m["section"])}</div>'
            continue
        sa, sb = m.get("sa"), m.get("sb")
        done = sa is not None and sb is not None
        wa, wb = done and sa > sb, done and sb > sa
        score = f"{sa} - {sb}" if done else spec.get("pending_label", "VS")
        rows += f"""
<div class="row">
  <div class="time">{html.escape(m['time'])}<span>JST</span></div>
  <div class="side right {'lose' if wb else ''}"><div>{html.escape(m['a'])}</div>{_logo_html(m['a'], lmap)}</div>
  <div class="score {'' if done else 'pending'}">{html.escape(score)}</div>
  <div class="side left {'lose' if wa else ''}">{_logo_html(m['b'], lmap)}<div>{html.escape(m['b'])}</div></div>
</div>"""
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{CSS}{_density_css(spec)}</style></head><body>
<div><div class="kicker">{html.escape(spec['kicker'])}</div><div class="hrow"><h1>{html.escape(spec['title'])}</h1>
<div class="sub">{html.escape(spec.get('sub', ''))}</div></div></div>
<div class="rows">{rows}</div>
<div class="foot">{html.escape(spec.get('foot', ''))}</div>
</body></html>"""


def render_png(spec: dict, out_path: str) -> str:
    from playwright.sync_api import sync_playwright

    page_html = build_html(spec)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    html_path = os.path.splitext(out_path)[0] + ".html"
    open(html_path, "w", encoding="utf-8").write(page_html)
    with sync_playwright() as p:
        kw = {}
        exe = os.environ.get("CHROMIUM_PATH")
        if exe:
            kw["executable_path"] = exe
        b = p.chromium.launch(**kw)
        pg = b.new_page(viewport={"width": 1200, "height": 600})
        pg.goto("file://" + os.path.abspath(html_path))
        pg.wait_for_timeout(300)
        pg.screenshot(path=out_path, full_page=True)
        b.close()
    return out_path
