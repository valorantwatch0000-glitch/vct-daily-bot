#!/usr/bin/env python3
"""Open Qualifier daily post: results of logo-board teams + their next matches, as images, via Typefully.

Reads VLR.gg event match pages (2 requests per run, once a day). Dry run unless LIVE=1.
  python tools/oq_daily.py            (env: TYPEFULLY_API_KEY, SOCIAL_SET_ID, LIVE, NOW_JST="YYYY-MM-DD HH:MM")
  python tools/oq_daily.py --selftest (no network; renders sample images to ./out)
"""
import datetime as dt
import html as H
import json
import os
import re
import sys
import time
import unicodedata

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import vct_bot as vb
import vct_render as vr

CFG = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "oq_config.json"), encoding="utf8"))
WD = vb.WEEKDAY
STATE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "oq_state.json")  # teams auto-added after reaching Qualifier Playoffs
PLAYOFF = re.compile(r"Playoff|Play-?In", re.I)


def load_state() -> dict:
    try:
        return json.load(open(STATE_PATH, encoding="utf8"))
    except Exception:
        return {}


def auto_register(ev: dict, ms: list, state: dict) -> list:
    """Teams playing a Qualifier Playoffs / Play-In match that are not on the board yet -> added to the board list (kept in oq_state.json)."""
    known = {nkey(n) for n in alias_map(ev["board"])}
    new = []
    for m in ms:
        if not PLAYOFF.search(m.stage or ""):
            continue
        for n in (m.a, m.b):
            if not vb.is_tbd(n) and nkey(n) not in known:
                known.add(nkey(n))
                new.append(n.strip())
    if new:
        lst = state.setdefault(ev["id"], [])
        lst += [n for n in new if n not in lst]
        for n in new:
            ev["board"].setdefault(n, [])
    return new
LATE = re.compile(r"Round of (8|4|2)\b|Quarter|Semi|Final", re.I)  # best 8 and later


def nkey(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).casefold()
    return re.sub(r"[^0-9a-zÀ-ɏ぀-ヿ一-鿿]", "", s)


def alias_map(board: dict) -> dict:
    out = {}
    for canon, al in board.items():
        for n in [canon] + al:
            out[nkey(n)] = canon
    return out


def mkey(ev: dict, m) -> str:
    """Identity of a match for "already posted" bookkeeping (single-elimination brackets: a pair meets once)."""
    return f"{ev['id']}|{nkey(m.a)}|{nkey(m.b)}"


def analyze_event(ev: dict, ms: list, now: dt.datetime, since: dt.datetime | None = None, posted: set | None = None) -> dict:
    amap = alias_map(ev["board"])
    order = list(ev["board"])
    canon = lambda n: amap.get(nkey(n))
    lo, hi = (since if since else now - dt.timedelta(hours=24)), now + dt.timedelta(hours=24)
    posted = posted or set()
    # results = matches finished since the last post (not yet posted), whatever their start time
    win = [m for m in ms if lo <= m.start.astimezone(vb.JST) < now and m.done and mkey(ev, m) not in posted]
    up = [m for m in ms if not m.done and now <= m.start.astimezone(vb.JST) < hi]
    adv, out, nxt, direct = set(), set(), {}, []
    for m in up:
        ca, cb = canon(m.a), canon(m.b)
        for c in (ca, cb):
            if c:
                adv.add(c)
                if c not in nxt or m.start < nxt[c].start:
                    nxt[c] = m
        if ca and cb:
            direct.append((ca, cb, m))
    state = {}  # latest decided result per team inside the window: True = won, False = lost
    for m in sorted(win, key=lambda m: m.start):
        if m.sa == m.sb:  # 0-0 etc. (walkover): outcome unknown, rely on later matches
            continue
        ca, cb = canon(m.a), canon(m.b)
        w, l = (ca, cb) if m.sa > m.sb else (cb, ca)
        if w:
            state[w] = True
        if l:
            state[l] = False
    adv |= {t for t, won in state.items() if won}
    out = {t for t, won in state.items() if not won} - {t for t in adv if t in nxt}
    for m in win + up:
        if canon(m.a) or canon(m.b):
            print(f"    [{'done' if m.done else 'up'}] {m.start.astimezone(vb.JST):%m-%d %H:%M} {m.a} {m.sa}-{m.sb} {m.b} ({m.stage})")
    first = min((m for m in nxt.values()), key=lambda m: m.start, default=None)
    known = lambda m: m.done or not any(str(x or "").strip().upper() in ("", "TBD", "未定") for x in (m.a, m.b))
    late = any(LATE.search(m.stage or "") and known(m) for m in win + up)  # best 8 really reached (teams known): usual full tables
    return {"ev": ev, "adv": [t for t in order if t in adv], "out": [t for t in order if t in out],
            "next": first, "direct": sorted(direct, key=lambda d: d[2].start), "late": late, "win": win, "up": up}


