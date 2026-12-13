"""Parser for markdown campaign briefs under dataset/campaign_briefs/."""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from code.schemas import CampaignBrief

_USD_RE = re.compile(r"USD\s*([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)


def _extract_field(text: str, label: str) -> str:
    m = re.search(rf"\*\*{re.escape(label)}\*\*\s*([^\r\n]+)", text)
    return m.group(1).strip() if m else ""


def _extract_usd(text: str) -> Decimal | None:
    m = _USD_RE.search(text)
    return Decimal(m.group(1)) if m else None


def parse_campaign_brief(path: Path) -> CampaignBrief:
    """Parse one campaign brief markdown file into a CampaignBrief dataclass."""
    text = path.read_text(encoding="utf-8")
    title_match = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
    cid_match = re.search(r"\*\*Campaign ID\*\*\s*`([^`]+)`", text)
    about_match = re.search(
        r"##\s*What the campaign is about\s*\n+(.*?)(?=\n##\s|\Z)", text, re.DOTALL
    )
    total_line = _extract_field(text, "Total budget")
    test_line = _extract_field(text, "Testing allowance")
    return CampaignBrief(
        campaign_id=cid_match.group(1).strip() if cid_match else "",
        title=title_match.group(1).strip() if title_match else path.stem,
        summary=about_match.group(1).strip() if about_match else "",
        primary_metric_desc=_extract_field(text, "Primary metric"),
        qualifying_outcome_desc=_extract_field(text, "Qualifying outcome"),
        total_budget_usd=_extract_usd(total_line),
        testing_allowance_usd=_extract_usd(test_line),
        decision_deadline_note=_extract_field(text, "Decision deadline"),
        file_path=str(path),
    )


def load_all_briefs(briefs_dir: Path) -> dict[str, CampaignBrief]:
    """Load all campaign briefs keyed by campaign_id."""
    if not briefs_dir.is_dir():
        raise FileNotFoundError(f"Campaign briefs directory not found: {briefs_dir}")
    briefs: dict[str, CampaignBrief] = {}
    for md_path in sorted(briefs_dir.glob("*.md")):
        brief = parse_campaign_brief(md_path)
        if not brief.campaign_id:
            raise ValueError(f"Missing Campaign ID in brief: {md_path}")
        briefs[brief.campaign_id] = brief
    return briefs
