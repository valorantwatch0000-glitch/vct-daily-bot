import sys
sys.path.insert(0,'.')
import vct_bot as vb
from bs4 import BeautifulSoup
for eid in ["3211","3205"]:
    st=BeautifulSoup(vb.fetch_html(f"https://www.vlr.gg/event/stats/{eid}/"),"html.parser")
    rows=st.select("table.st-table tbody tr")
    ok={}
    for tr in rows:
        a=tr.select_one("a[href^='/player/']");r=tr.select_one('td[data-col="rating"]');n=tr.select_one('td[data-col="rnd"]')
        print("ROW",eid,a.get_text(" ",strip=True)[:25] if a else None,"|R=",repr(r.get_text(strip=True)) if r else None,"|rnd=",repr(n.get_text(strip=True)) if n else None) if len(ok)<3 else None
        ok[len(ok)]=1
    print("EVENT",eid,"rows",len(rows))
    eh=BeautifulSoup(vb.fetch_html(f"https://www.vlr.gg/event/{eid}"),"html.parser")
    cards=eh.select("div.event-team")
    print("CARDS",eid,len(cards))
    for c in cards:
        nm=c.select_one("a.event-team-name"); ps=c.select("a.event-team-players-item")
        if nm and any(k in nm.get_text() for k in ("Nongshim","ToBe","Not Outdone")):
            print("TEAM",nm.get_text(" ",strip=True),"players",[p.get("href") for p in ps])
