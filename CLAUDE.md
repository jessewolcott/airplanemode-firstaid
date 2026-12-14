# First aid (airplanemode-firstaid): notes for Claude

An AirplaneMode app: emergency numbers, embassies and phrases for the country you're in, plus
WikiMed (a Kiwix ZIM) to read offline. The platform repo is `../airplanemode` (read its
`CLAUDE.md` and `docs/app-contract.md`); this app is platform decision 0030. How it's built: `llm/`.

## Commands

```powershell
# tests (libzim needs Python 3.11+; local Python is 3.10)
docker run --rm -v "H:\Github\airplanemode\airplanemode-firstaid:/src" -w /src python:3.12-slim sh -c "pip install -q -r requirements.txt && python tests/test_firstaid.py"
docker compose up -d --build        # standalone: http://localhost:8776
# in the platform's dev stack (from ../airplanemode): http://localhost:8080/firstaid/
```

In Git Bash, set `MSYS_NO_PATHCONV=1` for `docker run -v`.

## Rules the code depends on

- **No model, ever.** Safety content is hand-checked data in `data/`, never generated.
- **Never fill a number, address or phone from memory.** Each comes from an official page in
  that country's `sources`, read on its `checked` date. What couldn't be confirmed is `null`
  and listed in `unchecked` (a test enforces it). A country without a checked page shows no
  numbers (except the EU's 112, which EU law guarantees).
- The US embassy sites (`xx.usembassy.gov`) refuse plain HTTP fetches: read them in a real
  browser (the Playwright MCP tools) and record the read date in the source's title.
- **The country guess is explained, never silent** (`guess()` in `app.py`): both agree, then time
  zone, then IP. The page always shows the reason; a hand-picked country is kept in
  `localStorage` (`firstaid.country`).
- `library.py` and `download.py` are copied from `../airplanemode-guide`. Port security fixes
  both ways. Never serve ZIM HTML as is: `sanitize()` + the article CSP.
- **Relative URLs only** (the app runs at `/firstaid/`); a test checks the page. Home button on the
  page and on every article (app contract item 10).
- Phrases are machine-translated and say so on the page until a native speaker checks them.
- Mark anything not checked on real hardware or with real travellers as untested.

## Releasing

Push a `vX.Y.Z` tag. CI tests, then publishes `ghcr.io/jessewolcott/airplanemode-firstaid:X.Y.Z`
(arm64 + amd64). **Ask Jesse before pushing a release tag.** Released: 0.1.0, 0.1.1 (US embassy data for 8 more countries). Then bump the pin in the platform's
`compose.yaml`. Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
