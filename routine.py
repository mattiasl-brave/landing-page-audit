#!/usr/bin/env python3
"""Monthly landing page audit routine."""

import argparse
import csv
import json
import logging
import time
from datetime import date
from pathlib import Path
from typing import Optional

import config
from connectors import ga4 as ga4_connector
from connectors import claude as claude_connector
from connectors import slack as slack_connector
from connectors.middleware import MiddlewareClient
from utils.url_normalize import normalize_url, match_paid_to_ga4
from utils.severity import classify_severity, PAID_CHANNELS

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)


def load_clients(client_filter: Optional[str] = None) -> list[dict]:
    clients_path = Path(__file__).parent / "clients.json"
    with open(clients_path) as f:
        clients = json.load(f)
    if client_filter:
        clients = [c for c in clients if c["name"].lower() == client_filter.lower()]
        if not clients:
            raise ValueError(f"Client '{client_filter}' not found in clients.json")
    return clients


def _weighted_rate(channels: dict, channel_names: set) -> tuple[int, Optional[float]]:
    """Return (total_sessions, weighted_engagement_rate) for a subset of channels."""
    total_sessions = sum(
        channels[ch]["sessions"] for ch in channel_names if ch in channels
    )
    total_engaged = sum(
        channels[ch]["engaged_sessions"] for ch in channel_names if ch in channels
    )
    rate = round(total_engaged / total_sessions, 4) if total_sessions > 0 else None
    return total_sessions, rate


