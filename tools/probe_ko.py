import sys,re,json; sys.path.insert(0,'.')
import vct_bot as vb
from bs4 import BeautifulSoup
def S(u): return BeautifulSoup(vb.fetch_html(u),"html.parser")
ko=json.load(open('rating_config.json'))['kickoff']
pool={}
for eid in ko['events']:
    st=S(f"https://www.vlr.gg/event/stats/{eid}/")
    for tr in st.select("table.st-table tbody tr"):
        a=tr.select_one("a[href^='/player/']"); n=tr.select_one('td[data-col="rnd"]')
        if a and n: pool.setdefault(a['href'].split('/')[2],0); pool[a['href'].split('/')[2]]+=int(n.get_text(strip=True) or 0)
def pg(pid,ts):
    s=S(f"https://www.vlr.gg/player/{pid}/?timespan={ts}")
    for tb in s.select("table.st-table"):
        hd=[th.get_text(' ',strip=True).lower() for th in tb.select("thead th")]
        if "rnd" in hd:
            tot=0
            for tr in tb.select("tbody tr"):
                td=[c.get_text(' ',strip=True) for c in tr.select("td")]
                try: tot+=int(td[hd.index("rnd")])
                except: pass
            return tot
    return None
for name,ids in {"SEN":[1265,11494,18796,2172,36560],"CR":[6672,6668,2615,13002,43064],"T1":[485,9,804,29833,4],"NRG":[11225,5132,796,11118]}.items():
    for i in ids:
        i=str(i); print("P",name,i,"pool",pool.get(i),"90d",pg(i,"90d"),"all",pg(i,"all"))
