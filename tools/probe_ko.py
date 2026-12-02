import sys,re; sys.path.insert(0,'.')
import vct_bot as vb
from bs4 import BeautifulSoup
def S(u): return BeautifulSoup(vb.fetch_html(u),"html.parser")
r=S("https://www.vlr.gg/rankings")
regs=sorted({a['href'] for a in r.select("a[href^='/rankings/']")})
print("REGS",regs)
want=["KRÜ","All Gamers","Crazy Raccoon","Gen.G","T1","GAM","MIBR","Bilibili","Weibo"]
for h in regs:
    try: s=S("https://www.vlr.gg"+h)
    except Exception as e: print("ERR",h); continue
    names=[(" ".join(a.get_text(' ',strip=True).split())[:30],a['href']) for a in s.select("a.rank-item-team")]
    print("N",h,len(names),[x for x in names if any(w in x[0] for w in want)])
for tid in ["/team/2/mibr"]:
    pass
