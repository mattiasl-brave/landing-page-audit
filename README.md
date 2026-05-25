# Landing Page Audit Routine

Monthly automated audit of paid traffic landing pages across all GoBrave clients. Integrates with Meta Ads and Google Ads (via Cloud Run middleware) and GA4, produces per-client reports and an agency dashboard, and posts a summary to `#claude`.

## Overview

For each client the routine:
1. Pulls all URLs receiving paid traffic (Meta spend > 0, Google Ads impressions > 0) over the last 30 days
2. Queries GA4 for engagement metrics per page per channel (Paid Social, Paid Search, Organic, Direct, etc.)
3. Fetches platform quality signals (Google landing page quality, Meta conversion rate ranking)
4. Sends a structured JSON payload to Claude, which acts as a senior CRO analyst
5. Writes `reports/YYYY-MM-DD/` with a dashboard index, per-client Markdown reports, and a flat CSV
6. Posts a Slack notification to `#claude` with top-line counts and the worst-performing pages

## Prerequisites

```
Python 3.11+
pip install -r requirements.txt
```

Copy `.env.example` to `.env` and fill in your credentials — **never commit `.env`**.

```bash
cp .env.example .env
```

### Required environment variables

| Variable | Description |
|---|---|
| `META_SYSTEM_USER_TOKEN` | Meta system user token with `ads_read` |
| `GA4_SERVICE_ACCOUNT_JSON` | Path to GA4 service account JSON file, or the raw JSON string |
| `ANTHROPIC_API_KEY` | Anthropic API key |
| `SLACK_BOT_TOKEN` | Slack bot token (needs `chat:write`) |
| `MIDDLEWARE_BASE_URL` | Cloud Run FastAPI proxy base URL (europe-north1) |

Optional:

| Variable | Default | Description |
|---|---|---|
| `CLAUDE_MODEL` | `claude-sonnet-4-5` | Override Claude model |

## Running the audit

**Full agency run (all clients):**
```bash
python routine.py
```

**Single client:**
```bash
python routine.py --client "Duroc Machine Tool"
```

**Dry run (reports generated, no Slack notification):**
```bash
python routine.py --client "Duroc Machine Tool" --dry-run
```

Reports are written to `reports/YYYY-MM-DD/` (today's date). Re-running the same date overwrites cleanly.

## Onboarding a new client

### 1. Add the client to `clients.json`

```json
{
  "name": "New Client Name",
  "ga4_property_id": "properties/987654321",
  "google_ads_customer_id": "987-654-3210",
  "meta_ad_account_ids": ["act_987654321"],
  "primary_domain": "newclient.se"
}
```

- Set `google_ads_customer_id` to `null` to skip Google Ads steps
- Set `meta_ad_account_ids` to `[]` to skip Meta steps

### 2. Validate API access

```bash
python validate_clients.py --client "New Client Name"
```

This pings GA4, the Google Ads middleware, and the Meta middleware for that client and reports pass/fail per platform. Fix any access issues before continuing.

### 3. Dry-run audit

```bash
python routine.py --client "New Client Name" --dry-run
```

Review `reports/YYYY-MM-DD/New_Client_Name.md` to confirm data looks correct (URL counts, engagement rates, severity flags).

### 4. Commit

```bash
git add clients.json
git commit -m "onboard: add New Client Name"
```

## Output structure

```
reports/YYYY-MM-DD/
  00_INDEX.md         Agency dashboard — read this first (60-second scan)
  all_pages.csv       Every page, every client — sortable in Sheets
  ClientA.md          Per-client deep dive with Claude analysis
  ClientB.md
  ...
```

**`00_INDEX.md`** contains:
- Summary: X clients analyzed, Y critical pages across Z clients
- Table sorted by severity (critical → watch → ok)
- Quick-scan list of all critical pages with one-line reason

**`all_pages.csv`** columns:
`client, path, full_url, spend_signal, sessions_paid, engagement_rate_paid, engagement_rate_organic, engagement_gap_pp, google_rating, meta_ranking, severity`

## Project structure

```
routine.py              Entry point
config.py               Env loading, date range, thresholds
clients.json            Client registry
validate_clients.py     Pre-flight connectivity check
connectors/
  middleware.py         HTTP client for the Cloud Run proxy (Google Ads + Meta)
  ga4.py                Direct GA4 via google-analytics-data
  claude.py             Claude analysis with cached system prompt
  slack.py              Completion notification
utils/
  url_normalize.py      URL → path normalization + match diagnostics
  severity.py           Critical / watch / ok classification logic
reports/                Generated output (gitignored)
requirements.txt
.env.example
```

## Severity thresholds

| Severity | Condition |
|---|---|
| **critical** | Engagement gap > 15pp (paid underperforms non-paid) OR Google "Below average" OR Meta "Below average" |
| **watch** | Engagement gap 5–15pp |
| **ok** | Otherwise |

Engagement gap = `paid_engagement_rate − non_paid_engagement_rate` (negative = paid is worse).

## Notes

- **Error isolation**: one client's API failure does not abort other clients. The client is marked `errored` in the index and the run continues.
- **UNKNOWN Meta rankings**: expected for most ads (< 500 conversion threshold). Claude weighs GA4 signals more heavily in this case.
- **Google LandingPageView quality**: if the field is deprecated or empty, the connector falls back to flagging `UNAVAILABLE` in the report. Per-URL CTR and CVR from GA4 are used as proxies.
- **URL matching**: paid URLs are normalized to lowercase path only (query strings stripped). Unmatched URLs (template variables, auto-tagging issues) are logged and listed per-client in the report.
- **Prompt caching**: Claude system prompt is cached with `cache_control: ephemeral`. All per-client calls reuse the cached version, reducing cost and latency.
