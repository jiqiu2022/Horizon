"""Let the AI read the news itself, not just a headline or a repost.

Horizon passes on what a source's feed contains. Hacker News gives a title and comments, Telegram a
short retelling, and many feeds a teaser. install() adds three steps to Horizon's pipeline:

1. Linux.do posts that repost an article link to that article, with the thread as the discussion.
2. Items with little text get the full text of the page they link to.
3. Web search results used as references come with the text of the page, not only a snippet.

A page that cannot be read changes nothing: the item keeps the text it had.
"""
import asyncio
import logging
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup
from pydantic import HttpUrl

from src.extractors.trafilatura import TrafilaturaExtractor
from src.models import ContentItem, TrafilaturaExtractorConfig
from src.orchestrator import HorizonOrchestrator
from src.processing import tools

REPOSTS = Path("/feeds/linuxdo-news.xml")
ENOUGH = 1500  # characters; items with this much text are not fetched again
MIN_PAGE = 300  # anything shorter is a cookie notice or an error page
REFERENCE_CHARS = 3000  # per search result
AT_ONCE, PAGE_SECONDS, TOTAL_SECONDS = 10, 25, 150
RETRY_AFTER = 5  # seconds; sites that are asked for several pages at once may refuse one
# Forums the feeds already cover, and sites that show programs nothing useful or do not want them.
SKIP = ("linux.do", "nodeseek.com", "news.ycombinator.com", "techmeme.com", "t.me", "x.com", "twitter.com",
        "youtube.com", "youtu.be", "reddit.com", "mp.weixin.qq.com")
WHOLE = ("linux.do", "nodeseek.com")  # the feeds of these contain the whole text, however short

extractor = TrafilaturaExtractor(TrafilaturaExtractorConfig())


def on_site(url: str, sites: tuple[str, ...]) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == site or host.endswith("." + site) for site in sites)


def is_article(url: str) -> bool:
    """A page on another site: not a picture, and not a home page."""
    parts = urlsplit(url)
    return (parts.scheme in ("http", "https") and "." in (parts.hostname or "")
            and bool(parts.path.strip("/") or parts.query)
            and not on_site(url, ("linux.do", "ldstatic.com"))
            and not re.search(r"\.(png|jpe?g|gif|webp|svg|mp4)$", parts.path, re.I))


def original_link(post_html: str) -> str | None:
    """The article a post is about: its first link preview, or else its only outside link."""
    soup = BeautifulSoup(post_html, "html.parser")
    for card in soup.select("aside.onebox"):
        for link in [card.get("data-onebox-src"), *(a.get("href") for a in card.find_all("a", href=True))]:
            if link and is_article(link):
                return link
    links = {a["href"] for a in soup.find_all("a", href=True) if is_article(a["href"])}
    return links.pop() if len(links) == 1 else None


def reposts(feed: Path) -> dict[str, str]:
    """Thread address -> address of the original article."""
    if not feed.exists():
        return {}
    found = {}
    for post in ET.parse(feed).iterfind("channel/item"):
        link = original_link(post.findtext("description") or "")
        if link:
            found[(post.findtext("link") or "").strip()] = link
    return found


def link_to_originals(items: list[ContentItem], originals: dict[str, str]) -> int:
    count = 0
    for item in items:
        original = originals.get(str(item.url))
        if original:
            try:
                url = HttpUrl(original)
            except ValueError:
                continue
            item.metadata["discussion_url"] = str(item.url)
            item.url = url
            count += 1
    return count


async def read_page(url: str, client: httpx.AsyncClient) -> str | None:
    if on_site(url, SKIP):
        return None
    try:
        text = await asyncio.wait_for(extractor.extract(url, client), PAGE_SECONDS)
    except Exception:  # one unreadable page must never stop the briefing
        return None
    return text if text and len(text.strip()) >= MIN_PAGE else None


async def add_full_text(items: list[ContentItem], total_seconds: float = TOTAL_SECONDS) -> tuple[int, int]:
    """Returns how many pages were read, and how many were tried."""
    short = [i for i in items if i.profile != "cn-forum" and len(i.content or "") < ENOUGH]
    for item in short:  # until its page is read
        if not on_site(str(item.url), WHOLE):
            item.metadata["teaser_only"] = True
    todo = [i for i in short if not on_site(str(i.url), SKIP + WHOLE)]
    limit = asyncio.Semaphore(AT_ONCE)

    async def fill(item: ContentItem) -> bool:
        async with limit:
            text = await read_page(str(item.url), client)
        if not text:
            await asyncio.sleep(RETRY_AFTER)
            async with limit:
                text = await read_page(str(item.url), client)
        if not text:
            return False
        item.metadata.pop("teaser_only", None)
        if len(text) <= len(item.content or ""):
            return False
        item.content = f"{item.content}\n\n[Full text of the linked page]\n{text}" if item.content else text
        return True

    if not todo:
        return 0, 0
    async with httpx.AsyncClient(timeout=PAGE_SECONDS) as client:
        tasks = [asyncio.create_task(fill(item)) for item in todo]
        done, late = await asyncio.wait(tasks, timeout=total_seconds)
        for task in late:
            task.cancel()
        await asyncio.gather(*late, return_exceptions=True)
    return sum(task.result() for task in done), len(todo)


def readable(item: ContentItem) -> bool:
    """LWN marks articles only its subscribers can open with [$]."""
    return not (item.title.startswith("[$]") and on_site(str(item.url), ("lwn.net",)))


def install() -> None:
    logging.getLogger("src.extractors.trafilatura").setLevel(logging.ERROR)  # misses are counted below
    merge = HorizonOrchestrator.merge_cross_source_duplicates
    collect = HorizonOrchestrator.collect_for_digest

    def merge_with_originals(self, items):
        # Before merging, so that a repost and the same article from another source become one item.
        count = link_to_originals(items, reposts(REPOSTS))
        self.console.print(f"Linked {count} Linux.do posts to the original article")
        return merge(self, [item for item in items if readable(item)])

    async def collect_with_text(self, since):
        report, items = await collect(self, since)
        start = time.monotonic()
        read, tried = await add_full_text(items)
        self.console.print(f"Read the full text of {read} of {tried} linked pages in {time.monotonic() - start:.0f}s\n")
        return report, items

    HorizonOrchestrator.merge_cross_source_duplicates = merge_with_originals
    HorizonOrchestrator.collect_for_digest = collect_with_text

    search = tools.WebSearchTool.execute

    async def search_and_read(self, arguments):
        results = [result for result in await search(self, arguments) if "bing.com/aclick" not in result["url"]]  # ads
        async with httpx.AsyncClient(timeout=PAGE_SECONDS) as client:
            pages = await asyncio.gather(*(read_page(result["url"], client) for result in results))
        for result, page in zip(results, pages):
            if page:
                result["text"] += f"\n[Start of the page] {page[:REFERENCE_CHARS]}"
        return results

    tools.WebSearchTool.execute = search_and_read
