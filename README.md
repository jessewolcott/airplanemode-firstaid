# First aid (AirplaneMode app)

Emergency numbers, embassies and phrases for the country you're in, plus **WikiMed**
(Wikipedia's medical articles) to read offline. Part of
[AirplaneMode](https://github.com/jessewolcott/airplanemode); platform decision 0030.

<p align="center">
  <img src="docs/screenshots/country.png" width="230" alt="Japan from the phone's time zone, with the box's guess one tap away; emergency numbers and phrases">
</p>

<sub>Screenshot from the laptop dev stack; not yet tested on real hardware.</sub>

- **The right country, and why.** The page uses the phone's time zone (phones set it from the
  cell network when they land) and the country of the box's internet connection (the platform's
  `GET /api/where`). If they agree, it shows that country. If they disagree, the time zone wins
  and the IP's country is one tap away. It always says where the guess came from, and a country
  picked by hand is kept on that phone.
- **Checked by hand, never generated.** `data/countries.json` holds 15 countries: US, Canada,
  Mexico, UK, Ireland, France, Germany, Italy, Spain, Portugal, Netherlands, Japan, Vietnam,
  Thailand, Australia. Every number and address comes from an official page (GOV.UK travel
  advice, the embassies' own sites, NHS, FCC…). Each source is listed with the date it was
  read, and what's missing is listed as *not checked yet*. A country without a checked page
  gets no numbers: a wrong number is worse than none.
- **Show someone.** Seven phrases ("I need a doctor", "Please call an ambulance"…) in the local
  language, full screen at a tap, with a pronunciation for Japanese and Thai. They're
  machine-translated and not yet reviewed by a native speaker; the page says so.
- **WikiMed.** Kiwix's short English edition (introductions only, ~175 MB) downloads while the
  box is online. Search, plus links to first-aid topics (CPR, choking, anaphylaxis…). Articles
  are sanitized like the Travel Guide's (same reader, no scripts).
- **No model, on purpose.** Nothing on the page is written by the on-board model.

## Run it

```powershell
docker compose up -d --build        # standalone -> http://localhost:8776 (downloads WikiMed first)
# tests: libzim needs Python 3.11+, so run them in Docker
docker run --rm -v "H:\Github\airplanemode\airplanemode-firstaid:/src" -w /src python:3.12-slim sh -c "pip install -q -r requirements.txt && python tests/test_firstaid.py"
```

On the box it runs from the platform repo at `/firstaid/`.

## Settings

See `app.yaml`. For whole articles, set `ZIM_URL` to the nopic edition
(`https://download.kiwix.org/zim/wikipedia/wikipedia_en_medicine_nopic_2026-10.zim`, ~1 GB).

## Updating the data

- **A country:** read its sources again, change `data/countries.json`, set `checked` to that
  day, and list anything you couldn't confirm in `unchecked`. Never fill a value from memory.
- **Time zones:** `pip install tzdata && python tools/build_zones.py` regenerates
  `data/zones.json` and `data/iso3166.json` from the IANA database.
- **Phrases:** `data/phrases.json`. Correct a phrase when a native speaker does.

WikiMed content: Wikipedia contributors, CC BY-SA 4.0 (shown under every article).
