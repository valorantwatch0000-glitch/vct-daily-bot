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


def _logo_html(team: str, lmap: dict) -> str:
    e = lmap.get(_key(team))
    if e:
        p = os.path.join(LOGO_DIR, e["file"])
        if os.path.exists(p):
            b64 = base64.b64encode(open(p, "rb").read()).decode()
            glow = "filter:drop-shadow(0 0 1px #f2f4f7) drop-shadow(0 0 1px #f2f4f7);" if e.get("glow") else ""
            return f'<img src="data:image/png;base64,{b64}" style="width:76px;height:76px;object-fit:contain;{glow}">'
    words = re.findall(r"[A-Za-z0-9]+", team)
    ini = "".join(w[0] for w in words[:2]).upper() or "?"
    return f'<div class="ph">{html.escape(ini)}</div>'


CSS = """
body{margin:0;width:1200px;background:#0f1419;color:#f2f4f7;font-family:'Noto Sans CJK JP','Noto Sans JP',sans-serif;box-sizing:border-box;padding:48px 56px;display:flex;flex-direction:column;gap:28px}
.kicker{font-size:20px;font-weight:700;letter-spacing:.12em;color:#ff6b78}
h1{margin:6px 0 0;font-size:56px;font-weight:900}
.sub{font-size:20px;color:#a3adb8;margin-top:8px}
.rows{display:flex;flex-direction:column;gap:14px}
.row{height:128px;background:#171d24;border-radius:14px;display:flex;align-items:center;padding:0 28px;gap:20px;box-sizing:border-box}
.time{width:110px;font-size:34px;font-weight:900;display:flex;flex-direction:column;line-height:1}
.time span{font-size:14px;color:#a3adb8;margin-top:6px;font-weight:500}
.side{flex:1;display:flex;align-items:center;gap:16px;font-size:24px;font-weight:700}
.side.right{justify-content:flex-end;text-align:right}
.side.lose{opacity:.45}
.score{width:150px;text-align:center;font-size:44px;font-weight:900;color:#ff6b78}
.score.pending{font-size:20px;color:#a3adb8}
.ph{width:76px;height:76px;border-radius:38px;background:#26303b;display:flex;align-items:center;justify-content:center;font-size:26px;font-weight:900;flex-shrink:0}
.sec{font-size:22px;font-weight:700;letter-spacing:.06em;color:#ff6b78;margin-top:10px}
.foot{font-size:16px;color:#a3adb8;margin-top:8px}
"""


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
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>
<div><div class="kicker">{html.escape(spec['kicker'])}</div><h1>{html.escape(spec['title'])}</h1>
<div class="sub">{html.escape(spec.get('sub', ''))}</div></div>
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
