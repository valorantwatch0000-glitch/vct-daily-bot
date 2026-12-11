#!/usr/bin/env python3
"""VCT daily poster.

Reads match results / schedule from a VLR.gg event "matches" page and creates
Typefully drafts (scheduled posts) for X.

Safe by default: nothing is created unless LIVE=1. Without it the script only
prints what it parsed and what it WOULD post (dry run).

Environment variables
  TYPEFULLY_API_KEY  Typefully v2 API key (needed only when LIVE=1 or to de-duplicate)
  SOCIAL_SET_ID      Typefully social set id (number)
  ANALYZE            "1" = only print when matches start (JST) and the best day-boundary hour; posts nothing
  DAY_START          Hour (JST, 0-23) the "match day" starts. Default 0. Results/schedule are posted just after it.
  EVENTS             Events to cover, one per line: "3166 | VCT China 2026: Threshold" (id, optional name)
  PANDASCORE_TOKEN   PandaScore API token (free "Fixtures" plan). Matches come from PandaScore; the old VLR.gg reader
                     runs only with SOURCE=vlr. EVENT_FILTER is then matched against "league serie tournament".
  EVENT_FILTER       Regex; also cover every ongoing/upcoming event on vlr.gg/events whose title matches, e.g. "VCT 2027|Open Qualifier"
  EVENT_URL          (old way) a single VLR.gg event matches page
  LIVE               "1" to really create drafts. Anything else = dry run.
  SCHEDULE_AT        Local (JST) time for the "today's schedule" post, default 01:30
  RESULTS_AT         Local (JST) time for the results post, default 01:00
  NOW_JST            Override "now" for testing, e.g. "2026-10-22 00:10"
  DAY                Override the results day (YYYY-MM-DD) for testing
  HTML_FILE          Parse a saved HTML file instead of downloading (testing)
  VLR_TZ             Time zone VLR.gg shows times in when the page has no UTC stamps (default America/New_York, as seen on the live page)
  COMBINE            "1" = put results and the day's schedule into one thread (one draft) instead of two posts
  IMAGES             "0" to disable table images (text only). Default: images on.
  IMG_DIR            Where images are written (default ./out)
  CHROMIUM_PATH      Optional path to a Chromium binary for Playwright
"""
import datetime as dt
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
UTC = dt.timezone.utc
UA = "Mozilla/5.0 (compatible; vct-daily-bot/0.1; personal use)"
WEEKDAY = "月火水木金土日"
HASHTAGS = "#VALORANT #VCT"
X_LIMIT = 280  # weighted length for a non-premium X account


class ParseError(Exception):
    pass


class NoMatches(ParseError):
    """The event page has no matches (yet). Normal for events that have not been scheduled."""


@dataclass
class Match:
    start: dt.datetime  # aware, UTC
    a: str
    b: str
    sa: int | None
    sb: int | None
    live: bool
    stage: str
    event: str = ""

    @property
    def done(self) -> bool:
        return self.sa is not None and self.sb is not None and not self.live

    @property
    def jst_date(self) -> dt.date:
        return self.start.astimezone(JST).date()

    @property
    def jst_time(self) -> str:
        return self.start.astimezone(JST).strftime("%H:%M")


def is_tbd(name: str) -> bool:
    return name.strip().upper() in ("", "TBD")


# ----------------------------------------------------------------- parsing
def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _score(s: str):
    s = _clean(s)
    return int(s) if s.isdigit() else None


