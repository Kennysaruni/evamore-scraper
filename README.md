# evamore-scraper

Lead-generation and website-qualification tools for local service contractors using Serper.dev Google Maps search and local Lighthouse audits.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install requests beautifulsoup4
npm install -g lighthouse
```

Set your Serper API key before running:

```bash
export SERPER_API_KEY="your-serper-api-key"
```

## Usage

Find contractors without a working website (`No Website`, `Social-Only`, `Broken-Parked`):

```bash
python -u scraper.py \
  --niches "tree removal,concrete contractor,paver sealing,fence contractor,pressure washing" \
  --cities "Lakeland FL,Ocala FL,Spring Hill FL,Port Charlotte FL" \
  --per-city 40 \
  --out leads.csv
```

Optionally run local mobile Lighthouse audits on live sites (`--include-live` in `scraper.py`):

```bash
python -u pagespeed_check.py leads.csv --out leads_with_speed.csv
```
