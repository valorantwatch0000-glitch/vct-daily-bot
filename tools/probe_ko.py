import sys,re; sys.path.insert(0,'.')
import vct_bot as vb
from bs4 import BeautifulSoup
def S(u): return BeautifulSoup(vb.fetch_html(u),"html.parser")
seen={}
for u in ["https://www.vlr.gg/events/?tier=60","https://www.vlr.gg/events/?tier=60&page=2","https://www.vlr.gg/events/?tier=60&page=3","https://www.vlr.gg/vct-2026"]:
    try:
        s=S(u)
        for a in s.select("a[href^='/event/']"):
            t=" ".join(a.get_text(' ',strip=True).split())[:70]
            if '2026' in t: seen[a['href']]=t
    except Exception as e: print("ERR",u,e)
for k,v in seen.items(): print("EV",k,v)
# stats page for one finished event: row count and min rounds
