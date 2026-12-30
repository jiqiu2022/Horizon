#!/usr/bin/env python3
"""Download the Linux.do posts of the last 24 hours, about 40 pages of 30, with a pause between them.

run.sh runs this once per issue. It writes two feeds:
  feeds/linuxdo-all.xml    every post, for the forum overview (local/forum.py)
  feeds/linuxdo-news.xml   the posts of the news section, for Horizon
robots.txt allows the list of newest posts but not the feeds of single sections, so the news comes from that list.
"""
import copy
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from collect_nodeseek import USER_AGENT, write

FEEDS = Path(__file__).resolve().parent / "feeds"
URL = "https://linux.do/latest.rss?order=created&page={}"
NEWS = "前沿快讯"
HOURS = 24
PAUSE = 2.5  # seconds between pages
MOST_PAGES, MOST_SECONDS = 80, 400


def download(url: str) -> bytes:
    """curl, because Linux.do turns Python's own HTTP clients away."""
    return subprocess.run(["curl", "-fsS", "-m", "30", "--retry", "2", "-A", USER_AGENT, url], capture_output=True, check=True).stdout


def newest(since: datetime, get=download) -> tuple[ET.Element | None, list[ET.Element]]:
    """The first page, for its header, and every post since then, each once."""
    first, posts, start = None, {}, time.monotonic()
    for page in range(MOST_PAGES):
        if page:
            time.sleep(PAUSE)
        try:
            rss = ET.fromstring(get(URL.format(page)))
        except (subprocess.CalledProcessError, ET.ParseError) as exc:
            reason = exc.stderr.decode(errors="replace").strip() if isinstance(exc, subprocess.CalledProcessError) else exc
            print(f"WARNING: Linux.do page {page + 1} failed, {len(posts)} posts so far: {reason}", file=sys.stderr)
            break
        first = rss if first is None else first
        recent = [item for item in rss.iterfind("channel/item") if parsedate_to_datetime(item.findtext("pubDate")) > since]
        posts.update((item.findtext("link"), item) for item in recent if item.findtext("link") not in posts)
        if not recent:  # not "the last one is old": pinned posts are old too
            break
        if time.monotonic() - start > MOST_SECONDS:
            print(f"WARNING: Linux.do took too long, stopped after {page + 1} pages", file=sys.stderr)
            break
    return first, list(posts.values())


def save(first: ET.Element, posts: list[ET.Element], path: Path) -> None:
    rss = copy.deepcopy(first)
    channel = rss.find("channel")
    for item in channel.findall("item"):
        channel.remove(item)
    channel.extend(posts)
    write(path, '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss, encoding="unicode"))


def main() -> int:
    every, news = FEEDS / "linuxdo-all.xml", FEEDS / "linuxdo-news.xml"
    for path in (every, news):  # a failed download must show up as a failed source, not old news
        path.unlink(missing_ok=True)
    start = time.monotonic()
    first, posts = newest(datetime.now(timezone.utc) - timedelta(hours=HOURS))
    if not posts:
        return 1
    save(first, posts, every)
    save(first, [post for post in posts if post.findtext("category") == NEWS], news)
    print(f"Linux.do: {len(posts)} posts of the last {HOURS} hours in {time.monotonic() - start:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
