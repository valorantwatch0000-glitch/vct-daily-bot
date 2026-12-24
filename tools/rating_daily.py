#!/usr/bin/env python3
"""Daily Elo rating of teams that reached Closed Qualifier / Qualifier Playoffs or later.

Replays every finished match of the events in rating_config.json (VLR.gg event match pages, same parser as the
other bots), starting from the priors in rating_priors.json (made from the roster's VLR player ratings), and writes
docs/rating/index.html (self-contained, with logos), rating.json and rating.csv.

  python tools/rating_daily.py            (reads VLR.gg, writes docs/rating/*, updates rating_history.json)
  python tools/rating_daily.py --selftest (no network; replays tests/rating_sample_matches.csv, compares with tests/rating_expected.json)
"""
import csv
import re
import datetime as dt
import html as H
import json
import os
import time
import sys
from zoneinfo import ZoneInfo

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import vct_bot as vb  # noqa: E402
import vct_render as vr  # noqa: E402
from tools.oq_daily import nkey  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
P = lambda *a: os.path.join(ROOT, *a)  # noqa: E731
CFG = json.load(open(P("rating_config.json"), encoding="utf8"))
PRM = CFG["params"]
ROUNDS: dict = {}
PCACHE: dict = {}


def load(name, default):
    try:
        return json.load(open(P(name), encoding="utf8"))
    except Exception:
        return default


# --------------------------------------------------------------------------- engine
def round_value(rw: int, rl: int, gain: float) -> float:
    """Winner's value from the round share over all maps (0.5 even .. 1.0 blowout); 13-8 -> 0.74 at gain 2."""
    share = rw / (rw + rl) if rw + rl else 0.5
    return min(1.0, max(0.5, 0.5 + (share - 0.5) * gain))


def map_round_value(maps, gain: float) -> float:
    """1マップごとのラウンド差から値を出して平均する(勝者視点)。1マップ 13-8 -> 0.74、13-11 -> 0.58、負けたマップ 5-13 -> 0.0 (gain 2)。"""
    vs = []
    for x, y in maps:
        share = x / (x + y) if x + y else 0.5
        vs.append(min(1.0, max(0.0, 0.5 + (share - 0.5) * gain)))
    return sum(vs) / len(vs) if vs else 0.5


def final_value(sw: int, sl: int, rw, rl, prm: dict, maps=None) -> float:
    """Series result of the winner = (1-w) x map score + w x round value.
    ラウンドの値は、マップごとのラウンド差を平均する(maps があるとき)。無ければ合計ラウンドの割合。ラウンド不明なら試合のマップ数だけ。"""
    sm = series_result(sw, sl, float(prm.get("map_diff_power", 1.0)))
    wgt = float(prm.get("round_weight", 0))
    if not wgt or (rw is None and not maps):
        return sm
    gain = float(prm.get("round_gain", 2.0))
    rv = max(0.5, map_round_value(maps, gain)) if (maps and prm.get("round_mode", "per_map") == "per_map") else round_value(rw, rl, gain)
    return (1 - wgt) * sm + wgt * rv


def series_result(sw: int, sl: int, power: float = 1.0) -> float:
    """Result value of the winner by map difference: 2-0 -> 1.0, 2-1 -> 0.75 (power=1; loser gets 1 - value).
    power>1 widens the gap between a clean sweep and a close series (3-0 vs 3-2)."""
    return 0.5 + 0.5 * ((sw - sl) / sw) ** power


COUNTRY_GROUP = {
    "NA QP": ["United States", "Canada"],
    "Brazil QP": ["Brazil"],
    "LATAM North QP": ["Mexico", "Colombia", "Costa Rica", "Guatemala", "Panama", "Dominican Republic", "Puerto Rico", "Venezuela", "El Salvador", "Honduras", "Nicaragua", "Cuba", "Jamaica"],
    "LATAM South QP": ["Argentina", "Chile", "Peru", "Uruguay", "Bolivia", "Paraguay", "Ecuador"],
    "Türkiye QP": ["Türkiye", "Turkey"],
    "MENA QP": ["Saudi Arabia", "United Arab Emirates", "Egypt", "Jordan", "Kuwait", "Qatar", "Morocco", "Tunisia", "Algeria", "Iraq", "Lebanon", "Bahrain", "Oman", "Libya", "Palestine", "Syria"],
    "Korea QP": ["South Korea", "Korea, Republic of", "Korea"],
    "Japan QP": ["Japan"],
    "Oceania QP": ["Australia", "New Zealand"],
    "South Asia QP": ["India", "Pakistan", "Bangladesh", "Nepal", "Sri Lanka", "Bhutan", "Maldives"],
    "SEA QP": ["Singapore", "Indonesia", "Thailand", "Philippines", "Vietnam", "Malaysia", "Hong Kong", "Taiwan", "Cambodia", "Myanmar", "Laos", "Brunei", "Macau"],
    "China": ["China"],
}
EUROPE = ["Europe", "United Kingdom", "France", "Germany", "Spain", "Italy", "Poland", "Sweden", "Denmark", "Norway", "Finland", "Netherlands", "Belgium", "Portugal", "Russia", "Ukraine", "Czechia", "Czech Republic", "Romania", "Bulgaria", "Serbia", "Greece", "Croatia", "Hungary", "Austria", "Switzerland", "Ireland", "Estonia", "Latvia", "Lithuania", "Slovakia", "Slovenia", "Israel", "Kazakhstan", "Georgia", "Armenia", "Azerbaijan", "Iceland", "Belarus", "Bosnia and Herzegovina", "North Macedonia", "Albania", "Montenegro", "Cyprus", "Malta", "Luxembourg", "Moldova", "Kosovo"]
LEAGUE_OF_GROUP = {"NA QP": "Americas", "Brazil QP": "Americas", "LATAM North QP": "Americas", "LATAM South QP": "Americas",
                   "EU QP": "EMEA", "Türkiye QP": "EMEA", "MENA QP": "EMEA", "Korea QP": "Pacific", "Japan QP": "Pacific",
                   "Oceania QP": "Pacific", "South Asia QP": "Pacific", "SEA QP": "Pacific", "China": "China"}


def country_group(country: str) -> str:
    c = (country or "").strip()
    for g, names in COUNTRY_GROUP.items():
        if c in names:
            return g
    return "EU QP" if c in EUROPE else ""


def league_strength(cfg: dict) -> tuple[dict, dict, dict, list]:
    """2026年の国際大会(Masters・Champions)で、地域をまたいで戦った結果から地域の強さを出す。
    2段階: リーグ地域(Americas/EMEA/Pacific/China)と、より細かい地域(NA・Brazil・Korea など = 予選ごとの単位。チームの国で決める)。
    チームの強さ = リーグ地域 + 細かい地域。リーグが違う試合は両方に半分ずつ、同じリーグ内で細かい地域が違う試合は細かい地域に反映する。
    返り値: (リーグの強さ, 細かい地域の強さ, チーム→細かい地域, メモ)"""
    from bs4 import BeautifulSoup
    rs = cfg.get("region_strength")
    if not rs:
        return {}, {}, {}, []
    notes, team_reg, links = [], {}, {}
    for eid in list(cfg.get("kickoff", {}).get("events", [])) + list(cfg.get("kickoff", {}).get("link_events", [])):
        try:
            eh = BeautifulSoup(vb.fetch_html(vb.event_url(eid).replace("/matches", "")), "html.parser")
            for a in eh.select("a.event-team-name"):
                if a.get("href", "").startswith("/team/"):
                    links.setdefault(nkey(" ".join(a.get_text().split())), a["href"])
            if eid in rs["events"]:
                continue
            title = (eh.title.get_text() if eh.title else "") + " " + " ".join(h.get_text(" ") for h in eh.select("h1"))
            m = re.search(r"\b(Americas|EMEA|China|Pacific)\b", title)
            if m:
                for a in eh.select("a.event-team-name"):
                    team_reg.setdefault(nkey(" ".join(a.get_text().split())), m.group(1))
        except Exception:  # noqa: BLE001
            continue
    ccache = load("rating_team_country.json", {})

    def group_of(team: str) -> str:
        k = nkey(team)
        if k not in ccache and k in links:
            try:
                sp = BeautifulSoup(vb.fetch_html("https://www.vlr.gg" + links[k]), "html.parser")
                el = sp.select_one(".team-header-country")
                ccache[k] = " ".join(el.get_text().split()) if el else ""
            except Exception:  # noqa: BLE001
                pass
        return country_group(ccache.get(k, ""))

    evs = [dict(id=str(i), label=f"intl {i}", stage=None, tier="S+") for i in rs["events"]]
    ms, mn = fetch_matches(dict(CFG, events=evs))
    notes += mn
    RL = {"Americas": 0.0, "EMEA": 0.0, "Pacific": 0.0, "China": 0.0}
    RS = {g: 0.0 for g in COUNTRY_GROUP}
    RS["EU QP"] = 0.0
    nl = ns = skipped = 0
    for m in sorted(ms, key=lambda x: x["start"]):
        if m["sa"] == m["sb"]:
            continue
        w, l, sw, sl = (m["a"], m["b"], m["sa"], m["sb"]) if m["sa"] > m["sb"] else (m["b"], m["a"], m["sb"], m["sa"])
        gw, gl = group_of(w), group_of(l)
        lw, ll = LEAGUE_OF_GROUP.get(gw) or team_reg.get(nkey(w)), LEAGUE_OF_GROUP.get(gl) or team_reg.get(nkey(l))
        if not (gw and gl and lw and ll):
            skipped += 1
            continue
        if gw == gl:
            continue
        e = 1 / (1 + 10 ** (-((RL[lw] + RS[gw]) - (RL[ll] + RS[gl])) / PRM["div"]))
        d = float(rs.get("k", 40)) * (final_value(sw, sl, None, None, PRM) - e)
        if lw != ll:
            RL[lw] += d / 2
            RL[ll] -= d / 2
            RS[gw] += d / 2
            RS[gl] -= d / 2
            nl += 1
        else:
            RS[gw] += d
            RS[gl] -= d
            ns += 1
    json.dump(ccache, open(P("rating_team_country.json"), "w", encoding="utf8"), ensure_ascii=False, indent=1)
    ml = sum(RL.values()) / len(RL)
    RL = {k: v - ml for k, v in RL.items()}
    for lg in RL:  # 細かい地域の値は、同じリーグ内の平均が0になるようにそろえる(リーグ全体の強さはリーグ側が持つ)
        gs = [g for g, l_ in LEAGUE_OF_GROUP.items() if l_ == lg]
        mm = sum(RS[g] for g in gs) / len(gs)
        for g in gs:
            RS[g] -= mm
    notes.append(f"地域の強さ(国際大会 地域間{nl}試合+同リーグ内{ns}試合, 不明{skipped}試合): リーグ " + ", ".join(f"{k} {v:+.0f}" for k, v in sorted(RL.items(), key=lambda kv: -kv[1])))
    notes.append("細かい地域: " + ", ".join(f"{k} {v:+.0f}" for k, v in sorted(RS.items(), key=lambda kv: -kv[1])))
    team_group = {k: country_group(v) for k, v in ccache.items() if country_group(v)}
    return RL, RS, team_group, notes


def replay(matches: list, priors: dict, prm: dict = PRM, region_of=None, base_off=None):
    """matches: dicts(ev, start, a, b, sa, sb), finished only. Returns (teams, log, unknown)."""
    alias = {nkey(t): t for t in priors}
    for k_, v_ in (CFG.get("team_alias") or {}).items():  # VLRが同じチームを別の名前で載せている場合(例: Galatasaray / Galatasaray Esports)は1チームにまとめる
        if v_ in priors:
            alias[nkey(k_)] = v_
    teams, unknown, log = {}, [], []
    rg = region_of or {}  # nkey(team) -> 地域。地域をまたぐ試合の結果は、その地域の全チームの補正値に反映する
    off, share = dict(base_off or {}), float(prm.get("region_share", 0.0))

    def team(name, ev):
        c = alias.get(nkey(name))
        if c is None:
            c = name.strip()
            alias[nkey(c)] = c
            unknown.append(c)
            priors[c] = {"prior": float(prm["init"]), "event": ev, "source": "provisional"}
        if c not in teams:
            p = priors[c]
            teams[c] = dict(team=c, event=p.get("event", ev), source=p.get("source", ""), init=float(p["prior"]),
                            rating=float(p["prior"]), w=0, l=0, mw=0, ml=0, games=0)
        return teams[c]

    for t in priors:  # every team with a prior is listed, even before its first match
        team(t, priors[t].get("event", ""))
    for m in sorted(matches, key=lambda x: (x["start"], x["a"])):
        if m["sa"] == m["sb"]:
            continue
        a, b = team(m["a"], m["ev"]), team(m["b"], m["ev"])
        w, l, sw, sl = (a, b, m["sa"], m["sb"]) if m["sa"] > m["sb"] else (b, a, m["sb"], m["sa"])
        rd = m.get("rounds")  # [[a_rounds, b_rounds], ...] per map, in team a / b order
        rw = rl = None
        maps = None
        if rd:
            ia = 0 if w is a else 1
            rw, rl = sum(x[ia] for x in rd), sum(x[1 - ia] for x in rd)
            maps = [(x[ia], x[1 - ia]) for x in rd]  # 勝者視点の1マップごとのラウンド
        s = final_value(sw, sl, rw, rl, prm, maps)
        rwn, rln = rg.get(nkey(w["team"])), rg.get(nkey(l["team"]))
        cross = bool(share and rwn and rln and rwn != rln)
        ow, ol = (off.get(rwn, 0.0), off.get(rln, 0.0)) if cross else (0.0, 0.0)
        e = 1 / (1 + 10 ** (-((w["rating"] + ow) - (l["rating"] + ol)) / prm["div"]))
        pw = 1 / (1 + 10 ** (-((w["rating"] + ow) - (l["rating"] + ol)) / CFG.get("predict_div", prm["div"])))  # 勝率予想ページと同じ式の事前勝率
        km = lambda t: prm["k"] * (prm["boost1"] if t["games"] < prm["games1"] else prm["boost2"] if t["games"] < prm["games2"] else 1.0)  # noqa: E731
        wt = float(m.get("wt", 1.0))  # 大会の重み(サッカーのEloのK値の大会別係数に相当)
        dw, dl = wt * km(w) * (s - e), wt * km(l) * (s - e)
        if m.get("elim"):  # 敗退戦の負けは減点を少なくする(サッカーのFIFAランキングは敗退戦の負けを減点しない)
            dl *= float(prm.get("elim_loss_factor", 1.0))
            dw *= float(prm.get("elim_gain_factor", 1.0))  # 勝者の加点も同じ割合にして、増減の合計が偏らないようにする
        log.append(dict(start=m["start"], ev=m["ev"] + (f" [{m['tier']}]" if m.get("tier") else "") + (f" ×{wt:g}" if wt != 1 else "") + (" 敗退戦" if m.get("elim") else ""), w=w["team"], l=l["team"], score=f"{sw}-{sl}" + (f" <small>({', '.join(f'{x}-{y}' for x, y in maps)})</small>" if maps else ""), exp=e, pw=pw, dw=dw, dl=-dl))
        if cross:  # 加点・減点の一部(region_share)は両チームの地域全体の補正へ、残りをそのチームへ
            off[rwn] = off.get(rwn, 0.0) + share * dw
            off[rln] = off.get(rln, 0.0) - share * dl
            dw, dl = dw * (1 - share), dl * (1 - share)
        w["rating"] += dw
        l["rating"] -= dl
        w["games"] += 1
        l["games"] += 1
        w["w"] += 1
        l["l"] += 1
        w["mw"] += sw
        w["ml"] += sl
        l["mw"] += sl
        l["ml"] += sw
    for t in teams.values():  # 表示するレート = チーム自身の値 + 所属地域の補正
        t["region"] = rg.get(nkey(t["team"]), "")
        t["region_adj"] = off.get(t["region"], 0.0)
        t["rating"] += t["region_adj"]
    replay.region_offsets = off
    return teams, log, unknown


# --------------------------------------------------------------------------- data
def fetch_rounds(href: str, cache: dict):
    """Per-map round scores [[a, b], ...] from the VLR match page (cached by match path; None when unavailable)."""
    if href in cache:
        return cache[href]
    from bs4 import BeautifulSoup
    import time
    try:
        time.sleep(0.4)
        soup = BeautifulSoup(vb.fetch_html("https://www.vlr.gg" + href), "html.parser")
        maps = []
        for g in soup.select("div.vm-stats-game"):
            if (g.get("data-game-id") or "").strip().lower() == "all":
                continue
            sc = [x.get_text(strip=True) for x in g.select(".vm-stats-game-header .team .score")][:2]
            if len(sc) == 2 and all(x.isdigit() for x in sc):
                maps.append([int(sc[0]), int(sc[1])])
        if maps:
            cache[href] = maps
            return maps
    except Exception as e:  # noqa: BLE001
        print("WARN rounds", href, e)
    return None


BO: dict = {}  # match path -> 1/3/5 (rating_bo.json)


def fetch_bo(href):
    """VLR の試合ページから Bo1/Bo3/Bo5 を読む(試合の長さの目安用)。取れなければ None。"""
    if not href:
        return None
    if href in BO:
        return BO[href]
    from bs4 import BeautifulSoup
    import time
    try:
        time.sleep(0.4)
        soup = BeautifulSoup(vb.fetch_html("https://www.vlr.gg" + href), "html.parser")
        for el in soup.select(".match-header-vs-note, .match-header-vs"):
            m = re.search(r"\bBo\s*([135])\b", el.get_text(" ", strip=True), re.I)
            if m:
                BO[href] = int(m.group(1))
                return BO[href]
    except Exception as e:  # noqa: BLE001
        print("WARN bo", href, e)
    return None


def bo_guess(stage: str) -> int:
    return 5 if re.search(r"grand final", stage or "", re.I) else 3