def audit_client(client: dict, middleware: MiddlewareClient) -> dict:
    name = client["name"]
    t0 = time.time()
    logger.info("[%s] Starting audit (%s → %s)", name, config.START_DATE, config.END_DATE)

    # ── Step 1: Collect paid landing pages ───────────────────────────────────
    paid_urls: dict[str, dict] = {}  # norm_path → {full_url, spend_signal, sources}

    if client.get("meta_ad_account_ids"):
        for account_id in client["meta_ad_account_ids"]:
            for item in middleware.get_meta_paid_urls(
                account_id=account_id,
                start_date=config.START_DATE.isoformat(),
                end_date=config.END_DATE.isoformat(),
            ):
                norm = normalize_url(item["url"])
                entry = paid_urls.setdefault(norm, {
                    "full_url": item["url"],
                    "spend_signal": item.get("spend_signal", "low"),
                    "sources": set(),
                })
                entry["sources"].add("meta")
                # Keep highest spend signal
                if item.get("spend_signal") == "high":
                    entry["spend_signal"] = "high"
                elif item.get("spend_signal") == "medium" and entry["spend_signal"] == "low":
                    entry["spend_signal"] = "medium"

    if client.get("google_ads_customer_id"):
        for item in middleware.get_google_ads_paid_urls(
            customer_id=client["google_ads_customer_id"],
            start_date=config.START_DATE.isoformat(),
            end_date=config.END_DATE.isoformat(),
        ):
            norm = normalize_url(item["url"])
            entry = paid_urls.setdefault(norm, {
                "full_url": item["url"],
                "spend_signal": item.get("spend_signal", "low"),
                "sources": set(),
            })
            entry["sources"].add("google")
            if item.get("spend_signal") == "high":
                entry["spend_signal"] = "high"
            elif item.get("spend_signal") == "medium" and entry["spend_signal"] == "low":
                entry["spend_signal"] = "medium"

    logger.info("[%s] %d unique paid landing pages", name, len(paid_urls))
    if not paid_urls:
        logger.warning("[%s] No paid landing pages found — skipping GA4 and analysis", name)
        return {
            "client": name,
            "pages": [],
            "claude_analysis": None,
            "site_wide_engagement_rate": 0.0,
            "unmatched_paid_urls": [],
            "status": "ok",
        }

    # ── Step 2: GA4 engagement data ──────────────────────────────────────────
    ga4_data = ga4_connector.get_landing_page_engagement(
        property_id=client["ga4_property_id"],
        start_date=config.START_DATE.isoformat(),
        end_date=config.END_DATE.isoformat(),
    )
    site_wide_avg = ga4_data["site_wide_engagement_rate"]
    ga4_pages = ga4_data["pages"]

    matched_urls, unmatched = match_paid_to_ga4(paid_urls, ga4_pages)

    # ── Step 3: Platform quality signals ─────────────────────────────────────
    quality: dict[str, dict] = {}  # norm_path → {google_rating, meta_ranking}

    if client.get("google_ads_customer_id"):
        for item in middleware.get_google_landing_page_quality(
            customer_id=client["google_ads_customer_id"],
            start_date=config.START_DATE.isoformat(),
            end_date=config.END_DATE.isoformat(),
        ):
            if item.get("url"):
                norm = normalize_url(item["url"])
                quality.setdefault(norm, {})["google_rating"] = item.get("quality_score", "UNAVAILABLE")

    if client.get("meta_ad_account_ids"):
        for account_id in client["meta_ad_account_ids"]:
            for item in middleware.get_meta_conversion_rate_ranking(
                account_id=account_id,
                start_date=config.START_DATE.isoformat(),
                end_date=config.END_DATE.isoformat(),
            ):
                if item.get("url"):
                    norm = normalize_url(item["url"])
                    quality.setdefault(norm, {})["meta_ranking"] = item.get(
                        "conversion_rate_ranking", "UNKNOWN"
                    )

    # ── Step 4: Assemble per-page data ────────────────────────────────────────
    pages = []
    for norm_path, url_info in matched_urls.items():
        ga4_page = ga4_pages.get(norm_path, {})
        channels = ga4_page.get("by_channel", {})

        non_paid_names = set(channels.keys()) - PAID_CHANNELS

        paid_sessions, paid_rate = _weighted_rate(channels, PAID_CHANNELS)
        _, non_paid_rate = _weighted_rate(channels, non_paid_names)

        # Per-source breakdown
        _, paid_social_rate = _weighted_rate(channels, {"Paid Social"})
        _, paid_search_rate = _weighted_rate(channels, {"Paid Search"})
        _, organic_rate = _weighted_rate(channels, {"Organic Search"})
        _, direct_rate = _weighted_rate(channels, {"Direct"})

        gap: Optional[float] = None
        if paid_rate is not None and non_paid_rate is not None:
            gap = round((paid_rate - non_paid_rate) * 100, 2)

        signals = quality.get(norm_path, {})
        severity = classify_severity(
            engagement_gap_pp=gap,
            google_rating=signals.get("google_rating"),
            meta_ranking=signals.get("meta_ranking"),
        )

        pages.append({
            "path": norm_path,
            "full_url": url_info["full_url"],
            "spend_signal": url_info["spend_signal"],
            "sessions_paid": paid_sessions,
            "engagement_rate_paid": paid_rate,
            "engagement_rate_paid_social": paid_social_rate,
            "engagement_rate_paid_search": paid_search_rate,
            "engagement_rate_organic": organic_rate,
            "engagement_rate_direct": direct_rate,
            "engagement_gap_pp": gap,
            "google_rating": signals.get("google_rating", "UNAVAILABLE"),
            "meta_ranking": signals.get("meta_ranking", "UNKNOWN"),
            "severity": severity,
        })

    # Sort by severity then gap for consistent output
    pages.sort(key=lambda p: (
        {"critical": 0, "watch": 1, "ok": 2}[p["severity"]],
        p["engagement_gap_pp"] or 0,
    ))

    logger.info(
        "[%s] Pages: %d total — %d critical, %d watch, %d ok",
        name,
        len(pages),
        sum(1 for p in pages if p["severity"] == "critical"),
        sum(1 for p in pages if p["severity"] == "watch"),
        sum(1 for p in pages if p["severity"] == "ok"),
    )

    # ── Claude analysis ───────────────────────────────────────────────────────
    claude_result = None
    if pages:
        claude_result = claude_connector.analyze_client(
            client_name=name,
            date_range=f"{config.START_DATE.isoformat()} to {config.END_DATE.isoformat()}",
            site_wide_engagement_rate=site_wide_avg,
            pages=pages,
        )

    elapsed = time.time() - t0
    logger.info("[%s] Done in %.1fs", name, elapsed)

    return {
        "client": name,
        "pages": pages,
        "claude_analysis": claude_result,
        "site_wide_engagement_rate": site_wide_avg,
        "unmatched_paid_urls": unmatched,
        "status": "ok",
    }


# ── Report writers ────────────────────────────────────────────────────────────

def _fmt_rate(v: Optional[float]) -> str:
    return f"{v:.1%}" if v is not None else "—"


def _fmt_gap(v: Optional[float]) -> str:
    return f"{v:+.1f}" if v is not None else "—"


