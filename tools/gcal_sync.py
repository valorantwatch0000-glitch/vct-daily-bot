#!/usr/bin/env python3
"""docs/rating/upcoming.json の試合を Google カレンダーに反映する(同じ開始時刻の試合は1件にまとめる)。
環境変数: GCAL_SA_JSON(サービスアカウントのJSON)、GCAL_CALENDAR_ID。どちらか無ければ何もしない。"""
import datetime as dt
import hashlib
import json
import os
import sys
import urllib.parse

PFX = "【VALO】"
COLOR = {"Americas": "10", "EMEA": "9", "Pacific": "6", "China": "11", "Other": "7", "Masters": "3", "Champions": "5", "Mixed": "8"}  # 色: Basil/Blueberry/Tangerine/Tomato/Peacock/Grape(Masters)/Banana(Champions)/Graphite(複数)
MIN = {1: 45, 3: 120, 5: 240}  # Bo1 / Bo3 / Bo5 の想定時間(分)
API = "https://www.googleapis.com/calendar/v3/calendars/"


def main():
    sa, cal = os.environ.get("GCAL_SA_JSON", "").strip(), os.environ.get("GCAL_CALENDAR_ID", "").strip()
    if not sa or not cal:
        print("gcal: secrets not set, skip")
        return 0
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account

    cred = service_account.Credentials.from_service_account_info(json.loads(sa), scopes=["https://www.googleapis.com/auth/calendar"])
    ses = AuthorizedSession(cred)
    base = API + urllib.parse.quote(cal, safe="") + "/events"
    ms = json.load(open(os.path.join(os.path.dirname(__file__), "..", "docs", "rating", "upcoming.json"), encoding="utf8"))
    groups: dict = {}
    seen = set()
    for m in ms:
        k = (m["start"], m["a"], m["b"])
        if k in seen:
            continue
        seen.add(k)
        groups.setdefault(m["start"], []).append(m)
    want = {}
    for st, v in groups.items():
        evs = []
        for m in v:
            e = m["ev"].replace("オフ: ", "")
            if e not in evs:
                evs.append(e)
        if len(v) == 1:
            title = f'{PFX}{evs[0]}: {v[0]["a"]} vs {v[0]["b"]}'
        else:
            title = f'{PFX}{evs[0]}{"ほか" if len(evs) > 1 else ""}({len(v)}試合)'
        desc = "\n".join(f'・{m["ev"]} {m["stage"]} (Bo{m.get("bo", 3)}): {m["a"]} vs {m["b"]}' + (" (LIVE)" if m.get("live") else "") for m in v)
        zs = {m.get("reg", "Other") for m in v}
        col = COLOR["Champions" if "Champions" in zs else "Masters" if "Masters" in zs else zs.pop() if len(zs) == 1 else "Mixed"]
        dur = dt.timedelta(minutes=max(MIN.get(m.get("bo", 3), 120) for m in v))
        t0 = dt.datetime.strptime(st, "%Y-%m-%dT%H:%M:%SZ")
        eid = "valo" + hashlib.sha1(st.encode()).hexdigest()[:24]
        want[eid] = {"id": eid, "summary": title, "description": desc,
                     "start": {"dateTime": st, "timeZone": "Asia/Tokyo"}, "end": {"dateTime": (t0 + dur).strftime("%Y-%m-%dT%H:%M:%SZ"), "timeZone": "Asia/Tokyo"},
                     "colorId": col, "extendedProperties": {"private": {"valo": "1"}}, "reminders": {"useDefault": True}}
    now = dt.datetime.now(dt.timezone.utc)
    r = ses.get(base, params={"q": PFX, "timeMin": (now - dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), "maxResults": 250, "singleEvents": "true"})
    r.raise_for_status()
    have = {}
    ins = upd = dele = 0
    for ev in r.json().get("items", []):
        if not (ev.get("summary") or "").startswith(PFX):
            continue
        eid = ev["id"]
        mark = (ev.get("extendedProperties", {}).get("private", {}) or {}).get("valo") == "1"
        st = dt.datetime.fromisoformat(ev["start"].get("dateTime", ev["start"].get("date")).replace("Z", "+00:00"))
        if eid in want:
            have[eid] = ev
        elif (not mark) or st > now:  # 手動で作った古い予定は消す。自動の予定は、これから始まるものだけ消す(終わった試合は残す)
            ses.delete(f"{base}/{eid}").raise_for_status()
            dele += 1
    for eid, body in want.items():
        ev = have.get(eid)
        if ev is None:
            r = ses.post(base, json=body)
            if r.status_code == 409:  # 以前消したIDは、更新して復活させる
                r = ses.put(f"{base}/{eid}", json=dict(body, status="confirmed"))
            r.raise_for_status()
            ins += 1
        elif (ev.get("summary") != body["summary"] or (ev.get("description") or "") != body["description"] or ev.get("colorId") != body["colorId"]
              or dt.datetime.fromisoformat(ev["end"]["dateTime"]) != dt.datetime.fromisoformat(body["end"]["dateTime"].replace("Z", "+00:00"))):
            ses.patch(f"{base}/{eid}", json={"summary": body["summary"], "description": body["description"], "end": body["end"], "colorId": body["colorId"]}).raise_for_status()
            upd += 1
    print(f"gcal: want={len(want)} insert={ins} update={upd} delete={dele}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
