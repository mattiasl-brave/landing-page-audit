"""Severity classification for landing pages."""

from typing import Optional

# GA4 sessionDefaultChannelGroup values that count as paid traffic
PAID_CHANNELS = {"Paid Social", "Paid Search", "Cross-network", "Display"}

# Google Ads LandingPageView quality score enum values
GOOGLE_BELOW_AVERAGE = {"BELOW_AVERAGE", "Below average"}

# Meta conversion_rate_ranking values that trigger critical
META_BELOW_AVERAGE = {"Below average", "BELOW_AVERAGE"}


def classify_severity(
    engagement_gap_pp: Optional[float],
    google_rating: Optional[str],
    meta_ranking: Optional[str],
) -> str:
    """
    Returns 'critical', 'watch', or 'ok'.

    engagement_gap_pp = paid_engagement_rate - non_paid_engagement_rate (in pp).
    Negative value means paid underperforms non-paid.
    """
    google_below = google_rating in GOOGLE_BELOW_AVERAGE
    meta_below = meta_ranking in META_BELOW_AVERAGE

    if google_below or meta_below:
        return "critical"

    if engagement_gap_pp is not None:
        # Paid is worse than non-paid by more than threshold → critical/watch
        if engagement_gap_pp < -15.0:
            return "critical"
        if engagement_gap_pp < -5.0:
            return "watch"

    return "ok"
