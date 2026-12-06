"""First aid tests. Builds a tiny WikiMed (a few fake medical articles) as a real ZIM with a
full-text index, so nothing is downloaded. The platform's /api/where is stubbed.

Run:  python tests/test_firstaid.py        (Python 3.12 + requirements.txt; libzim needs 3.11+)
"""
import os
import re
import sys
import tempfile
import time
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="firstaid-test-"))
ZIM_DIR = TMP / "zim"
os.environ.update(ZIM_DIR=str(ZIM_DIR), ZIM_URL="", ADMIN_URL="http://admin.test")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from libzim.writer import Creator, Hint, Item, StringProvider  # noqa: E402

ZIM_ID = "testmed_en_mini_2026-01"


def page(title, body):
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><title>{title}</title>
<script src="./_res_/evil.js"></script></head><body><main id="content"><h1>{title}</h1>{body}</main></body></html>"""


ARTICLES = {
    "Cardiopulmonary_resuscitation": ("Cardiopulmonary resuscitation", page("Cardiopulmonary resuscitation",
        "<p><b>Cardiopulmonary resuscitation</b> (CPR) is an emergency procedure of chest compressions "
        "for someone in cardiac arrest.</p><p onclick='alert(1)'>See <a href='Choking'>choking</a>.</p><script>alert(1)</script>")),
    "Choking": ("Choking", page("Choking", "<p><b>Choking</b> is when the airway is blocked. Back blows and "
                                          "abdominal thrusts are first aid.</p>")),
    "Anaphylaxis": ("Anaphylaxis", page("Anaphylaxis", "<p><b>Anaphylaxis</b> is a serious allergic reaction; "
                                                       "epinephrine is the treatment.</p>")),
}


class Entry(Item):
    def __init__(self, path, title, content, mimetype="text/html", front=True):
        super().__init__()
        self.path, self.title, self.content, self.mimetype, self.front = path, title, content, mimetype, front

    def get_path(self):
        return self.path

    def get_title(self):
        return self.title

    def get_mimetype(self):
        return self.mimetype

    def get_contentprovider(self):
        return StringProvider(self.content)

    def get_hints(self):
        return {Hint.FRONT_ARTICLE: self.front}


def build_zim(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with Creator(str(path)).config_indexing(True, "eng") as c:
        c.set_mainpath("Choking")
        for p, (t, html) in ARTICLES.items():
            c.add_item(Entry(p, t, html))
        c.add_item(Entry("_res_/evil.js", "", "alert(1)", "application/javascript", False))
        c.add_redirection("CPR", "CPR", "Cardiopulmonary_resuscitation", {Hint.FRONT_ARTICLE: True})
        for k, v in {"Title": "Test Med", "Name": "testmed_en_mini", "Language": "eng", "Date": "2026-01-01",
                     "Source": "en.wikipedia.org", "Description": "Tests", "Creator": "tests",
                     "Publisher": "tests"}.items():
            c.add_metadata(k, v)


build_zim(ZIM_DIR / f"{ZIM_ID}.zim")

from fastapi.testclient import TestClient  # noqa: E402

import app as fa  # noqa: E402

c = TestClient(fa.app)
c.__enter__()  # run the lifespan (opens the ZIM)

WHERE = {"value": {"enabled": True, "country": "FR", "age_s": 60, "vpn": False}}


async def fake_where():
    if isinstance(WHERE["value"], Exception):
        raise WHERE["value"]
    return WHERE["value"]


fa.ask_where = fake_where


def ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text[:300])
    return r.json()


def guess(tz, where):
    WHERE["value"] = where
    fa._where["at"] = -1e9
    return ok(c.get("/api/guess", params={"tz": tz}))


# ---------------- which country ----------------
def test_guess_both_agree():
    g = guess("Europe/Paris", {"enabled": True, "country": "FR", "age_s": 60, "vpn": False})
    assert g["country"]["code"] == "FR" and g["reason"] == "both" and g["other"] is None, g
    assert g["country"]["checked"] is True and g["country"]["name"] == "France"


def test_guess_time_zone_wins_and_offers_the_ip():
    # on a plane or through a VPN the IP says the US, the phone has landed in Japan
    g = guess("Asia/Tokyo", {"enabled": True, "country": "US", "age_s": 60, "vpn": False})
    assert g["country"]["code"] == "JP" and g["reason"] == "tz" and g["other"]["code"] == "US", g
    # old browser names for zones still map (ICU reports Asia/Saigon, Asia/Calcutta)
    assert guess("Asia/Saigon", None)["country"]["code"] == "VN"
    assert guess("Asia/Calcutta", None)["country"]["code"] == "IN"


def test_guess_ip_when_the_time_zone_says_nothing():
    g = guess("UTC", {"enabled": True, "country": "TH", "age_s": 60, "vpn": False})
    assert g["country"]["code"] == "TH" and g["reason"] == "ip", g
    g = guess("", {"enabled": True, "country": "TH", "age_s": 3 * 86400, "vpn": False})
    assert g["reason"] == "ip_old", g                          # last time the box was online
    g = guess("Not/AZone", None)
    assert g["country"] is None and g["reason"] == "none", g


def test_guess_without_the_platform():
    g = guess("Europe/Lisbon", RuntimeError("admin down"))
    assert g["country"]["code"] == "PT" and g["ip"] is None, g
    assert guess("../../etc", None)["tz"] is None              # junk time zones are ignored
    WHERE["value"] = {"enabled": True, "country": "zz<script>", "age_s": "x"}
    fa._where["at"] = -1e9
    g = ok(c.get("/api/guess?tz=UTC"))
    assert g["country"] is None and g["ip"]["country"] is None and g["ip"]["age_s"] is None, g


# ---------------- the hand-checked data ----------------
def test_country_data_is_complete():
    """Every checked country has main numbers, sources and a date; every phone looks like one;
    every language has every phrase."""
    keys = fa.PHRASES["keys"]
    for lang, p in fa.PHRASES.items():
        if lang in ("_about", "keys"):
            continue
        assert p["name"] and all(p.get(k) for k in keys), lang
        if "say" in p:
            assert set(p["say"]) == set(keys), lang
    assert len(fa.COUNTRIES) >= 15
    for code, cty in fa.COUNTRIES.items():
        assert code in fa.NAMES and re.match(r"^\d{4}-\d{2}-\d{2}$", cty["checked"]), code
        assert any(n["main"] for n in cty["numbers"] if n.get("main")), f"{code}: no main number"
        for n in cty["numbers"]:
            assert re.match(r"^\+?[\d ]+$", n["number"]) and n["for"], (code, n)
        assert cty["sources"] and all(s["url"].startswith("https://") for s in cty["sources"]), code
        assert all(lang == "en" or lang in fa.PHRASES for lang in cty["langs"]), code
        for who, e in cty["embassies"].items():
            assert who in ("us", "uk"), code
            if e is None:
                continue
            assert e["name"] and e["url"].startswith("https://"), (code, who)
            for f in ("phone", "emergency_phone"):
                assert e[f] is None or e[f].startswith("+"), (code, who, f, e[f])
            if not (e["address"] and (e["phone"] or e["emergency_phone"])):
                assert cty["unchecked"], f"{code}: a missing embassy field must be listed as unchecked"
    assert fa.COUNTRIES["US"]["embassies"]["us"] is None and fa.COUNTRIES["GB"]["embassies"]["uk"] is None


def test_country_api():
    fr = ok(c.get("/api/country/fr"))
    assert fr["checked"] and fr["numbers"][0]["number"] == "112" and fr["phrases"][0]["lang"] == "fr", fr
    assert fr["english"]["doctor"] == "I need a doctor." and fr["fcdo"]["phone"].startswith("+44")
    us = ok(c.get("/api/country/US"))
    assert us["phrases"] == [], "no phrases for an English-speaking country"
    ca = ok(c.get("/api/country/CA"))
    assert [p["lang"] for p in ca["phrases"]] == ["fr"]
    other = ok(c.get("/api/country/BR"))
    assert other == {"code": "BR", "name": "Brazil", "checked": False, "fcdo": fa.FCDO}, other
    assert c.get("/api/country/XX").status_code == 404 and c.get("/api/country/../x").status_code == 404
    allc = ok(c.get("/api/countries"))["countries"]
    assert len(allc) > 200 and sum(x["checked"] for x in allc) == len(fa.COUNTRIES)


def test_zone_table():
    z = fa.ZONES
    assert z["Europe/Paris"] == "FR" and z["America/New_York"] == "US" and z["Australia/Sydney"] == "AU"
    assert "UTC" not in z and "Etc/GMT" not in z


# ---------------- WikiMed ----------------
def test_topics_and_search():
    t = ok(c.get("/api/topics"))
    labels = {x["label"]: x["href"] for x in t["topics"]}
    assert t["ready"] and labels["CPR"] == f"z/{ZIM_ID}/Cardiopulmonary_resuscitation" and "Choking" in labels, t
    assert "Stroke" not in labels, "topics missing from WikiMed are skipped"
    hits = ok(c.get("/api/search?q=epinephrine"))["results"]
    assert hits and hits[0]["title"] == "Anaphylaxis", hits
    assert ok(c.get("/api/suggest?q=Chok"))["results"][0]["title"] == "Choking"


def test_article_is_sanitized():
    r = c.get(f"/z/{ZIM_ID}/Cardiopulmonary_resuscitation")
    assert r.status_code == 200 and "script-src 'none'" in r.headers["content-security-policy"]
    t = r.text
    assert "<script" not in t and "onclick" not in t and "evil.js" not in t, t
    assert "Not medical advice" in t or "not medical advice" in t
    assert 'class="home" href="../../"' in t and "First aid" in t and 'class="am-home" href="../../../"' in t
    assert c.get(f"/z/{ZIM_ID}/_res_/evil.js").status_code == 404
    assert c.get(f"/z/{ZIM_ID}/CPR", follow_redirects=False).headers["location"] == "Cardiopulmonary_resuscitation"


def test_index_page():
    t = c.get("/").text
    for absolute in ('fetch("/', "href=\"/", "src=\"/", "action=\"/", "get(\"/", "get(`/"):
        assert absolute not in t, absolute
    assert not re.search(r"""(src|href)=["']https?://""", t), "no outside resources"
    assert '<a class="am-home" href="../"' in t and 'aria-label="AirplaneMode home"' in t, "home button"


def test_not_ready_without_content():
    lib = fa.library
    saved = lib.zims
    lib.zims = {}
    try:
        assert ok(c.get("/health"))["content_ready"] is False
        assert c.get("/api/search?q=burn").status_code == 503
        assert ok(c.get("/api/topics"))["ready"] is False
        assert ok(c.get("/api/country/JP"))["checked"], "the numbers never need WikiMed"
    finally:
        lib.zims = saved


if __name__ == "__main__":
    t0 = time.time()
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok  ", name)
    print(f"all passed in {time.time() - t0:.1f}s")
