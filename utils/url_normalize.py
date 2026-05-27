"""URL normalization and paid-to-GA4 path matching."""

import logging
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


def normalize_url(url: str) -> str:
    """Return lowercased path only, trailing slash stripped, no query/fragment."""
    try:
        parsed = urlparse(url.strip().lower())
        path = parsed.path.rstrip("/") or "/"
        return path
    except Exception:
        logger.warning("Could not normalize URL: %s", url)
        return url.strip().lower()


def has_template_variable(url: str) -> bool:
    """Detect unresolved ad template variables like {{campaign.name}}."""
    return "{{" in url or "}}" in url


def spend_signal(spend: float) -> str:
    from config import SPEND_HIGH_THRESHOLD, SPEND_MED_THRESHOLD
    if spend >= SPEND_HIGH_THRESHOLD:
        return "high"
    if spend >= SPEND_MED_THRESHOLD:
        return "medium"
    return "low"


def match_paid_to_ga4(
    paid_urls: dict,
    ga4_pages: dict,
) -> tuple[dict, list[str]]:
    """
    Match normalized paid URL paths against GA4 page data.

    Returns (matched_paths, unmatched_list).
    Logs each unmatched URL with a note about likely cause
    (template variables, auto-tagging, zero GA4 traffic).
    """
    matched = {}
    unmatched = []

    for norm_path, url_info in paid_urls.items():
        full_url = url_info.get("full_url", norm_path)

        if has_template_variable(full_url):
            logger.warning(
                "Paid URL contains unresolved template variable — skipping match: %s",
                full_url,
            )
            unmatched.append(full_url)
            continue

        if norm_path in ga4_pages:
            matched[norm_path] = url_info
        else:
            logger.warning(
                "Paid URL path '%s' (from %s) has no GA4 data. "
                "Possible causes: auto-tagging stripping params, zero organic traffic, "
                "GA4 filter on channel, or path mismatch.",
                norm_path,
                full_url,
            )
            unmatched.append(full_url)
            # Still include in output with empty GA4 data so the page appears in the report
            matched[norm_path] = url_info

    return matched, unmatched