def tier_weight(ev: dict) -> float:
    """大会のグレード(S+/S/A/B/C)から重みを引く。グレード未設定なら weight(既定1.0)。"""
    t = CFG.get("tiers", {}).get(ev.get("tier", ""))
    w = float(t["weight"]) if t else float(ev.get("weight", 1.0))
    return w * float(CFG.get("offseason_factor", 0.5)) if ev.get("offseason") else w  # オフシーズン大会はいつもの0.5倍の増減


def is_elim(stage: str, ev: dict) -> bool:
    """負けた側が敗退する試合か。下ブラケット・決勝・単独トーナメント、スイスで規定の敗数に達する試合。"""
    st = stage or ""
    if re.search(r"Lower|Grand Final", st, re.I):
        return True
    if re.search(r"Upper", st, re.I):
        return False
    sm = re.search(r"\((\d+)-(\d+)\)", st)
    if sm and re.search(r"Swiss", st, re.I):
        out = ev.get("swiss_out")
        return bool(out) and int(sm.group(2)) + 1 >= int(out)
    return bool(re.search(r"Quarterfinals|Semifinals|Finals?\b|Round of \d+", st, re.I)) and not sm


UPCOMING: list = []
UPC_OUT: list = []  # カレンダー同期用(docs/rating/upcoming.json)
ALLM: list = []  # 全試合(TBD含む)。ブラケット後半の予想用
PRED_DONE: list = []  # 予定だけの大会(Kickoff等)で終わった試合。レートには数えず、日程タブに結果として出す
SCHED_TBD: list = []  # 片方または両方が未定(TBD)の予定(日程タブ・Googleカレンダーにだけ出す)


def discover_events(cfg: dict) -> list:
    """設定 event_discover にある大会(IDが分からない新しい大会)を、VLRのイベント一覧のタイトルから探して cfg["events"] に足す。"""
    from bs4 import BeautifulSoup
    notes = []
    for d in cfg.get("event_discover", []):
        if any(e["label"] == d["label"] for e in cfg["events"]):
            continue
        pat, found = re.compile(d["pattern"], re.I), None
        for pg in range(1, 7):
            try:
                soup = BeautifulSoup(vb.fetch_html((d.get("list") or "https://www.vlr.gg/events/?region=24&tier=all") + (f"&page={pg}" if pg > 1 else "")), "html.parser")
            except Exception as e:  # noqa: BLE001
                notes.append(f"{d['label']}: イベント一覧の取得失敗 ({type(e).__name__})")
                break
            for a in soup.select("a[href^='/event/']"):
                m = re.match(r"/event/(\d+)/", a.get("href", ""))
                if m and re.search(r"China National|Offseason|Invitational|Home Ground|Blender|Esports Masters", a.get_text()):
                    print("  VLR一覧:", m.group(1), " ".join(a.get_text().split())[:90])
                if m and pat.search(" ".join(a.get_text().split())):
                    found = m.group(1)
                    break
            if found:
                break
        if found:
            ev = {k: v for k, v in d.items() if k not in ("pattern", "list")}
            ev["id"] = found
            cfg["events"].append(ev)
            notes.append(f"{d['label']}: VLRのイベントID {found} を見つけた")
        else:
            notes.append(f"{d['label']}: VLRのイベント一覧に見つからない({d['pattern']})")
    return notes


def fetch_matches(cfg: dict, only_upcoming: bool = False) -> tuple[list, list]:
    out, notes = [], []
    for ev in cfg["events"]:
        try:
            from bs4 import BeautifulSoup
            from zoneinfo import ZoneInfo
            html0 = vb.fetch_html(vb.event_url(ev["id"]))  # 取得時にVLRの表示時間帯を判定して VLR_TZ に入れる
            tz = ZoneInfo(os.environ.get("VLR_TZ") or "America/New_York")
            soup = BeautifulSoup(html0, "html.parser")
            for it in soup.select("a.match-item"):
                # 開始時刻のない未確定の試合(TBD vs TBD など)で全体が失敗しないよう除く。終了試合には必ず時刻がある
                if len(it.select(".match-item-vs-team")) >= 2 and vb._start_time(it, tz) is None:
                    it.decompose()
            page = str(soup)
            ms = vb.parse_matches(page, None)
            hrefs = [it.get("href") for it in BeautifulSoup(page, "html.parser").select("a.match-item")
                     if len(it.select(".match-item-vs-team")) >= 2]
        except vb.NoMatches:
            notes.append(f"{ev['label']}: 試合なし")
            continue
        except Exception as e:  # 1イベントの解析失敗で全体を止めない
            notes.append(f"{ev['label']}: 取得失敗 ({type(e).__name__}: {str(e)[:80]})")
            print("WARN", ev["label"], e)
            continue
        n = 0
        if only_upcoming:
            print("  予定取得:", ev["label"], "試合数", len(ms), [(m.a, m.b, m.start and m.start.isoformat(), m.done, m.live) for m in ms[:4]])
        sf = re.compile(ev["stage"], re.I) if ev.get("stage") else None
        for idx, m in enumerate(ms):
            if ev.get("offseason") and not m.done and not m.live and m.start and (vb.is_tbd(m.a) or vb.is_tbd(m.b)) \
                    and all(vb.is_tbd(x) or on_board(x) for x in (m.a, m.b)):
                SCHED_TBD.append(dict(ev=ev["label"], start=m.start, a=m.a, b=m.b, stage=m.stage or "", href=hrefs[idx] if idx < len(hrefs) else None))  # オフシーズン大会の未定の試合(準決勝・決勝など)も日程に出す
            if ev.get("offseason") and not (on_board(m.a) and on_board(m.b)):
                continue  # オフシーズン大会は、ロゴボードのチーム同士の試合だけ反映する
            if sf and not sf.search(m.stage or ""):
                continue  # 例: オープン予選のステージを除外し、Closed Qualifier 相当だけ数える
            href_ = hrefs[idx] if idx < len(hrefs) else None
            ALLM.append(dict(ev=ev["label"], stage=m.stage or "", a=m.a, b=m.b, start=m.start, done=bool(m.done), live=bool(m.live), sa=m.sa, sb=m.sb, href=href_))
            if not m.done and not m.live and not vb.is_tbd(m.a) and not vb.is_tbd(m.b):  # これからの試合(勝率予想用)
                UPCOMING.append(dict(ev=ev["label"], start=m.start, a=m.a, b=m.b, stage=m.stage or "", href=href_))
            if only_upcoming and m.done and m.start and not vb.is_tbd(m.a) and not vb.is_tbd(m.b) and m.sa is not None and m.sb is not None and m.sa != m.sb:
                PRED_DONE.append(dict(ev=ev["label"], start=m.start, a=m.a, b=m.b, sa=m.sa, sb=m.sb, stage=m.stage or "", href=href_))
            if (only_upcoming or ev.get("sched_tbd")) and not m.done and not m.live and m.start and (vb.is_tbd(m.a) or vb.is_tbd(m.b)):
                SCHED_TBD.append(dict(ev=ev["label"], start=m.start, a=m.a, b=m.b, stage=m.stage or "", href=href_))
            if only_upcoming:
                continue
            if m.done and not vb.is_tbd(m.a) and not vb.is_tbd(m.b):
                href = hrefs[idx] if idx < len(hrefs) else None
                rd = fetch_rounds(href, ROUNDS) if href else None
                if rd and (sum(x[0] > x[1] for x in rd), sum(x[1] > x[0] for x in rd)) != (m.sa, m.sb):
                    rd = None  # map count disagrees with the series score: do not trust the rounds
                sa, sb = m.sa, m.sb
                if max(sa, sb) >= 10 and sa != sb:  # スコアがマップ数でなくラウンド数(1マップだけの試合、例: Radiant Invitational)。1-0 のシリーズ+そのラウンドとして扱う
                    rd = [[sa, sb]]
                    sa, sb = (1, 0) if sa > sb else (0, 1)
                out.append(dict(ev=ev["label"], start=m.start, a=m.a, b=m.b, sa=sa, sb=sb, rounds=rd, wt=tier_weight(ev), tier=ev.get("tier", ""), elim=is_elim(m.stage, ev)))
                n += 1
        notes.append(f"{ev['label']}: 終了 {n} 試合")
    if cfg is CFG and not only_upcoming:
        # VLRに載らない大会(設定 manual_events)。日程は手入力、結果(sa/sb)を足せばレートにも反映(オフシーズン扱い=0.5倍、ボードのチーム同士のみ)
        for me in cfg.get("manual_events", []):
            n = 0
            evx = dict(me, offseason=True)
            for m in me.get("matches", []):
                st = dt.datetime.fromisoformat(m["start"].replace("Z", "+00:00"))
                if "sa" in m and "sb" in m:
                    if on_board(m["a"]) and on_board(m["b"]):
                        out.append(dict(ev=me["label"], start=st, a=m["a"], b=m["b"], sa=m["sa"], sb=m["sb"], rounds=m.get("rounds"), wt=tier_weight(evx), tier="", elim=False))
                        n += 1
                    ALLM.append(dict(ev=me["label"], stage=m.get("stage", ""), a=m["a"], b=m["b"], start=st, done=True, live=False, sa=m["sa"], sb=m["sb"], href=None))
                else:
                    UPCOMING.append(dict(ev=me["label"], start=st, a=m["a"], b=m["b"], stage=m.get("stage", ""), href=None, bo=m.get("bo")))
                    ALLM.append(dict(ev=me["label"], stage=m.get("stage", ""), a=m["a"], b=m["b"], start=st, done=False, live=False, sa=None, sb=None, href=None))
            notes.append(f"{me['label']}(手入力): 終了 {n} 試合")
    return out, notes


def sample_matches() -> list:
    order = {"Swiss R1": 1, "Swiss R2": 2, "Swiss R3": 3}
    out = []
    for r in csv.DictReader(open(P("tests", "rating_sample_matches.csv"), encoding="utf8")):
        d = dt.datetime.fromisoformat(r["date"]).replace(tzinfo=dt.timezone.utc) + dt.timedelta(hours=order[r["round"]])
        out.append(dict(ev=r["event"], start=d, a=r["team_a"], b=r["team_b"], sa=int(r["score_a"]), sb=int(r["score_b"])))
    return out


# --------------------------------------------------------------------------- output
_LOGO_CACHE: dict = {}


def auto_name(team: str) -> str:
    return re.sub(r"[^0-9A-Za-z_-]+", "_", team).strip("_") or "team"


def has_board_logo(team: str) -> bool:
    vr._find_by_filename("")
    return bool(vr._INDEX.get(vr._key(team)) or vr._INDEX.get(vr._key(CFG.get("logo_alias", {}).get(team, ""))))


def fetch_auto_logos(team_names: list) -> list:
    """ロゴボードに無いチームのロゴを VLR のチームページから取得して logos_auto/ に保存する(毎日の更新で自動)。"""
    import io

    import requests
    from bs4 import BeautifulSoup
    from PIL import Image

    notes, todo = [], [t for t in team_names if not has_board_logo(t) and not os.path.exists(P("logos_auto", auto_name(t) + ".png"))]
    if not todo:
        return notes
    links = {}
    srcs = [vb.event_url(ev["id"]).replace("/matches", "") for ev in CFG["events"]]
    srcs += [vb.event_url(e).replace("/matches", "") for e in CFG.get("kickoff", {}).get("events", [])]
    for u in srcs:
        try:
            for a in BeautifulSoup(vb.fetch_html(u), "html.parser").select("a.event-team-name"):
                if a.get("href", "").startswith("/team/"):
                    links.setdefault(nkey(" ".join(a.get_text().split())), a["href"])
        except Exception:  # noqa: BLE001
            continue
    os.makedirs(P("logos_auto"), exist_ok=True)
    for t in todo:
        href = links.get(nkey(t))
        if not href:
            notes.append(f"自動ロゴ: {t} のチームページが見つからない")
            continue
        try:
            sp = BeautifulSoup(vb.fetch_html("https://www.vlr.gg" + href), "html.parser")
            img = sp.select_one(".team-header img") or sp.select_one("div.wf-avatar img")
            src = (img or {}).get("src", "") if img else ""
            if not src or "tmp/vlr" in src:  # VLR の既定(ロゴ無し)画像は使わない
                notes.append(f"自動ロゴ: {t} はVLRにもロゴ無し")
                continue
            if src.startswith("//"):
                src = "https:" + src
            im = Image.open(io.BytesIO(requests.get(src, timeout=30).content)).convert("RGBA")
            im.thumbnail((256, 256))
            im.save(P("logos_auto", auto_name(t) + ".png"), "PNG", optimize=True)
            notes.append(f"自動ロゴ: {t} を VLR から取得")
        except Exception as e:  # noqa: BLE001
            notes.append(f"自動ロゴ: {t} 取得失敗 ({type(e).__name__})")
    return notes


def parse_placements(html: str) -> list:
    """VLR チームページの Event Placements を [(年, 大会名, [(ステージ, 順位文字列)])] にする。"""
    from bs4 import BeautifulSoup

    out = []
    for a in BeautifulSoup(html, "html.parser").select("a.team-event-item"):
        divs = [" ".join(d.get_text(" ").split()) for d in a.find_all("div", recursive=False)]
        yr = divs[-1] if divs else ""
        top = a.find("div")
        nd = top.find("div") if top else None
        name = " ".join(nd.get_text(" ").split()) if nd else (divs[0] if divs else "")
        name = re.sub(r"\s*(Main Event|Playoffs?|Group Stage|Play-Ins?)\s*[–-].*$", "", name).strip()
        ser = []
        for sp in a.select("span.team-event-item-series"):
            tx = re.sub(r"\$[\d,]+", "", " ".join(sp.get_text(" ").split())).strip()
            m = re.match(r"(.*?)\s*[–-]\s*(\d+(?:st|nd|rd|th)(?:\s*[–-]\s*\d+(?:st|nd|rd|th))?)\s*$", tx)
            if m:
                ser.append((m.group(1).strip(), m.group(2).replace(" ", "")))
        out.append((yr, name, ser))
    return out


def _place_no(p: str) -> int:
    m = re.match(r"(\d+)", p)
    return int(m.group(1)) if m else 99


def best_result(items: list, year: str = "2026"):
    """その年の最高結果(Champions > Masters > Kickoff > Stage > その他、同格は順位)。"""
    best = None
    for yr, name, ser in items:
        if yr != year or not ser:
            continue
        n = name.lower()
        imp = 100 if "champions" in n else 80 if "masters" in n else 55 if ("kickoff" in n or "stage" in n) else 30 if ("challengers" in n or "ascension" in n or "game changers" not in n and "vct" in n) else 10
        main = [x for x in ser if re.search(r"main|playoff|final|bracket", x[0], re.I)] or ser
        st, pl = min(main, key=lambda x: _place_no(x[1]))
        sc = imp * 100 - _place_no(pl)
        if best is None or sc > best[0]:
            best = (sc, name, pl)
    return None if best is None else f"{best[1]} {best[2]}"


def kickoff_result(items: list):
    for yr, name, ser in items:
        if yr == "2027" and "kickoff" in name.lower():
            if not ser:
                return "出場"
            st, pl = min(ser, key=lambda x: _place_no(x[1]))
            return pl
    return None


_ABR = [("LATAM North (LAN)", "LAN"), ("LATAM South (LAS)", "LAS"), ("North America", "NA"), ("South Asia", "SA"), ("Rest of SEA", "RoSEA"),
        ("NORTH//EAST", "N//E"), ("Americas", "AMER"), ("Pacific", "PAC"), ("China", "CN"), ("Brazil", "BR"), ("Japan", "JP"), ("Korea", "KR"),
        ("Türkiye", "TR"), ("Indonesia", "ID"), ("Philippines", "PH"), ("Vietnam", "VN"), ("Thailand", "TH"), ("Oceania", "OCE"), ("Europe", "EU"),
        ("France", "FR"), ("Spain", "ES"), ("Qualifier Playoffs", "QP"), ("Qualifier", "Q")]


def _bs():
    return load("board_status.json", {})


def _badge(tier: str, text: str, title: str = "", force: str = "") -> str:
    cls = force or {"S+": "bc", "S": "bv", "A+": "bp", "A": "ba", "B+": "bb", "B": "bt", "A/B": "bab"}.get(tier, "bn")
    return f'<span class="bd {cls}" title="{H.escape(title)}">{H.escape((tier + " " if tier else "") + text)}</span>'


def board_2026(team: str, fallback: str) -> str:
    """ロゴボードの2026最高結果バッジ(ティア+地域略称+結果)。ボードに無ければVLRの結果を中立の色で出す。"""
    ks = {nkey(team), nkey((CFG.get("logo_alias") or {}).get(team, team)), nkey((CFG.get("board_alias") or {}).get(team, team))}
    for key, (cl, tx) in _bs().get("res", {}).items():
        if nkey(key) in ks:
            tier = "A+" if ("LCQ" in tx and "Play-In" not in tx) else {"c": "S+", "m": "S+", "v": "S", "t1": "A", "lq": "A+", "t2": "B"}.get(cl, "")
            t = tx
            for f, to in _ABR:
                t = t.replace(f, to)
            t = t.replace("Challengers", "CL").replace("Pro Q ", "OQ ").replace("Regional Finals", "Finals")
            t = re.sub(r"(Stage|Split) (?=\d)", "S", t)
            return _badge(tier, t, "2026年の最高結果", "bm" if cl == "m" else "")
    return "–"


def board_region(team: str, region: str) -> tuple:
    """地域とサブリージョンはロゴボードの区分を使う(無ければ従来の区分)。"""
    ks = {nkey(team), nkey((CFG.get("logo_alias") or {}).get(team, team)), nkey((CFG.get("board_alias") or {}).get(team, team))}
    for key, v in _bs().get("sub", {}).items():
        if nkey(key) in ks:
            return v[0], {"TH": "SEA", "VN": "SEA", "ID": "SEA"}.get(v[1], v[1])
    sub = (region or "").replace(" QP", "")
    return LEAGUE_OF_GROUP.get(region, region), {"China": "CN"}.get(sub, sub)


