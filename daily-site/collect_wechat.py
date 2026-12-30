#!/usr/bin/env python3
"""Put the new articles of the WeChat accounts in wechat.txt into one feed, feeds/wechat.xml.

run.sh runs this once per issue. WeChat has no feeds; Wechat2RSS (https://wechat2rss.xlab.app) makes them for some
hundred accounts, but an article often appears there a day after it was published, too late for an issue that covers
the last 24 hours. So this remembers what it has seen, and gives an article that appeared late the time it was found.
The real time is in the feed too, and local/wechat.py puts it back.
"""
import json
import re
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from html import unescape
from pathlib import Path
from urllib.request import Request, urlopen

from collect_nodeseek import USER_AGENT, write

ROOT = Path(__file__).resolve().parent
ACCOUNTS, STATE, FEED = ROOT / "wechat.txt", ROOT / "state/wechat.json", ROOT / "feeds/wechat.xml"
BODY = "{http://purl.org/rss/1.0/modules/content/}encoded"
AT_ONCE, SECONDS = 4, 30
HANDED_ON = 23  # hours an article stays in the feed after it was found, so that an issue can be made again
LATE = 4  # days after which an article is no news, even when it was found just now
FIRST = 1  # days, for an account that was not read before
CHARS = 20000


def accounts(text: str) -> list[tuple[str, str]]:
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]
    return [tuple(part.strip() for part in line.rsplit(None, 1)) for line in lines]


def download(url: str) -> bytes:
    with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=SECONDS) as response:
        return response.read()


def plain(markup: str) -> str:
    """The text of an article, a line per paragraph."""
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", markup, flags=re.S | re.I)
    text = unescape(re.sub(r"<[^>]+>", " ", re.sub(r"</(p|section|h\d|li|div)>|<br\s*/?>", "\n", text, flags=re.I)))
    return re.sub(r"\s*\n\s*", "\n", re.sub(r"[^\S\n]+", " ", re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text))).strip()[:CHARS]


def read(account: tuple[str, str], get=download) -> tuple[str, list[dict] | None]:
    """The articles in the feed of one account, or None when it cannot be read."""
    name, url = account
    try:
        items = list(ET.fromstring(get(url)).iterfind("channel/item"))
        return name, [{"account": name, "title": (item.findtext("title") or "").strip(), "link": (item.findtext("link") or "").strip(),
                       "date": parsedate_to_datetime(item.findtext("pubDate")).astimezone(timezone.utc),
                       "text": plain(item.findtext(BODY) or item.findtext("description") or "")} for item in items]
    except Exception as exc:  # one broken feed must not stop the others
        print(f"WARNING: WeChat account {name}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return name, None


def fresh(found: dict[str, list[dict] | None], state: dict, now: datetime) -> list[dict]:
    """What to hand on. `state` holds when each article was found, and the accounts read so far."""
    chosen = []
    for name, articles in found.items():
        if articles is None:
            continue
        oldest = now - timedelta(days=LATE if name in state["read"] else FIRST)
        for one in articles:
            if one["link"] not in state["found"]:
                # Older ones are remembered as found long ago, so that they stay out.
                state["found"][one["link"]] = (now if one["date"] > oldest else datetime.min.replace(tzinfo=timezone.utc)).isoformat()
            if datetime.fromisoformat(state["found"][one["link"]]) > now - timedelta(hours=HANDED_ON):
                chosen.append(one)
        if name not in state["read"]:
            state["read"].append(name)
    listed = {one["link"] for articles in found.values() for one in articles or []}
    if all(articles is not None for articles in found.values()):  # else the articles of a broken feed would be new again
        state["found"] = {link: when for link, when in state["found"].items() if link in listed}
    return chosen


def feed(articles: list[dict], now: datetime) -> str:
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    for tag, text in (("title", "微信公众号"), ("link", "https://mp.weixin.qq.com"), ("description", "WeChat accounts, new articles")):
        ET.SubElement(channel, tag).text = text
    for one in articles:
        item = ET.SubElement(channel, "item")
        shown = max(one["date"], now - timedelta(minutes=10)) if one["date"] < now - timedelta(hours=HANDED_ON) else one["date"]
        for tag, text in (("title", one["title"]), ("link", one["link"]), ("guid", one["link"]), ("author", one["account"]),
                          ("pubDate", format_datetime(shown)), ("published", one["date"].isoformat()), ("description", one["text"])):
            ET.SubElement(item, tag).text = text
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss, encoding="unicode")


def main() -> int:
    if not ACCOUNTS.exists():
        return 0
    now = datetime.now(timezone.utc)
    state = {"found": {}, "read": []} | (json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {})
    with ThreadPoolExecutor(AT_ONCE) as pool:
        found = dict(pool.map(read, accounts(ACCOUNTS.read_text(encoding="utf-8"))))
    articles = fresh(found, state, now)
    write(FEED, feed(articles, now))
    write(STATE, json.dumps(state, ensure_ascii=False))
    broken = sum(one is None for one in found.values())
    print(f"WeChat: {len(articles)} new articles from {len({one['account'] for one in articles})} of {len(found)} accounts" + (f", {broken} could not be read" if broken else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
