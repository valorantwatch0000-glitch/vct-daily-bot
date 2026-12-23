"""一時的な調査用: VLR のイベントページのブラケット部分(Winner of / Loser of)のHTMLを debug_bracket.txt に書く。"""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vct_bot as vb

out = []
for eid in ("3181", "3176", "3178"):
    try:
        h = vb.fetch_html(f"https://www.vlr.gg/event/{eid}/")
    except Exception as e:  # noqa: BLE001
        out.append(f"== {eid} fetch error {e}")
        continue
    out.append(f"== {eid} len={len(h)}")
    for m in list(re.finditer(r"(Loser of|Winner of)", h))[:3]:
        out.append("-- " + h[max(0, m.start() - 1500): m.end() + 600].replace("\n", " "))
    i = h.find("Upper Round 2")
    out.append("== UR2 ctx: " + (h[max(0, i - 200): i + 1800].replace("\n", " ") if i >= 0 else "none"))
open("debug_bracket.txt", "w", encoding="utf8").write("\n".join(out))
print("\n".join(out)[:14000])
