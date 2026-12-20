#!/usr/bin/env python3
"""試合開始の通知を Discord の Webhook に送る(GitHub Actions から30分/15分ごとに呼ばれる)。
環境変数 DISCORD_WEBHOOK_URL が無ければ何もしない。送った試合は discord_notified.json に記録して、二重に送らない。
対象: 開始の35分前〜開始10分後の試合(チーム未定の試合は除く)。同じ開始時刻の試合は1通にまとめる。"""
import datetime as dt
import json
import os
import sys
import urllib.request

ROOT = os.path.join(os.path.dirname(__file__), "..")
STATE = os.path.join(ROOT, "discord_notified.json")
JST = dt.timezone(dt.timedelta(hours=9))
EMOJI = {"Americas": "🟢", "EMEA": "🔵", "Pacific": "🟠", "China": "🔴", "Masters": "🟣", "Champions": "🟡"}
DIV = 2667.0
PRE, POST = 35, 10  # 分


def load(p, d):
    try:
        return json.load(open(p, encoding="utf8"))
    except Exception:
        return d


def main():
    url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not url:
        print("discord: webhook not set, skip")
        return 0
    now = dt.datetime.now(dt.timezone.utc)
    ups = load(os.path.join(ROOT, "docs", "rating", "upcoming.json"), [])
    rt = {r["team"]: r["rating"] for r in load(os.path.join(ROOT, "docs", "rating", "rating.json"), [])}
    sent = load(STATE, {})
    sent = {k: v for k, v in sent.items() if (now - dt.datetime.fromisoformat(v)).days < 3}
    groups = {}
    for m in ups:
        if "未定" in (m["a"], m["b"]):
            continue
        t0 = dt.datetime.strptime(m["start"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        mins = (t0 - now).total_seconds() / 60
        if not (-POST <= mins <= PRE):
            continue
        key = f'{m["start"]}|{m["a"]}|{m["b"]}'
        if key in sent:
            continue
        groups.setdefault(m["start"], []).append((key, m, t0))
    ok = 0
    for start, items in sorted(groups.items()):
        t0 = items[0][2]
        lines = []
        for key, m, _ in items:
            a, b = m["a"], m["b"]
            wp = ""
            if a in rt and b in rt:
                pa = 1 / (1 + 10 ** ((rt[b] - rt[a]) / DIV))
                wp = f" — 勝率予想 {a} {pa*100:.0f}% / {b} {(1-pa)*100:.0f}%"
            ev = m["ev"].replace("オフ: ", "")
            lines.append(f'{EMOJI.get(m.get("reg"), "⚪")} **{a} vs {b}** (Bo{m.get("bo", 3)})\n　{ev} {m.get("stage", "")}{wp}')
        mins = (t0 - now).total_seconds() / 60
        head = "🎮 まもなく開始" if mins > 2 else "🔴 試合開始"
        body = {"embeds": [{"title": f'{head}  {t0.astimezone(JST).strftime("%m/%d %H:%M")} JST', "description": "\n".join(lines), "color": 0xFF4655}]}
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "User-Agent": "valo-daily-bot"}, method="POST")
        try:
            urllib.request.urlopen(req, timeout=20).read()
            for key, _, _ in items:
                sent[key] = now.isoformat()
            ok += 1
        except Exception as e:
            print("discord: post failed", e)
    json.dump(sent, open(STATE, "w", encoding="utf8"), ensure_ascii=False, indent=0)
    print(f"discord: posted {ok} message(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
