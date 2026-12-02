import sys,re,json; sys.path.insert(0,'.')
import vct_bot as vb
from bs4 import BeautifulSoup
from tools.oq_daily import nkey
def S(u): return BeautifulSoup(vb.fetch_html(u),"html.parser")
ko=json.load(open('rating_config.json'))['kickoff']
links={}
for eid in ko['events']+ko['link_events']:
    try:
        eh=S(vb.event_url(eid).replace("/matches",""))
        for a in eh.select("a.event-team-name"):
            if a.get("href","").startswith("/team/"): links.setdefault(nkey(" ".join(a.get_text().split())),a["href"])
    except Exception as e: pass
for t in ["G2 Esports","Team Liquid","NRG","LOUD","Sentinels","Crazy Raccoon","T1","Team Heretics"]:
    h=links.get(nkey(t)); print("TEAM",t,h)
    if not h: continue
    tp=S("https://www.vlr.gg"+h)
    for it in tp.select("div.team-roster-item"):
        a=it.select_one("a[href^='/player/']")
        print("  R"," ".join(it.get_text(' ',strip=True).split())[:70], a['href'].split('/')[2] if a else None)
