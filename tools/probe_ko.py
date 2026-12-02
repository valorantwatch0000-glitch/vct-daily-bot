import sys,json,collections; sys.path.insert(0,'.')
import vct_bot as vb, datetime
from bs4 import BeautifulSoup
from zoneinfo import ZoneInfo
c=json.load(open('rating_config.json'))
tz=ZoneInfo("America/New_York")
for ev in c['events']:
    try:
        soup=BeautifulSoup(vb.fetch_html(vb.event_url(ev['id'])),"html.parser")
        cnt=collections.Counter()
        for it in soup.select("a.match-item"):
            if len(it.select(".match-item-vs-team"))>=2 and vb._start_time(it,tz) is None: it.decompose()
        ms=vb.parse_matches(str(soup),None)
        for m in ms:
            if m.done: cnt[m.stage]+=1
        print("ST",ev['label'],dict(cnt))
    except Exception as e: print("ST",ev['label'],"ERR",type(e).__name__)