# ----------------------------------------------------------------- rendering
CSS = vr.CSS + """.sec{margin:24px 0 10px;font-size:26px;font-weight:800;color:#ff6b78}.sec small{font-size:19px;color:#a3adb8;font-weight:500;margin-left:12px}
.g{display:grid;grid-template-columns:repeat(5,1fr);gap:12px}.c{background:#1a212c;border-radius:14px;padding:14px 8px 12px;text-align:center}
.c .lg,.c .ph{width:76px;height:76px;margin:0 auto 8px}.c .nm{font-size:19px;font-weight:700;line-height:1.2;min-height:46px;display:flex;align-items:center;justify-content:center}
.c.out{opacity:.5}
.vs2{display:grid;grid-template-columns:repeat(2,1fr);gap:12px}.m{background:#1a212c;border-radius:14px;height:100px;display:flex;align-items:center;justify-content:center;gap:14px;outline:2px solid #ff6b78}
.m .t{display:flex;align-items:center;gap:10px;font-size:20px;font-weight:800}.m .vs{font-size:16px;color:#ff6b78;font-weight:900}
.note{margin-top:26px;background:#171d24;border-radius:14px;padding:18px 24px;font-size:22px;font-weight:700}"""


def _tile(lm, n, cls=""):
    return f'<div class="c {cls}">{vr._logo_html(n, lm)}<div class="nm">{H.escape(n)}</div></div>'


def _vs(lm, a, b):
    return (f'<div class="m"><div class="t">{vr._logo_html(a, lm)}{H.escape(a)}</div><div class="vs">VS</div>'
            f'<div class="t">{H.escape(b)}{vr._logo_html(b, lm)}</div></div>')


def when(m) -> str:
    t = m.start.astimezone(vb.JST)
    return f"{t.month}/{t.day}({WD[t.weekday()]}) {t:%-H:%M}〜"


def _shot(body: str, path: str) -> str:
    from playwright.sync_api import sync_playwright

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    hp = os.path.splitext(path)[0] + ".html"
    open(hp, "w", encoding="utf8").write(f'<!doctype html><meta charset="utf-8"><style>{CSS}</style><body>{body}</body>')
    with sync_playwright() as p:
        kw = {"executable_path": os.environ["CHROMIUM_PATH"]} if os.environ.get("CHROMIUM_PATH") else {}
        b = p.chromium.launch(**kw)
        pg = b.new_page(viewport={"width": 1200, "height": 700})
        pg.goto("file://" + os.path.abspath(hp))
        pg.wait_for_timeout(400)
        pg.screenshot(path=path, full_page=True)
        b.close()
    return path


def results_png(r: dict, now: dt.datetime, path: str) -> str:
    lm = vr._load_map()
    sub = f"{when(r['next'])} {r['next'].stage} に出場" if r["next"] else ""
    secs = ""
    if r["adv"]:
        secs += f'<div class="sec">勝ち上がり<small>{H.escape(sub)}</small></div><div class="g">{"".join(_tile(lm, t) for t in r["adv"])}</div>'
    if r["out"]:
        secs += f'<div class="sec">敗退</div><div class="g">{"".join(_tile(lm, t, "out") for t in r["out"])}</div>'
    body = (f'<div><div class="kicker">{H.escape(r["ev"]["kicker"])}</div><div class="hrow"><h1>{now.month}/{now.day} 結果と次の出場チーム</h1>'
            f'<div class="sub">ロゴボードのチーム</div></div></div>{secs}'
            '<div class="foot">ロゴボード掲載チームのみ / 時刻は日本時間 / 出典: VLR.gg</div>')
    return _shot(body, path)