def on_board(team: str) -> bool:
    """ロゴボードにいるチーム(board_status.json の区分にある、または設定 board_extra に名前がある)。"""
    ks = {nkey(team), nkey((CFG.get("logo_alias") or {}).get(team, team)), nkey((CFG.get("board_alias") or {}).get(team, team))}
    return any(nkey(k) in ks for k in _bs().get("sub", {})) or any(nkey(x) in ks for x in CFG.get("board_extra", []))


def board_kickoff(team: str) -> str:
    """ロゴボードの2027年の現状バッジ(ティア+段階)。"""
    bs = _bs()
    ks = {nkey(team), nkey((CFG.get("logo_alias") or {}).get(team, team)), nkey((CFG.get("board_alias") or {}).get(team, team))}
    note = next((v for key, v in bs.get("notes", {}).items() if nkey(key) in ks), "")
    parts = [p for p in note.split(" / ") if p]
    stage, cl = None, ""
    for p in parts:
        c = "lcq" if re.search(r"LCQ (進出|\d+位)|LATAM Final", p) else "qp" if re.match(r"QP", p) else "oq" if re.match(r"OQ", p) else "cq" if re.match(r"CQ", p) else "ko" if re.search(r"Kickoff|Cups", p) else ""
        PRI = {"": 0, "oq": 1, "cq": 2, "qp": 3, "lcq": 4, "ko": 5}  # 複数あれば一番上の段階(Kickoff進出 > LCQ進出 > QP > CQ > OQ)を使う
        if c and (not stage or PRI[c] > PRI[cl]):
            stage, cl = p, c
    if not stage and any(nkey(x) in ks for x in bs.get("P", [])):
        stage, cl = "Kickoff 参加", "ko"
    if stage:
        return _badge({"ko": "S", "lcq": "A+", "qp": "A/B" if board_region(team, "")[1] == "CN" else "A", "oq": "A/B", "cq": "B+"}[cl], stage, "2027年")
    if any(nkey(x) in ks for x in bs.get("W", [])):
        return _badge("", "Kickoff 不参加", "2027年")
    if any(nkey(x) in ks for x in bs.get("N", [])):
        return _badge("", "2027選外", "2027年")
    return ""


def fetch_placements(team_names: list) -> dict:
    """各チームの2026最高結果と2027 Kickoff結果を VLR チームページから取得(3日キャッシュ、1回60チームまで)。"""
    from bs4 import BeautifulSoup

    cache = load("rating_team_results.json", {})
    now = dt.datetime.now(dt.timezone.utc)
    stale = []
    for t in team_names:
        c = cache.get(nkey(t))
        if not c or (now - dt.datetime.fromisoformat(c["ts"])).days >= 3:
            stale.append(t)
    if stale:
        links = {}
        srcs = [vb.event_url(ev["id"]).replace("/matches", "") for ev in CFG["events"]]
        srcs += [vb.event_url(e).replace("/matches", "") for e in list(CFG.get("kickoff", {}).get("events", [])) + list(CFG.get("kickoff", {}).get("link_events", []))]
        for u in srcs:
            try:
                for a in BeautifulSoup(vb.fetch_html(u), "html.parser").select("a.event-team-name"):
                    if a.get("href", "").startswith("/team/"):
                        links.setdefault(nkey(" ".join(a.get_text().split())), a["href"])
            except Exception:  # noqa: BLE001
                continue
        for t in stale[:60]:
            href = links.get(nkey(t))
            if not href:
                continue
            try:
                items = parse_placements(vb.fetch_html("https://www.vlr.gg" + href))
                cache[nkey(t)] = dict(ts=now.isoformat(), best26=best_result(items) or "", k27=kickoff_result(items) or "")
            except Exception:  # noqa: BLE001
                continue
        json.dump(cache, open(P("rating_team_results.json"), "w", encoding="utf8"), ensure_ascii=False, indent=1)
    return cache


def _lighten(im):
    """真っ黒に近い色(黒〜濃いグレー)が大半のロゴだけ、その部分を明るい色にして暗い背景で見えるようにする。"""
    def blk(p):
        return p[3] > 0 and max(p[:3]) < 70 and max(p[:3]) - min(p[:3]) < 30

    px = list(im.getdata())
    op = [p for p in px if p[3] > 40]
    if not op or sum(1 for p in op if blk(p)) / len(op) < 0.7:
        return im
    n = im.copy()
    n.putdata([((236, 239, 243, p[3]) if blk(p) else p) for p in px])
    return n


def logo_html(team: str) -> str:
    """Small inline logo (max 88px, so the page stays light). Falls back to the bot's initials circle."""
    if team in _LOGO_CACHE:
        return _LOGO_CACHE[team]
    out = None
    try:
        import base64
        import io

        from PIL import Image

        vr._find_by_filename("")  # 索引を作る
        # 前方一致の曖昧マッチは別チームのロゴを拾う(Bonkers→BONK)ため使わず、完全一致+別名だけにする
        e = vr._INDEX.get(vr._key(team)) or vr._INDEX.get(vr._key(CFG.get("logo_alias", {}).get(team, "")))
        if e:
            im = Image.open(os.path.join(vr.LOGO_DIR, e["file"])).convert("RGBA")
            im.thumbnail((88, 88))
            if not e.get("glow") and not any(k in e["file"] for k in ("Fluxo", "Mafiosos", "BAAM", "BOOM Esports")):
                im = _lighten(im)
            buf = io.BytesIO()
            im.save(buf, "PNG", optimize=True)
            glow = "filter:drop-shadow(0 0 1px #f2f4f7) drop-shadow(0 0 1px #f2f4f7);" if e.get("glow") else ""
            out = f'<div class="lg"><img alt="" src="data:image/png;base64,{base64.b64encode(buf.getvalue()).decode()}" style="{glow}"></div>'
    except Exception:
        out = None
    if out is None:  # ロゴボードに無いチームは、VLR から自動取得したロゴ(logos_auto/)を使う
        try:
            import base64
            import io

            from PIL import Image

            fp = P("logos_auto", auto_name(team) + ".png")
            if os.path.exists(fp):
                im = Image.open(fp).convert("RGBA")
                im.thumbnail((88, 88))
                im = _lighten(im)
                buf = io.BytesIO()
                im.save(buf, "PNG", optimize=True)
                out = f'<div class="lg"><img alt="" src="data:image/png;base64,{base64.b64encode(buf.getvalue()).decode()}"></div>'
        except Exception:
            out = None
    if out is None:
        out = vr._logo_html(team, {})
    _LOGO_CACHE[team] = out
    return out

