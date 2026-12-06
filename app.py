"""First aid: an AirplaneMode app. Emergency numbers, embassies and phrases for the country
you're in, from hand-checked data in the repo, plus WikiMed (Wikipedia's medical articles, a
Kiwix ZIM) to read offline. No model, on purpose: safety content is never generated.

Which country? (platform decision 0030) The page sends the phone's time zone; the platform's
admin service says which country the box's internet connection was last in (its public IP).
Both agree -> that country. They disagree -> the time zone wins (the IP is wrong on planes,
through VPNs and on some hotel networks), and the IP's country is offered as the other choice.
No time zone country -> the IP. The page always says why, and one tap changes it.

Pages (all URLs relative: the platform serves the app at /firstaid/):
  /                     the emergency card, phrases, WikiMed search
  /z/<zim>/<path>       a WikiMed article (sanitized, no scripts) or one of its files
API:
  GET  /health          {"content_ready", "zims", "download"}   (update.sh waits on this)
  GET  /api/guess?tz=   the country to show, why, and the other choice
  GET  /api/countries   every country: code, name, whether there's a checked page
  GET  /api/country/<code>   the checked page (numbers, embassies, phrases, sources) or just the name
  GET  /api/topics      first-aid topics found in WikiMed (title + link)
  GET  /api/suggest?q=  WikiMed title suggestions
  GET  /api/search?q=   WikiMed full-text results
"""
import asyncio
import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from download import DEFAULT_ZIM_URL, Downloader
from library import (ARTICLE_CSP, RAW_CSP, Library, NotReady, heavy, prefix_for, raw_allowed,
                     render_article, trim_memory)

log = logging.getLogger("firstaid")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

HERE = Path(__file__).parent
DATA = HERE / "data"
ZIM_DIR = Path(os.getenv("ZIM_DIR", "/data/zim"))
ZIM_URLS = os.getenv("ZIM_URL", DEFAULT_ZIM_URL).split()      # space-separated; empty = never download
ZIM_SHA256 = os.getenv("ZIM_SHA256", "")
ADMIN_URL = os.getenv("ADMIN_URL", "").rstrip("/")
CLUSTER_CACHE_MB = int(os.getenv("CLUSTER_CACHE_MB", "8"))
IP_STALE_S = 12 * 3600          # an IP answer older than this is called "last time the box was online"
CODE_RE = re.compile(r"^[A-Z]{2}$")
TZ_RE = re.compile(r"^[A-Za-z0-9_+\-/]{1,64}$")

# First-aid topics to link from the start page, by WikiMed article title (missing ones are skipped).
TOPICS = [("CPR", "Cardiopulmonary resuscitation"), ("Choking", "Choking"), ("Severe allergy", "Anaphylaxis"),
          ("Bleeding", "Bleeding"), ("Burns", "Burn"), ("Stroke", "Stroke"), ("Heart attack", "Myocardial infarction"),
          ("Seizure", "Epileptic seizure"), ("Heat stroke", "Heat stroke"), ("Hypothermia", "Hypothermia"),
          ("Drowning", "Drowning"), ("Broken bone", "Bone fracture"), ("Head injury", "Concussion"),
          ("Snakebite", "Snakebite"), ("Dehydration", "Dehydration"), ("Food poisoning", "Foodborne illness"),
          ("Altitude sickness", "Altitude sickness"), ("Sunburn", "Sunburn")]


def load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


ZONES = load("zones.json")["zones"]
NAMES = load("iso3166.json")["countries"]
_c = load("countries.json")
COUNTRIES = {c["code"]: c for c in _c["countries"]}
FCDO = _c["fcdo"]
PHRASES = load("phrases.json")

client = httpx.AsyncClient(timeout=5)
library = Library(ZIM_DIR, CLUSTER_CACHE_MB)
downloader = Downloader(ZIM_URLS, ZIM_DIR, library.reload, client, ZIM_SHA256)


@asynccontextmanager
async def lifespan(_app):
    ZIM_DIR.mkdir(parents=True, exist_ok=True)
    await run_in_threadpool(library.reload)
    task = asyncio.create_task(downloader.run()) if downloader.state != "off" else None
    yield
    if task:
        task.cancel()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


# ---------------- which country ----------------
_where = {"at": -1e9, "value": None}


async def _ask_where():
    r = await client.get(f"{ADMIN_URL}/api/where", timeout=3)
    r.raise_for_status()
    return r.json()


ask_where = _ask_where   # tests replace this


async def where():
    """The platform's answer (country of the box's public IP), cached 30 s; None without it."""
    if not ADMIN_URL:
        return None
    now = time.monotonic()
    if now - _where["at"] > 30:
        try:
            d = await ask_where()
            c = str(d.get("country") or "").upper()
            _where["value"] = {"enabled": bool(d.get("enabled")), "country": c if CODE_RE.match(c) else None,
                               "age_s": d.get("age_s") if isinstance(d.get("age_s"), int) else None,
                               "vpn": bool(d.get("vpn"))}
        except Exception:
            _where["value"] = None
        _where["at"] = now
    return _where["value"]


def tz_country(tz):
    return ZONES.get(tz) if tz and TZ_RE.match(tz) else None


