"""Show WeChat articles with their account and the time they were published, see ../collect_wechat.py."""
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from src.orchestrator import HorizonOrchestrator

FEED = Path("/feeds/wechat.xml")


def published(feed: Path) -> dict[str, datetime]:
    if not feed.exists():
        return {}
    return {item.findtext("link"): datetime.fromisoformat(item.findtext("published")) for item in ET.parse(feed).iterfind("channel/item")}


def install() -> None:
    merge = HorizonOrchestrator.merge_cross_source_duplicates

    def with_accounts(self, items):
        times = published(FEED)
        for item in items:
            if str(item.url) in times:
                item.published_at = times[str(item.url)]
                item.metadata["feed_name"] = f"微信公众号 {item.author}"
        return merge(self, items)

    HorizonOrchestrator.merge_cross_source_duplicates = with_accounts