CSS = """.ce.sh{display:flex;align-items:center;gap:4px;padding:1px 4px}.ce.sh b{display:inline;margin:0}.ce.sh .cl{margin:0}.ce.sh .lg,.ce.sh .ph{width:22px;height:22px}.ce.sh .lg img{max-width:18px;max-height:18px}
.cl{display:flex;align-items:center;justify-content:center;gap:3px;flex-wrap:nowrap;margin-top:2px}.cl i,.cl em{font-style:normal;font-size:9px;color:#c9d1da;font-weight:700}.cl em{color:#fff;font-size:10px}.ce .lg,.ai .lg{width:30px;height:30px;border-radius:7px}.ce .lg img,.ai .lg img{max-width:25px;max-height:25px}.ce .ph,.ai .ph{width:30px;height:30px;border-radius:7px}.ce .ph span,.ai .ph span{font-size:9px!important}.lgx{font-size:9px;font-weight:700;max-width:30px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.ai .cl{margin:0 8px 0 0}.ai{align-items:center}

.calbar{display:flex;gap:8px;align-items:center;margin:12px 0;flex-wrap:wrap}.calbar button{padding:6px 14px;border:0;border-radius:999px;background:#1a222c;color:#e8edf2;font:inherit;font-weight:700;cursor:pointer}.calbar b{font-size:15px;margin-left:6px}.cleg{margin-left:auto;font-size:11px;color:#a3adb8}.cleg i{display:inline-block;width:10px;height:10px;border-radius:3px;margin:0 3px 0 8px;vertical-align:-1px}.cleg i.zA{background:#3ecf8e}.cleg i.zE{background:#4c8dff}.cleg i.zP{background:#ff9f43}.cleg i.zC{background:#ff5c8a}.cleg i.zO{background:#2dd4d4}.cleg i.zM{background:#a78bfa}.cleg i.zG{background:#ffd700}.cleg i.zX{background:#8a94a0}.cleg i.l{background:#ff4655}
.cs{max-height:72vh;overflow:auto;border:1px solid #26303b;border-radius:12px;background:#141a21}.ch{display:grid;grid-template-columns:44px repeat(7,minmax(0,1fr));position:sticky;top:0;z-index:3;background:#1a222c;border-bottom:1px solid #26303b}.ch div{text-align:center;padding:7px 0;font-size:12px;color:#a3adb8}.ch .tdy{color:#fff;font-weight:800}.ch .tdy span{background:#ff4655;border-radius:999px;padding:1px 7px}
.cb{display:grid;grid-template-columns:44px repeat(7,minmax(0,1fr));position:relative}.ct div{height:44px;box-sizing:border-box;font-size:10px;color:#7d8794;text-align:right;padding-right:6px}.cc{position:relative;border-left:1px solid #26303b;background-image:linear-gradient(#26303b 1px,transparent 1px);background-size:100% 44px}
.ce{position:absolute;box-sizing:border-box;border-radius:6px;padding:2px 4px;font-size:11px;line-height:1.25;overflow:hidden;cursor:pointer;border-left:3px solid}.ce b{display:block;font-size:10px;opacity:.85}.zA{--zc:#3ecf8e}.zE{--zc:#4c8dff}.zP{--zc:#ff9f43}.zC{--zc:#ff5c8a}.zO{--zc:#2dd4d4}.zM{--zc:#a78bfa}.zG{--zc:#ffd700}.zX{--zc:#8a94a0}.ce,.ai{background:color-mix(in srgb,var(--zc) 26%,#141a21);border-color:var(--zc);color:#eef2f6}.ce.p,.ai.p{opacity:.5}.ce.l,.ai.l{box-shadow:0 0 0 1px #ff4655,0 0 8px #ff465566}.nowl{position:absolute;left:0;right:0;height:2px;background:#ff4655;z-index:2;pointer-events:none}
.ca{display:none}.ca h3{margin:14px 0 6px;font-size:14px;color:#a3adb8}.ca h3.tdy{color:#fff}.ai{display:flex;gap:10px;padding:8px 10px;margin:4px 0;border-radius:8px;border-left:3px solid;cursor:pointer;font-size:13px}.ai time{flex:0 0 92px;font-weight:700}.cm{padding:8px 0;border-top:1px solid #26303b}.cm small{display:block;color:#a3adb8;margin-top:2px}
.ce.n2 .lg,.ce.n2 .ph{width:22px;height:22px}.ce.n2 .lg img{max-width:18px;max-height:18px}.ce.n2 .cl{gap:2px}.ce.n2 .cl i{display:none}.ce.n2,.ce.n3,.ce.n4{padding-left:2px;padding-right:1px}
.ce.n3 .lg,.ce.n3 .ph{width:17px;height:17px;border-radius:4px}.ce.n3 .lg img{max-width:14px;max-height:14px}.ce.n3 .cl{gap:1px}.ce.n3 .cl i,.ce.n3 .cl em{display:none}.ce.n3 b{font-size:9px}
.ce.n4 .lg,.ce.n4 .ph{width:14px;height:14px;border-radius:3px}.ce.n4 .lg img{max-width:11px;max-height:11px}.ce.n4 .cl{gap:1px;flex-direction:column;margin-top:0}.ce.sh.n3 b,.ce.sh.n4 b,.ce.n4 b{display:none}.ce.sh.n4{display:block;padding-top:1px}.ce.n4 .cl i,.ce.n4 .cl em{display:none}.ce.n4 b{font-size:8px}
.ce{display:flex;align-items:center;justify-content:center}.ce b{display:none!important}.ce .cl{margin:0}
.ce .lg,.ce .ph{width:34px;height:34px}.ce .lg img{max-width:28px;max-height:28px}
.ce.sh .lg,.ce.sh .ph{width:26px;height:26px}.ce.sh .lg img{max-width:21px;max-height:21px}
.ce.n2 .lg,.ce.n2 .ph{width:26px;height:26px}.ce.n2 .lg img{max-width:21px;max-height:21px}
.ce.n3 .lg,.ce.n3 .ph{width:20px;height:20px}.ce.n3 .lg img{max-width:16px;max-height:16px}
.ce.n4 .lg,.ce.n4 .ph{width:16px;height:16px}.ce.n4 .lg img{max-width:13px;max-height:13px}.ce.sh.n4{display:flex;padding-top:1px}
.cmode{display:inline-flex;gap:0;margin-left:4px}.calbar .cmode button{border-radius:0;padding:6px 12px}.calbar .cmode button:first-child{border-radius:999px 0 0 999px}.calbar .cmode button:last-child{border-radius:0 999px 999px 0}.calbar .cmode button.on{background:#4c8dff;color:#fff}
.dv .ce{justify-content:flex-start;gap:8px}.dv .ce b{display:inline!important;font-size:11px}.dv .cnm{font-size:12px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
.dv .ce.dvb{display:block;padding:3px 8px;overflow:hidden}.dvb .r1{display:flex;align-items:center;gap:8px;height:24px}.dvb .dt{display:flex;align-items:center;gap:6px;flex:1;min-width:0}.dvb .dt.rt{justify-content:flex-end}.dvb .nm{font-size:13px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}.dvb .lg,.dvb .ph{width:22px!important;height:22px!important;flex-shrink:0;border-radius:5px}.dvb .lg img{max-width:18px!important;max-height:18px!important}.dvb em{font-style:normal;font-weight:800;font-size:13px;flex-shrink:0;min-width:34px;text-align:center}.dvb .lo{opacity:.55}.dvb .r2{font-size:11px;color:#b4bdc8;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:1px}
@media (max-width:640px){.cs{display:none}.ca{display:block}}

#dm{position:fixed;inset:0;background:rgba(0,0,0,.7);z-index:50;display:flex;align-items:center;justify-content:center;padding:12px}#dm[hidden]{display:none}
#dm .db{position:relative;background:#101722;border:1px solid #2a3547;border-radius:14px;max-width:560px;width:100%;max-height:88vh;overflow:auto;padding:18px}
#dm .dx0{position:absolute;top:8px;right:10px;background:none;border:0;color:#9aa;font-size:26px;cursor:pointer}
.dh{display:flex;gap:12px;align-items:center;margin-bottom:12px}.dh h3{margin:0;font-size:20px}.dh small{color:#8a97a8}.dh .lg,.dh img{width:52px;height:52px;object-fit:contain}
.dk{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-bottom:10px}.dk div{background:#171f2d;border-radius:8px;padding:8px;text-align:center}.dk small{display:block;color:#8a97a8;font-size:11px}.dk b{font-size:18px}
.dh2{margin:14px 0 6px;font-weight:700;color:#cfd8e3;font-size:13px}.spk{width:100%;height:auto;background:#171f2d;border-radius:8px}.spl{display:flex;justify-content:space-between;color:#8a97a8;font-size:11px;margin-top:4px}
.dm{display:flex;gap:8px;align-items:center;background:#171f2d;border-radius:8px;padding:7px 9px;margin-bottom:5px;border-left:3px solid #3a4a63}.dm.dw{border-left-color:#3ddc97}.dm.dl{border-left-color:#ff4655}
.dm .dr{font-weight:800;width:22px;text-align:center}.dm .dx{flex:1;min-width:0}.dm .dx b{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.dm .dx small{color:#8a97a8;font-size:11px}.dm .ds2{font-size:12px;color:#cfd8e3}.dm .dd{font-weight:700;min-width:44px;text-align:right}

:root{color-scheme:dark}*{box-sizing:border-box}
body{margin:0;background:#0f1419;color:#f2f4f7;font:15px/1.45 'Noto Sans JP','Noto Sans CJK JP',system-ui,sans-serif;padding:24px max(16px,env(safe-area-inset-left))}
.wrap{max-width:980px;margin:0 auto}
.kicker{font-size:13px;font-weight:700;letter-spacing:.12em;color:#ff6b78}
h1{margin:4px 0 6px;font-size:30px;font-weight:900}
.sub{color:#a3adb8;font-size:13px;margin:0 0 16px}
.bar{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 14px}
.bar input,.bar button{font:inherit;color:#f2f4f7;background:#171d24;border:1px solid #2a3440;border-radius:999px;padding:7px 14px}
.bar button{cursor:pointer}.bar button.on{background:#ff4655;border-color:#ff4655;color:#0f1419;font-weight:700}
.bar input{flex:1 1 180px;min-width:0}
#subs:empty{display:none}
table{width:100%;border-collapse:separate;border-spacing:0 6px}
#t{table-layout:fixed;min-width:560px}#t th:nth-child(1){width:50px}#t th:nth-child(2){width:70px}#t th:nth-child(4){width:190px}#t th:nth-child(5){width:128px}#t th:nth-child(6){width:86px}#t th:nth-child(7){width:76px}#t th:nth-child(8){width:60px}#t th:nth-child(9){width:60px}
th{font-size:12px;color:#a3adb8;font-weight:600;text-align:right;padding:0 10px}th.l{text-align:left}
td{background:#171d24;padding:8px 10px;text-align:right;white-space:nowrap}
td:first-child{border-radius:12px 0 0 12px}td:last-child{border-radius:0 12px 12px 0}
td.l{text-align:left}td.rk{width:44px;font-weight:900;color:#a3adb8;text-align:center}
.tm{display:flex;align-items:center;gap:12px;font-weight:700;white-space:nowrap}.tm .tn{min-width:0;flex:1;overflow:hidden;text-overflow:ellipsis}.tm .lg,.tm .ph{flex-shrink:0}
.tm small{display:block;color:#a3adb8;font-weight:500;font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.lg,.ph{width:44px;height:44px;border-radius:10px;background:#26303b;display:flex;align-items:center;justify-content:center;flex-shrink:0;overflow:hidden}
.lg img{max-width:36px;max-height:36px;object-fit:contain}
.ph{font-weight:900;color:#7c8696}.ph span{font-size:14px!important}
.rt{font-size:20px;font-weight:900}.mv{font-weight:800;font-size:13px}.up{color:#4cc98a}.dn{color:#ff6b78}.fl{color:#a3adb8}
.res{font-size:12px;white-space:nowrap}
.bd{display:inline-block;border-radius:4px 10px 4px 10px;padding:3px 8px;font:700 12px/1.3 sans-serif;color:#fff;border:2px solid transparent}
.bc{color:#2a1a00;background:linear-gradient(135deg,#ffe27a,#f0a500);border-color:#b07800}.bm{background:#7a35b8;border-color:#7a35b8}.bv{background:#c8243a;border-color:#8f1627}.bp{background:#e07b00;border-color:#a65a00}.ba{color:#2a2200;background:#f2c200;border-color:#a88900}.bb{background:#3f8f2a;border-color:#2c6a1c}.bt{background:#2563c9;border-color:#1a4a9c}.bab{color:#fff;background:linear-gradient(90deg,#c9a000,#2563c9);border-color:#8a8a8a}.bn{color:#ddd;background:transparent;border-color:#667}
.prov{font-size:11px;color:#ffb347;border:1px solid #ffb347;border-radius:999px;padding:1px 6px;margin-left:6px}
.clk{margin:2px 0 0;font-size:22px;font-weight:800;font-variant-numeric:tabular-nums;color:#fff;letter-spacing:.02em}.clk span{color:#ff4655}.mc.lv{box-shadow:0 0 0 1px #ff4655aa,0 0 14px #ff465540}.lvb{margin-left:auto;color:#ff4655;font-weight:900;font-size:11px;white-space:nowrap;animation:lvp 1.4s ease-in-out infinite}@keyframes lvp{50%{opacity:.4}}.note{color:#a3adb8;font-size:12.5px;margin:18px 0 0}.note li{margin:3px 0}
h2{font-size:17px;margin:28px 0 8px}
tr.hid{display:none}
h3{font-size:14px;color:#c9d1d9;margin:14px 0 2px;padding-left:8px;border-left:3px solid #ff4655}
.rgh{display:inline-block;padding:4px 16px;border-radius:999px;background:linear-gradient(90deg,#ff4655,#c8243a);color:#fff;font-weight:900;letter-spacing:.06em;margin-top:22px}
.rg-EMEA{background:linear-gradient(90deg,#2563c9,#1a4a9c)}.rg-Pacific{background:linear-gradient(90deg,#3f8f2a,#2c6a1c)}.rg-China{background:linear-gradient(90deg,#e07b00,#a65a00)}.rg-その他{background:#3a4552}
.mg{display:grid;gap:6px}
.mc{background:#171d24;border-radius:10px;padding:6px 12px}
.mh{display:flex;gap:8px;align-items:baseline;color:#a3adb8;font-size:11px;margin-bottom:4px}.mh b{color:#f2f4f7;font-size:12px}
.mb{display:grid;grid-template-columns:minmax(0,1fr) minmax(120px,max-content) minmax(0,1fr);gap:10px;align-items:center}
.sd{display:flex;align-items:center;gap:10px;min-width:0;font-weight:600;color:#c9d1d9}.sd.fv{font-weight:900;color:#fff}
.sd.rt2{flex-direction:row-reverse;text-align:right}.cn{min-width:0;overflow-wrap:anywhere}.cn small{display:block;color:#a3adb8;font-weight:500;font-size:11px;line-height:1.3}
.sc2 .pw{font-style:normal;color:#a3adb8;font-size:11px;font-weight:600;margin-left:6px;white-space:nowrap}.mc .pbar{height:15px;font-size:11px;line-height:15px}.mc .pbar span{padding:0 8px;min-width:30px}.sc2{text-align:center;width:240px;max-width:100%;justify-self:center}.sc2 .pbar{width:100%}.mb>.pbar{width:240px;max-width:100%;justify-self:center}.sc2 b{font-size:15px;white-space:nowrap}.sc2 b small{display:inline;color:#a3adb8;font-size:11px;font-weight:500;margin:0 0 0 4px}.sc2 small{display:block;color:#a3adb8;font-size:10px;margin-top:2px}.sc2 .pbar{margin-top:3px}.dl-up,.dl-dn{font-weight:800;font-size:12px;white-space:nowrap}.dl-up{color:#4cc98a}.dl-dn{color:#ff6b78}.mc .lg,.mc .ph{width:30px;height:30px;border-radius:8px}.mc .lg img{max-width:24px;max-height:24px}.mc .sd{font-size:13px;gap:8px}.mc .cn small{font-size:10px}
@media (min-width:641px){.mc{display:flex;align-items:center;gap:14px;padding:5px 12px}.mc .mh{flex:0 0 138px;flex-direction:column;gap:0;margin:0;line-height:1.35}.mc .mh span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:138px}.mc .gkb,.mc .lvb{margin:1px 0 0}.mc .mb{flex:1;min-width:0}}
@media (max-width:640px){.mb{grid-template-columns:1fr 1fr;gap:8px}.mb .pbar,.mb>.sc2{grid-column:1/-1;grid-row:2}.mc{padding:10px}}
.tabs{display:flex;gap:6px;margin:14px 0 6px;position:sticky;top:0;z-index:5;background:#0f1419;padding:8px 0;border-bottom:1px solid #26303b}.tabs button{flex:1;padding:10px 6px;border:0;border-radius:999px;background:#1a222c;color:#a3adb8;font:inherit;font-weight:800;cursor:pointer;white-space:nowrap}.tabs button.on{background:linear-gradient(90deg,#ff4655,#c8243a);color:#fff}.tp[hidden]{display:none}
.mc.gk{background:linear-gradient(90deg,#3a2f0c,#171d24 55%);box-shadow:0 0 0 1px #ffd70099,0 0 18px #ffd70040;animation:gkp 2.4s ease-in-out infinite}@keyframes gkp{50%{box-shadow:0 0 0 1px #ffd700,0 0 26px #ffd70070}}.gkb{margin-left:auto;color:#ffd700;font-weight:900;font-size:11px;white-space:nowrap;text-shadow:0 0 8px #ffd70088}
.pt td{font-size:14px}.pb{width:220px;min-width:160px}.pbar{display:flex;height:26px;border-radius:999px;overflow:hidden;background:#26303b;font-weight:800;font-size:12px}.pbar span{display:flex;align-items:center;min-width:34px;padding:0 10px;color:#0f1419}.pa{background:linear-gradient(90deg,#ff4655,#ff8a94);justify-content:flex-start}.pz{background:linear-gradient(90deg,#6aa8ff,#2563c9);justify-content:flex-end;color:#fff!important}
#t tbody tr td{transition:background .15s}#t tbody tr:hover td{background:#1f2831}
#t tbody tr:nth-child(n+4):nth-child(-n+10) td{background:#1a222c}
#t tbody tr:nth-child(n+4):nth-child(-n+10) td.rk{color:#ff6b78}
#t tbody tr:nth-child(n+4):nth-child(-n+10) td:first-child{box-shadow:inset 4px 0 #ff4655}
#t tbody tr:nth-child(1) td{background:linear-gradient(90deg,#4a3a0a,#2a2410 60%,#1f1c10);border-top:1px solid #ffd700;border-bottom:1px solid #ffd700}
#t tbody tr:nth-child(2) td{background:linear-gradient(90deg,#3d4652,#252c35 60%,#1d242c);border-top:1px solid #c9d1d9;border-bottom:1px solid #c9d1d9}
#t tbody tr:nth-child(3) td{background:linear-gradient(90deg,#4a3018,#2a2018 60%,#1f1c18);border-top:1px solid #cd7f32;border-bottom:1px solid #cd7f32}
#t tbody tr:nth-child(-n+3) td:first-child{border-left:1px solid currentColor}
#t tbody tr:nth-child(1) td.rk{color:#ffd700;font-size:26px;text-shadow:0 0 12px #ffd700}#t tbody tr:nth-child(2) td.rk{color:#e3e8ee;font-size:24px;text-shadow:0 0 10px #c9d1d9}#t tbody tr:nth-child(3) td.rk{color:#e59a55;font-size:22px;text-shadow:0 0 10px #cd7f32}
#t tbody tr:nth-child(1) .rt{font-size:28px;color:#ffd700;text-shadow:0 0 14px #ffd70099}#t tbody tr:nth-child(2) .rt{font-size:25px;color:#e3e8ee}#t tbody tr:nth-child(3) .rt{font-size:23px;color:#e59a55}
#t tbody tr:nth-child(1) .lg,#t tbody tr:nth-child(1) .ph{box-shadow:0 0 0 2px #ffd700,0 0 16px #ffd70088}
#t tbody tr:nth-child(2) .lg,#t tbody tr:nth-child(2) .ph{box-shadow:0 0 0 2px #c9d1d9}#t tbody tr:nth-child(3) .lg,#t tbody tr:nth-child(3) .ph{box-shadow:0 0 0 2px #cd7f32}
#t tbody tr:nth-child(n+4):nth-child(-n+10) .rt{color:#fff}
.sc{overflow-x:auto;-webkit-overflow-scrolling:touch}
.tm>div{min-width:0;overflow-wrap:anywhere}
.bar button{white-space:nowrap}
@media (max-width:900px){.wrap{max-width:100%}td.opt,th.opt{display:none}}
@media (max-width:640px){
body{padding:14px 10px;font-size:14px}h1{font-size:23px}h2{font-size:15px}
td{padding:7px 6px}td.rk{width:30px}.rt{font-size:16px}.mv{font-size:12px}
.lg,.ph{width:34px;height:34px}.lg img{max-width:28px;max-height:28px}.tm{gap:8px}
#t tbody tr:nth-child(1) .rt{font-size:20px}#t tbody tr:nth-child(2) .rt{font-size:19px}#t tbody tr:nth-child(3) .rt{font-size:18px}

.bar input{flex-basis:100%}
.pt,.pt thead,.pt tbody,.pt tr,.pt td{display:block}.pt thead{display:none}
.pt tr{background:#171d24;border-radius:14px;padding:8px 10px;margin:0 0 8px}
.pt td{background:none;padding:2px 0;border-radius:0!important;white-space:normal;text-align:left}
.pt td.dt,.pt td.sg{display:inline-block;color:#a3adb8;font-size:12px;margin-right:8px}
.pt .pb{width:auto;min-width:0;padding:6px 0}
}
@media (max-width:380px){.rt{font-size:14px}td.rk{width:24px}.res,.bd{font-size:11px}}
"""
CAL_JS = """
(function(){var C=window.CAL||[],H=44,DN=['月','火','水','木','金','土','日'];
C.forEach(function(g,i){g.i=i});
function jd(ms){return new Date(ms+32400000)}function pad(n){return(n<10?'0':'')+n}
function fm(ms){var d=jd(ms);return pad(d.getUTCHours())+':'+pad(d.getUTCMinutes())}
function ds(ms){return Math.floor((ms+32400000)/86400000)*86400000-32400000}
function mon(ms){var d0=ds(ms);return d0-((jd(d0).getUTCDay()+6)%7)*86400000}
function md(ms){var d=jd(ms);return(d.getUTCMonth()+1)+'/'+d.getUTCDate()}
function esc(t){return String(t).replace(/&/g,'&amp;').replace(/</g,'&lt;')}
var LM={};document.querySelectorAll('#t tbody tr').forEach(function(r){var t=r.querySelector('.tm');if(t&&t.firstElementChild)LM[r.dataset.n]=t.firstElementChild.outerHTML});
function tl(n){return LM[String(n).toLowerCase()]||'<span class="lgx">'+esc(String(n).slice(0,10))+'</span>'}
function fit(){Array.prototype.forEach.call(document.querySelectorAll('#cs .ce'),function(e){var cl=e.querySelector('.cl');if(!cl)return;var W=e.clientWidth-8,Hh=e.clientHeight-4;if(e.parentNode.parentNode.parentNode.classList.contains('dv'))W=Math.min(W,150);var mid=cl.querySelector('em,i');if(W<8||Hh<8)return;var r1=Math.min(Hh,(W-24)/2),r2=Math.min(Hh,W/2),c=Math.min(W,(Hh-1)/2),sz,mode;if(r1>=r2*.85&&r1>=c*.85){sz=r1;mode=1}else if(r2>=c){sz=r2;mode=2}else{sz=c;mode=3}sz=Math.max(10,Math.floor(Math.min(sz,56)));cl.style.flexDirection=mode==3?'column':'row';cl.style.gap=mode==3?'1px':'3px';if(mid)mid.style.display=mode==1?'inline':'none';Array.prototype.forEach.call(cl.querySelectorAll('.lg,.ph'),function(x){x.style.width=x.style.height=sz+'px';var im=x.querySelector('img');if(im){im.style.maxWidth=im.style.maxHeight=Math.floor(sz*.84)+'px'}})})}
window.addEventListener('resize',function(){try{fit()}catch(x){}});
function lgs(g){if(g.m.length!=1)return esc(ttl(g));var m=g.m[0];return '<div class="cl">'+tl(m.a)+(m.r?'<em>'+esc(m.r.split(' ')[0])+'</em>':'<i>vs</i>')+tl(m.b)+'</div>'}
function dvb(g){var m=g.m[0],sc=m.r?m.r.split(' ')[0]:'',i0=m.r?m.r.indexOf('('):-1,mp=i0>0?m.r.slice(i0):'',inf=(m.live?'● LIVE ・ ':'')+fm(g.s)+'–'+fm(g.s+g.d*6e4)+' ・ Bo'+m.bo+(mp?' '+mp:'')+' ・ '+m.e+(m.g?' ・ '+m.g:'');
return '<div class="r1"><span class="dt'+(g.p&&sc?' w':'')+'">'+tl(m.a)+'<span class="nm">'+esc(m.a)+'</span></span><em>'+(sc?esc(sc):'vs')+'</em><span class="dt rt'+(g.p&&sc?' lo':'')+'"><span class="nm">'+esc(m.b)+'</span>'+tl(m.b)+'</span></div><div class="r2">'+esc(inf)+'</div>'}
function ttl(g){return g.m.length==1?g.m[0].a+' vs '+g.m[0].b:g.m[0].e+' '+g.m.length+'試合'}
function cls(g){return 'z'+g.z.charAt(0)+(g.m.some(function(m){return m.live})?' l':g.p?' p':'')}
var ws=mon(Date.now()),dd=ds(Date.now()),mode='w',el=document.getElementById('cal');
function lay(L){L.sort(function(x,y){return x.s-y.s});var cols=[],cl=[],end=0;function fl(){cl.forEach(function(g){g.n=cols.length});cols=[];cl=[];end=0}
L.forEach(function(g){var e=g.s+g.d*60000;if(cl.length&&g.s>=end)fl();var i=0;while(i<cols.length&&cols[i]>g.s)i++;cols[i]=e;g.c=i;cl.push(g);end=Math.max(end,e)});fl()}
function render(){var N=mode=='d'?1:7,S=mode=='d'?dd:ws,we=S+N*864e5,now=Date.now(),wk=C.filter(function(g){return g.s>=S&&g.s<we});H=mode=='d'?72:44;
document.getElementById('crange').textContent=mode=='d'?md(S)+'('+DN[(jd(S).getUTCDay()+6)%7]+')':md(S)+' – '+md(we-864e5);
var DL=[],i,d;
for(i=0;i<N;i++){d=S+i*864e5;var L0=wk.filter(function(g){return g.s>=d&&g.s<d+864e5});lay(L0);DL.push(L0)}
var mx=1;if(mode=='d')DL[0].forEach(function(g){if(g.n>mx)mx=g.n});var gt=mode=='d'?'grid-template-columns:44px minmax('+mx*300+'px,1fr);min-width:'+(44+mx*300)+'px':'';
var h='<div class="cs'+(mode=='d'?' dv':'')+'" id="cs"><div class="ch" style="'+gt+'"><div></div>';
for(i=0;i<N;i++){d=S+i*864e5;var t=ds(now)===d;h+='<div class="'+(t?'tdy':'')+'">'+DN[(jd(d).getUTCDay()+6)%7]+' '+(t?'<span>'+md(d)+'</span>':md(d))+'</div>'}
h+='</div><div class="cb" style="'+gt+'"><div class="ct">';for(i=0;i<24;i++)h+='<div style="height:'+H+'px">'+(i?i+':00':'')+'</div>';h+='</div>';
for(i=0;i<N;i++){d=S+i*864e5;var L=DL[i];
h+='<div class="cc" style="height:'+H*24+'px;background-size:100% '+H+'px">';
L.forEach(function(g){var top=(g.s-d)/6e4*H/60,ht=Math.max(g.d*H/60-2,g.n>=4?36:28),w=100/g.n;
h+='<div class="ce '+cls(g)+(mode=='d'&&g.m.length==1?' dvb':(ht<44?' sh':'')+(g.n>=4?' n4':g.n==3?' n3':g.n==2?' n2':''))+'" data-i="'+g.i+'" style="top:'+top+'px;height:'+ht+'px;left:'+g.c*w+'%;width:calc('+w+'% - 2px)" title="'+esc(ttl(g)).replace(/"/g,'&quot;')+'">'+(mode=='d'&&g.m.length==1?dvb(g):'<b>'+fm(g.s)+(g.m.some(function(m){return m.live})?' LIVE':'')+'</b>'+lgs(g))+'</div>'});
if(now>=d&&now<d+864e5)h+='<div class="nowl" style="top:'+(now-d)/6e4*H/60+'px"></div>';
h+='</div>'}
h+='</div></div><div class="ca">';
for(i=0;i<N;i++){d=S+i*864e5;var A=wk.filter(function(g){return g.s>=d&&g.s<d+864e5}).sort(function(x,y){return x.s-y.s});if(!A.length)continue;
h+='<h3 class="'+(ds(now)===d?'tdy':'')+'">'+md(d)+'('+DN[(jd(d).getUTCDay()+6)%7]+')</h3>';
A.forEach(function(g){h+='<div class="ai '+cls(g)+'" data-i="'+g.i+'"><time>'+fm(g.s)+'–'+fm(g.s+g.d*6e4)+'</time><span class="al">'+lgs(g)+'</span><span>'+esc(ttl(g))+'</span></div>'})}
if(!wk.length)h+='<p>この週の試合はありません</p>';
h+='</div>';el.innerHTML=h;
var cs=document.getElementById('cs');if(cs){var first=wk.length?Math.min.apply(null,wk.map(function(g){return(g.s-ds(g.s))/6e4})):480;if(S<=now&&now<we)first=Math.min(first,(now-ds(now))/6e4);cs.scrollTop=Math.max(0,first*H/60-H)}fit()}
window.calRender=render;
function stp(k){if(mode=='d')dd+=k*864e5;else ws+=k*7*864e5;render()}
document.getElementById('cprev').onclick=function(){stp(-1)};document.getElementById('cnext').onclick=function(){stp(1)};document.getElementById('ctoday').onclick=function(){ws=mon(Date.now());dd=ds(Date.now());render()};
function sm(m){if(m==mode)return;if(m=='d'){var t=ds(Date.now());dd=(t>=ws&&t<ws+7*864e5)?t:ws}else ws=mon(dd);mode=m;document.getElementById('cmw').classList.toggle('on',m=='w');document.getElementById('cmd').classList.toggle('on',m=='d');render()}
document.getElementById('cmw').onclick=function(){sm('w')};document.getElementById('cmd').onclick=function(){sm('d')};
el.addEventListener('click',function(e){var n=e.target.closest('[data-i]');if(!n)return;var g=C[+n.dataset.i],dm=document.getElementById('dm'),db=dm.querySelector('.db');
var h='<button class="dx0">×</button><h3 style="margin:0 0 4px">'+esc(ttl(g))+'</h3><p style="margin:0 0 8px;color:#a3adb8">'+md(g.s)+' '+fm(g.s)+(g.p?'':'–'+fm(g.s+g.d*6e4)+'(想定)')+'</p>';
g.m.forEach(function(m){h+='<div class="cm"><b>'+esc(m.a)+(m.r?' '+esc(m.r)+' ':' vs ')+esc(m.b)+'</b><small>'+esc(m.e)+(m.g?' ・ '+esc(m.g):'')+(m.bo?' ・ Bo'+m.bo:'')+(m.live?' ・ LIVE':'')+'</small></div>'});
db.innerHTML=h;dm.hidden=false;document.body.style.overflow='hidden';db.scrollTop=0});
})();
"""

