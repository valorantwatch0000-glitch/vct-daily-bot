import sys
sys.path.insert(0,'.')
import vct_bot as vb
from bs4 import BeautifulSoup
eid="3206"
st=BeautifulSoup(vb.fetch_html(f"https://www.vlr.gg/event/stats/{eid}/"),"html.parser")
stat={}
for tr in st.select("table.st-table tbody tr"):
    a=tr.select_one("a[href^='/player/']");r=tr.select_one('td[data-col="rating"]');n=tr.select_one('td[data-col="rnd"]');m=tr.select_one('td[data-col="maps"]')
    try: stat[a["href"].split("/")[2]]=(a.select_one(".st-pl-name").get_text(strip=True),float(r.get_text(strip=True)),int(n.get_text(strip=True)),int(m.get_text(strip=True)))
    except Exception: pass
tot=sum(v[2] for v in stat.values()); mean=sum(v[1]*v[2] for v in stat.values())/tot
print("MEAN",round(mean,4),"players",len(stat),"rounds",tot)
eh=BeautifulSoup(vb.fetch_html(f"https://www.vlr.gg/event/{eid}"),"html.parser")
for c in eh.select("div.event-team"):
    t=" ".join(c.select_one("a.event-team-name").get_text().split())
    if t not in ("GodLike Esports","Revenant XSpark"): continue
    ids=[x["href"].split("/")[2] for x in c.select("a.event-team-players-item")]
    print("TEAM",t)
    adj=[]
    for i in ids:
        if i in stat:
            nm,r,n,mp=stat[i]; a=(r*n+mean*150)/(n+150); adj.append((a,n)); print("P",nm,"R",r,"rounds",n,"maps",mp,"adjR",round(a,3))
        else: print("P",i,"no stats")
    tr=sum(a*n for a,n in adj)/sum(n for _,n in adj)
    print("TEAMR",round(tr,4),"PRIOR",round(10000+(tr-mean)*2000,1))