def _start_time(item, tz) -> dt.datetime | None:
    """Start time (aware UTC). Prefers data-utc-ts; otherwise date header + time text in VLR_TZ."""
    el = item.select_one("[data-utc-ts]")
    if el:
        try:
            return dt.datetime.strptime(el["data-utc-ts"].strip(), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
        except ValueError:
            pass
    t_el = item.select_one(".match-item-time")
    # nearest preceding text that looks like a date header, e.g. "Wed, October 21st"
    label_txt = item.find_previous(string=re.compile(r"(Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s+[A-Z][a-z]+\s+\d{1,2}"))
    if not t_el or not label_txt:
        return None
    ttxt = _clean(t_el.get_text(" "))
    m = re.search(r"(\d{1,2}:\d{2})\s*([AaPp][Mm])?", ttxt)
    # "Tue, October 20, 2026" / "Wed, October 21st": month, day, optional year
    d = re.search(r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s+([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(\d{4}))?",
                  _clean(str(label_txt)))
    if not m or not d:
        return None
    try:
        tm = dt.datetime.strptime(m.group(1) + (" " + m.group(2).upper() if m.group(2) else ""),
                                  "%I:%M %p" if m.group(2) else "%H:%M")
        month = dt.datetime.strptime(d.group(1)[:3], "%b").month
    except ValueError:
        return None
    today = dt.datetime.now(tz).date()
    best = None
    for y in ([int(d.group(3))] if d.group(3) else [today.year - 1, today.year, today.year + 1]):  # year from header, else closest to today
        try:
            cand = dt.date(y, month, int(d.group(2)))
        except ValueError:
            continue
        if best is None or abs((cand - today).days) < abs((best - today).days):
            best = cand
    if best is None:
        return None
    return dt.datetime.combine(best, tm.time(), tzinfo=tz).astimezone(UTC)


def parse_matches(html: str, tz: ZoneInfo | None = None) -> list[Match]:
    """Parse VLR.gg event matches page.

    NOTE: written from knowledge of VLR's markup (a.match-item, .match-item-vs-team,
    data-utc-ts) and NOT yet verified against the live page. Run a dry run first.
    """
    from bs4 import BeautifulSoup

    tz = tz or ZoneInfo(os.environ.get("VLR_TZ") or "America/New_York")
    soup = BeautifulSoup(html, "html.parser")
    out: list[Match] = []
    for item in soup.select("a.match-item"):
        teams = item.select(".match-item-vs-team")
        if len(teams) < 2:
            continue
        names, scores = [], []
        for t in teams[:2]:
            n = t.select_one(".match-item-vs-team-name")
            names.append(_clean(n.get_text(" ")) if n else "")
            sc = t.select_one(".match-item-vs-team-score")
            scores.append(_score(sc.get_text()) if sc else None)
        start = _start_time(item, tz)
        if start is None:
            snippet = _clean(str(item))[:1200]
            href = item.get("href") or ""
            i = html.find(href) if href else -1
            before = _clean(html[max(0, i - 900):i]) if i > 0 else ""
            raise ParseError(f"no start time found for {names[0]} vs {names[1]}\n"
                             f"--- HTML just BEFORE this item (send this to Claude) ---\n{before}\n"
                             f"--- HTML of this item ---\n{snippet}\n--- end ---")
        eta = item.select_one(".match-item-eta")
        live = bool(eta and "live" in eta.get_text().lower())
        stage_el = item.select_one(".match-item-event")
        out.append(Match(start, names[0], names[1], scores[0], scores[1], live, _clean(stage_el.get_text(" ")) if stage_el else ""))
    if not out:
        raise NoMatches("no matches found (not scheduled yet, or the page layout changed / the request was blocked)")
    return out


TZ_ABBR = {"EDT": "America/New_York", "EST": "America/New_York", "CDT": "America/Chicago", "CST": "America/Chicago",
           "MDT": "America/Denver", "MST": "America/Denver", "PDT": "America/Los_Angeles", "PST": "America/Los_Angeles",
           "UTC": "UTC", "GMT": "Europe/London", "BST": "Europe/London", "CET": "Europe/Berlin", "CEST": "Europe/Berlin",
           "JST": "Asia/Tokyo", "KST": "Asia/Seoul"}


def tz_from_text(text: str) -> ZoneInfo | None:
    """Find a time like '12:00 AM EDT' and return the matching zone."""
    m = re.search(r"\d{1,2}:\d{2}\s*[AaPp][Mm]\s+([A-Z]{2,5})\b", text)
    if m and m.group(1) in TZ_ABBR:
        return ZoneInfo(TZ_ABBR[m.group(1)])
    return None


def detect_tz(event_html: str) -> ZoneInfo | None:
    """VLR.gg shows times in the visitor's time zone (varies by server location). The match page
    prints the zone next to the time (e.g. '12:00 AM EDT'), so read it from the first match."""
    from bs4 import BeautifulSoup

    a = BeautifulSoup(event_html, "html.parser").select_one("a.match-item")
    if not a or not a.get("href"):
        return None
    import requests

    r = requests.get("https://www.vlr.gg" + a["href"], headers={"User-Agent": UA, "Accept-Language": "en"}, timeout=30)
    if r.status_code != 200:
        return None
    from bs4 import BeautifulSoup as BS

    return tz_from_text(BS(r.text, "html.parser").get_text(" "))


_TZ_DONE = False
_TZ_CANDIDATES = ["America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles", "America/Phoenix", "UTC", "Europe/London", "Europe/Berlin", "Asia/Tokyo"]


def _guess_vlr_tz(html: str) -> str | None:
    """VLR.gg shows times in a zone chosen from the visitor's IP (it changes between GitHub runners).
    The event page carries both the UTC stamp (data-utc-ts) and the displayed text, so the zone can be read off them."""
    from zoneinfo import ZoneInfo

    pairs = re.findall(r'data-utc-ts="(\d{9,11})"[^>]*>\s*<div>\s*(?:<span></span>)?\s*(\d{1,2}:\d{2} [ap]m), ([A-Z][a-z]{2} \d{1,2})', html)
    if not pairs:
        return None
    for name in _TZ_CANDIDATES:
        z = ZoneInfo(name)
        ok = 0
        for ts, tm, day in pairs[:12]:
            t = dt.datetime.fromtimestamp(int(ts), z)
            if t.strftime("%I:%M %p").lstrip("0").lower() == tm and t.strftime("%b %d").replace(" 0", " ") == day:
                ok += 1
        if ok == len(pairs[:12]):
            return name
    return None


def _calibrate_tz(url: str, html: str) -> None:
    global _TZ_DONE
    if _TZ_DONE or os.environ.get("VLR_TZ"):
        return
    import requests

    name = _guess_vlr_tz(html)
    if not name:
        m = re.search(r"/event/(?:matches/)?(\d+)", url)
        if m:
            try:
                r = requests.get(f"https://www.vlr.gg/event/{m.group(1)}/", headers={"User-Agent": UA, "Accept-Language": "en"}, timeout=30)
                name = _guess_vlr_tz(r.text) if r.status_code == 200 else None
            except Exception:  # noqa: BLE001
                name = None
    if name:
        os.environ["VLR_TZ"] = name
        _TZ_DONE = True
        print("VLR time zone:", name)


def fetch_html(url: str) -> str:
    import requests

    r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "en"}, timeout=30)
    if r.status_code != 200:
        raise ParseError(f"VLR.gg returned HTTP {r.status_code}")
    _calibrate_tz(url, r.text)
    return r.text


# ----------------------------------------------------------------- texts

# ----------------------------------------------------------------- open-stage reduction
_FAMOUS: set | None = None


def _fkey(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower()) or name.strip().lower()


def famous_keys() -> set:
    """famous.json = teams worth naming when they lose in the early open rounds (made from the logo board)."""
    global _FAMOUS
    if _FAMOUS is None:
        try:
            _FAMOUS = {_fkey(n) for n in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "famous.json"), encoding="utf-8"))}
        except Exception:
            _FAMOUS = set()
    return _FAMOUS


def is_famous(name: str) -> bool:
    k = _fkey(name)
    fk = famous_keys()
    return k in fk or any(len(x) >= 5 and len(k) >= 5 and (k.startswith(x) or x.startswith(k)) for x in fk)


OPEN_RE = r"Open|Qualifier|\bQ[1-9]\b"
LATE_RE = r"Playoff|Swiss|Round of (32|16|8|4)\b|Quarter|Semi|Final|Upper|Lower|Decider|Last Chance|Group|Kickoff Stage"


