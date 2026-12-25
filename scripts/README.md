# scripts/

Standalone tools that aren't part of the pipeline or the server.

| Script | Env | What it does |
|---|---|---|
| `pdf_to_md.py` | root `.venv` | Converts reference paper PDFs to markdown in `references/md/` so agents can read them |
| `latency_probe.py` | `backend/.venv` | Measures LLM time-to-first-token and total time against `backend/.env` |
| `deploy_probe.py` | `backend/.venv` | Step 0 numbers for the deploy: writer cold start and time per bit, Kokoro render speed and RAM |
| `inspect_events.py` | root `.venv` | Eyeball checks on pipeline output: text before each laugh, act-out markers, set list. Prints transcript text locally; don't commit or share its output. |
| `export_seed.py` | `backend/.venv` | Copies session logs into the public demo's director seed, without face rows, operator names, recordings, typed facts, prompts or unplayed jokes, and checks the director learns the same: `export_seed.py OUT_DIR [--source data/sessions]`. Joke text stays; don't commit the output. |
| `demo_token.py` | `backend/.venv` | Makes a token for the public demo, signed with `DEMO_SECRET` from the environment: `demo_token.py prof-1 [--days 7 \| --never] [--url https://...]`. Labels show in server logs, so don't use a person's name. |

## pdf_to_md.py

```sh
.venv/Scripts/python scripts/pdf_to_md.py references/                       # every PDF
.venv/Scripts/python scripts/pdf_to_md.py references/paper.pdf references/md/name.md
```

Strips ACL review line numbers when it detects them. Pinned to `pymupdf4llm` 0.x because 2.x
ships an empty wheel on Python 3.14.

## latency_probe.py

```sh
backend/.venv/Scripts/python scripts/latency_probe.py --runs 5
```

Prints per-run TTFT and the median **warm** TTFT (the first run includes connection setup or
model load). Compare providers by changing `backend/.env`. Target: well under 1 s, leaving
room for TTS in the ~1 s budget.

## deploy_probe.py

```sh
JOKE_WRITER_PROVIDER=ollama OLLAMA_URL=https://<app>.modal.run/v1 OLLAMA_API_KEY=<id>.<secret> \
    python scripts/deploy_probe.py writer
python scripts/deploy_probe.py voice
```

Reads the environment only, not `backend/.env`. Each number is printed beside its step 0 gate. The first
`writer` request is a cold start only if the writer had scaled to zero.

## `sync_wiki.py`: publish docs/wiki to the GitHub wiki

```sh
git clone https://github.com/supriya-kotturu/humor-me.wiki.git ../humor-me.wiki   # once
python scripts/sync_wiki.py ../humor-me.wiki
cd ../humor-me.wiki && git add -A && git commit -m "Sync from docs/wiki @ <sha>" && git push
```

Run after any merged change to `docs/wiki/`. README.md becomes Home, pages are named from
their H1, wiki-to-wiki links become wiki links, links to other repo files become github.com
URLs, and a sidebar lists pages in the index's reading order. Pages that exist only on the
GitHub wiki are left alone and listed.
