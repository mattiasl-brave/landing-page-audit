"""Slack notification on routine completion."""

import logging
from typing import Optional

import requests

logger = logging.getLogger(__name__)

_API_URL = "https://slack.com/api/chat.postMessage"


def notify_completion(
    results: list[dict],
    critical_pages: list[dict],
    report_dir: str,
    bot_token: Optional[str] = None,
    channel_id: Optional[str] = None,
) -> None:
    if bot_token is None:
        from config import SLACK_BOT_TOKEN
        bot_token = SLACK_BOT_TOKEN
    if channel_id is None:
        from config import SLACK_CHANNEL_ID
        channel_id = SLACK_CHANNEL_ID

    ok_results = [r for r in results if r.get("status") == "ok"]
    errored = [r for r in results if r.get("status") == "errored"]

    total_clients = len(ok_results)
    total_critical = sum(
        len([p for p in r.get("pages", []) if p["severity"] == "critical"])
        for r in ok_results
    )
    clients_with_critical = len([
        r for r in ok_results
        if any(p["severity"] == "critical" for p in r.get("pages", []))
    ])

    header = (
        f":bar_chart: *Monthly Landing Page Audit complete* — "
        f"{total_clients} clients analyzed, "
        f"*{total_critical} critical pages* across {clients_with_critical} clients"
    )
    if errored:
        header += f" | :warning: {len(errored)} client(s) errored: {', '.join(r['client'] for r in errored)}"

    blocks = [
        {"type": "section", "text": {"type": "mrkdwn", "text": header}},
        {"type": "divider"},
    ]

    # Top 5 critical pages
    top_critical = sorted(
        critical_pages,
        key=lambda p: (p.get("engagement_gap_pp") or 0),
    )[:5]

    if top_critical:
        lines = ["*Top critical pages:*"]
        for p in top_critical:
            gap_str = f"{p['engagement_gap_pp']:+.1f}pp" if p.get("engagement_gap_pp") is not None else ""
            reason_parts = []
            if gap_str:
                reason_parts.append(f"gap {gap_str}")
            if p.get("google_rating") in ("BELOW_AVERAGE", "Below average"):
                reason_parts.append("Google: Below avg")
            if p.get("meta_ranking") in ("Below average", "BELOW_AVERAGE"):
                reason_parts.append("Meta: Below avg")
            reason = " · ".join(reason_parts) if reason_parts else "see report"
            lines.append(f"• *{p['client']}* — `{p['path']}` — {reason}")
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)}})
    else:
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": ":white_check_mark: No critical pages found this month."},
        })

    blocks.append({
        "type": "section",
        "text": {"type": "mrkdwn", "text": f":file_folder: Reports saved to `{report_dir}`"},
    })

    payload = {
        "channel": channel_id,
        "text": f"Landing Page Audit complete — {total_critical} critical pages found",
        "blocks": blocks,
    }

    try:
        resp = requests.post(
            _API_URL,
            headers={"Authorization": f"Bearer {bot_token}", "Content-Type": "application/json"},
            json=payload,
            timeout=15,
        )
        data = resp.json()
        if not data.get("ok"):
            logger.error("Slack API error: %s", data.get("error"))
        else:
            logger.info("Slack notification posted to %s", channel_id)
    except Exception as e:
        logger.error("Failed to post Slack notification: %s", e)


def ping(bot_token: Optional[str] = None, channel_id: Optional[str] = None) -> bool:
    """Verify bot can post to the channel."""
    if bot_token is None:
        from config import SLACK_BOT_TOKEN
        bot_token = SLACK_BOT_TOKEN
    if channel_id is None:
        from config import SLACK_CHANNEL_ID
        channel_id = SLACK_CHANNEL_ID
    try:
        resp = requests.post(
            "https://slack.com/api/auth.test",
            headers={"Authorization": f"Bearer {bot_token}"},
            timeout=10,
        )
        return resp.json().get("ok", False)
    except Exception as e:
        logger.error("Slack ping failed: %s", e)
        return False