def is_early_open(m: Match) -> bool:
    """Early open-qualifier round (before the best 32): names come from PandaScore, tune with PS_OPEN / PS_LATE."""
    text = f"{m.event} {m.stage}"
    return bool(re.search(os.environ.get("PS_OPEN") or OPEN_RE, text, re.I)) and not re.search(os.environ.get("PS_LATE") or LATE_RE, text, re.I)


def reduce_open(done: list[Match]) -> tuple[list[Match], int]:
    """Early open rounds: keep only matches a famous team lost; return (matches to show, how many were left out)."""
    keep, hidden = [], 0
    for m in done:
        if not is_early_open(m):
            keep.append(m)
            continue
        loser = m.b if (m.sa or 0) > (m.sb or 0) else m.a
        if m.sa != m.sb and is_famous(loser):
            keep.append(m)
        else:
            hidden += 1
    return keep, hidden

def wlen(s: str) -> int:
    """Approximate X weighted length: CJK / full-width characters count double."""
    n = 0
    for ch in s:
        o = ord(ch)
        n += 1 if (o <= 0x10FF or 0x2000 <= o <= 0x200D or 0x2010 <= o <= 0x201F or 0x2032 <= o <= 0x2037) else 2
    return n


def split_posts(head: str, lines: list[str], foot: str) -> list[str]:
    """Build one post, or split into a thread when over the X limit."""
    full = "\n".join([head, "", *lines, "", foot]).strip()
    if wlen(full) <= X_LIMIT:
        return [full]
    posts, cur = [], [head, ""]
    for ln in lines:
        trial = "\n".join(cur + [ln])
        if wlen(trial) > X_LIMIT - wlen("\n" + foot) and len(cur) > 2:
            posts.append("\n".join(cur).strip())
            cur = [ln]
        else:
            cur.append(ln)
    cur += ["", foot]
    posts.append("\n".join(cur).strip())
    return posts


def md(d: dt.date) -> str:
    return f"{d.month}/{d.day}({WEEKDAY[d.weekday()]})"


def groups(ms: list[Match]) -> list[tuple[str, list[Match]]]:
    """Matches grouped by event (order of first appearance), each sorted by start time."""
    order: list[str] = []
    for m in sorted(ms, key=lambda m: m.start):
        if m.event not in order:
            order.append(m.event)
    return [(e, sorted([m for m in ms if m.event == e], key=lambda m: m.start)) for e in order]


def event_name(ms: list[Match]) -> str:
    """Event name when all matches belong to one event, else ''."""
    names = {m.event for m in ms}
    return names.pop() if len(names) == 1 else ""


def _lines(ms: list[Match], fmt) -> list[str]:
    gs = groups(ms)
    if len(gs) == 1:
        return [fmt(m) for m in gs[0][1]]
    out: list[str] = []
    for name, g in gs:
        out.append(f"■ {name}")
        out += [fmt(m) for m in g]
    return out


def results_posts(day: dt.date, done: list[Match], partial: bool, hidden: int = 0) -> list[str]:
    lines = _lines(done, lambda m: f"{m.a} {m.sa}-{m.sb} {m.b}")
    foot = ("※一部の試合は結果待ちです\n" if partial else "") + (f"※ほか{hidden}試合の結果は省略\n" if hidden else "") + HASHTAGS
    return split_posts(f"【{md(day)} 結果】{event_name(done)}", lines, foot)


def day_word(day: dt.date, today: dt.date | None) -> str:
    """"本日" / "明日" / plain date; today=None keeps the old behaviour ("本日")."""
    if today is None or day == today:
        return f"本日 {md(day)}"
    if day == today + dt.timedelta(days=1):
        return f"明日 {md(day)}"
    return md(day)


def schedule_posts(day: dt.date, ms: list[Match], today: dt.date | None = None) -> list[str]:
    lines = _lines(ms, lambda m: f"{m.jst_time} {m.a if not is_tbd(m.a) else '未定'} vs {m.b if not is_tbd(m.b) else '未定'}")
    en = event_name(ms)
    dw = day_word(day, today)
    head = f"【{dw}の対戦予定】{en}(日本時間)" if en else f"【{dw}の対戦予定】(日本時間)"
    return split_posts(head, lines, "※時刻は変更になる場合があります\n" + HASHTAGS)


def _img_rows(ms: list[Match]) -> list[dict]:
    gs = groups(ms)
    rows: list[dict] = []
    for name, g in gs:
        if len(gs) > 1:
            rows.append({"section": name})
        rows += [{"time": m.jst_time, "a": m.a if not is_tbd(m.a) else "TBD", "b": m.b if not is_tbd(m.b) else "TBD",
                  "sa": m.sa if m.done else None, "sb": m.sb if m.done else None} for m in g]
    return rows


def results_image(day: dt.date, done: list[Match], partial: bool, hidden: int = 0) -> dict:
    return {"kicker": (event_name(done) or "VALORANT").upper(), "title": f"{md(day)} 結果",
            "sub": "時刻は日本時間(JST)",
            "foot": " / ".join(x for x in ("一部の試合は結果待ちです" if partial else "", f"ほか{hidden}試合の結果は省略" if hidden else "") if x),
            "rows": _img_rows(done)}


def schedule_image(day: dt.date, ms: list[Match], today: dt.date | None = None) -> dict:
    return {"kicker": (event_name(ms) or "VALORANT").upper(), "title": (f"{md(day)} 本日の対戦" if today is None or day == today else f"{md(day)} 明日の対戦" if day == today + dt.timedelta(days=1) else f"{md(day)} の対戦"),
            "sub": "時刻は日本時間(JST)", "pending_label": "VS",
            "foot": "時刻は変更になる場合があります", "rows": _img_rows(ms)}


# ----------------------------------------------------------------- planning
@dataclass
class Action:
    key: str
    title: str
    posts: list[str]
    publish_at: dt.datetime
    image: dict | None = None  # table spec for vct_render; attached to the first post
    more_images: list = field(default_factory=list)  # [(post_index, spec)] for later posts


def at_time(d: dt.date, hhmm: str) -> dt.datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return dt.datetime(d.year, d.month, d.day, h, m, tzinfo=JST)


