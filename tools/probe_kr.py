import sys
sys.path.insert(0,'.')
import vct_bot as vb
from bs4 import BeautifulSoup
st=BeautifulSoup(vb.fetch_html("https://www.vlr.gg/event/stats/3211/"),"html.parser")
stat={}
for tr in st.select("table.st-table tbody tr"):
    a=tr.select_one("a[href^='/player/']");r=tr.select_one('td[data-col="rating"]');n=tr.select_one('td[data-col="rnd"]')
    stat[a["href"].split("/")[2]]=(a.get_text(" ",strip=True)[:20],r.get_text(strip=True),n.get_text(strip=True))
print("STATIDS",len(stat),list(stat)[:6])
eh=BeautifulSoup(vb.fetch_html("https://www.vlr.gg/event/3211"),"html.parser")
for c in eh.select("div.event-team"):
    nm=c.select_one("a.event-team-name").get_text(" ",strip=True)
    ids=[x["href"].split("/")[2] for x in c.select("a.event-team-players-item")]
    print("CARD",nm,ids,[stat.get(i) for i in ids])
    if nm in("ToBe Gaming",): print("HTML",str(c)[:900].replace("\n"," "))
