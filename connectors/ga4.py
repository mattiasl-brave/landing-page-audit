"""GA4 engagement data via google-analytics-data Python library."""

import json
import logging
import os
from typing import Optional

from google.analytics.data_v1beta import BetaAnalyticsDataClient
from google.analytics.data_v1beta.types import (
    DateRange,
    Dimension,
    Metric,
    RunReportRequest,
)
from google.oauth2 import service_account

from utils.url_normalize import normalize_url
from utils.severity import PAID_CHANNELS  # noqa: F401 — re-exported for convenience

logger = logging.getLogger(__name__)

_GA4_SCOPES = ["https://www.googleapis.com/auth/analytics.readonly"]


def _build_client(service_account_env: str) -> BetaAnalyticsDataClient:
    """Build GA4 client from either a file path or an inline JSON string."""
    raw = service_account_env.strip()
    if not raw:
        raise EnvironmentError("GA4_SERVICE_ACCOUNT_JSON is not set")

    if raw.startswith("{"):
        info = json.loads(raw)
        creds = service_account.Credentials.from_service_account_info(
            info, scopes=_GA4_SCOPES
        )
    else:
        if not os.path.isfile(raw):
            raise FileNotFoundError(f"GA4 service account file not found: {raw}")
        creds = service_account.Credentials.from_service_account_file(
            raw, scopes=_GA4_SCOPES
        )

    return BetaAnalyticsDataClient(credentials=creds)


def get_landing_page_engagement(
    property_id: str,
    start_date: str,
    end_date: str,
    ga4_service_account_env: Optional[str] = None,
) -> dict:
    """
    Query GA4 for engagement metrics broken down by landing page and channel group.

    Returns:
    {
        "site_wide_engagement_rate": 0.523,
        "pages": {
            "/products/machines": {
                "by_channel": {
                    "Paid Social": {
                        "sessions": 250, "engaged_sessions": 71,
                        "engagement_rate": 0.285, "avg_session_duration": 45.2,
                        "conversions": 3
                    },
                    ...
                },
                "total_sessions": 890,
                "total_conversions": 28,
            }
        }
    }
    """
    if ga4_service_account_env is None:
        from config import GA4_SERVICE_ACCOUNT_JSON
        ga4_service_account_env = GA4_SERVICE_ACCOUNT_JSON

    client = _build_client(ga4_service_account_env)
    date_range = [DateRange(start_date=start_date, end_date=end_date)]

    # Per-page per-channel breakdown
    report = client.run_report(
        RunReportRequest(
            property=property_id,
            dimensions=[
                Dimension(name="landingPagePlusQueryString"),
                Dimension(name="sessionDefaultChannelGroup"),
            ],
            metrics=[
                Metric(name="sessions"),
                Metric(name="engagedSessions"),
                Metric(name="engagementRate"),
                Metric(name="averageSessionDuration"),
                Metric(name="conversions"),
            ],
            date_ranges=date_range,
            keep_empty_rows=False,
        )
    )

    pages: dict[str, dict] = {}
    for row in report.rows:
        raw_path = row.dimension_values[0].value
        channel = row.dimension_values[1].value
        norm_path = normalize_url(raw_path)

        sessions = int(row.metric_values[0].value or 0)
        engaged = int(row.metric_values[1].value or 0)
        eng_rate = float(row.metric_values[2].value or 0)
        avg_dur = float(row.metric_values[3].value or 0)
        conversions = float(row.metric_values[4].value or 0)

        if norm_path not in pages:
            pages[norm_path] = {"by_channel": {}, "total_sessions": 0, "total_conversions": 0}

        pages[norm_path]["by_channel"][channel] = {
            "sessions": sessions,
            "engaged_sessions": engaged,
            "engagement_rate": round(eng_rate, 4),
            "avg_session_duration": round(avg_dur, 1),
            "conversions": conversions,
        }
        pages[norm_path]["total_sessions"] += sessions
        pages[norm_path]["total_conversions"] += conversions

    # Site-wide aggregate engagement rate
    site_report = client.run_report(
        RunReportRequest(
            property=property_id,
            metrics=[
                Metric(name="sessions"),
                Metric(name="engagedSessions"),
            ],
            date_ranges=date_range,
        )
    )

    total_sessions = 0
    total_engaged = 0
    for row in site_report.rows:
        total_sessions += int(row.metric_values[0].value or 0)
        total_engaged += int(row.metric_values[1].value or 0)

    site_wide = round(total_engaged / total_sessions, 4) if total_sessions > 0 else 0.0

    logger.info(
        "GA4 %s: %d pages, site-wide engagement %.1f%%",
        property_id, len(pages), site_wide * 100,
    )
    return {"site_wide_engagement_rate": site_wide, "pages": pages}


def ping(property_id: str, ga4_service_account_env: Optional[str] = None) -> bool:
    """Quick connectivity check — fetch one row of metadata."""
    if ga4_service_account_env is None:
        from config import GA4_SERVICE_ACCOUNT_JSON
        ga4_service_account_env = GA4_SERVICE_ACCOUNT_JSON
    try:
        client = _build_client(ga4_service_account_env)
        client.run_report(
            RunReportRequest(
                property=property_id,
                dimensions=[Dimension(name="sessionDefaultChannelGroup")],
                metrics=[Metric(name="sessions")],
                date_ranges=[DateRange(start_date="yesterday", end_date="yesterday")],
                limit=1,
            )
        )
        return True
    except Exception as e:
        logger.error("GA4 ping failed for %s: %s", property_id, e)
        return False