def gday(m: Match, cut: int = 0) -> dt.date:
    """Which "match day" a match belongs to when the day starts at `cut`:00 JST."""
    return (m.start.astimezone(JST) - dt.timedelta(hours=cut)).date()


def build_plan(ms: list[Match], now: dt.datetime, day: dt.date, results_at="01:00", schedule_at="01:30", cut: int = 0) -> list[Action]:
    """Decide what to post. `now` and the returned times are JST-aware.

    - results of `day`: when all of its matches are finished -> post (at RESULTS_AT next day).
      On the "final" run (JST hour >= 1) post whatever is finished.
    - schedule of `day + 1`: post at SCHEDULE_AT (next day).
    """
    actions: list[Action] = []
    final = (now - dt.timedelta(hours=cut)).hour >= 1
    nxt = day + dt.timedelta(days=1)
    soon = now + dt.timedelta(minutes=5)

    todays = [m for m in ms if gday(m, cut) == day and not is_tbd(m.a) and not is_tbd(m.b)]
    done = [m for m in todays if m.done]
    if todays and done:
        all_done = len(done) == len(todays)
        shown, hidden = reduce_open(done)  # early open rounds: only famous-team losses are listed, the rest is counted
        if (all_done or final) and shown:
            when = max(at_time(nxt, results_at), soon) if all_done else soon
            shown = sorted(shown, key=lambda m: m.start)
            actions.append(Action(f"[bot:results:{day}]", f"{md(day)} 結果 [bot:results:{day}]",
                                  results_posts(day, shown, not all_done, hidden), when,
                                  results_image(day, shown, not all_done, hidden)))

    tomorrow = [m for m in ms if gday(m, cut) == nxt and not (is_tbd(m.a) and is_tbd(m.b))]
    if tomorrow:
        when = max(at_time(nxt, schedule_at), soon)
        actions.append(Action(f"[bot:schedule:{nxt}]", f"{md(nxt)} 対戦予定 [bot:schedule:{nxt}]",
                              schedule_posts(nxt, tomorrow), when, schedule_image(nxt, tomorrow)))
    # Always post the results first, then the schedule: if both would go out at the same minute (or the
    # schedule earlier), push the schedule 2 minutes after the results.
    res = [a for a in actions if ":results:" in a.key]
    sch = [a for a in actions if ":schedule:" in a.key]
    if res and sch and sch[0].publish_at <= res[0].publish_at:
        sch[0].publish_at = res[0].publish_at + dt.timedelta(minutes=2)
    return actions


def combine_plan(plan: list[Action]) -> list[Action]:
    """Put the results post(s) and the schedule post(s) into ONE thread (one draft), results first."""
    res = [a for a in plan if ":results:" in a.key]
    sch = [a for a in plan if ":schedule:" in a.key]
    if not res or not sch:
        return plan
    r, c = res[0], sch[0]
    merged = Action(key=r.key, title=f"{r.title} {c.key}", posts=r.posts + c.posts, publish_at=r.publish_at,
                    image=r.image, more_images=[(len(r.posts), c.image)] if c.image else [])
    return [merged]


# ----------------------------------------------------------------- Typefully
class Typefully:
    BASE = "https://api.typefully.com/v2"

    def __init__(self, key: str, social_set: str):
        import requests

        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {key}"
        self.sid = social_set

    def titles(self) -> list[str]:
        r = self.s.get(f"{self.BASE}/social-sets/{self.sid}/drafts", params={"limit": 50}, timeout=30)
        r.raise_for_status()
        return [d.get("draft_title") or "" for d in r.json().get("results", [])]

    def upload_image(self, path: str, alt: str = "") -> str:
        """Upload a PNG via Typefully's presigned URL and wait until it is ready. Returns media_id."""
        import time

        import requests

        name = os.path.basename(path)
        body = {"file_name": name}
        if alt:
            body["alt_text"] = alt[:1000]
        r = self.s.post(f"{self.BASE}/social-sets/{self.sid}/media/upload", json=body, timeout=30)
        r.raise_for_status()
        info = r.json()
        media_id, url = info["media_id"], info["upload_url"]
        # Raw bytes only; no extra headers (they would break the S3 signature).
        with open(path, "rb") as f:
            up = requests.put(url, data=f.read(), timeout=120)
        if up.status_code not in (200, 204):
            raise RuntimeError(f"image upload failed: HTTP {up.status_code} {up.text[:200]}")
        for _ in range(30):
            g = self.s.get(f"{self.BASE}/social-sets/{self.sid}/media/{media_id}", timeout=30)
            g.raise_for_status()
            st = g.json().get("status")
            if st == "ready":
                return media_id
            if st == "failed":
                raise RuntimeError(f"media failed: {g.json().get('error_reason')}")
            time.sleep(2)
        raise RuntimeError("media did not become ready in time")

    def create(self, a: Action, media: dict[int, str] | None = None):
        posts = [{"text": t} for t in a.posts]
        for idx, mid in (media or {}).items():
            posts[idx]["media_ids"] = [mid]
        body = {
            "draft_title": a.title,
            "platforms": {"x": {"enabled": True, "posts": posts}},
            "publish_at": a.publish_at.isoformat(),
        }
        r = self.s.post(f"{self.BASE}/social-sets/{self.sid}/drafts", json=body, timeout=30)
        r.raise_for_status()
        return r.json()