def guess(tz_cc, ip):
    """(country, reason, other choice). reason: both | tz | ip | ip_old | none."""
    ipc = ip.get("country") if ip else None
    if tz_cc and ipc == tz_cc:
        return tz_cc, "both", None
    if tz_cc:
        return tz_cc, "tz", ipc
    if ipc:
        return ipc, ("ip" if (ip.get("age_s") or 0) < IP_STALE_S else "ip_old"), None
    return None, "none", None


def brief(code):
    return {"code": code, "name": NAMES.get(code, code), "checked": code in COUNTRIES} if code else None


@app.get("/api/guess")
async def api_guess(tz: str = ""):
    tz = tz[:64]
    ip = await where()
    tzc = tz_country(tz)
    country, reason, other = guess(tzc, ip)
    return {"country": brief(country), "reason": reason, "other": brief(other), "tz": tz if TZ_RE.match(tz) else None,
            "tz_country": brief(tzc), "ip": ip}


# ---------------- countries ----------------
@app.get("/api/countries")
async def countries():
    return {"countries": sorted((brief(c) for c in NAMES), key=lambda c: c["name"])}


@app.get("/api/country/{code}")
async def country(code: str):
    code = code.upper()
    if not CODE_RE.match(code) or code not in NAMES:
        raise HTTPException(404, "No such country.")
    c = COUNTRIES.get(code)
    if not c:
        return {**brief(code), "fcdo": FCDO}
    langs = [lang for lang in c["langs"] if lang != "en" and lang in PHRASES]
    phrases = [{"lang": lang, **PHRASES[lang]} for lang in langs]
    return {**brief(code), **c, "phrases": phrases, "english": PHRASES["en"], "phrase_keys": PHRASES["keys"],
            "fcdo": FCDO}


# ---------------- WikiMed ----------------
def not_ready():
    d = downloader.status()
    if d["state"] in ("downloading", "verifying") and d["percent"] is not None:
        msg = f"WikiMed is still downloading ({d['percent']:.0f}%)."
    elif d["state"] == "waiting":
        msg = "WikiMed hasn't been downloaded yet. It will be, the next time the box is online."
    else:
        msg = "WikiMed isn't on this box yet."
    return HTTPException(503, msg)


@app.get("/health")
async def health():
    return {"content_ready": library.ready, "zims": [z.info() for z in library.zims.values()],
            "download": downloader.status()}


_topics = {"key": None, "value": []}


def _find_topics():
    out = []
    for label, title in TOPICS:
        hit = library.title_entry(title)
        if hit:
            z, e = hit
            out.append({"label": label, "title": e.title, "href": f"z/{quote(z.id)}/{quote(e.path)}"})
    return out


@app.get("/api/topics")
async def topics():
    if not library.ready:
        return {"ready": False, "topics": [], "download": downloader.status()}
    key = tuple(sorted(library.zims))
    if _topics["key"] != key:
        _topics["value"], _topics["key"] = await run_in_threadpool(_find_topics), key
    return {"ready": True, "topics": _topics["value"], "download": downloader.status()}


@app.get("/api/suggest")
async def suggest(q: str = ""):
    q = q.strip()[:100]
    if not q:
        return {"results": []}
    try:
        return {"results": await run_in_threadpool(library.suggest, q)}
    except NotReady:
        raise not_ready()


@app.get("/api/search")
async def search(q: str = ""):
    q = q.strip()[:200]
    if not q:
        return {"results": []}
    try:
        return {"results": await run_in_threadpool(library.search, q, 25)}
    except NotReady:
        raise not_ready()


def _heavy(fn, *args):
    with heavy:
        try:
            return fn(*args)
        finally:
            trim_memory()


def _render(z, zim_id, path):
    _z, title, real, raw = library.article_html(zim_id, path)
    return render_article(z, title, real, raw, prefix_for(path))


@app.get("/z/{zim_id}/{path:path}")
async def zim_entry(zim_id: str, path: str):
    z, e = library.entry(zim_id, path)
    if not z:
        raise not_ready() if not library.ready else HTTPException(404, "No such library.")
    if not e:
        raise HTTPException(404, "That page isn't in WikiMed.")
    if e.is_redirect:
        target = e.get_redirect_entry().path
        return RedirectResponse("../" * path.count("/") + quote(target), status_code=302)
    item = e.get_item()
    mt = item.mimetype
    if mt.startswith("text/html"):
        page = await run_in_threadpool(_heavy, _render, z, zim_id, path)
        return HTMLResponse(page, headers={"Content-Security-Policy": ARTICLE_CSP,
                                           "X-Content-Type-Options": "nosniff",
                                           "Referrer-Policy": "no-referrer",
                                           "Cache-Control": "private, max-age=3600"})
    if not raw_allowed(mt):
        raise HTTPException(404, "Not served.")
    return Response(bytes(item.content), media_type=mt,
                    headers={"Content-Security-Policy": RAW_CSP, "X-Content-Type-Options": "nosniff",
                             "Cache-Control": "public, max-age=86400"})


app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.get("/")
async def index():
    return FileResponse(HERE / "static" / "index.html", headers={"Cache-Control": "no-cache"})
