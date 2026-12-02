import sys,re; sys.path.insert(0,'.')
import vct_bot as vb
from bs4 import BeautifulSoup
def S(u): return BeautifulSoup(vb.fetch_html(u),"html.parser")
for u in ["https://www.vlr.gg/search/?q=Sentinels&type=teams","https://www.vlr.gg/search/?q=Sentinels"]:
    h=vb.fetch_html(u); print("SEARCHLEN",u,len(h)); print("SEARCHLINKS",re.findall(r'href="(/team/[^"]+)"',h)[:6])
ev=S("https://www.vlr.gg/events")
print("EVENTS",[(a['href'],a.get_text(' ',strip=True)[:60]) for a in ev.select("a[href^='/event/']") if 'Kickoff' in a.get_text() or '2027' in a.get_text()][:20])