JS = """
(function(){var e=document.getElementById('clk');function t(){var d=new Date(Date.now()+(new Date().getTimezoneOffset()+540)*60000),p=function(n){return String(n).padStart(2,'0')};e.textContent=d.getFullYear()+'-'+p(d.getMonth()+1)+'-'+p(d.getDate())+' '+p(d.getHours())+':'+p(d.getMinutes())+':'+p(d.getSeconds())}t();setInterval(t,1000)})();
const rows=[...document.querySelectorAll('#t tbody tr')];let ev='',sb='',q='';
const ap=()=>rows.forEach(r=>r.classList.toggle('hid',!((!ev||r.dataset.ev===ev)&&(!sb||r.dataset.sub===sb)&&(!q||r.dataset.n.includes(q)))));
const subs=document.getElementById('subs');
const mk=()=>{subs.innerHTML='';sb='';if(!ev){return}
 const m=new Map();rows.filter(r=>r.dataset.ev===ev).forEach(r=>m.set(r.dataset.sub,(m.get(r.dataset.sub)||0)+1));
 const add=(v,l)=>{const b=document.createElement('button');b.textContent=l;b.dataset.sub=v;if(v===sb)b.className='on';b.onclick=()=>{sb=v;[...subs.children].forEach(x=>x.classList.toggle('on',x===b));ap()};subs.append(b)};
 add('','すべて');subs.firstChild.className='on';
 [...m.entries()].sort((a,b)=>b[1]-a[1]).forEach(([v,n])=>add(v,(v||'その他')+' '+n))};
document.querySelectorAll('#rg button').forEach(b=>b.onclick=()=>{ev=b.dataset.ev;document.querySelectorAll('#rg button').forEach(x=>x.classList.toggle('on',x===b));mk();ap()});
document.getElementById('q').oninput=e=>{q=e.target.value.toLowerCase();ap()};

(function(){var tb=document.querySelectorAll('#tabs button');function show(n){tb.forEach(function(b){b.classList.toggle('on',b.dataset.tab===n)});['rank','pred','cal','rec','board'].forEach(function(x){document.getElementById('tp-'+x).hidden=(x!==n)});if(n==='board'){var bp=document.getElementById('tp-board');if(!bp.firstChild){var fr=document.createElement('iframe');fr.src='https://valorantwatch0000-glitch.github.io/vct-daily-bot/board/';fr.title='ロゴボード';fr.style.cssText='width:100%;height:calc(100vh - 76px);border:0;border-radius:8px;background:#fff;margin-top:6px';bp.appendChild(fr)}}if(n==='cal'&&window.calRender)window.calRender();try{history.replaceState(null,'','#'+n)}catch(e){}window.scrollTo(0,0)}
tb.forEach(function(b){b.addEventListener('click',function(){show(b.dataset.tab)})});
var dm=document.getElementById('dm'),db=dm.querySelector('.db');function cl(){dm.hidden=true;document.body.style.overflow=''}
dm.addEventListener('click',function(e){if(e.target===dm||e.target.classList.contains('dx0'))cl()});document.addEventListener('keydown',function(e){if(e.key==='Escape')cl()});
document.querySelectorAll('#t tbody tr').forEach(function(r){r.style.cursor='pointer';r.addEventListener('click',function(){var h=window.TD[r.dataset.n];if(!h)return;db.innerHTML='<button class="dx0">×</button>'+h.replace('@@LOGO@@',r.querySelector('.tm').firstElementChild.outerHTML);dm.hidden=false;document.body.style.overflow='hidden';db.scrollTop=0})});
var h=(location.hash||'').slice(1);show(['rank','pred','cal','rec','board'].indexOf(h)>=0?h:'cal')})();
"""


GUIDE = " / ".join(f"{k}({v['name']}) ×{v['weight']:g}" for k, v in CFG.get("tiers", {}).items())


RESULTS: dict = {}
PREVW: dict = {}
HIST: dict = {}
FAST = False