# ----------------------------------------------------------------- analysis
def analyze(ms: list[Match], dur_h: float = 3.5) -> None:
    """Print when matches start (JST) and which day-boundary hour splits the fewest matches."""
    real = [m for m in ms if not (is_tbd(m.a) and is_tbd(m.b))]
    if not real:
        print("no matches to analyze")
        return
    hrs = [(m.start.astimezone(JST).hour + m.start.astimezone(JST).minute / 60) for m in real]
    days = len({m.jst_date for m in real})
    print(f"\n== analysis: {len(real)} matches on {days} days (match length assumed {dur_h}h) ==")
    print("start hour (JST): number of matches starting")
    for h in range(24):
        n = sum(1 for t in hrs if int(t) == h)
        print(f"  {h:02d}:00  {'#' * n if n < 60 else '#' * 60 + '+'} {n}")
    cost = {}
    for b in range(24):
        cost[b] = sum(1 for t in hrs if 0 < (b - t) % 24 < dur_h)  # boundary falls while the match is on
    print("\nmatches that would be split by a day boundary at HH:00 (fewer is better):")
    for b, c in sorted(cost.items(), key=lambda kv: (kv[1], kv[0]))[:6]:
        print(f"  {b:02d}:00  split={c} ({c * 100 // len(real)}%)")
    best = min(cost.values())
    ok = [b for b, c in cost.items() if c == best]
    print(f"\nbest boundary hour(s): {', '.join(f'{b:02d}:00' for b in ok)}  (DAY_START = hour number)")


# ----------------------------------------------------------------- events
def event_url(eid: str) -> str:
    return f"https://www.vlr.gg/event/matches/{eid}/?series_id=all&group=all"


def parse_events(env) -> list[tuple[str, str]]:
    """EVENTS: one event per line (or ';'): '3166' or '3166 | name' or a VLR event URL.
    Falls back to the old EVENT_URL / EVENT_NAME."""
    raw = env.get("EVENTS", "").strip()
    out: list[tuple[str, str]] = []
    for part in re.split(r"[\n;]+", raw):
        part = part.strip()
        if not part:
            continue
        ref, _, name = part.partition("|")
        m = re.search(r"(\d+)", ref)
        if m:
            out.append((m.group(1), name.strip()))
    if not out:
        m = re.search(r"/event(?:/matches)?/(\d+)", env.get("EVENT_URL", ""))
        out = [(m.group(1) if m else "event", env.get("EVENT_NAME", ""))]
    return out


def discover_events(html: str, pattern: str) -> list[tuple[str, str]]:
    """Events listed on https://www.vlr.gg/events (ongoing + upcoming) whose title matches `pattern` (regex, case-insensitive)."""
    from bs4 import BeautifulSoup

    rx = re.compile(pattern, re.I)
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for a in BeautifulSoup(html, "html.parser").select("a[href]"):
        m = re.match(r"^/event/(\d+)(?:/|$)", a["href"])
        if not m or m.group(1) in seen:
            continue
        t = a.select_one(".event-item-title") or a.select_one(".wf-title")
        title = _clean(t.get_text(" ")) if t else _clean(a.get_text(" ")).split(" Status")[0][:120]
        if title and rx.search(title):
            seen.add(m.group(1))
            out.append((m.group(1), title))
    return out


def page_title(html: str) -> str:
    from bs4 import BeautifulSoup

    h = BeautifulSoup(html, "html.parser").select_one("h1")
    return _clean(h.get_text(" ")) if h else ""



# ----------------------------------------------------------------- PandaScore source
PS_BASE = "https://api.pandascore.co"


def parse_ps_matches(rows: list, pattern: str = "", exclude: str = "") -> list[Match]:
    """PandaScore match objects -> Match. `pattern` (regex) filters on "league serie tournament"."""
    out: list[Match] = []
    seen = set()
    for r in rows:
        if r.get("id") in seen or r.get("status") in ("canceled", "postponed"):
            continue
        seen.add(r.get("id"))
        league = (r.get("league") or {}).get("name") or ""
        serie = (r.get("serie") or {}).get("full_name") or (r.get("serie") or {}).get("name") or ""
        tour = (r.get("tournament") or {}).get("name") or ""
        label = _clean(f"{league} {serie}")
        if pattern and not re.search(pattern, f"{league} {serie} {tour}", re.I):
            continue
        if exclude and re.search(exclude, f"{league} {serie} {tour}", re.I):
            continue
        t = r.get("begin_at") or r.get("scheduled_at")
        if not t:
            continue
        try:
            start = dt.datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone(UTC)
        except ValueError:
            continue
        opp = [(o.get("opponent") or {}) for o in (r.get("opponents") or [])]
        names = [o.get("name") or "TBD" for o in opp] + ["TBD", "TBD"]
        ids = [o.get("id") for o in opp]
        live = r.get("status") == "running"
        sa = sb = None
        if r.get("status") in ("finished", "running"):
            sc = {x.get("team_id"): x.get("score") for x in (r.get("results") or [])}
            if len(ids) == 2 and all(i in sc for i in ids):
                sa, sb = sc[ids[0]], sc[ids[1]]
        out.append(Match(start, names[0], names[1], sa, sb, live, tour, label or league))
    return out


