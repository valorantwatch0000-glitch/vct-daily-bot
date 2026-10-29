"""Make abbr.json: a short label (max 4 chars) for every team, with no two teams sharing one.
Usage: python3 tools/make_abbr.py teams.json   (teams.json = [[region, sub, team, group], ...], best groups first: P, T, N, C, D, Q, O)
Run it again after the team list grows; add manual fixes in abbr_manual.json ({"Team name": "ABC"}), which always win.
"""
import json, re, sys, os

ORDER = "PTNCDQO"


def words(name):
    return [w for w in (re.sub(r"[\W_]", "", x) for x in name.split()) if w]


def candidates(name):
    ws = words(name)
    if not ws:
        yield "?"
        return
    if len(ws) == 1:
        w = ws[0]
        yield w[:4]
        yield w[:3]
        if len(w) > 4:
            yield w[:2] + w[-2:]
            yield w[0] + w[-3:]
            yield w[:3] + w[-1]
        for i in range(2, 10):
            yield w[:3] + str(i)
        return
    ini = "".join(w[0] for w in ws[:4]).upper()
    yield ini
    a, b = ws[0], ws[1]
    yield (a[:2] + "".join(w[0] for w in ws[1:3])).upper()[:4]
    yield (a[:1] + b[:2] + "".join(w[0] for w in ws[2:3])).upper()[:4]
    yield (a[:2] + b[:2]).upper()
    yield (a[:3] + b[:1]).upper()
    yield (a[:1] + b[:3]).upper()
    yield (a[:3] + b[:1] + "").upper()
    for i in range(2, 10):
        yield (ini[:3] + str(i))[:4]


def main(path):
    teams = json.load(open(path, encoding="utf-8"))
    manual = {}
    mp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "abbr_manual.json")
    if os.path.exists(mp):
        manual = json.load(open(mp, encoding="utf-8"))
    teams = sorted(teams, key=lambda t: (ORDER.index(t[3]) if t[3] in ORDER else 99))
    used, out = set(), {}
    for n, v in manual.items():
        used.add(v.lower()); out[n] = v
    for _r, _s, name, _g in teams:
        if name in out:
            continue
        for c in candidates(name):
            c = c[:4]
            if c.lower() not in used:
                used.add(c.lower()); out[name] = c
                break
        else:
            raise SystemExit("no free label for " + name)
    json.dump(dict(sorted(out.items())), open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "abbr.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(len(out), "labels,", len({v.lower() for v in out.values()}), "unique")


if __name__ == "__main__":
    main(sys.argv[1])