def plan_png(rs: list, ongoing: list, path: str) -> str:
    lm = vr._load_map()
    secs = ""
    for r in rs:
        if not r["adv"]:
            continue
        dts = f"{when(r['next'])} {r['next'].stage} に試合あり" if r["next"] else ""
        pair = {t for a, b, _ in r["direct"] for t in (a, b)}
        solo = [t for t in r["adv"] if t not in pair]
        secs += f'<div class="sec">{H.escape(r["ev"]["short"])}<small>{H.escape(dts)}</small></div>'
        if solo:
            secs += f'<div class="g">{"".join(_tile(lm, t) for t in solo)}</div>'
        if r["direct"]:
            secs += (f'<div class="sec" style="margin-top:16px">チームどうしの対戦</div><div class="vs2">'
                     f'{"".join(_vs(lm, a, b) for a, b, _ in r["direct"])}</div>')
    notes = "".join(f'<div class="note">{H.escape(n)}</div>' for n in ongoing)
    body = ('<div><div class="kicker">VCT 2027 OPEN QUALIFIERS</div><div class="hrow"><h1>次のロゴボードチームの予定</h1></div></div>'
            f'{secs}{notes}<div class="foot">ロゴボード掲載チームのみ / 時刻は日本時間 / 出典: VLR.gg</div>')
    return _shot(body, path)


def build(rs: list, now: dt.datetime, img_dir: str, slot: str = "A"):
    """-> list of (text, png_path or None) in thread order."""
    posts = []
    for r in rs:
        if r["late"]:  # usual style: every match of the stage, results then schedule
            for m in r["win"] + r["up"]:
                m.event = r["ev"]["short"]
            short = re.sub(r"[^0-9A-Za-z]+", "_", r["ev"]["short"])
            if r["win"]:
                for i, t in enumerate(vb.results_posts(now.date(), r["win"], False)):
                    posts.append((t, vr.render_png(vb.results_image(now.date(), r["win"], False), os.path.join(img_dir, f"late_res_{short}.png")) if i == 0 else None))
            if r["up"]:
                day = min(r["up"], key=lambda m: m.start).start.astimezone(vb.JST).date()
                for i, t in enumerate(vb.schedule_posts(day, r["up"], now.date())):
                    posts.append((t, vr.render_png(vb.schedule_image(day, r["up"], now.date()), os.path.join(img_dir, f"late_sch_{short}.png")) if i == 0 else None))
            continue
        if not (r["adv"] or r["out"]):
            continue
        t = f"【{r['ev']['label']}】 {now.month}/{now.day}の結果\n▶ 勝ち上がり{len(r['adv'])}チーム／敗退{len(r['out'])}チーム\n"
        if r["next"]:
            t += f"{when(r['next'])} {r['next'].stage} に出場\n"
        t += "※ロゴボード掲載チームのみ。時刻は日本時間\n出典: VLR.gg"
        short = re.sub(r"[^0-9A-Za-z]+", "_", r["ev"]["short"])
        posts.append((t, results_png(r, now, os.path.join(img_dir, f"res_{short}.png"))))
    planned = [r for r in rs if r["adv"] and not r["late"] and r["next"]]
    ongoing = CFG.get("ongoing", []) if slot == "A" else []
    if planned or ongoing:
        lines = ["【VCT Open Qualifiers】 ロゴボードのチームの予定"]
        for r in planned:
            lines.append(f"{r['ev']['short']}: {when(r['next'])} {r['next'].stage}")
        lines += ongoing
        lines.append("※時刻は日本時間\n出典: VLR.gg")
        posts.append(("\n".join(lines), plan_png(planned, ongoing, os.path.join(img_dir, "plan.png"))))
    return posts


