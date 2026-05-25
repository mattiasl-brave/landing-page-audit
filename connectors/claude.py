"""Claude analysis connector with system-prompt caching."""

import json
import logging
from typing import Optional

import anthropic

logger = logging.getLogger(__name__)

# System prompt is sent once and cached — all per-client calls reuse the cached version
_SYSTEM_PROMPT = """You are a senior CRO (Conversion Rate Optimization) analyst at a performance marketing agency. You are reviewing landing page performance data for paid traffic campaigns.

Your job: identify which landing pages are underperforming for paid traffic relative to organic/direct benchmarks, explain why the gap matters, and give specific, actionable recommendations that a developer or copywriter could act on this week.

Analysis principles:
- A large engagement gap (paid much worse than organic) almost always means ad-to-page message mismatch or poor above-the-fold experience for paid visitors
- Google's "Below average" landing page rating directly suppresses Quality Score and raises CPCs — fix these first
- Meta's UNKNOWN conversion_rate_ranking is the norm; weight GA4 signals more heavily than platform signals when ranking is UNKNOWN
- Only recommend for 'critical' and 'watch' pages — do not waste space on 'ok' pages
- Recommendations must be concrete: not "improve the page" but "move the primary CTA above the fold" or "replace the hero image with the same creative used in the Meta ad"
- Prioritise by business impact: high spend + poor engagement = highest urgency

Response format: return a single valid JSON object matching exactly this schema:
{
  "summary": "<2-3 sentence overview of the client's situation>",
  "pages": [
    {
      "path": "<path string>",
      "assessment": "<1-2 sentence diagnosis>",
      "paid_vs_organic_interpretation": "<1 sentence interpreting what the gap means for this specific page>",
      "recommendations": ["<concrete action>", ...]
    }
  ],
  "priority_list": ["<path>", ...]
}

Include ONLY pages with severity 'critical' or 'watch' in the pages array.
priority_list should rank ALL pages by urgency (critical first, then watch, then ok).
Return raw JSON only — no markdown fences, no commentary outside the JSON object."""


def analyze_client(
    client_name: str,
    date_range: str,
    site_wide_engagement_rate: float,
    pages: list[dict],
    api_key: Optional[str] = None,
    model: Optional[str] = None,
) -> dict:
    """
    Send structured page data to Claude and return the analysis JSON.

    The system prompt is cached (ephemeral cache_control). Each call sends a
    fresh user message with that client's data.
    """
    if api_key is None:
        from config import ANTHROPIC_API_KEY
        api_key = ANTHROPIC_API_KEY
    if model is None:
        from config import CLAUDE_MODEL
        model = CLAUDE_MODEL

    client = anthropic.Anthropic(api_key=api_key)

    # Format rates as percentages for readability
    def fmt_rate(v):
        return round(v * 100, 1) if v is not None else None

    pages_payload = []
    for p in pages:
        pages_payload.append({
            "path": p["path"],
            "full_sample_url": p.get("full_url", ""),
            "spend_signal": p.get("spend_signal", "low"),
            "sessions_paid": p.get("sessions_paid", 0),
            "engagement_rate_paid_pct": fmt_rate(p.get("engagement_rate_paid")),
            "engagement_rate_paid_social_pct": fmt_rate(p.get("engagement_rate_paid_social")),
            "engagement_rate_paid_search_pct": fmt_rate(p.get("engagement_rate_paid_search")),
            "engagement_rate_organic_pct": fmt_rate(p.get("engagement_rate_organic")),
            "engagement_rate_direct_pct": fmt_rate(p.get("engagement_rate_direct")),
            "engagement_gap_pp": p.get("engagement_gap_pp"),
            "site_wide_benchmark_pct": fmt_rate(site_wide_engagement_rate),
            "google_landing_page_rating": p.get("google_rating", "UNAVAILABLE"),
            "meta_conversion_rate_ranking": p.get("meta_ranking", "UNKNOWN"),
            "severity": p.get("severity", "ok"),
        })

    user_message = json.dumps({
        "client": client_name,
        "date_range": date_range,
        "site_wide_engagement_rate_pct": fmt_rate(site_wide_engagement_rate),
        "landing_pages": pages_payload,
    }, ensure_ascii=False, indent=2)

    response = client.messages.create(
        model=model,
        max_tokens=4096,
        system=[
            {
                "type": "text",
                "text": _SYSTEM_PROMPT,
                "cache_control": {"type": "ephemeral"},
            }
        ],
        messages=[{"role": "user", "content": user_message}],
    )

    raw = response.content[0].text.strip()

    # Strip accidental markdown fences if present
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
        raw = raw.rsplit("```", 1)[0].strip()

    try:
        result = json.loads(raw)
    except json.JSONDecodeError as e:
        logger.error("Claude returned invalid JSON for %s: %s\nRaw: %s", client_name, e, raw[:500])
        result = {"summary": raw, "pages": [], "priority_list": []}

    usage = response.usage
    logger.info(
        "Claude [%s]: input=%d, output=%d, cache_read=%d, cache_created=%d",
        client_name,
        usage.input_tokens,
        usage.output_tokens,
        getattr(usage, "cache_read_input_tokens", 0),
        getattr(usage, "cache_creation_input_tokens", 0),
    )

    return result
