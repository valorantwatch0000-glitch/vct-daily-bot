import sys
sys.path.insert(0,'.')
import vct_bot as vb
from bs4 import BeautifulSoup
for u in ["https://www.vlr.gg/event/stats/3218/","https://www.vlr.gg/event/stats/3218/?exclude=&min_rounds=0&min_rating=0&agent=all&map_id=all"]:
    h=vb.fetch_html(u); s=BeautifulSoup(h,"html.parser")
    print("URL",u,"len",len(h),"tables",[t.get("class") for t in s.select("table")])
    t=s.select_one("table")
    if t:
        print("TH",[x.get_text(" ",strip=True) for x in t.select("th")][:14])
        for r in t.select("tr")[1:4]: print("TR",[c.get_text(" ",strip=True) for c in r.select("td")][:12]); print("HTML",str(r)[:700].replace("\n"," "))
    else:
        i=h.find("stats"); print("NOTABLE",h[:300].replace("\n"," "))
