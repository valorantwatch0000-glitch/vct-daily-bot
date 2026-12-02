import sys; sys.path.insert(0,'.')
import vct_bot as vb
from bs4 import BeautifulSoup
def S(u): return BeautifulSoup(vb.fetch_html(u),"html.parser")
s=S("https://www.vlr.gg/search/?q=Sentinels&type=teams")
print("SEARCH", [(a['href'],a.get_text(' ',strip=True)[:40]) for a in s.select("a[href^='/team/']")][:5])
tid=[a['href'] for a in s.select("a[href^='/team/']")][0]
t=S("https://www.vlr.gg"+tid)
for it in t.select("div.team-roster-item")[:12]:
    print("ROSTER", " ".join(it.get_text(' ',strip=True).split())[:80], it.select_one("a")['href'] if it.select_one("a") else None)
print("ROSTERHTML", str(t.select_one("div.team-roster-item"))[:600])
base="https://www.vlr.gg/stats/?event_group_id=all&event_id=all&region=all&country=all&min_rounds=50&min_rating=0&agent=all&map_id=all&timespan=all"
for extra in ["", "&date_start=2026-01-01&date_end=2026-12-31"]:
    p=S(base+extra); rows=p.select("table.mod-stats tbody tr, table.st-table tbody tr")
    print("STATS",extra,len(rows), [" ".join(r.get_text(' ',strip=True).split())[:90] for r in rows[:2]])
    print("HEAD",[th.get_text(' ',strip=True) for th in p.select("thead th")][:14])
    print("ROW0", str(rows[0])[:900] if rows else None)