# ----------------------------------------------------------------- main
def selftest() -> int:
    J = vb.JST
    now = dt.datetime(2026, 11, 6, 11, 5, tzinfo=J)
    U = lambda d, h, mi=0: dt.datetime(2026, 11, d, h, mi, tzinfo=J).astimezone(vb.UTC)
    ms = [vb.Match(U(6, 5, 30), "Szach Mat", "Rvani Tyz", 2, 0, False, "Round of 128"),
          vb.Match(U(6, 5, 30), "VINFO Esports", "Engines Stuttgart", 1, 2, False, "Round of 128"),
          vb.Match(U(7, 3), "Szach Mat", "Team Protocol", None, None, False, "Round of 64"),
          vb.Match(U(7, 3), "Barca eSports", "FAST LEARNER", None, None, False, "Round of 64"),
          vb.Match(U(6, 3), "Espergaerde Esport", "Atlas", 2, 0, False, "Round of 256"),
          vb.Match(U(6, 5, 30), "Espergaerde Esport", "Engines Stuttgart", 1, 2, False, "Round of 128"),
          vb.Match(U(6, 3), "LEO Esports", "Malgachitos", 0, 0, False, "Round of 256")]
    r = analyze_event(CFG["events"][0], ms, now)
    assert r["adv"] == ["Szach Mat", "Barça eSports", "FAST LEARNER"], r["adv"]
    assert r["out"] == ["Espergærde Esport", "VINFO Esports"], r["out"]  # won R256, lost R128 -> out; 0-0 ignored
    assert len(r["direct"]) == 1
    posts = build([r, analyze_event(CFG["events"][1], [], now)], now, os.environ.get("IMG_DIR", "out"))
    assert len(posts) == 2 and all(os.path.exists(p) for _, p in posts)
    L = [vb.Match(U(8, 5), "Jackpot", "Rase", 2, 0, False, "Round of 8 Open Qualifier #1", event="NA Q1"),
         vb.Match(U(9, 7), "Dynamo", "Berzerkers", None, None, False, "Round of 4 Open Qualifier #1", event="NA Q1")]
    nowl = dt.datetime(2026, 11, 8, 11, 5, tzinfo=J)
    rl = analyze_event(CFG["events"][1], L, nowl)
    assert rl["late"]
    pl = build([rl], nowl, os.environ.get("IMG_DIR", "out"))
    assert len(pl) == 3 and "結果" in pl[0][0] and "対戦予定" in pl[1][0] and "開催中" in pl[2][0], pl
    ev = json.loads(json.dumps(CFG["events"][1]))
    st = {}
    new = auto_register(ev, [vb.Match(U(9, 7), "Brand New Team", "Dynamo", None, None, False, "Qualifier Playoffs"),
                             vb.Match(U(9, 7), "TBD", "Jackpot", None, None, False, "Qualifier Playoffs")], st)
    assert new == ["Brand New Team"] and "Brand New Team" in ev["board"] and st == {"3186": ["Brand New Team"]}, (new, st)
    assert is_live({"EVENT_NAME": "schedule"}) and not is_live({"EVENT_NAME": "schedule", "VAR_LIVE": "0"})
    assert not is_live({"EVENT_NAME": "workflow_dispatch", "INPUT_LIVE": "0", "VAR_LIVE": "1"}) and is_live({"EVENT_NAME": "workflow_dispatch", "INPUT_LIVE": "1"})
    assert not is_live({})
    print("selftest ok")
    return 0


def is_live(env) -> bool:
    """Scheduled runs are live unless the repo variable OQ_LIVE is "0". Manual runs follow their own "live" input."""
    if env.get("EVENT_NAME") == "workflow_dispatch":
        return env.get("INPUT_LIVE") == "1"
    if env.get("EVENT_NAME") == "schedule":
        return env.get("VAR_LIVE") != "0"
    return env.get("LIVE") == "1"


