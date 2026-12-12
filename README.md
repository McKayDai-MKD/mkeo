# MKEO — Machine-ready Knowledge Engine Optimization

**MKEO (Machine-ready Knowledge Engine Optimization)** is a discipline for making your website *readable, trustworthy, visible and measurable* to both search engines and AI engines — so that when a buyer searches Google, asks ChatGPT, or glances at an AI summary, all of those entry points lead to you. It packages SEO, GEO (Generative Engine Optimization), AEO (Answer Engine Optimization), entity signals and content engineering into one system: **five parallel working surfaces, plus one requirement that runs across all five.**

| Surface | Question a machine asks | Typical work |
|---|---|---|
| **S1 Reached** | Can it get this page — and will it keep it? | Server-rendered text, one canonical, real status codes, no soft 404s, `llms.txt` |
| **S2 Retrievable** | Can it find the passage that answers the question? | Answer units, question inventory, one landing page per item, zero orphans |
| **S3 Trustworthy** | Can it tell who is speaking, and does it believe them? | One entity `@id`, a `sameAs` graph, named authors, sourced claims |
| **S4 Corroborated** | Does anyone besides you say the same thing? | Published datasets and methods, earned traces, copyable citation assets |
| **S5 Corrective** | Once it has got you wrong, what can you still do? | Map each error to an authority source, paired before/after probes, close only after retest |
| **Measurable** *(across S1–S5)* | Can someone else recompute the number? | Recognition, recommendation, search visibility and audit gates — each with a written criterion and a baseline taken before work starts |

**Measurable is not a sixth surface.** It is a requirement imposed on the other five: every output has to become a number an independent party can reproduce. Only S1 is a hard blocker — a page that cannot be parsed contributes nothing downstream; S2/S3/S4 compensate for each other. The boundary with GEO is scope, not vocabulary — GEO covers one link in the chain (being cited by a generative engine); MKEO covers the whole chain from crawl to citation and requires a recomputable number on each link (see "Known limits" below: crawl and index currently have audit gates only, not monitored time-series metrics).

This repository is the **reference implementation of MKEO measurement**: a self-contained, zero-dependency operations platform that continuously monitors how visible your site is in search engines and AI engines, audits its machine-readability, and keeps the evidence in plain JSON files you own.

> **Definition of record: <https://mkeo.io/>** (English; Chinese version at <https://mkeo.io/zh/>). The term's definition, the five-surface framework and its cross-cutting measurement requirement are published there, with a public timeline of the term's adoption. This repository is the reference implementation behind those metrics — every number they define can be reproduced with it.

> Language note: the engine and dashboard are bilingual (Chinese + English). This README is English; a Chinese version is in [README.zh-CN.md](README.zh-CN.md).

## What it does

- **AI visibility probes** — ask real buyer questions to a registry of LLM engines (OpenAI-compatible endpoints: DeepSeek, Moonshot, Qwen, GLM, Doubao, Qianfan… plus Anthropic, Gemini, Perplexity, and a DataForSEO LLM Responses channel covering ChatGPT/Claude/Gemini/Perplexity without individual keys) and record whether they *recognize* your brand and *recommend* it — two different scores, deliberately separated to avoid self-confirmation traps.
- **Keyword rank monitoring** — Google / Bing / Baidu organic rankings per keyword, per market, with a consistent "top-100 / top-20" policy per engine and three-state results (seen / not seen / not-yet-checked).
- **Page performance** — Google Lighthouse scores via the DataForSEO On-Page endpoint (reachable from networks where googleapis.com is not), mobile-first by default.
- **Site audit** — crawls your sitemap, classifies pages (conversion / pillar / cluster), checks FAQ coverage, `sameAs` entity links, orphan pages, structured data, and tracks each metric against per-site targets.
- **Content & link ledgers** — pillar-cluster content plans, internal-link rules, outbound-channel watch lists, all in plain JSON.
- **Issues mindmap** — the dashboard's first section aggregates problems from all ledgers into a six-branch tree (search visibility / AI visibility / site health / entity signals / off-site footprint / platform jobs), color-coded red-yellow-grey, auto-disappearing when fixed. Zero manual maintenance.
- **Scheduled jobs registry** — auto / semi / manual task tiers; the platform never pretends a manual task was automated.
- **Dashboard** — a single-file web console, mobile-friendly, served by the engine itself.

Everything is stored as **plain JSON files in a directory you own** (`data/`, `sites/`) — no database, no lock-in, `tar` the directory and you have a full backup.

## Quick start

Requirements: **Python 3.11+** (tested on 3.13). No pip installs — the engine is pure standard library.

