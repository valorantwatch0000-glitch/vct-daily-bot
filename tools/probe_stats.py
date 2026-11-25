import sys
sys.path.insert(0,'.')
import vct_bot as vb
from bs4 import BeautifulSoup
for eid in ["3218","3177","3167","3206","3205","3207"]:
    s=BeautifulSoup(vb.fetch_html(f"https://www.vlr.gg/event/stats/{eid}/"),"html.parser")
    rows=s.select("table.st-table tbody tr")
    withR=[r for r in rows if r.select_one('td[data-col="rating"]') and r.select_one('td[data-col="rating"]').get_text(strip=True)]
    print("EVENT",eid,"rows",len(rows),"withR",len(withR))
    if withR: print("R-ROW",withR[0].select_one('td[data-col="rating"]').get_text(strip=True),withR[0].select_one(".st-pl-name").get_text(strip=True))
es=BeautifulSoup(vb.fetch_html("https://www.vlr.gg/event/3177"),"html.parser")
c=es.select_one(".event-team")
print("TEAMBLOCK",str(c)[:1500].replace("\n"," ") if c else es.select_one(".event-teams-container"))