def write_client_report(result: dict, report_dir: Path) -> None:
    name = result["client"]
    safe_name = name.replace(" ", "_")
    pages = result["pages"]
    analysis = result.get("claude_analysis") or {}

    lines = [
        f"# {name} — Landing Page Audit",
        f"",
        f"**Date range:** {config.START_DATE.isoformat()} to {config.END_DATE.isoformat()}  ",
        f"**Site-wide engagement rate:** {result['site_wide_engagement_rate']:.1%}  ",
        f"**Pages audited:** {len(pages)} "
        f"({sum(1 for p in pages if p['severity']=='critical')} critical, "
        f"{sum(1 for p in pages if p['severity']=='watch')} watch, "
        f"{sum(1 for p in pages if p['severity']=='ok')} ok)",
        "",
    ]

    if analysis.get("summary"):
        lines += ["## Summary", "", analysis["summary"], ""]

    # Per-page analysis (critical and watch only)
    analysis_pages = {p["path"]: p for p in analysis.get("pages", [])}
    priority_list = analysis.get("priority_list", [])

    if analysis_pages:
        lines += ["## Analysis", ""]
        for p in pages:
            if p["severity"] not in ("critical", "watch"):
                continue
            icon = "🔴" if p["severity"] == "critical" else "🟡"
            ap = analysis_pages.get(p["path"], {})
            rank = priority_list.index(p["path"]) + 1 if p["path"] in priority_list else "—"

            lines += [
                f"### {icon} `{p['path']}` — Priority #{rank}",
                "",
                f"**Assessment:** {ap.get('assessment', '_No analysis_')}",
                "",
                f"**Paid vs. Organic:** {ap.get('paid_vs_organic_interpretation', '—')}",
                "",
            ]
            recs = ap.get("recommendations", [])
            if recs:
                lines.append("**Recommendations:**")
                for rec in recs:
                    lines.append(f"- {rec}")
                lines.append("")

    # Raw data table
    lines += [
        "## Raw Data",
        "",
        "| Path | Spend | Sessions (Paid) | ER Paid | ER Organic | Gap (pp) | Google Rating | Meta Ranking | Severity |",
        "|------|-------|-----------------|---------|------------|----------|---------------|--------------|----------|",
    ]
    for p in pages:
        lines.append(
            f"| `{p['path']}` | {p['spend_signal']} | {p['sessions_paid']:,} | "
            f"{_fmt_rate(p['engagement_rate_paid'])} | {_fmt_rate(p['engagement_rate_organic'])} | "
            f"{_fmt_gap(p['engagement_gap_pp'])} | {p['google_rating']} | "
            f"{p['meta_ranking']} | **{p['severity']}** |"
        )

    # Unmatched paid URLs
    if result.get("unmatched_paid_urls"):
        lines += [
            "",
            "## Unmatched Paid URLs",
            "",
            "_These paid URLs had no matching GA4 data. Likely causes: unresolved template variables "
            "(`{{campaign.name}}`), auto-tagging stripping paths, or zero GA4 traffic to the page._",
            "",
        ]
        for url in result["unmatched_paid_urls"]:
            lines.append(f"- `{url}`")

    out = report_dir / f"{safe_name}.md"
    out.write_text("\n".join(lines) + "\n")
    logger.info("[%s] Report written: %s", name, out)