def fetch_pandascore(token: str, now: dt.datetime, pattern: str = "", exclude: str = "") -> tuple[list[Match], list[str]]:
    """Past + running + upcoming VALORANT matches around `now` (free "Fixtures" plan endpoints only)."""
    import requests

    lo = (now - dt.timedelta(days=4)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    hi = (now + dt.timedelta(days=4)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows: list = []
    for path in ("past", "running", "upcoming"):
        params = {"page[size]": 100, "sort": "begin_at"}
        if path != "running":
            params["range[begin_at]"] = f"{lo},{hi}"
        r = requests.get(f"{PS_BASE}/valorant/matches/{path}", params=params,
                         headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}, timeout=30)
        if r.status_code != 200:
            raise ParseError(f"PandaScore /{path} returned HTTP {r.status_code}: {r.text[:200]}")
        rows += r.json()
        time.sleep(0.5)
    leagues = sorted({_clean(f"{(x.get('league') or {}).get('name', '')} {(x.get('serie') or {}).get('full_name') or (x.get('serie') or {}).get('name', '')}") for x in rows})
    return parse_ps_matches(rows, pattern, exclude), leagues

# ----------------------------------------------------------------- main
def main() -> int:
    env = os.environ
    if "--selftest" in sys.argv:
        return selftest()
    now_txt = re.sub(r"\s+", " ", (env.get("NOW_JST") or "").replace("T", " ")).strip()  # tolerate stray spaces
    now = (dt.datetime.strptime(now_txt, "%Y-%m-%d %H:%M").replace(tzinfo=JST) if now_txt else dt.datetime.now(JST))
    live = env.get("LIVE") == "1"

    use_ps = env.get("SOURCE", "") != "vlr"  # VLR.gg is read only when SOURCE=vlr is set explicitly (its terms forbid bots)
    if use_ps and not env.get("PANDASCORE_TOKEN"):
        print("ERROR: PANDASCORE_TOKEN is not set (GitHub: Settings > Secrets and variables > Actions > Secrets). Nothing fetched, nothing posted.", file=sys.stderr)
        return 2
    events = [] if use_ps else (parse_events(env) if (env.get("EVENTS", "").strip() or not env.get("EVENT_FILTER")) else [])
    if env.get("EVENT_FILTER") and not use_ps:
        try:
            found = discover_events(fetch_html("https://www.vlr.gg/events"), env["EVENT_FILTER"])
        except Exception as e:
            print(f"WARNING: could not read the VLR event list ({e!r})", file=sys.stderr)
            found = []
        known = {i for i, _ in events}
        events += [(i, n) for i, n in found if i not in known]
        print(f"events found by EVENT_FILTER={env['EVENT_FILTER']!r}: {found}")
    print(f"events: {[(i, n) for i, n in events]}")
    tz = ZoneInfo(env["VLR_TZ"]) if env.get("VLR_TZ") else None
    cut = int(env.get("DAY_START") or "0")
    day = dt.date.fromisoformat(env["DAY"]) if env.get("DAY") else (now - dt.timedelta(hours=cut)).date() - dt.timedelta(days=1)
    all_ms: list[Match] = []
    failed = False
    if use_ps:
        try:
            # EVENTS used to name VLR event ids; PandaScore has no such ids, so events already running
            # under EVENTS (e.g. Threshold) are matched by name too: PS_EXTRA (regex), default "Threshold".
            pat = "|".join(x for x in (env.get("EVENT_FILTER", ""), env.get("PS_EXTRA", "Threshold")) if x)
            all_ms, seen_events = fetch_pandascore(env["PANDASCORE_TOKEN"], now, pat, env.get("PS_EXCLUDE", "Game Changers|Streamers Battle"))
            print(f"PandaScore: events seen in the window: {seen_events}")
            print(f"PandaScore: {len(all_ms)} matches kept (EVENT_FILTER={env.get('EVENT_FILTER', '')!r})")
            for m in sorted(all_ms, key=lambda m: m.start):
                st = "LIVE" if m.live else ("done" if m.done else "upcoming")
                sc = f"{m.sa}-{m.sb}" if m.sa is not None else "-"
                print(f"  {m.jst_date} {m.jst_time} JST  {m.a} vs {m.b}  [{st}] {sc}  {m.event} / {m.stage}")
        except Exception as e:
            print(f"PANDASCORE ERROR: {e!r}", file=sys.stderr)
            failed = True
    for eid, ename in ([] if use_ps else events):
        try:
            if env.get("HTML_FILE"):
                html = open(env["HTML_FILE"], encoding="utf-8").read()
            else:
                if all_ms or failed or eid != events[0][0]:
                    time.sleep(1.5)  # be polite to vlr.gg when many events are covered
                html = fetch_html(event_url(eid))
                if tz is None:
                    try:
                        tz = detect_tz(html)
                    except Exception as e:
                        print(f"WARNING: could not detect VLR time zone ({e!r})", file=sys.stderr)
            print(f"\n===== event {eid} =====  VLR time zone: {tz or 'default (America/New_York)'}")
            ms = parse_matches(html, tz)
        except NoMatches as e:
            print(f"event {eid}: {e}")  # not an error: many events are listed before their matches exist
            continue
        except ParseError as e:
            print(f"PARSE ERROR (event {eid}): {e}", file=sys.stderr)
            failed = True
            continue
        name = ename or page_title(html) or f"VLR event {eid}"
        for m in ms:
            m.event = name
        print(f"{name}: parsed {len(ms)} matches")
        for m in sorted(ms, key=lambda m: m.start):
            st = "LIVE" if m.live else ("done" if m.done else "upcoming")
            sc = f"{m.sa}-{m.sb}" if m.sa is not None else "-"
            print(f"  {m.jst_date} {m.jst_time} JST  {m.a} vs {m.b}  [{st}] {sc}  {m.stage}")
        all_ms += ms
    if env.get("ANALYZE") == "1":
        for name in dict.fromkeys(m.event for m in all_ms):
            analyze([m for m in all_ms if m.event == name])
        if len({m.event for m in all_ms}) > 1:
            print("\n######## ALL EVENTS TOGETHER ########")
            analyze(all_ms)
        return 2 if failed else 0
    print(f"\nnow={now:%Y-%m-%d %H:%M} JST  day starts {cut:02d}:00 JST  results_day={day}  live={live}")
    if not all_ms:
        print("no matches.")
        return 2 if failed else 0
    plan = build_plan(all_ms, now, day, env.get("RESULTS_AT") or f"{(cut + 1) % 24:02d}:00",
                      env.get("SCHEDULE_AT") or f"{cut % 24:02d}:30", cut)
    if not plan:
        print("nothing to post.")
        return 2 if failed else 0

    api = None
    existing: list[str] = []
    if env.get("TYPEFULLY_API_KEY") and env.get("SOCIAL_SET_ID"):
        api = Typefully(env["TYPEFULLY_API_KEY"], env["SOCIAL_SET_ID"])
        existing = api.titles()
    if env.get("COMBINE") == "1":
        # combine only what is not already posted (e.g. the schedule may have been created by an earlier run)
        fresh = [a for a in plan if not any(a.key in t for t in existing)]
        plan = combine_plan(fresh) + [a for a in plan if a not in fresh]

    for a in plan:
        dup = any(a.key in t for t in existing)
        print(f"\n--- {a.title}  publish_at={a.publish_at:%Y-%m-%d %H:%M} JST  {'(already exists, skip)' if dup else ''}")
        for i, t in enumerate(a.posts, 1):
            print(f"[post {i}/{len(a.posts)}  weighted_len={wlen(t)}]\n{t}\n")
        if dup:
            continue
        imgs: dict[int, str] = {}  # post index -> png path
        todo = ([(0, a.image)] if a.image else []) + list(a.more_images)
        if todo and env.get("IMAGES") != "0":
            from vct_render import render_png

            for idx, spec in todo:
                try:
                    safe = re.sub(r"[^0-9A-Za-z]+", "_", a.key).strip("_")
                    imgs[idx] = render_png(spec, os.path.join(env.get("IMG_DIR", "out"), f"{safe}_{idx}.png"))
                    print("image:", imgs[idx], "-> post", idx + 1)
                except Exception as e:  # never block the text post because of the image
                    print(f"WARNING: could not render image ({e!r}); that post is text only", file=sys.stderr)
        if live:
            if not api:
                raise SystemExit("LIVE=1 needs TYPEFULLY_API_KEY and SOCIAL_SET_ID")
            media: dict[int, str] = {}
            for idx, path in imgs.items():
                try:
                    media[idx] = api.upload_image(path, alt=a.posts[idx].split("\n")[0])
                except Exception as e:
                    print(f"WARNING: image upload failed ({e!r}); that post is text only", file=sys.stderr)
            res = api.create(a, media)
            print("created draft id:", res.get("id"), "status:", res.get("status"), "images:", len(media))
        else:
            print("(dry run: not created)")
    try:
        from vct_render import MISSING

        if MISSING:
            print("\nteams drawn WITHOUT a logo (put <team name>.png in the logos folder):", ", ".join(sorted(MISSING)))
    except Exception:
        pass
    return 2 if failed else 0


# ----------------------------------------------------------------- self test
def selftest() -> int:
    def M(day, hhmm, a, b, sa=None, sb=None, live=False):
        h, m = (int(x) for x in hhmm.split(":"))
        start = dt.datetime(day.year, day.month, day.day, h, m, tzinfo=JST).astimezone(UTC)
        return Match(start, a, b, sa, sb, live, "Round of 12")

    d = dt.date(2026, 10, 21)
    n = d + dt.timedelta(days=1)
    ms = [M(d, "13:00", "Wolves Esports", "A Team", 2, 0), M(d, "15:20", "Any Questions Gaming", "World Sports Invictus Gaming", 2, 0),
          M(d, "18:00", "Unsettled Resentment", "Octagonal Disposition Gaming", 2, 1), M(d, "20:00", "Dragon Ranger Gaming", "Rare Atom"),
          M(n, "18:00", "KeepBest Gaming", "Wolves Esports"), M(n, "20:00", "Nova Esports", "Any Questions Gaming"),
          M(n + dt.timedelta(days=1), "18:00", "Titan Esports Club", "TBD")]
    # 00:10, one match unfinished -> no results post, only the schedule post
    p = build_plan(ms, dt.datetime(2026, 10, 22, 0, 10, tzinfo=JST), d)
    assert [a.key for a in p] == [f"[bot:schedule:{n}]"], p
    # 01:05 (final run), one unfinished -> partial results + schedule
    p = build_plan(ms, dt.datetime(2026, 10, 22, 1, 5, tzinfo=JST), d)
    assert [a.key for a in p] == [f"[bot:results:{d}]", f"[bot:schedule:{n}]"], p
    assert "結果待ち" in p[0].posts[-1]
    assert "Dragon Ranger" not in "".join(p[0].posts)
    # 00:10, all finished -> results at 01:00 + schedule at 01:30
    ms[3] = M(d, "20:00", "Dragon Ranger Gaming", "Rare Atom", 0, 2)
    p = build_plan(ms, dt.datetime(2026, 10, 22, 0, 10, tzinfo=JST), d)
    assert [a.key for a in p] == [f"[bot:results:{d}]", f"[bot:schedule:{n}]"], p
    assert p[0].publish_at == dt.datetime(2026, 10, 22, 1, 0, tzinfo=JST)
    assert p[1].publish_at == dt.datetime(2026, 10, 22, 1, 30, tzinfo=JST)
    assert "結果待ち" not in "".join(p[0].posts)
    # live match is not "done"
    assert not M(d, "20:00", "a", "b", 1, 0, live=True).done
    # TBD handled in schedule text
    t = schedule_posts(n + dt.timedelta(days=1), [ms[-1]])
    assert "未定" in "".join(t)
    # long text splits into a thread under the limit
    many = [M(d, "10:00", f"Team Number {i}", f"Opponent Number {i}", 2, 0) for i in range(12)]
    tp = results_posts(d, many, False)
    assert len(tp) > 1 and all(wlen(x) <= X_LIMIT for x in tp), [wlen(x) for x in tp]
    # every planned post carries an image spec; HTML builds without a browser
    from vct_render import build_html

    assert all(a.image and a.image["rows"] for a in p)
    page = build_html(p[0].image)
    assert "Wolves Esports" in page and "2 - 0" in page and "data:image/png" in page, "logo/score missing"
    assert "結果" in build_html(p[0].image)
    # fallback parser: date header + local time text
    os.environ["VLR_TZ"] = "Asia/Tokyo"
    fb = """<div class="wf-label mod-large">Wed, October 21</div>
    <a class="match-item"><div class="match-item-time">1:00 PM</div>
    <div class="match-item-vs-team"><div class="match-item-vs-team-name">Wolves Esports</div><div class="match-item-vs-team-score">2</div></div>
    <div class="match-item-vs-team"><div class="match-item-vs-team-name">A Team</div><div class="match-item-vs-team-score">0</div></div></a>"""
    fm = parse_matches(fb)
    assert fm[0].jst_time == "13:00" and fm[0].jst_date.month == 10 and fm[0].done, fm
    del os.environ["VLR_TZ"]
    rows = [{"id": 1, "status": "finished", "begin_at": "2026-11-05T08:00:00Z", "league": {"name": "VCT EMEA"}, "serie": {"full_name": "Kickoff 2027"},
             "tournament": {"name": "Group A"}, "opponents": [{"opponent": {"id": 10, "name": "Team Liquid"}}, {"opponent": {"id": 11, "name": "Fnatic"}}],
             "results": [{"team_id": 10, "score": 2}, {"team_id": 11, "score": 1}]},
            {"id": 2, "status": "not_started", "scheduled_at": "2026-11-06T11:00:00Z", "league": {"name": "VCT EMEA"}, "serie": {"name": "Kickoff"},
             "opponents": [{"opponent": {"id": 10, "name": "Team Liquid"}}], "results": []},
            {"id": 3, "status": "canceled", "begin_at": "2026-11-06T12:00:00Z", "league": {"name": "X"}, "serie": {}, "opponents": [], "results": []},
            {"id": 4, "status": "finished", "begin_at": "2026-11-05T08:00:00Z", "league": {"name": "Other League"}, "serie": {}, "opponents": [], "results": []}]
    ex = parse_ps_matches(rows, "VCT", "Kickoff 2027")  # row 1 is excluded by its serie name, row 2 (serie "Kickoff") stays
    assert [(m.a, m.b) for m in ex] == [("Team Liquid", "TBD")], ex
    pm = parse_ps_matches(rows, "VCT")
    assert [(m.a, m.b, m.sa, m.sb, m.done) for m in pm] == [("Team Liquid", "Fnatic", 2, 1, True), ("Team Liquid", "TBD", None, None, False)], pm
    assert pm[0].event == "VCT EMEA Kickoff 2027" and pm[1].start.hour == 11
    mm = lambda a, b, sa, sb, ev, st="": Match(dt.datetime(2026, 11, 5, 9, 0, tzinfo=UTC), a, b, sa, sb, False, st, ev)
    o = [mm("Unknown FC", "Team Liquid", 2, 0, "VCT EMEA Kickoff 2027: EU Q1", "Round of 128"),  # famous loser -> shown
         mm("Foo", "Bar", 2, 1, "VCT EMEA Kickoff 2027: EU Q1", "Round of 128"),  # nobody famous -> hidden
         mm("Fnatic", "Team Heretics", 2, 1, "VCT EMEA Kickoff 2027: EU Q1", "Round of 32"),  # best 32 -> always shown
         mm("Fnatic", "Gentle Mates", 2, 0, "VCT EMEA Kickoff 2027", "Group A")]  # not an open round
    sh, hd = reduce_open(o)
    assert (len(sh), hd) == (3, 1) and sh[0].a == "Unknown FC", (sh, hd)
    assert "ほか1試合" in results_posts(dt.date(2026, 11, 5), sh, False, 1)[0] and "ほか1試合" in results_image(dt.date(2026, 11, 5), sh, False, 1)["foot"]
    assert parse_events({"EVENTS": "3166 | VCT China 2026: Threshold\n2500\nhttps://www.vlr.gg/event/matches/99/x/"}) == [("3166", "VCT China 2026: Threshold"), ("2500", ""), ("99", "")]
    assert parse_events({"EVENT_URL": "https://www.vlr.gg/event/matches/3166/a/?x=1", "EVENT_NAME": "N"}) == [("3166", "N")]
    live_fb = """<div class="wf-label mod-large"> Tue, October 20, 2026 </div> <div class="wf-card"> <a class="wf-module-item match-item mod-color mod-first" href="/777944/x"> <div class="match-item-time"> 10:00 PM </div> <div class="match-item-vs"> <div class="match-item-vs-team mod-winner"> <div class="match-item-vs-team-name"> <div class="text-of"> <span class="flag mod-cn"></span> Wolves Esports </div> </div> <div class="match-item-vs-team-score sp-mask mod-dash"> 2 </div> </div> <div class="match-item-vs-team"> <div class="match-item-vs-team-name"> <div class="text-of"> A Team </div> </div> <div class="match-item-vs-team-score sp-mask mod-dash"> 0 </div> </div> </div> <div class="match-item-eta"> <div class="ml mod-completed"> <div class="ml-status">Completed</div> </div> </div> </a> </div>"""
    lm = parse_matches(live_fb, ZoneInfo("America/Denver"))[0]
    assert (lm.jst_date, lm.jst_time, lm.sa, lm.sb, lm.done) == (dt.date(2026, 10, 21), "13:00", 2, 0, True), lm
    dh = """<a class="wf-card mod-flex event-item" href="/event/3167/vct-2027-emea-kickoff-mena-qualifier"><div class="event-item-title">VCT 2027: EMEA Kickoff - MENA Qualifier</div></a>
    <a class="wf-card event-item" href="/event/3161/x"><div class="event-item-title">Valorant Masters Seoul 2027</div></a>
    <a class="wf-card event-item" href="/event/3167/vct-2027-emea-kickoff-mena-qualifier"><div class="event-item-title">VCT 2027: EMEA Kickoff - MENA Qualifier</div></a>"""
    assert discover_events(dh, "VCT 2027|Open Qualifier") == [("3167", "VCT 2027: EMEA Kickoff - MENA Qualifier")]
    cp = combine_plan(p)
    assert len(cp) == 1 and len(cp[0].posts) == len(p[0].posts) + len(p[1].posts) and cp[0].more_images[0][0] == len(p[0].posts)
    assert p[1].key in cp[0].title and p[0].key in cp[0].title
    assert str(tz_from_text("Wednesday, October 21 12:00 AM EDT")) == "America/New_York"
    assert str(tz_from_text("x 9:00 PM PDT y")) == "America/Los_Angeles"
    # same match seen from a Pacific-time server gives the same JST time
    pf = fb.replace("1:00 PM", "9:00 PM").replace("Wed, October 21", "Tue, October 20")
    assert parse_matches(pf, ZoneInfo("America/Los_Angeles"))[0].jst_time == "13:00"
    assert parse_matches(pf, ZoneInfo("America/Los_Angeles"))[0].jst_date.day == 21
    print("selftest OK")
    for a in p:
        print("\n", a.title, a.publish_at.strftime("%m/%d %H:%M"))
        print("\n".join(a.posts))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ParseError as e:
        print("PARSE ERROR:", e, file=sys.stderr)
        sys.exit(2)
