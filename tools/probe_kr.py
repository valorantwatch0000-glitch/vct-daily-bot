import sys
sys.path.insert(0,'.')
import vct_bot as vb
from bs4 import BeautifulSoup
for u in ["https://www.vlr.gg/player/488/?timespan=90d","https://www.vlr.gg/player/488/rb"]:
    h=vb.fetch_html(u); s=BeautifulSoup(h,"html.parser")
    print("URL",u,"len",len(h),"tables",[(t.get("class"),[x.get_text(" ",strip=True) for x in t.select("th")][:8],len(t.select("tbody tr"))) for t in s.select("table")])
    t=s.select_one("table.wf-table")
    if t:
        for r in t.select("tbody tr")[:2]: print("TR",[c.get_text(" ",strip=True) for c in r.select("td")][:8])