def write_index(client_summaries: list[dict], critical_pages: list[dict], report_dir: Path) -> None:
    ok = [c for c in client_summaries if c["status"] == "ok"]
    errored = [c for c in client_summaries if c["status"] == "errored"]
    total_critical = sum(c["critical"] for c in ok)
    clients_with_critical = sum(1 for c in ok if c["critical"] > 0)

    lines = [
        "# Agency Landing Page Audit",
        "",
        f"**Date range:** {config.START_DATE.isoformat()} to {config.END_DATE.isoformat()}  ",
        f"**{len(ok)} clients analyzed, {total_critical} critical pages found across {clients_with_critical} clients**",
    ]
    if errored:
        lines.append(f"**Errors:** {len(errored)} client(s) failed — {', '.join(c['name'] for c in errored)}")
    lines.append("")

    # Client summary table — sorted by critical desc, then watch desc
    lines += [
        "## Client Summary",
        "",
        "| Client | # Critical | # Watch | # OK | Worst Gap | Report |",
        "|--------|-----------|---------|------|-----------|--------|",
    ]
    sorted_summaries = sorted(
        client_summaries,
        key=lambda c: (-c.get("critical", 0), -c.get("watch", 0)),
    )
    for c in sorted_summaries:
        if c["status"] == "errored":
            lines.append(f"| {c['name']} | — | — | — | — | ❌ ERROR |")
        else:
            gap_str = f"{c['worst_gap']:+.1f}pp" if c.get("worst_gap") is not None else "—"
            safe = c["name"].replace(" ", "_")
            link = f"[{c['name']}](./{safe}.md)"
            lines.append(
                f"| {link} | **{c['critical']}** | {c['watch']} | {c['ok']} | {gap_str} | [→](./{safe}.md) |"
            )

    # Quick-scan critical list
    lines += [
        "",
        "## Critical Pages — Quick Scan",
        "",
    ]
    if critical_pages:
        sorted_critical = sorted(critical_pages, key=lambda p: p.get("engagement_gap_pp") or 0)
        for p in sorted_critical:
            reasons = []
            if p.get("engagement_gap_pp") is not None and p["engagement_gap_pp"] < -15:
                reasons.append(f"engagement gap {p['engagement_gap_pp']:+.1f}pp")
            if p.get("google_rating") in ("BELOW_AVERAGE", "Below average"):
                reasons.append("Google: Below average")
            if p.get("meta_ranking") in ("Below average", "BELOW_AVERAGE"):
                reasons.append("Meta: Below average")
            reason = " · ".join(reasons) if reasons else "see report"
            lines.append(f"- **{p['client']}** — `{p['path']}` — {reason}")
    else:
        lines.append("_No critical pages this month._")

    out = report_dir / "00_INDEX.md"
    out.write_text("\n".join(lines) + "\n")
    logger.info("Index written: %s", out)


def write_csv(all_page_rows: list[dict], report_dir: Path) -> None:
    cols = [
        "client", "path", "full_url", "spend_signal",
        "sessions_paid", "engagement_rate_paid",
        "engagement_rate_organic", "engagement_gap_pp",
        "google_rating", "meta_ranking", "severity",
    ]
    out = report_dir / "all_pages.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(all_page_rows)
    logger.info("CSV written: %s (%d rows)", out, len(all_page_rows))


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Monthly landing page audit")
    parser.add_argument("--client", help="Audit a single client by name")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Generate reports but skip Slack notification"
    )
    args = parser.parse_args()

    report_date = date.today().isoformat()
    report_dir = Path(config.REPORTS_DIR) / report_date
    report_dir.mkdir(parents=True, exist_ok=True)

    clients = load_clients(args.client)
    logger.info(
        "Auditing %d client(s) | %s → %s | reports → %s",
        len(clients), config.START_DATE, config.END_DATE, report_dir,
    )

    middleware = MiddlewareClient(base_url=config.require_env("MIDDLEWARE_BASE_URL"))

    results = []
    for client in clients:
        try:
            result = audit_client(client, middleware)
        except Exception as exc:
            logger.error("[%s] FAILED: %s", client["name"], exc, exc_info=True)
            result = {"client": client["name"], "status": "errored", "error": str(exc), "pages": []}
        results.append(result)

    # Collect aggregates
    all_page_rows = []
    client_summaries = []
    all_critical = []

    for r in results:
        pages = r.get("pages", [])
        if r["status"] == "errored":
            client_summaries.append({"name": r["client"], "critical": 0, "watch": 0, "ok": 0, "status": "errored"})
            continue

        critical = [p for p in pages if p["severity"] == "critical"]
        watch = [p for p in pages if p["severity"] == "watch"]
        ok_pages = [p for p in pages if p["severity"] == "ok"]

        worst_gap = min(
            (p["engagement_gap_pp"] for p in critical if p["engagement_gap_pp"] is not None),
            default=None,
        )
        client_summaries.append({
            "name": r["client"],
            "critical": len(critical),
            "watch": len(watch),
            "ok": len(ok_pages),
            "worst_gap": worst_gap,
            "status": "ok",
        })

        for p in critical:
            all_critical.append({**p, "client": r["client"]})

        for p in pages:
            all_page_rows.append({"client": r["client"], **p})

        write_client_report(r, report_dir)

    write_index(client_summaries, all_critical, report_dir)
    write_csv(all_page_rows, report_dir)

    logger.info("All reports written to %s", report_dir)

    if not args.dry_run:
        slack_connector.notify_completion(
            results=results,
            critical_pages=all_critical,
            report_dir=str(report_dir),
        )
    else:
        logger.info("Dry run — Slack notification skipped")


if __name__ == "__main__":
    main()
