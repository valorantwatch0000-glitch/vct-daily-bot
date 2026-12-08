import re, sys
sys.path.insert(0, ".")
import vct_bot as vb
from bs4 import BeautifulSoup
h = vb.fetch_html("https://www.vlr.gg/team/2/sentinels")
sp = BeautifulSoup(h, "html.parser")
i = h.find("Event Placements")
print("IDX", i)
seg = h[i:i + 4500] if i > 0 else h[:200]
print(re.sub(r"\s+", " ", seg))
print("---- classes")
for el in sp.select("a[href^='/event/']")[:8]:
    print(el.name, el.get("class"), re.sub(r"\s+", " ", el.get_text(" "))[:160])
