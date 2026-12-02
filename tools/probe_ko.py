import sys,re; sys.path.insert(0,'.')
import vct_bot as vb
from bs4 import BeautifulSoup
def S(u): return BeautifulSoup(vb.fetch_html(u),"html.parser")
for u in ["https://www.vlr.gg/events/?tier=60","https://www.vlr.gg/events/?tier=60&page=2"]:
    for a in S(u).select("a[href^='/event/']"):
        t=" ".join(a.get_text(' ',strip=True).split())[:70]
        if '2027' in t and 'Qualifier' not in t: print("EV27",a['href'],t)
t=S("https://www.vlr.gg/team/7386/mibr")
print("MIBR items",len(t.select("div.team-roster-item")), [" ".join(i.get_text(' ',strip=True).split())[:50] for i in t.select("div.team-roster-item")][:10])