def main() -> int:
    env = os.environ
    slot = (env.get("SLOT") or "A").strip().upper() or "A"
    events = [e for e in CFG["events"] if e.get("slot", "A") == slot]
    if "--selftest" in sys.argv:
        return selftest()
    txt = re.sub(r"\s+", " ", (env.get("NOW_JST") or "").replace("T", " ")).strip()
    now = dt.datetime.strptime(txt, "%Y-%m-%d %H:%M").replace(tzinfo=vb.JST) if txt else dt.datetime.now(vb.JST)
    live = is_live(env)
    rs, failed = [], False
    state = load_state()
    for ev in events:
        for n in state.get(ev["id"], []):
            ev["board"].setdefault(n, [])
    changed = False
    last = (state.get("_last") or {}).get(slot)
    since = None
    if last:
        since = max(dt.datetime.fromisoformat(last) - dt.timedelta(hours=6), now - dt.timedelta(hours=48))
    posted = set(state.get("_posted") or [])
    for i, ev in enumerate(events):
        try:
            if i:
                time.sleep(2)
            page = vb.fetch_html(vb.event_url(ev["id"]))
            tz = None
            try:
                tz = vb.detect_tz(page)
            except Exception:
                pass
            try:
                ms = vb.parse_matches(page, tz)
            except vb.NoMatches:  # not scheduled yet: not an error, just nothing to report for this event
                ms = []
            print(f"{ev['short']}: parsed {len(ms)} matches")
            added = auto_register(ev, ms, state)
            if added:
                changed = True
                print(f"  auto-registered (reached Qualifier Playoffs): {added}")
            rs.append(analyze_event(ev, ms, now, since, posted))
            r = rs[-1]
            print(f"  advanced={r['adv']} out={r['out']} direct={[(a, b) for a, b, _ in r['direct']]}")
        except Exception as e:
            print(f"ERROR {ev['short']}: {e!r}", file=sys.stderr)
            failed = True
    if failed:  # never post a half-true picture
        print("a source failed: nothing posted", file=sys.stderr)
        return 2
    if changed and live:
        json.dump(state, open(STATE_PATH, "w", encoding="utf8"), ensure_ascii=False, indent=1)
    posts = build(rs, now, env.get("IMG_DIR", "out"), slot)
    if not posts:
        print("nothing to post.")
        return 0
    key_day = (now - dt.timedelta(hours=6)).date()  # a run just after midnight still belongs to the previous evening
    key = f"[bot:oq:{key_day:%Y-%m-%d}]" if slot == "A" else f"[bot:oq:{key_day:%Y-%m-%d}:{slot}]"
    if slot == "A":  # a manual catch-up post in the morning must not block the regular 12:05 post
        key = key[:-1] + (":early]" if now.hour < 9 else ":noon]")
    api = None
    if env.get("TYPEFULLY_API_KEY") and env.get("SOCIAL_SET_ID"):
        api = vb.Typefully(env["TYPEFULLY_API_KEY"], env["SOCIAL_SET_ID"])
        if any(key in t for t in api.titles()):
            print("already posted today, skip")
            return 0
    for t, p in posts:
        print(f"\n--- post ({p})\n{t}")  # p may be None (text-only continuation)
    if not live:
        print("(dry run: not created)")
        return 0
    body_posts = []
    for t, p in posts:
        d = {"text": t}
        try:
            if p:
                d["media_ids"] = [api.upload_image(p, alt=t.split("\n")[0])]
        except Exception as e:
            print(f"WARNING: image upload failed ({e!r}); text only", file=sys.stderr)
        body_posts.append(d)
    pa = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=3)).replace(microsecond=0).isoformat()  # X rejects direct publish of URL-like text
    body = {"draft_title": f"Open Qualifier {now.month}/{now.day} {key}", "platforms": {"x": {"enabled": True, "posts": body_posts}}}
    if (env.get("OQ_DRAFT_ONLY", "1") or "1") != "1":  # default: leave as a draft; the owner schedules it by hand (Typefully free plan = 10 publishes/month)
        body["publish_at"] = pa
    r = api.s.post(f"{api.BASE}/social-sets/{api.sid}/drafts", json=body, timeout=30)
    print(r.status_code, r.text[:300])
    r.raise_for_status()
    try:  # queue for the browser extension: text + images, committed to the repo by the workflow
        import shutil
        qn = key.strip("[]").replace("bot:oq:", "").replace(":", "_")
        os.makedirs("queue", exist_ok=True)
        qposts = []
        for i, (t, p) in enumerate(posts):
            img = None
            if p and os.path.exists(p):
                img = f"queue/{qn}_{i}.png"
                shutil.copyfile(p, img)
            qposts.append({"text": t, "image": img})
        if slot == "B":  # the late-evening (Pacific/China) post goes out with tomorrow's 12:00 post: stash it for slot A
            pn = f"{key_day + dt.timedelta(days=1):%Y-%m-%d}_pre"
            for i, qp in enumerate(qposts):
                if qp["image"]:
                    shutil.copyfile(qp["image"], f"queue/{pn}_{i}.png")
            json.dump({"key": key, "name": pn, "created": now.isoformat(), "posts": [{"text": qp["text"], "image": (f"queue/{pn}_{i}.png" if qp["image"] else None)} for i, qp in enumerate(qposts)]}, open(f"queue/{pn}.json", "w", encoding="utf8"), ensure_ascii=False, indent=1)
        if slot == "A" and os.path.exists(f"queue/{now:%Y-%m-%d}_pre.json"):  # add last night's results (first post only; skip its schedule footer)
            pre = json.load(open(f"queue/{now:%Y-%m-%d}_pre.json", encoding="utf8"))["posts"][:1]
            if pre and qposts:
                qposts = qposts[:-1] + pre + qposts[-1:]
        json.dump({"key": key, "name": qn, "created": now.isoformat(), "posts": qposts}, open(f"queue/{qn}.json", "w", encoding="utf8"), ensure_ascii=False, indent=1)
    except Exception as e:
        print(f"WARNING: queue file failed ({e!r})", file=sys.stderr)
    state.setdefault("_last", {})[slot] = now.isoformat()
    keys = set(posted)
    for ev, rr in zip(events, rs):
        keys |= {mkey(ev, m) for m in rr["win"]}
    state["_posted"] = sorted(keys)[-800:]
    json.dump(state, open(STATE_PATH, "w", encoding="utf8"), ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