```bash
git clone https://github.com/McKayDai-MKD/mkeo.git
cd mkeo

# 1. Register your site (copy the template, fill in your domain)
cp sites/_template-site.json sites/yourdomain.json   # edit it

# 2. Crawl and audit it (structure, FAQ, sameAs, orphans, targets)
python engine/gp.py audit --site yourdomain.json

# 3. Generate a bilingual content plan for your markets
python engine/gp.py plan --site yourdomain.json

# 4. Open the dashboard (local mode, no password needed on 127.0.0.1)
python engine/gp.py serve
# → http://127.0.0.1:8787
```

AI probes, rank monitoring and performance monitoring are **read-only on your config** — until you add keys in `config/`, the dashboard shows them as "missing key" instead of pretending to have data. Add keys per [config/config.example.json](config/config.example.json):

```bash
mkdir -p config && cp config/config.example.json config/perf-keys.json   # then edit
```

### Building the mkeo.io site

The definition site under `site/` has its own build chain (nine hard gates over `framework.yaml`, then static render to `out/`). It needs `pyyaml`:

```bash
pip install pyyaml
node site/build.mjs
# → out/ (55 pages + 404 + sitemap.xml + llms.txt + llms-full.txt + probes-v1.json)
```

Deploy with any static host, e.g. `wrangler pages deploy out --project-name <your-project>`. The output path is auto-detected: `out/` when run from a standalone clone, or the sibling deploy directory when the repo sits inside a monorepo. Override the registry location with `python scripts/check-framework.py --root=<dir>`.

## Configuration model

| Path | Role | In version control? |
|---|---|---|
| `ai/engines.json` | LLM engine registry — add one JSON entry = add one engine | ✅ yes |
| `markets/*.json` | Per-market plan seeds and targets (cn / intl) | ✅ yes |
| `channels/channels.json` | Off-site channel profiles (controllability, API, AI-citation weight) | ✅ yes |
| `jobs/jobs.json` | Scheduled-task registry (auto / semi / manual tiers) | ✅ yes |
| `perf/pagespeed.json` | Performance data-source registry (DataForSEO Lighthouse) | ✅ yes |
| `sites/*.json` | **Your** site profiles | ✅ your choice (example template included) |
| `config/*.json` | **Keys and passwords** | ❌ never (gitignored) |
| `data/` | **Your** ledgers and audit snapshots | ❌ runtime state |

## Server deployment

A zero-dependency Dockerfile and a compose example are in [`deploy/`](deploy/). The engine refuses to start on `0.0.0.0` without a password — set one first:

```bash
docker compose -f deploy/docker-compose.example.yml run --rm mkeo \
  python mkeo/engine/gp.py passwd --password 'your-passphrase'
docker compose -f deploy/docker-compose.example.yml up -d --build
```

Put your reverse proxy in front (nginx/caddy), add `X-Robots-Tag: noindex` for the panel, and point the platform's client mode at it via `config/remote.json` — after that your laptop is a thin client and the server holds the only copy of the data.

## Design principles

1. **Facts shared, judgments separated.** For bilingual sites, the fact layer is identical across languages while strategic advice is written per audience — machine-identical translation gets filtered as duplicate, so the platform never asks you to fake it.
2. **Never pretend.** Missing key ≠ zero score; not-yet-checked ≠ not-found. Every unknown has its own state.
3. **Files over databases.** You can read, diff, grep and `tar` everything. The dashboard and CLI are views on the same files.
4. **Registry pattern.** Engines, markets, channels, jobs and data sources are JSON registries — extending the platform means adding a record, not patching code.

## Repository layout

| Path | What it is |
|---|---|
| `engine/`, `ai/`, `markets/`, `channels/`, `jobs/`, `perf/`, `ui/` | The measuring platform (zero-dependency Python + a single-file dashboard). |
| `site/` | Source of <https://mkeo.io/> — the definition-of-record site: `framework.yaml` (the 5 pillars + 18 nodes + 6 leaves), 8 HTML templates, `build.mjs`. `node site/build.mjs` renders the static output. |
| `scripts/` | Build-time gates for the site: `check-framework.py` (nine hard gates over `framework.yaml`) and `fw-json.py` (YAML → JSON for the Node renderer). |

## Status & support

This is a working tool extracted from daily production use on real sites. It is provided **as-is** under the [MIT license](LICENSE): PRs are welcome; there is no issue-response guarantee. Some engine messages are currently Chinese-first; English surfaces are improving.

*MKEO is a term coined by MK Service. This repo is its reference implementation; the term itself is defined at <https://mkeo.io/>.*
