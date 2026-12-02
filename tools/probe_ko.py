import sys,re; sys.path.insert(0,'.')
import vct_bot as vb
from bs4 import BeautifulSoup
def S(u): return BeautifulSoup(vb.fetch_html(u),"html.parser")
tm={}
for reg in ["north-america","europe","brazil","asia-pacific","korea","japan","latin-america","china","turkey","mena","oceania"]:
    try:
        s=S(f"https://www.vlr.gg/rankings/{reg}")
        n=0
        for a in s.select("a.rank-item-team"):
            nm=a.select_one(".ge-text") or a
            tm[" ".join(nm.get_text(' ',strip=True).split()[:6])]=a['href']; n+=1
        print("RANK",reg,n)
    except Exception as e: print("RANKERR",reg,e)
print("RANKSAMPLE",list(tm.items())[:6])
tid=next((v for k,v in tm.items() if 'Sentinels' in k),list(tm.values())[0])
t=S("https://www.vlr.gg"+tid)
for it in t.select("div.team-roster-item")[:12]:
    print("ROSTER", " ".join(it.get_text(' ',strip=True).split())[:80], it.select_one("a")['href'] if it.select_one("a") else None)
print("ROSTERHTML", str(t.select_one("div.team-roster-item"))[:500].replace("\n"," "))
base="https://www.vlr.gg/stats/?event_group_id=all&event_id=all&region=all&country=all&min_rounds=50&min_rating=0&agent=all&map_id=all&timespan=all"
for extra in ["", "&date_start=2026-01-01&date_end=2026-12-31"]:
    p=S(base+extra); rows=p.select("table.mod-stats tbody tr, table.st-table tbody tr")
    print("STATS",extra,len(rows), [" ".join(r.get_text(' ',strip=True).split())[:90] for r in rows[:2]])
    print("HEAD",[th.get_text(' ',strip=True) for th in p.select("thead th")][:14])
    print("ROW0", str(rows[0])[:700].replace("\n"," ") if rows else None)
