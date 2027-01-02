#!/usr/bin/env python3
"""Put the new articles of WeChat accounts into one list, feeds/wechat.json, from which local/wechat.py chooses.

run.sh runs this once per issue. WeChat has no feeds, but others make some:
- those in wechat.txt, one per account, with the whole text of each article;
- Doonsec (https://wechat.doonsec.com), which gathers the articles of accounts on security, several hundred a day. It
  gives the title and sometimes an introduction, and one of its two feeds holds only what its own filter found good.
The articles themselves are not fetched: WeChat's robots.txt keeps programs out. So an article that only Doonsec has
is listed without its text.

An article often appears in these feeds a day after it was published. So this remembers what it has seen, and hands on
what is new to it.
"""
import gzip
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path
from urllib.request import Request, urlopen

from collect_nodeseek import USER_AGENT, write

ROOT = Path(__file__).resolve().parent
ACCOUNTS, STATE, OUT = ROOT / "wechat.txt", ROOT / "state/wechat.json", ROOT / "feeds/wechat.json"
DOONSEC = {"Doonsec 精选": "https://wechat.doonsec.com/rss/bayes_rss.xml", "Doonsec": "https://wechat.doonsec.com/rss/rss.xml"}
BODY = "{http://purl.org/rss/1.0/modules/content/}encoded"
SHANGHAI = timezone(timedelta(hours=8))
AT_ONCE, SECONDS, GIVE_UP = 4, 30, 120  # feeds at a time; seconds for one of them; seconds after which the rest is left out
HANDED_ON = 23  # hours an article stays in the list after it was found, so that a page can be made again
LATE = 4  # days after which an article is no news, even when it was found just now
FIRST = 1  # days, the first time this runs
LONG_AGO = datetime.min.replace(tzinfo=timezone.utc)
CHARS = 8000


def accounts(text: str) -> list[tuple[str, str]]:
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]
    return [tuple(part.strip() for part in line.rsplit(None, 1)) for line in lines]


def download(url: str) -> bytes:
    with urlopen(Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}), timeout=SECONDS) as response:
        body = response.read()
        return gzip.decompress(body) if response.headers.get("Content-Encoding") == "gzip" else body


def plain(markup: str) -> str:
    """The text of an article, a line per paragraph."""
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", markup, flags=re.S | re.I)
    text = unescape(re.sub(r"<[^>]+>", " ", re.sub(r"</(p|section|h\d|li|div)>|<br\s*/?>", "\n", text, flags=re.I)))
    return re.sub(r"\s*\n\s*", "\n", re.sub(r"[^\S\n]+", " ", re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text))).strip()[:CHARS]


def words(text: str | None) -> str:
    """A line of text. Doonsec's feeds have remains of WeChat's own code in it, such as \\\\x26quot; for a quotation mark,
    or only xa0 for a space."""
    text = re.sub(r"\\+x([0-9a-fA-F]{2})", lambda code: chr(int(code[1], 16)), text or "")
    text = re.sub(r"(?<!0)xa0(?![0-9a-f])", " ", text)
    text = re.sub(r"\\+u200[b-f]|[\u200b-\u200f\ufeff]", "", unescape(unescape(text)))
    return " ".join(re.sub(r"<[^>]+>|\\+(?=[\"'n])", " ", text).split())


def intro(text: str | None, title: str) -> str:
    """What stands under the title in WeChat, unless it is a disclaimer or the title again."""
    said, bare = words(text), lambda text: re.sub(r"\W", "", text)
    return "" if re.match(r"(免责)?声明", said) or bare(said) in bare(title) else said


def when(text: str) -> datetime:
    """Doonsec's times are those of Shanghai and do not say so."""
    try:
        moment, zone = datetime.fromisoformat(text), SHANGHAI
    except ValueError:
        moment, zone = parsedate_to_datetime(text), timezone.utc
    return (moment if moment.tzinfo else moment.replace(tzinfo=zone)).astimezone(timezone.utc)


def read(feed: tuple[str, str], get=download) -> tuple[str, list[dict] | None]:
    """The articles in a feed, or None when it cannot be read."""
    name, url = feed
    try:
        found, channel = [], ET.fromstring(get(url)).find("channel")
        account = words(channel.findtext("title")) or name  # accounts change their names
        for item in channel.iterfind("item"):
            one = {"account": account, "title": words(item.findtext("title")), "link": (item.findtext("link") or "").strip(), "date": when(item.findtext("pubDate"))}
            if name in DOONSEC:
                one |= {"account": words(item.findtext("author")), "intro": intro(item.findtext("description"), one["title"]), "text": ""}
            else:
                one |= {"intro": "", "text": plain(item.findtext(BODY) or item.findtext("description") or "")}
            if one["title"]:
                found.append(one)
        return name, found
    except Exception as exc:  # one broken feed must not stop the others
        print(f"WARNING: WeChat, {name}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return name, None


def key(article: dict) -> str:
    """The same in all feeds, which have different links to one article and different names for one account."""
    title = re.sub(r"\W", "", article["title"]).lower()
    return title if len(title) > 7 else f"{article['account']} {title}"


def together(found: dict[str, list[dict] | None]) -> dict[str, dict]:
    """Each article once, with what any of the feeds says about it."""
    articles: dict[str, dict] = {}
    for one in (one for listed in found.values() for one in listed or []):
        known = articles.setdefault(key(one), dict(one))
        known |= {"intro": known["intro"] or one["intro"], "text": known["text"] or one["text"], "date": min(known["date"], one["date"])}
    return articles


def fresh(found: dict[str, list[dict] | None], seen: dict[str, str], now: datetime) -> list[dict]:
    """What to hand on, the newest first. `seen` holds when each article was found, and is kept for the next run."""
    articles, oldest = together(found), now - timedelta(days=LATE if seen else FIRST)
    for name, one in articles.items():
        seen.setdefault(name, (now if one["date"] > oldest else LONG_AGO).isoformat())
    if None not in found.values():  # else the articles of a broken feed would be new again
        for name in seen.keys() - articles.keys():
            del seen[name]
    new = [one for name, one in articles.items() if datetime.fromisoformat(seen[name]) > now - timedelta(hours=HANDED_ON)]
    return sorted(new, key=lambda one: one["date"], reverse=True)


def main() -> int:
    if not ACCOUNTS.exists():
        return 0
    now = datetime.now(timezone.utc)
    seen = json.loads(STATE.read_text(encoding="utf-8")).get("seen", {}) if STATE.exists() else {}
    stop = time.monotonic() + GIVE_UP
    with ThreadPoolExecutor(AT_ONCE) as pool:
        found = dict(pool.map(lambda feed: read(feed) if time.monotonic() < stop else (feed[0], None),
                              [*DOONSEC.items(), *accounts(ACCOUNTS.read_text(encoding="utf-8"))]))
    articles = fresh(found, seen, now)
    write(OUT, json.dumps({"made": now.isoformat(), "articles": [one | {"date": one["date"].isoformat()} for one in articles]}, ensure_ascii=False))
    write(STATE, json.dumps({"seen": seen}, ensure_ascii=False))
    broken = sum(listed is None for listed in found.values())
    print(f"WeChat: {len(articles)} new articles from {len({one['account'] for one in articles})} accounts, {sum(bool(one['text']) for one in articles)} with their text"
          + (f"; {broken} of {len(found)} feeds could not be read" if broken else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
