"""VLR のイベントページのブラケット(bk-cell)を読み、各試合の2つの枠に入りうるチームを候補で返す。
枠の表記: チーム名 / 「Winner of N」「Loser of N」(N=ブラケットの試合番号) / 「TBD」。"""
import datetime as dt
import re

CELL = re.compile(r'<div class="bk-cell[^"]*"([^>]*)>(.*?)(?=<div class="bk-cell|</div>\s*</div>\s*</div>\s*<script|\Z)', re.S)


def parse(html: str) -> list:
    labels = [(int(l), int(t), tx.strip()) for l, t, tx in re.findall(r'<div class="bk-label" style="left:\s*(\d+)px;\s*top:\s*(\d+)px[^"]*">([^<]*)</div>', html)]
    cells = []
    for m in CELL.finditer(html):
        attrs, body = m.group(1), m.group(2)
        if 'class="bk-item' not in body:
            continue
        num = re.search(r'<div class="bk-num">\s*(\d+)\s*</div>', body)
        href = re.search(r'<a class="bk-item[^"]*"[^>]*href="/(\d+)/', body)
        ts = re.search(r'data-utc-ts="(\d+)"', body)
        col = re.search(r'data-col="(\d+)"', attrs)
        top = re.search(r"top:\s*(\d+)px", attrs)
        slots = []
        for t in re.finditer(r'<div class="bk-team[ "][^>]*>(.*?)<div class="bk-team-score">\s*(\d*)', body, re.S):
            nm = re.search(r"<span>([^<]*)</span>", t.group(1))
            txt = (nm.group(1) if nm else "").strip()
            r = re.match(r"(Winner|Loser) of (\d+)$", txt)
            slots.append(dict(kind="ref", w=r.group(1) == "Winner", n=int(r.group(2))) if r else dict(kind="tbd") if txt in ("", "TBD") else dict(kind="team", name=txt, score=int(t.group(2)) if t.group(2) else None))
        if len(slots) != 2:
            continue
        left = re.search(r"left:\s*(\d+)px", attrs)
        lab = ""
        if left and top:
            ls = [(t_, tx) for l_, t_, tx in labels if l_ == int(left.group(1)) and t_ <= int(top.group(1))]
            lab = max(ls)[1] if ls else ""
        cells.append(dict(label=lab, num=int(num.group(1)) if num else None, mid=href.group(1) if href else None,
                          start=dt.datetime.fromtimestamp(int(ts.group(1)), dt.timezone.utc) if ts else None,
                          col=int(col.group(1)) if col else -1, top=int(top.group(1)) if top else 0, slots=slots))
    return cells


def candidates(cells: list, known, result=lambda mid: None) -> dict:
    """cells: parse() の結果。known(name) -> 正規化したチーム名 or None。
    戻り値: {セルの index: (a の候補集合, b の候補集合)}(どちらも空でないものだけ)"""
    by_num = {c["num"]: c for c in cells if c["num"] is not None}
    # 番号なしの TBD 枠: 前の列で同じ順番の試合の勝者(1対1)、または前の列の2試合ずつの勝者(2対1)から来るとみなす(曖昧なときは未解決)
    groups = {}
    for c in cells:
        groups.setdefault(c.get("label", ""), []).append(c)
    for v in groups.values():
        v.sort(key=lambda c: c["top"])
    memo = {}

    def slot_set(c, k, depth=0):
        s = c["slots"][k]
        if s["kind"] == "team":
            n = known(s["name"])
            return {n} if n else set()
        if s["kind"] == "ref":
            src = by_num.get(s["n"])
            return outcome(src, s["w"], depth + 1) if src else set()
        return set()  # 未定: 下で順番ルールで補う

    def outcome(c, win, depth=0):
        key = (id(c), win)
        if key in memo:
            return memo[key]
        memo[key] = set()  # 循環の保険
        if depth > 12:
            return set()
        a, b = fed_sets(c, depth)
        res = a | b
        r = result(c["mid"]) if c.get("mid") else None  # (aチーム名, bチーム名, aのマップ数, bのマップ数) 終了した試合だけ
        if r:
            ta, tb, sa, sb = known(r[0]), known(r[1]), r[2], r[3]
            if ta and tb and sa is not None and sb is not None and sa != sb:
                res = {ta if (sa > sb) == win else tb}
        memo[key] = res
        return res

    fed_memo = {}

    def fed_sets(c, depth=0):
        key = id(c)
        if key in fed_memo:
            return fed_memo[key]
        sets = [slot_set(c, 0, depth), slot_set(c, 1, depth)]
        tbd = [k for k in (0, 1) if c["slots"][k]["kind"] == "tbd"]
        mm = re.match(r"(Upper) Round (\d+)$", c.get("label", ""))
        if tbd and mm and int(mm.group(2)) > 1:  # 番号の無い未定の枠は Upper だけ、前のラウンドの勝者から来るとみなす(Middle・Lower は途中参加があるので使わない)
            col = groups.get(c["label"], [])
            prev = groups.get(f"Upper Round {int(mm.group(2)) - 1}", [])
            idx = col.index(c)
            if len(prev) == len(col) and len(tbd) == 1:
                sets[tbd[0]] = outcome(prev[idx], True, depth + 1)
            elif len(prev) == 2 * len(col) and len(tbd) == 2:
                sets[0] = outcome(prev[2 * idx], True, depth + 1)
                sets[1] = outcome(prev[2 * idx + 1], True, depth + 1)
        fed_memo[key] = (sets[0], sets[1])
        return fed_memo[key]

    out = {}
    for i, c in enumerate(cells):
        a, b = fed_sets(c)
        if a and b:
            out[i] = (a, b)
    return out