def build_page(teams: dict, log: list, prev: dict, now: dt.datetime, notes: list, unknown: list) -> str:
    order = sorted(teams.values(), key=lambda t: (-t["rating"], t["team"]))
    if CFG.get("hide_other"):  # ロゴボードの「その他」(地域が決まらないチーム)は表に載せない
        order = [t for t in order if on_board(t["team"]) and board_region(t["team"], t.get("region", ""))[0] in ("Americas", "EMEA", "Pacific", "China")]
    rank, last = {}, None
    for i, t in enumerate(order, 1):
        r = round(t["rating"], 1)
        rank[t["team"]] = rank[last] if last is not None and r == round(teams[last]["rating"], 1) else i
        last = t["team"]
    events = list(dict.fromkeys(t["event"] for t in order))
    prev = PREVW or prev  # 順位の変動も増減と同じく1週間前との比較
    prank, lastp = {}, None  # 1週間前の順位(FIFAランキングのように順位の上下を出す)
    for i, (tn, pv) in enumerate(sorted(prev.items(), key=lambda kv: (-kv[1], kv[0])), 1):
        prank[tn] = prank[lastp] if lastp is not None and round(pv, 1) == round(prev[lastp], 1) else i
        lastp = tn
    TD = {}
    for t in order:
        nm = t["team"]
        pts = [(d_, h_[nm]) for d_, h_ in sorted(HIST.items()) if nm in h_] + [("今", round(t["rating"], 1))]
        spark = ""
        if len(pts) >= 2:
            vs = [p[1] for p in pts]
            lo, hi = min(vs), max(vs)
            span = (hi - lo) or 1
            xy = " ".join(f"{6 + i * 308 / (len(pts) - 1):.1f},{66 - (v - lo) / span * 56:.1f}" for i, v in enumerate(vs))
            spark = (f'<svg viewBox="0 0 320 76" class="spk"><polyline points="{xy}" fill="none" stroke="#ff4655" stroke-width="2.2" stroke-linejoin="round"/></svg>'
                     f'<div class="spl"><span>{H.escape(pts[0][0][5:])} {pts[0][1]:,.0f}</span><span>最高 {hi:,.0f} / 最低 {lo:,.0f}</span><span>{H.escape(pts[-1][0])} {pts[-1][1]:,.0f}</span></div>')
        ms = []
        for x in sorted(log, key=lambda x: x["start"], reverse=True):
            if nm not in (x["w"], x["l"]):
                continue
            win = x["w"] == nm
            opp = x["l"] if win else x["w"]
            pe = x["pw"] if win else 1 - x["pw"]
            dlt = x["dw"] if win else x["dl"]
            ms.append(f'<div class="dm {"dw" if win else "dl"}"><span class="dr">{"勝" if win else "負"}</span><div class="dx"><b>{H.escape(opp)}</b><small>{x["start"].astimezone(JST):%m/%d} ・ {H.escape(x["ev"])} ・ 事前予想 {pe * 100:.0f}%</small></div><span class="ds2">{x["score"]}</span><span class="dd {"up" if win else "dn"}">{"+" if win else ""}{dlt:,.0f}</span></div>')
        ow = sum(1 for x in log if x["w"] == nm)
        TD[nm.lower()] = (f'<div class="dh">@@LOGO@@<div><h3>{H.escape(nm)}</h3><small>{H.escape(t["event"])}</small></div></div>'
                          f'<div class="dk"><div><small>順位</small><b>{rank[nm]}</b></div><div><small>ポイント</small><b>{t["rating"]:,.0f}</b></div><div><small>勝敗</small><b>{t["w"]}-{t["l"]}</b></div><div><small>マップ</small><b>{t["mw"]}-{t["ml"]}</b></div></div>'
                          f'<div class="dh2">レートの推移</div>{spark or "<small>履歴はまだありません</small>"}'
                          f'<div class="dh2">試合結果({len(ms)}試合)</div>' + ("".join(ms) or "<small>レートに反映した試合はまだありません</small>"))
    rows = []
    for t in order:
        pr = prank.get(t["team"])
        mv = rank[t["team"]]
        if not prev:
            mc, ms = "fl", "–"
        elif pr is None:
            mc, ms = "up", "NEW"
        elif pr == mv:
            mc, ms = "fl", "–"
        else:
            mc, ms = ("up", f"▲{pr - mv}") if pr > mv else ("dn", f"▼{mv - pr}")
        d = t["rating"] - PREVW[t["team"]] if t["team"] in PREVW else None
        dc = "fl" if d is None or abs(d) < 0.5 else "up" if d > 0 else "dn"
        ds = "–" if d is None else ("±0" if abs(d) < 0.5 else f"{'▲' if d > 0 else '▼'}{abs(d):,.0f}")
        prov = '<span class="prov">暫定</span>' if t["source"] == "provisional" else ""
        rows.append(
            f'<tr data-ev="{H.escape(board_region(t["team"], t.get("region", ""))[0])}" data-sub="{H.escape(board_region(t["team"], t.get("region", ""))[1])}" data-n="{H.escape(t["team"].lower())}"><td class="rk">{rank[t["team"]]}</td><td class="{mc} mv">{ms}</td>'
            f'<td class="l"><div class="tm">{logo_html(t["team"])}<div class="tn">{H.escape(t["team"])}{prov}<small>{H.escape(t["event"])}</small></div></div></td>'
            f'<td class="opt l res">{board_2026(t["team"], (RESULTS.get(nkey(t["team"]), {}).get("best26", "") or ""))}</td><td class="opt l res">{H.escape(RESULTS.get(nkey(t["team"]), {}).get("k27", "")) or board_kickoff(t["team"]) or "–"}</td><td class="rt">{t["rating"]:,.0f}</td><td class="{dc}">{ds}</td>'
            f'<td>{t["w"]}-{t["l"]}</td><td class="opt">{t["mw"]}-{t["ml"]}</td></tr>')
    recent = sorted(log, key=lambda x: x["start"], reverse=True)
    upc, seen_u = [], set()
    now_utc = dt.datetime.now(dt.timezone.utc)
    for u in sorted(UPCOMING, key=lambda x: x["start"]):
        ka = (nkey(u["a"]), nkey(u["b"]), u["start"])
        if ka in seen_u or u["start"] < now_utc - dt.timedelta(hours=1):
            continue
        byk = {nkey(n): n for n in teams}  # 大文字・小文字だけ違う表記(LEONES / Leones)を同じチームとして扱う
        ua, ub = (u["a"] if u["a"] in teams else byk.get(nkey(u["a"]), u["a"])), (u["b"] if u["b"] in teams else byk.get(nkey(u["b"]), u["b"]))
        u = dict(u, a=ua, b=ub)
        ta, tb = teams.get(ua), teams.get(ub)
        if not ta or not tb:
            continue
        seen_u.add(ka)
        pa = 1 / (1 + 10 ** (-(ta["rating"] - tb["rating"]) / CFG.get("predict_div", PRM["div"])))
        upc.append(dict(u, pa=pa))
    lives, seen_l = [], set()
    for m in ALLM:  # 試合中(LIVE)の試合: 勝率予想のタブの先頭に出す
        if not m.get("live") or m.get("done"):
            continue
        byk = {nkey(n): n for n in teams}  # 表記ゆれ(FNATIC / Fnatic)でも同じチームとして扱う
        ma, mb = byk.get(nkey(m["a"]), m["a"]), byk.get(nkey(m["b"]), m["b"])
        m = dict(m, a=ma, b=mb)
        ta, tb = teams.get(ma), teams.get(mb)
        kl = (nkey(m["a"]), nkey(m["b"]), m["start"])
        if kl in seen_l:
            continue
        seen_l.add(kl)
        pa_ = 1 / (1 + 10 ** (-(ta["rating"] - tb["rating"]) / CFG.get("predict_div", PRM["div"]))) if ta and tb else 0.5  # 表に無いチームでも試合中は出す
        lives.append(dict(ev=m["ev"], start=m["start"], a=m["a"], b=m["b"], stage=m.get("stage", ""), pa=pa_, sa=m.get("sa"), sb=m.get("sb"), href=m.get("href")))
    # ダブルエリミネーション(8チーム)のブラケットを最後(Grand Final)まで予想する。
    # まだ決まっていない枠は、入る可能性のあるチームの平均レートで予想する。
    pdiv = CFG.get("predict_div", PRM["div"])

    def known(x):
        return x if x and not vb.is_tbd(x) and x in teams else None

    def winner_loser(m):
        if not m["done"] or m.get("sa") is None or m.get("sb") is None or m["sa"] == m["sb"]:
            return None
        return (m["a"], m["b"]) if m["sa"] > m["sb"] else (m["b"], m["a"])

    by_ev: dict = {}
    for m in ALLM:
        by_ev.setdefault(m["ev"], []).append(m)
    brk_rows, brk_evs = [], set()
    for evn, ms_ in by_ev.items():
        def st(pat, excl=None):
            return sorted([m for m in ms_ if re.search(pat, m["stage"], re.I) and not (excl and re.search(excl, m["stage"], re.I))], key=lambda m: m["start"])
        S = dict(uq=st(r"Upper Quarter"), l1=st(r"Lower Round 1"), us=st(r"Upper Semi"), l2=st(r"Lower Round 2"), l3=st(r"Lower Round 3"),
                 uf=st(r"Upper Final"), lf=st(r"Lower Final"), gf=st(r"Grand Final"))
        if not (len(S["uq"]) == 4 and len(S["l1"]) == 2 and len(S["us"]) == 2 and len(S["l2"]) == 2 and len(S["l3"]) == 1 and len(S["uf"]) == 1 and len(S["lf"]) == 1 and len(S["gf"]) == 1):
            continue
        brk_evs.add(evn)
        W, L, SL = {}, {}, {}  # 勝者・敗者の候補(集合)、各試合の枠

        def slot(own, src):  # own: 試合に載っているチーム名(確定なら1チーム)、src: 前の試合から来る候補
            return {own} if known(own) else set(src)

        def play(key, i, sa_src, sb_src):
            m = S[key][i]
            a, b = slot(m["a"], sa_src), slot(m["b"], sb_src)
            SL[(key, i)] = (m, a, b)
            wl = winner_loser(m)
            if wl:
                W[(key, i)], L[(key, i)] = {wl[0]}, {wl[1]}
            else:
                W[(key, i)] = a | b
                L[(key, i)] = a | b

        for i in range(4):
            play("uq", i, set(), set())
        play("l1", 0, L[("uq", 0)], L[("uq", 1)])
        play("l1", 1, L[("uq", 2)], L[("uq", 3)])
        play("us", 0, W[("uq", 0)], W[("uq", 1)])
        play("us", 1, W[("uq", 2)], W[("uq", 3)])
        play("l2", 0, L[("us", 1)], W[("l1", 0)])
        play("l2", 1, L[("us", 0)], W[("l1", 1)])
        play("l3", 0, W[("l2", 0)], W[("l2", 1)])
        play("uf", 0, W[("us", 0)], W[("us", 1)])
        play("lf", 0, L[("uf", 0)], W[("l3", 0)])
        play("gf", 0, W[("uf", 0)], W[("lf", 0)])
        for (key, i), (m, a, b) in SL.items():
            if m["done"] or m["start"] < now_utc - dt.timedelta(hours=3):
                continue
            a = {x for x in a if x in teams}
            b = {x for x in b if x in teams}
            if not a or not b or (len(a) == 1 and a == b):
                continue
            ra = sum(teams[x]["rating"] for x in a) / len(a)
            rb = sum(teams[x]["rating"] for x in b) / len(b)

            def lab(side):
                side = sorted(side, key=lambda x: -teams[x]["rating"])
                return side[0] if len(side) == 1 else f'候補{len(side)}チーム(平均): {" / ".join(side)}'

            avg = len(a) > 1 or len(b) > 1
            brk_rows.append(dict(ev=evn, start=m["start"], a=lab(a), b=lab(b), stage=m["stage"] + ("・平均レートで予想" if avg else ""), pa=1 / (1 + 10 ** (-(ra - rb) / pdiv)), fake=avg, live=m["live"]))
    upc = [u for u in upc if u["ev"] not in brk_evs] + brk_rows
    # VLRのブラケット(「Winner of N」「Loser of N」)を読み、未定の枠に入りうるチームを候補にして、全大会の未定の試合も予想する
    from tools import vlr_bracket
    _kb = {nkey(n): n for n in teams}
    _lab2id = {e["label"]: e["id"] for e in CFG.get("events", []) + CFG.get("predict_events", []) if e.get("id") and e.get("label")}
    _resid: dict = {}
    for _m in ALLM:
        _h = re.search(r"/(\d{4,})(?:/|$)", _m.get("href") or "")
        if _h and _m.get("done") and _m.get("sa") is not None and _m.get("sb") is not None:
            _resid[_h.group(1)] = (_m["a"], _m["b"], _m["sa"], _m["sb"])
    covered: set = set()
    for evn in sorted({u["ev"] for u in SCHED_TBD}):
        eid_ = _lab2id.get(evn)
        if not eid_ or evn in brk_evs:
            continue
        try:
            cells_ = vlr_bracket.parse(vb.fetch_html(vb.event_url(eid_).replace("/matches", "")))
            cand_ = vlr_bracket.candidates(cells_, lambda n: _kb.get(nkey(n)), lambda mid: _resid.get(mid))
        except Exception as e:  # noqa: BLE001
            print(f"ブラケット解析に失敗: {evn} ({type(e).__name__}: {e})")
            continue
        print(f"ブラケット解析: {evn} 試合{len(cells_)} 候補を出せた試合{len(cand_)}")
        for i_, (a_, b_) in cand_.items():
            c_ = cells_[i_]
            if not c_["start"] or c_["start"] < now_utc - dt.timedelta(hours=1) or (c_["mid"] and c_["mid"] in _resid):
                continue
            a_ = {x for x in a_ if x in teams}
            b_ = {x for x in b_ if x in teams}
            if not a_ or not b_ or (len(a_) == 1 and len(b_) == 1) or (len(a_) == 1 and a_ == b_):
                continue
            if len(a_) != 1 and len(b_) != 1:  # 勝率予想に出すのは、片方のチームが決まっている試合だけ(両方未定は日程にだけ出す)
                continue
            src_ = next((u for u in SCHED_TBD if u["ev"] == evn and u["start"] == c_["start"]), None)
            if not src_:
                continue
            ra_ = sum(teams[x]["rating"] for x in a_) / len(a_)
            rb_ = sum(teams[x]["rating"] for x in b_) / len(b_)

            def lab2(side):
                side = sorted(side, key=lambda x: -teams[x]["rating"])
                return side[0] if len(side) == 1 else f'候補{len(side)}チーム(平均)' + (f': {" / ".join(side)}' if len(side) < 5 else "")
            upc.append(dict(ev=evn, start=c_["start"], a=lab2(a_), b=lab2(b_), stage=(src_.get("stage") or c_["label"]) + "・相手未定: 勝ち上がる候補の平均レートで予想",
                            pa=1 / (1 + 10 ** (-(ra_ - rb_) / pdiv)), fake=True, live=False, href=src_.get("href"), halftbd=True))
            covered.add((evn, c_["start"]))
    # 片方のチームだけ確定している試合(もう片方はTBD)も勝率予想に出す。相手は、その大会に出ている他のチームの平均レートで予想する
    _pool_ev: dict = {}
    for _src in (ALLM, UPCOMING, SCHED_TBD, PRED_DONE):
        for _m in _src:
            for _x in (_m["a"], _m["b"]):
                _n = _kb.get(nkey(_x)) if _x and not vb.is_tbd(_x) else None
                if _n:
                    _pool_ev.setdefault(_m["ev"], set()).add(_n)
    _upc_keys = {(u["start"], n) for u in upc for n in (u["a"], u["b"])}
    for u in SCHED_TBD:
        if u["ev"] in brk_evs or u["start"] < now_utc - dt.timedelta(hours=1) or (u["ev"], u["start"]) in covered:
            continue
        ka_, kb_ = _kb.get(nkey(u["a"])) if not vb.is_tbd(u["a"]) else None, _kb.get(nkey(u["b"])) if not vb.is_tbd(u["b"]) else None
        if bool(ka_) == bool(kb_):  # 両方確定(通常の予想で出る)か、両方未定(出さない)
            continue
        me = ka_ or kb_
        if (u["start"], me) in _upc_keys:
            continue
        pool = sorted(_pool_ev.get(u["ev"], set()) - {me}, key=lambda x: -teams[x]["rating"])
        narrowed = False
        _mm = re.match(r"\s*(Upper|Middle|Lower) Round (\d+)", u.get("stage") or "")
        if _mm and int(_mm.group(2)) > 1:  # 「X Round n」の未定の枠は、「X Round n-1」で同じ順番の試合の勝者(2チーム)に絞る
            def _round(n_):
                seen_, out_ = set(), []
                for _src in (ALLM, UPCOMING, SCHED_TBD, PRED_DONE):
                    for _m in _src:
                        if _m["ev"] == u["ev"] and re.match(rf"\s*{_mm.group(1)} Round {n_}\b", _m.get("stage") or "") and (_m["start"], _m["a"], _m["b"]) not in seen_:
                            seen_.add((_m["start"], _m["a"], _m["b"]))
                            out_.append(_m)
                return sorted(out_, key=lambda x: x["start"])
            cur_, prev_ = _round(int(_mm.group(2))), _round(int(_mm.group(2)) - 1)
            idx_ = next((i for i, x in enumerate(cur_) if x["start"] == u["start"] and ((_kb.get(nkey(x["a"])) or _kb.get(nkey(x["b"]))) == me)), None)
            if idx_ is not None and len(cur_) == len(prev_):
                pm = prev_[idx_]
                pc = [_kb.get(nkey(x)) for x in (pm["a"], pm["b"]) if not vb.is_tbd(x)]
                pc = [x for x in pc if x and x != me]
                if pm.get("done") and pm.get("sa") is not None and pm.get("sb") is not None and pm["sa"] != pm["sb"]:
                    pc = [_kb.get(nkey(pm["a"] if pm["sa"] > pm["sb"] else pm["b"]))]
                    pc = [x for x in pc if x]
                if pc:
                    pool, narrowed = sorted(pc, key=lambda x: -teams[x]["rating"]), True
        if not pool:
            continue
        ro = sum(teams[x]["rating"] for x in pool) / len(pool)
        lab_ = f'候補{len(pool)}チーム(平均)' + (f': {" / ".join(pool)}' if len(pool) < 5 else "")
        pa_ = 1 / (1 + 10 ** (-(teams[me]["rating"] - ro) / pdiv))
        upc.append(dict(ev=u["ev"], start=u["start"], a=me if ka_ else lab_, b=lab_ if ka_ else me, stage=(u.get("stage") or "") + ("・相手未定: 勝ち上がる候補の平均レートで予想" if narrowed else "・相手未定: 出場チームの平均レートで予想"),
                        pa=pa_ if ka_ else 1 - pa_, fake=True, live=False, href=u.get("href"), halftbd=True))
    upc.sort(key=lambda x: x["start"])
    upc = upc[:150]

    def _cal_name(n):  # 確定していない側は「未定(候補)」と書く
        if n.startswith("候補"):
            lst_ = n.partition(": ")[2]
            return "未定(" + lst_ + ")" if lst_ else "未定"
        return n
    PRED_REG = {d["label"]: d["region"] for d in CFG.get("predict_events", []) + [e for e in CFG.get("events", []) if e.get("sched_tbd")] if d.get("region")}
    PRED_REG.update({e["label"]: e["venue"] for e in CFG.get("manual_events", []) if e.get("venue")})
    OFF_VENUE = {d["label"]: d["venue"] for d in CFG.get("event_discover", []) + CFG.get("events", []) if d.get("venue")}  # オフシーズン大会は開催地の地域

    def _reg(ev_, a_, b_):
        base = re.sub(r"\s*[\[×敗].*$", "", ev_)
        if not base.startswith("オフ") and re.search(r"\bMasters\b", base):
            return "Masters"  # 地域に関係なく紫
        if not base.startswith("オフ") and re.search(r"Champions(?! Tour)", base):
            return "Champions"  # 地域に関係なく金
        if base in OFF_VENUE:
            return OFF_VENUE[base]
        if base in PRED_REG:
            return PRED_REG[base]  # 予定だけの大会(Kickoff等)は設定の地域。TBD同士でも分類できる
        r = LEAGUE_OF_GROUP.get(base)
        if not r and not base.startswith("オフ") and re.search(r"\bChina\b", base):
            r = "China"  # 中国の大会(下位チームはボードに無くても中国)
        if not r:
            for t in (a_, b_):
                if t in teams:
                    r = board_region(t, "")[0]
                    if r:
                        break
        return r if r in ("Americas", "EMEA", "Pacific", "China") else "Other"
    UPC_OUT[:] = [dict(start=x["start"].astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), ev=x["ev"], stage=x.get("stage", ""), a=_cal_name(x["a"]), b=_cal_name(x["b"]), live=bool(x.get("live")) or any(x is l for l in lives), ls=(None if x.get("sa") is None else [x.get("sa"), x.get("sb") or 0]), bo=(x.get("bo") or fetch_bo(x.get("href")) or bo_guess(x.get("stage", ""))), reg=_reg(x["ev"], x["a"], x["b"]))
                  for x in sorted(lives + [u for u in upc if not u.get("live")], key=lambda x: x["start"])]
    _have = {(x["start"], x["a"], x["b"]) for x in UPC_OUT}
    _byk2 = {nkey(n): n for n in teams}
    for u in sorted(SCHED_TBD, key=lambda x: x["start"]):  # 対戦チームが未定の予定も日程に入れる
        if u["start"] < now_utc - dt.timedelta(hours=1):
            continue
        na = "未定" if vb.is_tbd(u["a"]) else _byk2.get(nkey(u["a"]), u["a"])
        nb = "未定" if vb.is_tbd(u["b"]) else _byk2.get(nkey(u["b"]), u["b"])
        row = dict(start=u["start"].astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), ev=u["ev"], stage=u.get("stage", ""), a=na, b=nb, live=False,
                   bo=(fetch_bo(u.get("href")) or bo_guess(u.get("stage", ""))), reg=_reg(u["ev"], na, nb))
        if (row["start"], na, nb) in _have and na != "未定":
            continue
        if (u["ev"], u["start"]) in covered:
            continue  # 勝率予想の側(候補つき)で日程に入っている
        if any(x["start"] == row["start"] and (x["a"] == (na if na != "未定" else nb) or x["b"] == (na if na != "未定" else nb)) for x in UPC_OUT) and "未定" in (na, nb) and not (na == nb == "未定"):
            continue  # 片方確定の試合は、勝率予想側の行(未定(候補…))で日程に入っている
        UPC_OUT.append(row)
    UPC_OUT.sort(key=lambda x: x["start"])
    def side(name, fav, right, extra=""):
        if name.startswith("候補"):
            head, _, lst = name.partition(": ")
            nteam = lst.count(" / ") + 1
            who = f'<div class="cn">{H.escape(head.replace("(平均)", ""))}' + (f'<small>{H.escape(lst)}</small>' if nteam < 5 else "") + '</div>'
            lg = '<div class="ph"><span>?</span></div>'
        else:
            who, lg = f'<div class="cn">{H.escape(name)}</div>', logo_html(name)
        return f'<div class="sd{" fv" if fav else ""}{" rt2" if right else ""}">{lg}{who}{extra}</div>'

    def urow(x, live=False):
        pa = x["pa"]
        lv = f'<span class="lvb">● LIVE {x["sa"] if x.get("sa") is not None else 0}-{x["sb"] if x.get("sb") is not None else 0}</span>' if live else ""
        return (f'<div class="mc{" lv" if live else ""}"><div class="mh"><b>{x["start"].astimezone(JST):%m/%d %H:%M}</b><span>{H.escape(x["ev"])} ・ {H.escape(x["stage"])}</span>{lv}</div>'
                f'<div class="mb">{side(x["a"], pa >= 0.5, False)}'
                f'<div class="pbar"><span class="pa" style="width:{pa*100:.1f}%">{pa*100:.0f}%</span><span class="pz" style="width:{(1-pa)*100:.1f}%">{(1-pa)*100:.0f}%</span></div>'
                f'{side(x["b"], pa < 0.5, True)}</div></div>')

    def rcard(x):
        e = x["pw"]
        gk = e <= 0.35
        badge = '<span class="gkb">⚡ GIANT KILLING</span>' if gk else ""
        return (f'<div class="mc{" gk" if gk else ""}"><div class="mh"><b>{x["start"].astimezone(JST):%m/%d %H:%M}</b><span>{H.escape(x["ev"])}</span>{badge}</div>'
                f'<div class="mb">{side(x["w"], True, False, f"<span class=dl-up>+{x["dw"]:,.0f}</span>")}'
                f'<div class="sc2"><b>{x["score"]}<em class="pw">予想 {e*100:.0f}%</em></b><div class="pbar"><span class="pa" style="width:{e*100:.1f}%"></span><span class="pz" style="width:{(1-e)*100:.1f}%"></span></div></div>'
                f'{side(x["l"], False, True, f"<span class=dl-dn>{x["dl"]:,.0f}</span>")}</div></div>')

    rl = "".join(rcard(x) for x in recent)

    def _short_ev(e):
        return re.sub(r"\s*[\[×敗].*$", "", e.replace("オフ: ", ""))
    def _bo_of(sc):  # 終わった試合は、勝者のマップ数から形式を推定(1→Bo1、2→Bo3、3→Bo5)
        m_ = re.match(r"\s*(\d+)-(\d+)", sc)
        return {1: 1, 2: 3, 3: 5}.get(int(m_.group(1)), 3) if m_ else 3
    href_of = {(m_["start"], frozenset((m_["a"], m_["b"]))): m_.get("href") for m_ in ALLM if m_.get("href") and m_.get("start")}
    fetched = [0]

    def _bo_past(x):  # 終わった試合も、VLRの試合ページの Bo を優先して読む(1回に最大80件、読んだ分は保存して次から使う)
        h = href_of.get((x["start"], frozenset((x["w"], x["l"]))))
        if h and h not in BO and fetched[0] < 80:
            fetched[0] += 1
        elif h and h not in BO:
            h = None
        return (fetch_bo(h) if h else None) or _bo_of(re.sub(r"<[^>]+>", "", x["score"]))
    cal_ms = []
    for x in UPC_OUT:
        t0 = dt.datetime.strptime(x["start"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        cal_ms.append(dict(t=int(t0.timestamp()), e=_short_ev(x["ev"]), g=x["stage"], a=x["a"], b=x["b"], bo=x.get("bo", 3), live=1 if x.get("live") else 0, r="", z=x.get("reg", "Other"),
                           mp=(min(sum(x["ls"]) + 1, {1: 1, 3: 3, 5: 5}.get(x.get("bo", 3), 5)) if x.get("live") and x.get("ls") else (1 if x.get("live") else None))))
    _stg = {(int(m_["start"].timestamp()), frozenset((nkey(m_["a"]), nkey(m_["b"])))): m_["stage"] for m_ in ALLM}
    for x in recent:
        cal_ms.append(dict(t=int(x["start"].timestamp()), e=_short_ev(x["ev"]), g=_stg.get((int(x["start"].timestamp()), frozenset((nkey(x["w"]), nkey(x["l"])))), ""), a=x["w"], b=x["l"], bo=_bo_past(x), past=1, live=0, r=re.sub(r"<[^>]+>", "", x["score"]), z=_reg(x["ev"], x["w"], x["l"])))
    _have_p = {(int(x["t"]), frozenset((nkey(x["a"]), nkey(x["b"])))) for x in cal_ms if x.get("past")}
    for x in PRED_DONE:  # 予定だけの大会の終わった試合も、結果として日程に残す(消えないように)
        t_ = int(x["start"].timestamp())
        w_, l_ = (x["a"], x["b"]) if x["sa"] > x["sb"] else (x["b"], x["a"])
        w_, l_ = _byk2.get(nkey(w_), w_), _byk2.get(nkey(l_), l_)
        if (t_, frozenset((nkey(w_), nkey(l_)))) in _have_p:
            continue
        cal_ms.append(dict(t=t_, e=_short_ev(x["ev"]), g=x.get("stage", ""), a=w_, b=l_, bo=(fetch_bo(x.get("href")) or bo_guess(x.get("stage", ""))), past=1, live=0, r=f'{max(x["sa"], x["sb"])}-{min(x["sa"], x["sb"])}', z=_reg(x["ev"], w_, l_)))
    zc = {"Americas": "A", "EMEA": "E", "Pacific": "P", "China": "C", "Other": "O", "Masters": "M", "Champions": "G"}
    CAL = []  # 同じ時刻の試合も、1試合ずつ別の予定にする
    for m in sorted(cal_ms, key=lambda m: (m["t"], m["a"])):
        dur = {1: 40, 3: 120, 5: 240}.get(m["bo"], 120)  # 予定の段階はBoで決める
        if m.get("live") or m.get("past"):  # 試合中・試合後は、実際に行ったマップ数×45分(試合中は進行中のマップを含む)
            mp_ = m.get("mp")
            if mp_ is None:
                mm = re.match(r"\s*(\d+)-(\d+)", m.get("r") or "")
                mp_ = (int(mm.group(1)) + int(mm.group(2))) if mm else None
                if mp_ and mp_ >= 10:
                    mp_ = 1  # ラウンド数がスコアになっている1マップの試合
            if m.get("live"):  # 試合中は、Boの長さ・進行中のマップ数・経過時間(+次の更新までの余裕)のうち一番長いものにする(試合中なのに枠が終わってしまわないように)
                el_ = (dt.datetime.now(dt.timezone.utc).timestamp() - m["t"]) / 60
                dur = int(min(max(dur, 45 * (mp_ or 1), el_ + 45), 480))
            elif mp_:
                dur = 45 * mp_
        CAL.append(dict(s=m["t"] * 1000, d=dur, p=1 if m.get("past") else 0, z=zc[m["z"]], m=[{k_: m[k_] for k_ in ("e", "g", "a", "b", "bo", "live", "r")}]))

    def reg_of(x):
        r = LEAGUE_OF_GROUP.get(x["ev"])
        if not r:
            for t in (x["a"], x["b"]):
                if t in teams:
                    r = board_region(t, "")[0]
                    if r:
                        break
        return r if r in ("Americas", "EMEA", "Pacific", "China") else "その他"

    up_html = '<div class="mg">' + "".join(urow(x) for x in upc) + "</div>" if upc else ""
    if up_html:
        up_html = '<h2>これからの試合 勝率予想</h2>' + up_html
    if lives:
        up_html = '<h2>試合中(LIVE)の試合</h2><div class="mg">' + "".join(urow(x, True) for x in lives) + "</div>" + up_html
    btn = '<button class="on" data-ev="">すべて</button>' + "".join(f'<button data-ev="{e}">{e}</button>' for e in ("Americas", "EMEA", "Pacific", "China"))
    nt = "".join(f"<li>{H.escape(n)}</li>" for n in notes)
    warn = f'<li>初期値が未登録で暫定(10000)のチーム: {H.escape(", ".join(unknown))}</li>' if unknown else ""
    return f"""<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Cpolygon points='0,0 50,0 64,14 64,64 14,64 0,50' fill='%230f1923'/%3E%3Cpolygon points='50,0 64,14 64,26 40,0' fill='%23ff4655'/%3E%3Cpolygon points='0,38 0,50 14,64 26,64' fill='%23ff4655'/%3E%3Ccircle cx='32' cy='32' r='13' fill='none' stroke='%23ece8e1' stroke-width='4'/%3E%3Cpath d='M32 8v12M32 44v12M8 32h12M44 32h12' stroke='%23ff4655' stroke-width='5' stroke-linecap='butt'/%3E%3Crect x='29' y='29' width='6' height='6' fill='%23ff4655'/%3E%3C/svg%3E"><title>{H.escape(CFG['title'])}</title><style>{CSS}</style></head><body><div class="wrap">
<div class="kicker">VALORANT DAILY RATING</div><h1>{H.escape(CFG['title'])}</h1>
<p class="clk"><span id="clk">--:--:--</span> JST</p>
<p class="sub">データ更新: {now.astimezone(JST).replace(minute=now.astimezone(JST).minute // (15 if FAST else 30) * (15 if FAST else 30), second=0, microsecond=0):%Y-%m-%d %H:%M} JST({"予選(QP/OQ)の日は15分ごと" if FAST else "30分ごと・毎時00分と30分"}) ・ {len(order)} チーム ・ 終了 {len(log)} 試合</p>
<div class="tabs" id="tabs"><button class="on" data-tab="cal">日程</button><button data-tab="pred">勝率予想</button><button data-tab="rec">試合結果</button><button data-tab="rank">ランキング</button><button data-tab="board">ロゴボード</button></div>
<div class="tp" id="tp-rank">
<div class="bar" id="rg"><input id="q" type="search" placeholder="チーム名で検索">{btn}</div><div class="bar" id="subs"></div>
<div class="sc"><table id="t"><thead><tr><th>順位</th><th>変動(今週)</th><th class="l">チーム</th><th class="opt l">2026最高結果</th><th class="opt l">2027 Kickoff</th><th>ポイント</th><th>増減(今週)</th><th>勝敗</th><th class="opt">マップ</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
</div>
<div class="tp" id="tp-pred" hidden>{up_html}</div>
<div class="tp" id="tp-cal" hidden><div class="calbar"><button id="cprev">‹</button><button id="ctoday">今日</button><button id="cnext">›</button><span class="cmode"><button id="cmw" class="on">週</button><button id="cmd">日</button></span><b id="crange"></b><span class="cleg"><i class="zA"></i>Americas <i class="zE"></i>EMEA <i class="zP"></i>Pacific <i class="zC"></i>China <i class="zM"></i>Masters <i class="zG"></i>Champions <i class="zO"></i>その他 <i class="zX"></i>複数 <i class="l"></i>LIVE(赤枠) ・ 薄い=終了</span></div><div id="cal"></div></div>
<div class="tp" id="tp-board" hidden></div>
<div class="tp" id="tp-rec" hidden><h2>試合結果(レートに反映した全試合)</h2><div class="mg">{rl}</div></div>
<ul class="note"><li>Elo方式。期待勝率 = 1 ÷ (1 + 10^(−レート差 ÷ {PRM['div']}))、増減 = K({PRM['k']}) × 大会の重み × (結果値 − 期待勝率)。結果値はマップ勝敗とラウンド比を半々で混ぜた値。</li>
<li>大会のグレードと重み: {GUIDE}</li>
<li>順位の変動・ポイントの増減は今週(月曜〜日曜。日曜と月曜の間で切り替え)の初めとの比較。NEW は先週末の表に無かったチーム。</ul></div><div id="dm" hidden><div class="db"></div></div><script>window.TD={json.dumps(TD, ensure_ascii=False).replace("</", "<\\/")};</script><script>window.CAL={json.dumps(CAL, ensure_ascii=False).replace("</", "<\\/")};</script><script>{JS}{CAL_JS}</script></body></html>"""


def player_page_stat(pid: str, cache: dict, span: str = "90d"):
    """選手個人ページ(直近90日)の Rating 2.0 とラウンド数 (R, rounds)。イベント統計に載らない招待チーム用。"""
    ck = pid if span == "90d" else f"{pid}:{span}"
    if ck in cache:
        return cache[ck]
    from bs4 import BeautifulSoup
    res = None
    try:
        soup = BeautifulSoup(vb.fetch_html(f"https://www.vlr.gg/player/{pid}/?timespan={span}"), "html.parser")
        for tb in soup.select("table.st-table"):
            hd = [th.get_text(" ", strip=True).lower() for th in tb.select("thead th")]
            if "rnd" in hd and "r" in hd:
                ir, ig = hd.index("rnd"), hd.index("r")
                tot = wsum = 0.0
                for tr in tb.select("tbody tr"):
                    td = [c.get_text(" ", strip=True) for c in tr.select("td")]
                    try:
                        n, r = int(td[ir]), float(td[ig])
                    except (ValueError, IndexError):
                        continue
                    tot, wsum = tot + n, wsum + n * r
                if tot > 0:
                    res = (wsum / tot, int(tot))
                break
    except Exception as e:  # noqa: BLE001
        print("WARN player", pid, e)
    cache[ck] = res
    return res


def roster_ids(tp) -> list:
    """チームページの現役ロスターの選手ID(控え・コーチ・Inactive などは除く)。"""
    ids = []
    for it in tp.select("div.team-roster-item"):
        if set(it.get_text(" ", strip=True).lower().split()) & {"sub", "coach", "manager", "analyst", "inactive"}:
            continue
        a = it.select_one("a[href^='/player/']")
        if a:
            ids.append(a["href"].split("/")[2])
    return ids


def pool_events(ids) -> dict:
    """VLR のイベント統計ページ(複数)の選手成績を合算: player id -> (Rating, rounds)。"""
    from bs4 import BeautifulSoup
    pool = {}
    for eid in ids:
        try:
            st = BeautifulSoup(vb.fetch_html(f"https://www.vlr.gg/event/stats/{eid}/"), "html.parser")
        except Exception:  # noqa: BLE001
            continue
        for tr in st.select("table.st-table tbody tr"):
            a, r_td, n_td = tr.select_one("a[href^='/player/']"), tr.select_one('td[data-col="rating"]'), tr.select_one('td[data-col="rnd"]')
            if not (a and r_td and n_td):
                continue
            try:
                r, n = float(r_td.get_text(strip=True)), int(n_td.get_text(strip=True))
            except ValueError:
                continue
            acc = pool.setdefault(a["href"].split("/")[2], [0.0, 0])
            acc[0], acc[1] = acc[0] + r * n, acc[1] + n
    return {i: (w / n, n) for i, (w, n) in pool.items() if n > 0}


def tier2_event_ids(cfg: dict, notes: list) -> list:
    """2026年のTier 2(Challengers・Ascension)のイベントを、イベント統計ページのタイトルから探す。見つけたIDと走査済みの範囲は保存して、次回は続きだけ調べる。"""
    from bs4 import BeautifulSoup
    t2 = cfg.get("tier2")
    if not t2:
        return []
    cache = load("rating_tier2_events.json", {"scanned_to": int(t2["scan_from"]) - 1, "events": []})
    pat = re.compile(t2.get("pattern", "Challengers 2026|Ascension 2026"), re.I)
    t0, i = time.time(), cache["scanned_to"] + 1
    while i <= int(t2["scan_to"]) and time.time() - t0 < float(t2.get("budget_sec", 420)):
        try:
            h = BeautifulSoup(vb.fetch_html(f"https://www.vlr.gg/event/stats/{i}/"), "html.parser")
            if h.title and pat.search(h.title.get_text()):
                cache["events"].append(i)
        except Exception:  # noqa: BLE001
            pass
        cache["scanned_to"] = i
        i += 1
    json.dump(cache, open(P("rating_tier2_events.json"), "w", encoding="utf8"), indent=1)
    notes.append(f"Tier 2 イベント: {len(cache['events'])}件 (ID {t2['scan_from']}〜{cache['scanned_to']} を走査済み)")
    return list(dict.fromkeys(list(cache["events"]) + [int(x) for x in t2.get("extra_events", [])]))  # extra_events: 中国のTier 2など、タイトルでは探せない大会


T2_FIT: list = []  # [a, b]: Tier 1 の値 = a + b × Tier 2 の値(pool_with_tier2 が決める)


def pool_with_tier2(cfg: dict, notes: list) -> tuple[dict, float | None]:
    """2026年Tier 1の選手成績に、Tier 2の成績を足す。Tier 2は相手が弱いので、両方で戦った選手の差(Tier 1 - Tier 2)から
    1次式で Tier 1 の基準へ補正してから合算する。返り値: (player id -> (Rating, rounds), Tier 1 の平均Rating)"""
    p1 = pool_events(cfg.get("kickoff", {}).get("events", []))
    m1 = (sum(r * n for r, n in p1.values()) / sum(n for _, n in p1.values())) if p1 else None
    ids2 = tier2_event_ids(cfg, notes)
    if cfg.get("tier2") and load("rating_tier2_events.json", {}).get("scanned_to", 0) < int(cfg["tier2"]["scan_to"]):
        notes.append("Tier 2 イベントの走査が途中のため、今回は Tier 2 を使わない(次回の実行で続きを調べる)")
        return p1, m1
    if not ids2 or not p1:
        return p1, m1
    p2 = pool_events(ids2)
    both = [(p2[i][0], p1[i][0], min(p1[i][1], p2[i][1])) for i in p1 if i in p2 and min(p1[i][1], p2[i][1]) >= 100]
    if len(both) < 8:
        notes.append(f"Tier 2 補正: 両方で戦った選手が{len(both)}人(8人未満)のため補正できず、Tier 2 は使わない")
        return p1, m1
    sw = sum(w for _, _, w in both)
    mx, my = sum(x * w for x, _, w in both) / sw, sum(y * w for _, y, w in both) / sw
    vx = sum(w * (x - mx) ** 2 for x, _, w in both) / sw
    b = (sum(w * (x - mx) * (y - my) for x, y, w in both) / sw / vx) if vx else 1.0
    b = max(0.5, min(1.2, b))
    a_ = my - b * mx
    T2_FIT[:] = [a_, b]
    merged = {}
    for i in set(p1) | set(p2):
        r1, n1 = p1.get(i, (0.0, 0))
        r2, n2 = p2.get(i, (0.0, 0))
        r2a = a_ + b * r2
        n = n1 + n2
        merged[i] = ((r1 * n1 + r2a * n2) / n, n)
    notes.append(f"Tier 2 補正: Tier 2 {len(ids2)}大会・{len(p2)}人、両方で戦った{len(both)}人から 補正後 = {a_:+.3f} + {b:.2f} × Tier 2の値 (Tier 2 の平均 {mx:.2f} → Tier 1 で {my:.2f})")
    return merged, m1


def stats_priors(cfg: dict, priors: dict, only: set) -> list:
    """選手統計(VLR event stats の Rating 2.0)から、暫定/未登録チームの初期値を作る。
    チーム値 = 全体平均との差 x scale。選手Rを rounds で重み付けし、shrink ラウンド分だけ平均へ寄せる。"""
    from bs4 import BeautifulSoup
    sp = cfg.get("stats_prior", {"scale": 2000, "shrink": 150})
    notes, have, seen = [], {nkey(t): t for t in priors}, set()
    p26, m26 = pool_with_tier2(cfg, notes)
    for ev in cfg["events"]:
        if ev.get("offseason"):
            continue  # オフシーズン大会は初期値づくりには使わない
        try:
            st = BeautifulSoup(vb.fetch_html(f"https://www.vlr.gg/event/stats/{ev['id']}/"), "html.parser")
            stat = {}
            for tr in st.select("table.st-table tbody tr"):
                a, r_td, n_td = tr.select_one("a[href^='/player/']"), tr.select_one('td[data-col="rating"]'), tr.select_one('td[data-col="rnd"]')
                if not (a and r_td and n_td):
                    continue
                try:
                    stat[a["href"].split("/")[2]] = (float(r_td.get_text(strip=True)), int(n_td.get_text(strip=True)))
                except ValueError:
                    continue
            if not stat:  # このイベントに選手統計が無い: 2026年VCT(Tier 1+Tier 2)の成績と個人ページだけで作る
                if m26 is None:
                    notes.append(f"{ev['label']}: 選手Ratingなし")
                    continue
                notes.append(f"{ev['label']}: イベントの選手統計なし(2026年の成績・個人ページを使う)")
                mean = m26
            else:
                tot = sum(n for _, n in stat.values())
                mean = sum(r * n for r, n in stat.values()) / tot
            eh = BeautifulSoup(vb.fetch_html(vb.event_url(ev["id"]).replace("/matches", "")), "html.parser")
            for card in eh.select("div.event-team"):
                name = card.select_one("a.event-team-name")
                if not name:
                    continue
                team = " ".join(name.get_text().split())
                ids = [x["href"].split("/")[2] for x in card.select("a.event-team-players-item")]
                seen.add(nkey(team))
                o0 = have.get(nkey(team))
                redo = bool(cfg.get("recompute_players")) and o0 is not None and priors[o0].get("source") == "players" and priors[o0].get("event") == ev["label"]
                need = o0 is None or priors[o0].get("source") == "provisional" or redo  # 既に初期値のあるチームは、recompute_players が真のときだけ作り直す
                if need and len(ids) < 5 and nkey(team) in only and (name.get("href") or "").startswith("/team/"):
                    try:  # イベントの出場メンバー欄が5人に満たない: チームページの現役ロスターを使う
                        tids = roster_ids(BeautifulSoup(vb.fetch_html("https://www.vlr.gg" + name["href"]), "html.parser"))
                        if len(tids) >= len(ids):
                            ids = tids
                    except Exception:  # noqa: BLE001
                        pass
                # 2026年VCT(トップ大会)で十分な試合数のある選手はその成績を優先(予選の弱い相手との成績で過小/過大評価しないため)
                got = [((p26[i][0], min(p26[i][1], 600), m26) if (i in p26 and m26 is not None and p26[i][1] >= 200) else (*stat[i], mean)) for i in ids if i in stat or (i in p26 and m26 is not None and p26[i][1] >= 200)]
                ids_have = {i for i in ids if i in stat or (i in p26 and m26 is not None and p26[i][1] >= 200)}
                if need and len(got) < len(ids) and ids and nkey(team) in only:
                    # イベント統計に載っていない選手: 2026年VCTイベントの成績(その平均を基準)、無ければ個人ページの直近90日→通算(ラウンドは上限300)
                    used = 0
                    for i in ids:
                        if i in ids_have:
                            continue
                        if i in p26 and m26 is not None:
                            got.append((p26[i][0], min(p26[i][1], 600), m26))
                            used += 1
                            continue
                        x = player_page_stat(i, PCACHE) or player_page_stat(i, PCACHE, "all")
                        if x:
                            if T2_FIT and m26 is not None:  # 個人ページはTier 2など弱い相手の成績を含む: Tier 2 と同じ補正で Tier 1 の基準へ
                                got.append((T2_FIT[0] + T2_FIT[1] * x[0], min(x[1], 300), m26))
                            else:
                                got.append((x[0], min(x[1], 300), mean))
                            used += 1
                    if used:
                        notes.append(f"{ev['label']}: {team} は選手{used}人を2026VCT成績/個人ページで代用")
                rn = sum(n for _, n, _ in got)
                if not got:
                    continue
                adj = [((r * n + m * sp["shrink"]) / (n + sp["shrink"]) - m, n) for r, n, m in got]
                tr_ = sum(a * n for a, n in adj) / sum(n for _, n in adj)
                val = round(cfg["params"]["init"] + tr_ * sp["scale"], 1)
                if nkey(team) not in only:
                    continue  # 試合に出ていないチーム(オープン予選など)は表に入れない
                old = have.get(nkey(team))
                if old is None or priors[old].get("source") == "provisional" or redo:
                    priors[old or team] = {"prior": val, "event": ev["label"], "source": "players"}
                    have[nkey(team)] = old or team
                    notes.append(f"{ev['label']}: {team} 初期値 {val} (選手{len(got)}/{len(ids)}人, {rn}R)")
        except Exception as e:  # noqa: BLE001
            notes.append(f"{ev['label']}: 選手統計の取得失敗 ({type(e).__name__}: {str(e)[:80]})")
    for t in sorted(only):
        o = have.get(t)
        if (o is None or priors[o].get("source") == "provisional") and t not in seen:
            notes.append(f"暫定のまま: {o or t} はイベントのチーム一覧に見つからない(名前の表記違いの可能性)")
    return notes


def kickoff_player_priors(cfg: dict, priors: dict, base: float) -> list:
    """Kickoff 直接参加チーム: 発表済みロスターの選手の2026年VCT成績(Rating 2.0)から初期値を作る。
    選手Rを全選手の平均へ shrink ラウンド分だけ寄せ、チーム値 = init + (チームR - 全体平均) x scale。
    最後に、チーム値の平均が「QP全勝相当(base)」になるようそろえる(成績の取れないチームは base)。"""
    import statistics
    from bs4 import BeautifulSoup
    ko, sp = cfg["kickoff"], cfg.get("stats_prior", {"scale": 2000, "shrink": 150})
    notes = []
    pool = {}  # player id -> [sum(R*n), n]
    for eid in ko.get("events", []):
        try:
            st = BeautifulSoup(vb.fetch_html(f"https://www.vlr.gg/event/stats/{eid}/"), "html.parser")
        except Exception as e:  # noqa: BLE001
            notes.append(f"Kickoff: 2026統計 {eid} 取得失敗 ({type(e).__name__})")
            continue
        for tr in st.select("table.st-table tbody tr"):
            a, r_td, n_td = tr.select_one("a[href^='/player/']"), tr.select_one('td[data-col="rating"]'), tr.select_one('td[data-col="rnd"]')
            if not (a and r_td and n_td):
                continue
            try:
                r, n = float(r_td.get_text(strip=True)), int(n_td.get_text(strip=True))
            except ValueError:
                continue
            acc = pool.setdefault(a["href"].split("/")[2], [0.0, 0])
            acc[0], acc[1] = acc[0] + r * n, acc[1] + n
    stat = {i: (w / n, n) for i, (w, n) in pool.items() if n > 0}
    try:  # Tier 2 の成績も、Tier 1 の基準へ補正して足す(QP側の初期値と同じ扱い)
        p_all, _m1 = pool_with_tier2(cfg, notes)
        if T2_FIT:
            stat = {i: v for i, v in p_all.items() if v[1] > 0}
    except Exception as e:  # noqa: BLE001
        notes.append(f"Kickoff: Tier 2 補正に失敗 ({type(e).__name__})")
    if not stat:
        return notes + ["Kickoff: 2026選手統計なし(全チーム QP全勝相当)"]
    mean = sum(r * n for r, n in stat.values()) / sum(n for _, n in stat.values())
    links = {}
    for eid in list(ko.get("events", [])) + list(ko.get("link_events", [])) + [e["id"] for e in cfg.get("events", []) if not e.get("offseason")]:  # 2026イベントのチーム一覧からチームページを引く
        try:
            eh = BeautifulSoup(vb.fetch_html(vb.event_url(eid).replace("/matches", "")), "html.parser")
            for a in eh.select("a.event-team-name"):
                if a.get("href", "").startswith("/team/"):
                    links.setdefault(nkey(" ".join(a.get_text().split())), a["href"])
        except Exception:  # noqa: BLE001
            continue
    for reg in ["north-america", "europe", "brazil", "asia-pacific", "japan", "china", "mena", "oceania", "latin-america", "korea"]:
        try:
            rk = BeautifulSoup(vb.fetch_html(f"https://www.vlr.gg/rankings/{reg}"), "html.parser")
            for a in rk.select("a.rank-item-team"):
                nm = re.split(r"\s+#\w+", " ".join(a.get_text(" ", strip=True).split()))[0]
                links.setdefault(nkey(nm), a["href"])
        except Exception:  # noqa: BLE001
            continue
    vals = {}
    kteams = list(ko["teams"])
    uni = []  # Kickoff 以外(QP・CQ側)で選手成績から作った初期値のチーム: Kickoff直接と同じ式・同じ平均・同じ底上げで作り直す(1回だけ)
    if cfg.get("unify_players"):
        kn = {nkey(t) for t in kteams}
        uni = [t for t, v in priors.items() if v.get("source") == "players" and not v.get("unified") and nkey(t) not in kn]
    for team in kteams + uni:
        href = links.get(nkey(team))
        if not href:
            notes.append(f"Kickoff: {team} VLRチームページ不明(QP全勝相当)")
            continue
        try:
            tp = BeautifulSoup(vb.fetch_html("https://www.vlr.gg" + href), "html.parser")
        except Exception:  # noqa: BLE001
            continue
        ids = []
        for it in tp.select("div.team-roster-item"):
            txt = it.get_text(" ", strip=True).lower()
            if set(txt.split()) & {"sub", "coach", "manager", "analyst", "inactive"}:
                continue
            a = it.select_one("a[href^='/player/']")
            if a:
                ids.append(a["href"].split("/")[2])
        got = []
        for i in ids[:5]:
            if i in stat:
                got.append(stat[i])
                notes.append(f"Kickoff内訳: {team} 選手{i} 2026成績 R={stat[i][0]:.2f} ({stat[i][1]}R)")
            else:  # 2026年のVCT大会に出ていない選手: 個人ページの直近90日(無ければ通算)で代用(ラウンドは上限300)
                x = player_page_stat(i, PCACHE) or player_page_stat(i, PCACHE, "all")  # 直近90日が無ければ通算
                if x:
                    r_ = x[0]
                    if T2_FIT:  # 個人ページはTier 2など弱い相手の成績を含むので、Tier 2 と同じ補正で Tier 1 の基準へ下げる
                        r_ = T2_FIT[0] + T2_FIT[1] * r_
                    got.append((r_, min(x[1], 300)))
                    notes.append(f"Kickoff内訳: {team} 選手{i} 個人ページ R={x[0]:.2f}→{r_:.2f} ({min(x[1], 300)}R)")
        if not got:
            notes.append(f"Kickoff: {team} 2026統計なし(ロスター{len(ids)}人, QP全勝相当)")
            continue
        adj = [((r * n + mean * sp["shrink"]) / (n + sp["shrink"]), n) for r, n in got]
        tr_ = sum(a * n for a, n in adj) / sum(n for _, n in adj)
        vals[team] = (cfg["params"]["init"] + (tr_ - mean) * sp["scale"], len(got), sum(n for _, n in got), len(ids) >= 5 and len(got) == 5)
    if vals:
        # 平均のそろえ方は成績が取れた全チームで計算し、反映するのは5人そろったチームだけ
        shift = base - statistics.mean(v[0] for t, v in vals.items() if t in ko["teams"])  # 底上げは Kickoff 直接の平均でそろえ、QP・CQ側にも同じ値を足す
        have = {nkey(t): t for t in priors}
        for team in uni:
            if team in vals and vals[team][3]:
                v, k, rn, _ = vals[team]
                old_v = priors[team]["prior"]
                priors[team] = {**priors[team], "prior": round(v + shift, 1), "unified": True}
                notes.append(f"統一: {team} 初期値 {old_v} → {round(v + shift, 1)} (選手{k}/5人, {rn}R)")
            else:
                priors[team] = {**priors[team], "unified": True}  # 取れなかったチームも毎回やり直さない
                notes.append(f"統一: {team} は選手5人分の成績が取れず従来の値のまま")
        for team, (v, k, rn, full) in vals.items():
            if team in uni:
                continue
            if not full:
                notes.append(f"Kickoff: {team} 選手{k}/5人のため反映せず(QP全勝相当)")
                continue
            key = have.get(nkey(team), team)
            priors[key] = {"prior": round(v + shift, 1), "event": "Kickoff直接(2026選手成績)", "source": "kickoff"}
            notes.append(f"Kickoff: {team} 初期値 {round(v + shift, 1)} (選手{k}/5人, {rn}R)")
    return notes


def main() -> int:
    selftest = "--selftest" in sys.argv
    priors = load("tests/rating_priors_selftest.json" if selftest else "rating_priors.json", {})
    ROUNDS.update(load("rating_rounds.json", {}))
    BO.update(load("rating_bo.json", {}))
    now = dt.datetime.now(dt.timezone.utc)
    ko = CFG.get("kickoff")
    if ko and not selftest:  # Kickoff 直接参加: 「QP を全勝した場合」と同じ値(init から n 連勝・2-0・平均相手)
        r, prm = float(PRM["init"]), PRM
        for g in range(int(ko["wins"])):
            km = prm["k"] * (prm["boost1"] if g < prm["games1"] else prm["boost2"] if g < prm["games2"] else 1.0)
            r += km * (1 - 1 / (1 + 10 ** (-(r - prm["init"]) / prm["div"])))
        have = {nkey(t): t for t in priors}
        for name in ko["teams"]:
            old = have.get(nkey(name))
            if old is None or priors[old].get("source") in ("provisional", "kickoff"):  # kickoff は毎回作り直す
                priors[old or name] = {"prior": round(r, 1), "event": "Kickoff直接", "source": "kickoff"}
        if ko.get("events"):
            print("\n".join(kickoff_player_priors(CFG, priors, r)))
    disc_notes = [] if selftest else discover_events(CFG)
    print("\n".join(disc_notes))
    if selftest:
        matches, notes = sample_matches(), ["selftest"]
        prior_notes = []
    else:
        matches, notes = fetch_matches(CFG)
        prior_notes = stats_priors(CFG, priors, {nkey(x) for m in matches for x in (m["a"], m["b"])})
        print("\n".join(prior_notes))
    if not selftest and CFG.get("predict_events"):  # Kickoff など、これから行われる大会の試合(勝率予想だけに使う)
        _, pn = fetch_matches(dict(CFG, events=CFG["predict_events"]), only_upcoming=True)
        notes += pn
    region_of = {}
    if not selftest:
        ev_region = {e["label"]: e.get("group", e["label"]) for e in CFG["events"]}  # 予選ごと(NA QP, Brazil QP, ...)を1つの「地域」として扱う
        for t, v in priors.items():
            if ev_region.get(v.get("event")):
                region_of[nkey(t)] = ev_region[v["event"]]
        for reg, names in CFG.get("kickoff_regions", {}).items():
            for t in names:
                region_of[nkey(t)] = reg
    base_off = {}
    if not selftest and CFG.get("region_strength"):
        RL, RS, team_group, sn = league_strength(CFG)
        notes += sn
        for t in priors:  # Kickoff直接などのチームも、国で決めた細かい地域のグループに入れる
            k = nkey(t)
            if region_of.get(k) in (None, "Americas", "EMEA", "Pacific", "China") and team_group.get(k):
                region_of[k] = team_group[k]
        for g, lg in LEAGUE_OF_GROUP.items():
            base_off[g] = RL.get(lg, 0.0) + RS.get(g, 0.0)
        for lg in RL:  # 国が分からないチームは、リーグ全体の値
            base_off.setdefault(lg, RL[lg])
    teams, log, unknown = replay(matches, priors, PRM, region_of, base_off)
    if getattr(replay, "region_offsets", None):
        notes.append("地域補正: " + ", ".join(f"{k} {v:+.1f}" for k, v in sorted(replay.region_offsets.items())))
    shift = 0.0
    if not selftest and PRM.get("normalize_mean") and teams:  # 全チームの平均を常に基準値(10000)にそろえる
        shift = float(PRM["init"]) - sum(t["rating"] for t in teams.values()) / len(teams)
        for t in teams.values():
            t["rating"] += shift
            t["init"] += shift
        notes.append(f"平均を {PRM['init']} にそろえる補正: {shift:+.1f}")
    if selftest:
        exp = json.load(open(P("tests", "rating_expected.json"), encoding="utf8"))
        bad = [(t, round(teams[t]["rating"], 1), v) for t, v in exp.items() if abs(teams[t]["rating"] - v) > 0.6]
        print(f"selftest: {len(exp)} teams, {len(log)} matches, mismatches={len(bad)}", bad[:5])
        out_dir = P("out")
        os.makedirs(out_dir, exist_ok=True)
        open(os.path.join(out_dir, "rating_selftest.html"), "w", encoding="utf8").write(build_page(teams, log, {}, now, notes, unknown))
        return 1 if bad or len(log) != 52 else 0
    if not matches:
        print("no finished matches fetched; leaving the page unchanged")
        return 0
    today = now.astimezone(JST).date().isoformat()
    # レートの推移は、毎回「今の方式」で過去の日ごとに計算し直す(方式を変えても過去の履歴が古い計算のまま残らない)
    import copy
    hist = {}
    try:
        days = sorted({m["start"].astimezone(JST).date() for m in matches})
        d0, d1 = days[0], now.astimezone(JST).date() - dt.timedelta(days=1)
        saved = getattr(replay, "region_offsets", None)
        d_ = d0
        while d_ <= d1:
            cut = dt.datetime.combine(d_ + dt.timedelta(days=1), dt.time(0, 0), tzinfo=JST)
            ms = [m for m in matches if m["start"] < cut]
            tm, _, _ = replay(ms, copy.deepcopy(priors), PRM, region_of, base_off)
            if tm:
                sh = float(PRM["init"]) - sum(t["rating"] for t in tm.values()) / len(tm) if PRM.get("normalize_mean") else 0.0
                hist[d_.isoformat()] = {t["team"]: round(t["rating"] + sh, 1) for t in tm.values()}
            d_ += dt.timedelta(days=1)
        replay.region_offsets = saved
    except Exception as e:  # 失敗しても更新は止めない(従来の保存済み履歴を使う)
        print("履歴の再計算に失敗:", e)
        hist = load("rating_history.json", {})
    before = [d for d in sorted(hist) if d < today]
    prev = hist[before[-1]] if before else {}
    if prev and PRM.get("normalize_mean"):  # 過去の履歴も同じ基準(平均=基準値)にそろえて、順位変動・増減を比べられるようにする
        pm = sum(prev.values()) / len(prev)
        prev = {k: v + float(PRM["init"]) - pm for k, v in prev.items()}
    # 増減は今週(日曜と月曜の間で区切る)の合計: 直前の日曜日以前の最後の履歴(無ければいちばん古い履歴)と比べる。そのチームがまだ履歴に無い日は、現れた最初の日から
    global PREVW
    td_ = now.astimezone(JST).date()  # 週の区切りは日曜日と月曜日の間(基準は直前の日曜日の終わり)
    wk = (td_ - dt.timedelta(days=((td_.weekday() + 1) % 7) or 7)).isoformat()
    cand = [d for d in sorted(hist) if d <= wk] or sorted(hist)[:1]
    PREVW = {}
    if cand:
        days = [d for d in sorted(hist) if d >= cand[-1] and d < today]
        for d in days:
            h_ = hist[d]
            hm = sum(h_.values()) / len(h_) if h_ else 0
            for k_, v_ in h_.items():
                if k_ not in PREVW:
                    PREVW[k_] = v_ + (float(PRM["init"]) - hm if PRM.get("normalize_mean") else 0)
    notes += fetch_auto_logos(list(teams))
    global RESULTS
    RESULTS = fetch_placements(list(teams))
    global HIST, FAST
    HIST = hist
    # QP/OQ(予選)の試合が試合中、または今日(日本時間)まだ終わっていない日は、更新を15分ごとにする
    td0 = now.astimezone(JST).date()
    FAST = any((m["live"] or m["start"].astimezone(JST).date() == td0) for m in ALLM
               if not m["done"] and re.search(CFG.get("fast_pattern", r"\bQP\b|\bOQ\b|Qualifier"), m["ev"]))
    open(P("fast_mode.txt"), "w").write("1" if FAST else "0")
    for m in ALLM:  # 予選の試合の状態(確認用ログ)
        if re.search(r"SEA QP|Japan QP", m["ev"]):
            print("  QP試合:", m["ev"], m["stage"], m["a"], "vs", m["b"], m["start"].astimezone(JST).strftime("%m/%d %H:%M"), "終了" if m["done"] else ("LIVE" if m["live"] else "予定"), f'{m["sa"]}-{m["sb"]}')
    page = build_page(teams, log, prev, now, notes, unknown)
    os.makedirs(P("docs", "rating"), exist_ok=True)
    open(P("docs", "rating", "index.html"), "w", encoding="utf8").write(page)
    order = sorted(teams.values(), key=lambda t: -t["rating"])
    json.dump([{k: (round(v, 1) if isinstance(v, float) else v) for k, v in t.items()} for t in order],
              open(P("docs", "rating", "rating.json"), "w", encoding="utf8"), ensure_ascii=False, indent=1)
    json.dump(UPC_OUT, open(P("docs", "rating", "upcoming.json"), "w", encoding="utf8"), ensure_ascii=False, indent=1)
    with open(P("docs", "rating", "rating.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["rank", "team", "event", "rating", "initial", "wins", "losses", "map_wins", "map_losses"])
        for i, t in enumerate(order, 1):
            w.writerow([i, t["team"], t["event"], round(t["rating"]), round(t["init"]), t["w"], t["l"], t["mw"], t["ml"]])
    hist[today] = {t["team"]: round(t["rating"], 1) for t in order}
    for d in sorted(hist)[:-60]:
        del hist[d]
    json.dump(hist, open(P("rating_history.json"), "w", encoding="utf8"), ensure_ascii=False)
    if not selftest:
        json.dump(ROUNDS, open(P("rating_rounds.json"), "w", encoding="utf8"), separators=(",", ":"))
        json.dump(BO, open(P("rating_bo.json"), "w", encoding="utf8"), separators=(",", ":"))
    if unknown or ko or prior_notes:  # keep them listed on the next run as provisional teams
        json.dump(priors, open(P("rating_priors.json"), "w", encoding="utf8"), ensure_ascii=False, indent=1)
    print("\n".join(notes), f"\nteams={len(teams)} matches={len(log)} unknown={unknown} missing_logos={sorted(t for t in vr.MISSING if not os.path.exists(P('logos_auto', auto_name(t) + '.png')))}", sep="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
