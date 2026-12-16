# Run ONCE on a computer with internet:  python fetch_images.py
# Downloads a real photo of every produce item into static/produce/ (from Wikipedia, free-licensed).
import json, os, urllib.request, urllib.parse
from produce_catalog import CATALOG
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "produce")
os.makedirs(OUT, exist_ok=True)
H = {"User-Agent": "AgriConnect-College-Project/1.0 (student project)"}
def get(u): return urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=30).read()
for name, cat, slug, wiki, emoji in CATALOG:
    if any(f.startswith(slug + ".") for f in os.listdir(OUT)): print("have  ", name); continue
    try:
        src = json.loads(get("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(wiki.replace(" ", "_"))))["thumbnail"]["source"]
        ext = os.path.splitext(src.split("?")[0])[1].lower()
        ext = ext if ext in (".jpg", ".jpeg", ".png", ".webp") else ".jpg"
        open(os.path.join(OUT, slug + ext), "wb").write(get(src)); print("ok    ", name)
    except Exception as e: print("FAILED", name, e)
