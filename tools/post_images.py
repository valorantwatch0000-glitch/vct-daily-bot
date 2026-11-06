"""One-shot: upload local PNGs and create a Typefully X draft (optionally publish now).
Usage: python tools/post_images.py posts/job.json   (env: TYPEFULLY_API_KEY, SOCIAL_SET_ID, LIVE=1 to publish)
job.json: {"title": str, "publish_at": "now" | ISO datetime, "posts": [{"text": str, "image": "posts/x.png"|null}]}
"""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from vct_bot import Typefully

job = json.load(open(sys.argv[1], encoding="utf8"))
api = Typefully(os.environ["TYPEFULLY_API_KEY"], os.environ["SOCIAL_SET_ID"])
posts = []
for p in job["posts"]:
    d = {"text": p["text"]}
    if p.get("image"):
        d["media_ids"] = [api.upload_image(p["image"], alt=p["text"].split("\n")[0])]
    posts.append(d)
body = {"draft_title": job["title"], "platforms": {"x": {"enabled": True, "posts": posts}}}
if os.environ.get("LIVE") == "1":
    pa = job.get("publish_at", "now")
    if pa == "now":  # X blocks direct publishing of text that looks like a URL (e.g. "VLR.gg"); schedule 3 min ahead instead
        import datetime as dt
        pa = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=3)).replace(microsecond=0).isoformat()
    body["publish_at"] = pa
r = api.s.post(f"{api.BASE}/social-sets/{api.sid}/drafts", json=body, timeout=30)
print(r.status_code, r.text[:500])
r.raise_for_status()
