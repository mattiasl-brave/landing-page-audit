"""
HTTP client for the existing Cloud Run FastAPI middleware (europe-north1).

The middleware handles OAuth / API auth for both Google Ads and Meta.
This module makes plain HTTP GET requests and normalises the responses.

Expected endpoint contract (adjust paths to match your actual middleware):

  GET /google-ads/ads
      ?customer_id=123-456-7890&start_date=YYYY-MM-DD&end_date=YYYY-MM-DD
      → [{"url": "https://...", "impressions": 123, "clicks": 12, "spend": 450.0}, ...]

  GET /google-ads/landing-page-quality
      ?customer_id=123-456-7890&start_date=YYYY-MM-DD&end_date=YYYY-MM-DD
      → [{"url": "https://...", "quality_score": "BELOW_AVERAGE"}, ...]
        quality_score values: ABOVE_AVERAGE | AVERAGE | BELOW_AVERAGE | UNKNOWN | UNAVAILABLE

  GET /meta/ads
      ?account_id=act_123456789&start_date=YYYY-MM-DD&end_date=YYYY-MM-DD
      → [{"url": "https://...", "spend": 1200.0}, ...]

  GET /meta/conversion-rankings
      ?account_id=act_123456789&start_date=YYYY-MM-DD&end_date=YYYY-MM-DD
      → [{"url": "https://...", "ad_id": "...", "conversion_rate_ranking": "UNKNOWN"}, ...]
        conversion_rate_ranking: ABOVE_AVERAGE | AVERAGE | BELOW_AVERAGE | UNKNOWN
"""

import logging
from typing import Optional

import requests

from utils.url_normalize import spend_signal

logger = logging.getLogger(__name__)

_TIMEOUT = 30  # seconds per request


class MiddlewareClient:
    def __init__(self, base_url: str):
        if not base_url:
            raise ValueError(
                "MIDDLEWARE_BASE_URL is not set. "
                "Point it at the Cloud Run FastAPI proxy URL."
            )
        self.base_url = base_url.rstrip("/")
        self._session = requests.Session()

    def _get(self, path: str, params: dict) -> list:
        url = f"{self.base_url}{path}"
        try:
            resp = self._session.get(url, params=params, timeout=_TIMEOUT)
            resp.raise_for_status()
            return resp.json()
        except requests.HTTPError as e:
            logger.error("Middleware %s returned %s: %s", url, e.response.status_code, e.response.text[:200])
            raise
        except Exception as e:
            logger.error("Middleware request failed for %s: %s", url, e)
            raise

    # ── Google Ads ───────────────────────────────────────────────────────────

    def get_google_ads_paid_urls(
        self, customer_id: str, start_date: str, end_date: str
    ) -> list[dict]:
        """
        Returns ads with impressions > 0. Each item: {url, impressions, clicks, spend, spend_signal}.
        """
        raw = self._get(
            "/google-ads/ads",
            {"customer_id": customer_id, "start_date": start_date, "end_date": end_date},
        )
        result = []
        for item in raw:
            if item.get("impressions", 0) > 0 and item.get("url"):
                item["spend_signal"] = spend_signal(float(item.get("spend", 0)))
                result.append(item)
        logger.info("Google Ads: %d paid URLs for customer %s", len(result), customer_id)
        return result

    def get_google_landing_page_quality(
        self, customer_id: str, start_date: str, end_date: str
    ) -> list[dict]:
        """
        Returns LandingPageView quality scores per URL.
        If the field is deprecated/empty in the middleware response, returns UNAVAILABLE.
        """
        try:
            raw = self._get(
                "/google-ads/landing-page-quality",
                {"customer_id": customer_id, "start_date": start_date, "end_date": end_date},
            )
        except Exception:
            logger.warning(
                "Landing page quality unavailable for %s — "
                "Google may have deprecated LandingPageView quality_score. "
                "Falling back to CTR/CVR proxies if available.",
                customer_id,
            )
            return []

        result = []
        for item in raw:
            if not item.get("quality_score"):
                item["quality_score"] = "UNAVAILABLE"
            result.append(item)

        empty = sum(1 for r in result if r["quality_score"] in ("UNAVAILABLE", "UNKNOWN"))
        if empty == len(result) and result:
            logger.warning(
                "All %d LandingPageView quality scores are %s for %s. "
                "Google may have moved this into Ad Strength — "
                "report will flag this and rely on GA4 signals instead.",
                len(result),
                "UNAVAILABLE/UNKNOWN",
                customer_id,
            )
        return result

    # ── Meta ─────────────────────────────────────────────────────────────────

    def get_meta_paid_urls(
        self, account_id: str, start_date: str, end_date: str
    ) -> list[dict]:
        """
        Returns ads with spend > 0. Each item: {url, spend, spend_signal}.
        """
        raw = self._get(
            "/meta/ads",
            {"account_id": account_id, "start_date": start_date, "end_date": end_date},
        )
        result = []
        for item in raw:
            if float(item.get("spend", 0)) > 0 and item.get("url"):
                item["spend_signal"] = spend_signal(float(item.get("spend", 0)))
                result.append(item)
        logger.info("Meta: %d paid URLs for account %s", len(result), account_id)
        return result

    def get_meta_conversion_rate_ranking(
        self, account_id: str, start_date: str, end_date: str
    ) -> list[dict]:
        """
        Returns conversion_rate_ranking per ad/URL.
        UNKNOWN is expected for most ads (< 500 conversion threshold).
        """
        raw = self._get(
            "/meta/conversion-rankings",
            {"account_id": account_id, "start_date": start_date, "end_date": end_date},
        )
        unknown_count = sum(1 for r in raw if r.get("conversion_rate_ranking") == "UNKNOWN")
        if raw:
            logger.info(
                "Meta conversion rankings for %s: %d/%d are UNKNOWN (< 500 conversion threshold)",
                account_id, unknown_count, len(raw),
            )
        return raw

    def ping(self) -> bool:
        """Health check — returns True if middleware is reachable."""
        try:
            resp = self._session.get(f"{self.base_url}/health", timeout=5)
            return resp.ok
        except Exception:
            return False
