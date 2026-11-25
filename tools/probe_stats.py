import re,sys
sys.path.insert(0,'.')
import vct_bot as vb
from bs4 import BeautifulSoup
for eid in ["3218","3177","3167","3206","3205","3207"]:
    url=f"https://www.vlr.gg/event/stats/{eid}/?exclude=&min_rounds=0&min_rating=0&agent=all&map_id=all"
    try:
        h=vb.fetch_html(url)
    except Exception as e:
        print(eid,"FAIL",e); continue
    s=BeautifulSoup(h,"html.parser")
    rows=s.select("table.wf-table tbody tr")
    print("EVENT",eid,"rows",len(rows))
    hd=[th.get_text(" ",strip=True) for th in s.select("table.wf-table thead th")]
    print("HEAD",hd[:8])
    for r in rows[:3]:
        print("ROW",[c.get_text(" ",strip=True) for c in r.select("td")][:6])
    eh=vb.fetch_html(f"https://www.vlr.gg/event/{eid}")
    es=BeautifulSoup(eh,"html.parser")
    print("TEAMLINKS",[a.get_text(" ",strip=True)[:30] for a in es.select("a.event-team-name, .event-teams-container a")][:12])
