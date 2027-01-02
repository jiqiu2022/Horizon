"""Tests for the scripts in daily-site/, which are run as files and are not part of the package."""

import asyncio
import importlib.util
import inspect
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from html import escape as html_escape
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from bs4 import BeautifulSoup

from src.ai import client as ai_client
from src.models import (
    AIConfig, ClassificationResult, Config, ContentAnalysis, ContentArtifact, ContentBlock, ContentItem, ProcessingResult,
)
from src.processing import tools
from src.processing.profiles import ProfileRegistry

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "daily-site"


def load(name: str):
    path = SITE / name
    spec = importlib.util.spec_from_file_location("daily_site_" + path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


horizon_go = load("local/horizon_go.py")
collector = load("collect_nodeseek.py")
sys.path[:0] = [str(SITE), str(SITE / "local")]  # some scripts import the file next to them
linuxdo = load("collect_linuxdo.py")
forum = load("local/forum.py")
board = load("local/board.py")
news_section, forum_section = board.news_section, board.forum_section
fulltext = load("local/fulltext.py")
trust = load("local/trust.py")
pictures = load("local/pictures.py")

BRIEFING = """# Horizon 每日速递

> 从 40 条内容中筛选出 2 条重要资讯。

---

## 科技新闻

<a id="item-1"></a>
### [第一条 <b>标题</b>](https://example.com/a?x=1&y=2) ⭐️ 9.0/10

摘要 <script>alert(1)</script>[坏链接](javascript:alert(1)) [好链接](https://example.com/ok)。

rss · Some Blog · 12月28日 23:30 · [社区讨论](https://example.com/talk)

**「背景」** 一段背景。

**标签**: `#安全`, `#开源`

---

## 论坛精选

<a id="item-2"></a>
### [第二条](https://example.com/b) ⭐️ 5.5/10

另一段摘要。

rss · NodeSeek · 12月29日 01:00
"""


def feed(path: Path, *links: str) -> Path:
    items = "".join(f"<item><title>{link}</title><link>{link}</link></item>" for link in links)
    path.write_text(f"<rss><channel>{items}</channel></rss>", encoding="utf-8")
    return path


def links(path: Path) -> list[str]:
    return [e.text for e in BeautifulSoup(path.read_text(encoding="utf-8"), "xml").find_all("link")]


def briefing(folder: Path, name: str, when: datetime, text: str = BRIEFING) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text, encoding="utf-8")
    os.utime(path, (when.timestamp(), when.timestamp()))
    return path


def types_of(page: BeautifulSoup, section: str) -> list[list[str]]:
    """Each type of a section with its titles."""
    return [[block.h3.get_text() if block.h3 else "", *(title.get_text() for title in block.select("article > h4"))] for block in page.select(f"#{section} > .type")]


def page_of(source: Path, out: Path) -> BeautifulSoup:
    """The page of a day that has only a daily issue."""
    day = f"{news_section.made_at(source):%Y-%m-%d}"
    page, problems = board.build(day, {"news": source}, [day], out)
    assert not problems
    return BeautifulSoup(page, "html.parser")


def test_page_keeps_stories_and_drops_unsafe_markup(tmp_path):
    source = briefing(tmp_path, "horizon-2026-12-28-zh.md", datetime(2026, 12, 28, 23, 5, tzinfo=timezone.utc))
    soup = page_of(source, tmp_path)
    page = str(soup)

    assert soup.title.get_text() == "Horizon 2026-12-29" and soup.h1.get_text() == "12月29日星期二"  # the reader's date, not UTC
    first, second = soup.select("#news article")
    assert types_of(soup, "news") == [["科技新闻", "第一条 标题"], ["论坛精选", "第二条"]]
    assert first.h4.a["href"] == "https://example.com/a?x=1&y=2" and first.time.get_text() == "12月29日 07:30"
    assert first.summary.get_text().endswith("评分 9展开全文") and "一段背景" in first.select_one(".more").get_text()
    assert second.details is None and "评分 5.5" in second.select_one(".facts").get_text()  # nothing to unfold
    assert not soup.find("script") and "alert(1)" not in page
    assert "javascript:" not in page and "https://example.com/ok" in page
    assert soup.footer.find("a", href=board.REPO)


@pytest.mark.parametrize(("kinds", "expected"), [
    ({}, [["科技新闻", "第一条 标题"], ["论坛 <b>精选", "第四条", "第二条", "第三条"]]),  # the parts of the briefing
    ({"第三条": "AI 动态", "第二条": "AI 动态", "第一条 <b>标题</b>": "安全"}, [["AI 动态", "第二条", "第三条"], ["安全", "第一条 标题"], ["其他", "第四条"]]),
])
def test_in_each_type_the_highest_scores_come_first(tmp_path, kinds, expected):
    text = BRIEFING.replace("论坛精选", "论坛 <b>精选") + "".join(f"\n### [{title}](https://example.com/c) ⭐️ {score}/10\n\n摘要。\n" for title, score in (("第三条", "?"), ("第四条", "7.5")))
    source = briefing(tmp_path, "horizon-2026-12-28-zh.md", datetime(2026, 12, 28, 23, 5, tzinfo=timezone.utc), text)
    section, _ = news_section.section(source, tmp_path, kinds)
    assert section["count"] == 4 and types_of(BeautifulSoup(board.section_html(section), "html.parser"), "news") == expected


def test_the_page_brings_its_font_and_allows_no_script(tmp_path):
    soup = page_of(briefing(tmp_path, "horizon-2026-12-28-zh.md", datetime(2026, 12, 28, 23, 5, tzinfo=timezone.utc)), tmp_path)
    policy = soup.find("meta", {"http-equiv": "Content-Security-Policy"})["content"]
    assert "default-src 'none'" in policy and "font-src data:" in policy and "script-src" not in policy
    assert "url(data:font/woff2;base64," in soup.style.string and "FONT" not in soup.style.string


def test_a_changed_briefing_format_is_reported_and_leaves_the_rest(forum_site, capsys):
    source = next(Path("data/summaries").iterdir())
    briefing(source.parent, source.name, datetime(2026, 12, 28, 23, 10, tzinfo=timezone.utc), BRIEFING.replace("⭐️", "*"))
    assert board.main() == 1 and "expected 2" in capsys.readouterr().err
    page = BeautifulSoup((forum_site / "index.html").read_text(encoding="utf-8"), "html.parser")
    assert "没有生成" in page.select_one("#news").get_text() and page.select("#linuxdo article")


def test_every_day_has_a_page_and_leads_to_the_others(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["board.py"])
    with pytest.raises(SystemExit, match="nothing to show"):
        board.main()
    summaries = tmp_path / "data/summaries"
    read = lambda name: BeautifulSoup((tmp_path / "data/html" / name).read_text(encoding="utf-8"), "html.parser")
    for month, day in ((11, 29), (12, 27), (12, 28)):
        briefing(summaries, f"horizon-2026-{month}-{day}-zh.md", datetime(2026, month, day, 23, tzinfo=timezone.utc))
        assert board.main() == 0

    assert read("index.html").h1.get_text() == read("2026-12-29.html").h1.get_text() == "12月29日星期二"
    near = lambda name: {a["rel"][0]: a["href"] for a in read(name).select("header nav:not(.jump) > a")}
    assert near("index.html") == {"prev": "2026-12-28.html"} and near("2026-11-30.html") == {"next": "2026-12-28.html"}
    assert near("2026-12-28.html") == {"prev": "2026-11-30.html", "next": "2026-12-29.html"}  # made before that day existed
    calendar = read("2026-11-30.html").select_one("header details div")
    assert [h4.get_text() for h4 in calendar.select("h4")] == ["2026年12月", "2026年11月"] and [a.get_text() for a in calendar.select("a")] == ["28", "29", "30"]
    assert calendar.select_one("[aria-current]")["href"] == "2026-11-30.html"

    (summaries / "horizon-2026-11-29-zh.md").unlink()  # its page stays
    before = (tmp_path / "data/html/2026-11-30.html").read_bytes()
    monkeypatch.setattr(sys, "argv", ["board.py", "all"])
    assert board.main() == 0 and (tmp_path / "data/html/2026-11-30.html").read_bytes() == before
    monkeypatch.setattr(sys, "argv", ["board.py", "2026-11-30"])
    with pytest.raises(SystemExit, match="nothing saved for 2026-11-30"):
        board.main()
    assert not list((tmp_path / "data/html").glob("*.tmp"))


def test_the_chinese_issue_of_a_day_counts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    briefing(tmp_path / "data/summaries", "horizon-2026-12-28-zh.md", datetime(2026, 12, 28, 23, tzinfo=timezone.utc))
    briefing(tmp_path / "data/summaries", "horizon-2026-12-28-en.md", datetime(2026, 12, 28, 23, 5, tzinfo=timezone.utc))
    assert board.sources() == {"2026-12-29": {"news": Path("data/summaries/horizon-2026-12-28-zh.md")}}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("修复了漏洞 (tool-1-1)。", "修复了漏洞。"),
        ("已确认（tool-2-1、tool-2-3）。", "已确认。"),
        ("see `tool-1-1` for more", "see a linked source for more"),
        ("用 tool-kit 即可", "用 tool-kit 即可"),
    ],
)
def test_search_codes_are_removed(text, expected):
    assert horizon_go.strip_codes(text) == expected


def test_escaped_code_is_shown_as_code():
    text = r"PHP 会执行 \`user\_admin.php\`，\`get\_page\(\)\` 返回 \`&lt;b&gt;\`"
    assert news_section.inline(text) == "PHP 会执行 <code>user_admin.php</code>，<code>get_page()</code> 返回 <code>&lt;b&gt;</code>"


def test_go_headers_are_only_sent_to_opencode(monkeypatch):
    sent = {}

    def fake_init(self, config):
        async def create(**kwargs):
            sent.update(kwargs)

        host = SimpleNamespace(host=config.base_url)
        self.client = SimpleNamespace(base_url=host, chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    monkeypatch.setattr(ai_client.OpenAIClient, "__init__", fake_init)
    horizon_go.install()
    for host, expected in (("opencode.ai", True), ("api.example.com", False)):
        sent.clear()
        config = AIConfig(provider="openai", model="m", api_key_env="K", base_url=host)
        client = ai_client.OpenAIClient(config).client
        asyncio.run(client.chat.completions.create(messages=[{"role": "user", "content": "hi"}]))
        assert ("x-opencode-session" in sent.get("extra_headers", {})) is expected


def test_horizon_still_has_the_method_the_cleanup_wraps(monkeypatch):
    enricher = horizon_go.ai_enricher.ContentEnricher
    monkeypatch.setattr(enricher, "_localized_artifact", enricher.__dict__["_localized_artifact"])
    block = SimpleNamespace(title="背景", content="内容 (tool-1-1)")
    original = staticmethod(lambda *args: SimpleNamespace(title="标题 (tool-1-2)", blocks=[block]))
    assert isinstance(enricher.__dict__["_localized_artifact"], staticmethod)
    monkeypatch.setattr(enricher, "_localized_artifact", original)
    horizon_go.install_cleanup()
    artifact = enricher._localized_artifact(None, None, "zh", {})
    assert (artifact.title, block.content) == ("标题", "内容")


def test_repeats_are_dropped_from_the_top_posts(tmp_path):
    news, top = feed(tmp_path / "news.xml", "a", "c"), feed(tmp_path / "top.xml", "c", "d")
    subprocess.run([sys.executable, SITE / "local/drop_repeats.py", top, news], check=True)
    assert links(top) == ["d"]


def linuxdo_page(*posts: tuple[str, float, str]) -> bytes:
    """Posts are (link, hours ago, section)."""
    now = datetime.now(timezone.utc)
    items = "".join(f"<item><title>{link}</title><link>{link}</link><category>{section}</category>"
                    f"<pubDate>{format_datetime(now - timedelta(hours=hours))}</pubDate></item>" for link, hours, section in posts)
    return f"<rss><channel><title>L</title><link>site</link>{items}</channel></rss>".encode()


@pytest.fixture
def linuxdo_pages(monkeypatch, tmp_path):
    """Serve these pages instead of Linux.do; None is a failed download."""
    pages, asked = [], []

    def download(url: str) -> bytes:
        asked.append(url)
        if (page := pages[len(asked) - 1]) is None:
            raise subprocess.CalledProcessError(22, "curl", stderr=b"403")
        return page

    monkeypatch.setattr(linuxdo, "FEEDS", tmp_path)
    monkeypatch.setattr(linuxdo, "PAUSE", 0)
    monkeypatch.setattr(linuxdo.newest, "__defaults__", (download,))
    return SimpleNamespace(pages=pages, asked=asked, folder=tmp_path)


def test_a_day_of_linuxdo_posts_is_collected_once_each(linuxdo_pages):
    linuxdo_pages.pages += [
        linuxdo_page(("pinned", 900, "公告"), ("a", 1, "前沿快讯"), ("b", 2, "搞七捻三")),
        linuxdo_page(("b", 2, "搞七捻三"), ("c", 23, "前沿快讯"), ("old", 25, "前沿快讯")),
        linuxdo_page(("older", 26, "前沿快讯")),
    ]
    assert linuxdo.main() == 0 and len(linuxdo_pages.asked) == 3
    assert links(linuxdo_pages.folder / "linuxdo-all.xml") == ["site", "a", "b", "c"]
    assert links(linuxdo_pages.folder / "linuxdo-news.xml") == ["site", "a", "c"]


def test_a_failed_page_keeps_the_posts_so_far(linuxdo_pages, capsys):
    linuxdo_pages.pages += [linuxdo_page(("a", 1, "搞七捻三")), None]
    assert linuxdo.main() == 0 and links(linuxdo_pages.folder / "linuxdo-all.xml") == ["site", "a"]
    assert "WARNING: Linux.do page 2 failed, 1 posts so far: 403" in capsys.readouterr().err


def test_a_failed_download_leaves_no_old_posts(linuxdo_pages):
    old = [feed(linuxdo_pages.folder / name, "old") for name in ("linuxdo-all.xml", "linuxdo-news.xml")]
    linuxdo_pages.pages += [None]
    assert linuxdo.main() == 1 and not any(path.exists() for path in old)


def test_only_allowed_linuxdo_feeds_are_fetched():
    """robots.txt closes /c/ (single sections) and /t/ (single threads) to feed readers."""
    assert linuxdo.URL.startswith("https://linux.do/latest.rss?")
    assert "linux.do/c/" not in (SITE / "run.sh").read_text(encoding="utf-8")


def test_nodeseek_posts_are_kept_in_three_feeds(tmp_path, monkeypatch):
    """Runs a copy of the program in a folder of its own, where only the download is replaced."""
    program, now = load(shutil.copy(SITE / "collect_nodeseek.py", tmp_path)), format_datetime(datetime.now(timezone.utc), usegmt=True)
    monkeypatch.setattr(sys, "argv", ["collect_nodeseek.py"])

    def run(**posts: tuple[str, str]) -> int:
        items = "".join(f"<item><guid>{n}</guid><title>{title}</title><link>{n}</link><category>{section}</category><pubDate>{now}</pubDate></item>"
                        for n, (section, title) in posts.items())
        monkeypatch.setattr(program.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=f"<rss><channel>{items}</channel></rss>".encode()))
        return program.main()

    assert run(a=("tech", "面板怎么装？"), b=("daily", "早上好"), c=("trade", "收 DMIT")) == 0
    assert run(c=("trade", "收 DMIT"), d=("carpool", "拼车"), e=("review", "出一台闲置"), f=("review", "DMIT 实测")) == 0
    found = {path.name: sorted(links(path)[1:]) for path in (tmp_path / "feeds").iterdir()}
    # Questions are for the forum overview only, sales for machines.py.
    assert found == {"nodeseek.xml": ["f"], "nodeseek-all.xml": ["a", "b", "e", "f"], "nodeseek-trade.xml": ["c"]}


@pytest.mark.parametrize(
    ("section", "title", "text", "expected"),
    [
        ("tech", "自建 DNS 教程", "步骤", True),
        ("tech", "这个面板怎么装？", "", False),
        ("promotion", "求推荐香港机器", "", False),
        ("info", "出一台闲置", "", False),
        ("trade", "自建 DNS 教程", "", False),
        ("review", "某商家测评", "基本信息 CPU ...", False),
    ],
)
def test_nodeseek_filter(section, title, text, expected):
    assert collector.wanted({"section": section, "title": title, "text": text}) is expected


def test_example_config_is_valid():
    config = Config.model_validate(json.loads((SITE / "config.example.json").read_text(encoding="utf-8")))
    registry = ProfileRegistry.from_config(config, base_dir=ROOT)
    registry.validate_config(config)
    assert "cn-forum" in [source.profile for source in config.sources.rss]


def news(url: str, content: str | None = None, **kwargs) -> ContentItem:
    fields = {"title": "Title", "profile": "tech-news", **kwargs}
    return ContentItem(id=url, source_type="rss", url=url, content=content,
                       published_at=datetime(2026, 12, 28, tzinfo=timezone.utc), **fields)


CARD = '<aside class="onebox"><header><a href="https://news.example.com/a">site</a></header></aside>'


@pytest.mark.parametrize(
    ("post", "expected"),
    [
        (CARD + '<a href="https://other.example.com/b">more</a>', "https://news.example.com/a"),
        ('<a href="https://cdn3.ldstatic.com/x.png"><img></a><a href="https://news.example.com/a">原文</a>', "https://news.example.com/a"),
        ('<a href="http://Paint.NET">Paint.NET</a> <a href="https://a.example.com/1">1</a> <a href="https://b.example.com/2">2</a>', None),
        ('<a href="https://www.example.com/">网站好像复活了</a>', None),
        ('<a href="https://linux.do/t/topic/1">阅读完整话题</a>', None),
        ("没有链接", None),
    ],
)
def test_original_article_of_a_repost(post, expected):
    assert fulltext.original_link(post) == expected


def test_reposts_link_to_the_article_and_keep_the_thread(tmp_path):
    feed_file = tmp_path / "news.xml"
    escaped = CARD.replace("<", "&lt;")
    feed_file.write_text(f"<rss><channel><item><link>https://linux.do/t/topic/1</link>"
                         f"<description>{escaped}</description></item></channel></rss>", encoding="utf-8")
    items = [news("https://linux.do/t/topic/1"), news("https://linux.do/t/topic/2")]
    assert fulltext.link_to_originals(items, fulltext.reposts(feed_file)) == 1
    assert str(items[0].url) == "https://news.example.com/a"
    assert items[0].metadata["discussion_url"] == "https://linux.do/t/topic/1"
    assert str(items[1].url) == "https://linux.do/t/topic/2" and "discussion_url" not in items[1].metadata
    assert fulltext.reposts(tmp_path / "missing.xml") == {}


class FakePages:
    def __init__(self, pages: dict[str, object]):
        self.pages, self.asked = pages, []

    async def extract(self, url, client):
        self.asked.append(url)
        page = self.pages.get(url)
        if isinstance(page, Exception):
            raise page
        if isinstance(page, float):
            await asyncio.sleep(page)
        return page if isinstance(page, str) else None


def test_full_text_is_added_only_where_it_helps(monkeypatch):
    article = "正文" * 400
    items = {
        "headline": news("https://a.example.com/1"),
        "teaser": news("https://a.example.com/2", "一句话"),
        "complete": news("https://a.example.com/3", "长" * 2000),
        "forum": news("https://a.example.com/4", profile="cn-forum"),
        "thread": news("https://linux.do/t/topic/1"),
        "broken": news("https://a.example.com/5", "原来的内容"),
        "notice": news("https://a.example.com/6", "原来的内容"),
    }
    pages = FakePages({f"https://a.example.com/{n}": article for n in (1, 2, 3, 4)}
                      | {"https://a.example.com/5": OSError("reset"), "https://a.example.com/6": "Enable JavaScript"})
    monkeypatch.setattr(fulltext, "extractor", pages)
    monkeypatch.setattr(fulltext, "RETRY_AFTER", 0)
    assert asyncio.run(fulltext.add_full_text(list(items.values()))) == (2, 4)
    assert {name for name, item in items.items() if item.metadata.get("teaser_only")} == {"broken", "notice"}
    assert items["headline"].content == article
    assert items["teaser"].content.startswith("一句话\n\n[Full text") and article in items["teaser"].content
    assert items["broken"].content == items["notice"].content == "原来的内容"
    assert sorted(pages.asked) == [f"https://a.example.com/{n}" for n in (1, 2, 5, 5, 6, 6)]  # one more try each


def test_slow_pages_do_not_hold_up_the_briefing(monkeypatch):
    items = [news("https://a.example.com/1"), news("https://a.example.com/2")]
    monkeypatch.setattr(fulltext, "extractor", FakePages({"https://a.example.com/1": "正文" * 400, "https://a.example.com/2": 30.0}))
    start = time.monotonic()
    assert asyncio.run(fulltext.add_full_text(items, total_seconds=0.3)) == (1, 2)
    assert time.monotonic() - start < 5 and items[1].content is None


def test_subscriber_only_articles_are_left_out():
    assert not fulltext.readable(news("https://lwn.net/Articles/1/", title="[$] File descriptors"))
    assert fulltext.readable(news("https://lwn.net/Articles/2/", title="OpenSSH 10.7 released"))


def test_horizon_runs_the_added_steps(monkeypatch):
    orchestrator = fulltext.HorizonOrchestrator
    for owner, name in ((orchestrator, "merge_cross_source_duplicates"), (orchestrator, "collect_for_digest"),
                        (tools.WebSearchTool, "execute")):
        monkeypatch.setattr(owner, name, getattr(owner, name))  # restored after the test
    monkeypatch.setattr(tools, "_search_links", lambda query, timeout: [
        {"title": "A", "href": "https://a.example.com/1", "body": "snippet"},
        {"title": "B", "href": "https://x.com/post", "body": "snippet"},
    ])
    monkeypatch.setattr(fulltext, "extractor", FakePages({"https://a.example.com/1": "字" * 5000}))
    monkeypatch.setattr(fulltext, "reposts", lambda path: {"https://linux.do/t/topic/1": "https://a.example.com/1"})
    fulltext.install()

    class Collector:
        async def fetch(self, since):
            items = [news("https://linux.do/t/topic/1"), news("https://a.example.com/1", title="Same story"),
                     news("https://lwn.net/Articles/1/", title="[$] Paid")]
            return SimpleNamespace(total_fetched=len(items), items=items)

    horizon = SimpleNamespace(collector=Collector(), icons={"fetched": "", "merge": ""}, console=SimpleNamespace(print=lambda *a: None))
    horizon.merge_cross_source_duplicates = lambda items: orchestrator.merge_cross_source_duplicates(horizon, items)
    _, items = asyncio.run(orchestrator.collect_for_digest(horizon, None))
    assert [str(i.url) for i in items] == ["https://a.example.com/1"]
    assert items[0].metadata["discussion_url"] == "https://linux.do/t/topic/1" and len(items[0].content) == 5000

    first, second = asyncio.run(tools.WebSearchTool().execute({"query": "q"}))
    assert first["text"].startswith("snippet\n[Start of the page] ") and len(first["text"]) < fulltext.REFERENCE_CHARS + 50
    assert second["text"] == "snippet"


PUBLISHED = datetime(2026, 12, 28, 9, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "text, evidence, missing",
    [
        ("每周 5.25 万美元", "costs $52,500 per week", []),
        ("约 300 万家，1,026 个", "3 million companies and 1026 versions", []),
        ("482B 参数、9.4 万 token", "482 billion parameters, 94K tokens", []),
        ("6 章 81 条，24 人", "共六章八十一条, twenty-four people", []),
        ("从 5 家减至 3 家", "(from 5 to 3)", []),
        ("约 80%", "79.6%", []),
        ("约 85%", "79.6%", ["85"]),
        ("5.19.13 和 5.19.14", "fixed in 5.19.13", ["5.19.14"]),
        ("CVE-2026-149118", "CVE-2026-149119", ["149118"]),
        ("H100 上快 45%", "faster on H100", ["45"]),
        ("10 个", "in 2010 and 100 others", ["10"]),
        ("12 月 27 日 22:37", "on Sunday night", []),  # worked out from the publication date
        ("10 月 3 日", "on Oct. 3", []),
        ("2 月 26 日", "on Sunday", ["2", "26"]),
    ],
)
def test_numbers_are_checked_against_the_source(text, evidence, missing):
    assert trust.unsupported_numbers(text, evidence, PUBLISHED) == missing


def test_a_site_is_one_owner():
    assert trust.site("https://blog.example.co.uk/x") == "example.co.uk"
    assert trust.site("https://www.example.com/x") == trust.site("https://docs.example.com") == "example.com"


def page(url: str, text: str) -> dict[str, str]:
    return {"title": "T", "url": url, "text": text}


CLAIM = "Red Hat confirmed the incident on Monday."
FOUND = "On December 26, Lava discovered that an attacker broke in."


def verdict(publisher: str, *evidence: tuple, doubt: tuple | None = None) -> dict:
    return {"publisher": publisher, "evidence": [dict(zip(("who", "role", "page", "quote"), one)) for one in evidence],
            "doubt": doubt and {"kind": doubt[0], "quote": doubt[1], "reason": "原文称消息来自匿名人士。"}}


LAVA, RED_HAT = ("Lava", "outsider", "S", FOUND), ("Red Hat", "party", "P1", CLAIM)
RUMOUR = "according to people familiar with the matter"


@pytest.mark.parametrize(
    "answer, keep, expected",
    [
        (verdict("outsider", LAVA), None, "第三方披露。这是当事方以外的人或机构自己的发现，没有查到其他独立印证。"),
        (verdict("outsider", LAVA, RED_HAT), [1, 2], "多方印证。Lava、Red Hat各自给出了依据。"),
        (verdict("outsider", LAVA, RED_HAT), [1], "第三方披露。这是当事方以外的人或机构自己的发现，没有查到其他独立印证。"),
        (verdict("press", LAVA, RED_HAT), [], "媒体报道。报道依据的是Lava的发现，没有查到其他独立印证。"),
        (verdict("press", RED_HAT), None, "媒体报道。报道依据的是Red Hat的公开说明。"),
        (verdict("outsider", RED_HAT), None, "媒体报道。报道依据的是Red Hat的公开说明。"),  # nothing was found by an outsider
        (verdict("party"), None, "当事方发布。这是当事方自己发布的消息，其中的效果和评价也是它自己的说法。"),
        (verdict("press"), None, "媒体报道。没有查到其他独立印证。"),
        # Not counted, so there is nothing to look at twice:
        (verdict("press", LAVA, ("Red Hat", "party", "P1", "Red Hat denied everything.")), None, "媒体报道。报道依据的是Lava的发现，没有查到其他独立印证。"),
        (verdict("press", LAVA, ("Red Hat", "party", "P9", CLAIM)), None, "媒体报道。报道依据的是Lava的发现，没有查到其他独立印证。"),
        (verdict("press", LAVA, ("Nobody Corp", "party", "P1", CLAIM)), None, "媒体报道。报道依据的是Lava的发现，没有查到其他独立印证。"),
        (verdict("press", LAVA, ("Lava Security", "outsider", "P1", CLAIM)), None, "媒体报道。报道依据的是Lava的发现，没有查到其他独立印证。"),
        (verdict("press", LAVA, ("Jane Roe", "outsider", "S", FOUND)), None, "媒体报道。报道依据的是Lava的发现，没有查到其他独立印证。"),
        (verdict("press", LAVA, ("Content Farm", "press", "P1", CLAIM)), None, "媒体报道。报道依据的是Lava的发现，没有查到其他独立印证。"),
        # Doubt needs a real quote from the source, not from any site a search turned up:
        (verdict("press", LAVA, doubt=("unconfirmed", RUMOUR)), None, "尚未证实。原文称消息来自匿名人士。"),
        (verdict("press", LAVA, doubt=("disputed", "Lava denies this.")), None, "媒体报道。报道依据的是Lava的发现，没有查到其他独立印证。"),
        (verdict("press", LAVA, doubt=("disputed", CLAIM)), None, "媒体报道。报道依据的是Lava的发现，没有查到其他独立印证。"),
    ],
)
def test_a_label_needs_real_independent_quotes(answer, keep, expected):
    pages = {"S": page("https://news.example.com/1", f"{FOUND} It was sold, {RUMOUR}. Jane Roe wrote this for Lava Security."),
             "P1": page("https://www.example.org/a", f"Content Farm. {CLAIM} More.")}
    answers = [answer] + ([{"keep": keep}] if keep is not None else [])

    async def answer_next(model, **kwargs):
        return model.model_validate(answers.pop(0))

    enricher = SimpleNamespace(languages=["zh"], _complete_model=answer_next)
    item = news("https://news.example.com/1")
    item.processing = ProcessingResult(classification=ClassificationResult(profile="tech-news", method="source_override"),
                                       artifacts={"zh": ContentArtifact(language="zh", title="标题", blocks=[
                                           ContentBlock(id="summary", title="摘要", content="内容", primary=True)])})
    result = asyncio.run(trust.decide(enricher, item, pages))
    text, used = trust.explain(item, result, pages, "zh")
    assert text == expected and not answers
    assert [p["url"] for p in used] == (["https://www.example.org/a"] if "Red Hat" in text else [])


def test_a_quote_may_skip_text_but_not_change_it():
    text = "The flaw was fixed in 5.19.13. Nobody reported attacks. Admins should update now."
    assert trust.says(text, "The flaw was fixed in 5.19.13. ... Admins should update now.")
    assert not trust.says(text, "The flaw was fixed in 5.19.13. Admins should wait a week.")
    assert not trust.says(text, "flaw")


def test_second_sources_must_be_other_sites():
    item = news("https://www.example.com/story")
    item.metadata["also_reported"] = [page("https://other.example.org/1", "x"), page("https://docs.example.com/2", "same owner")]
    found = SimpleNamespace(tool="web_search", results=[
        page("https://other.example.org/1#top", "again"), page("https://x.com/post", "social"), page("https://third.example.net/", "y")])
    history = SimpleNamespace(tool="history_search", results=[page("https://old.example.edu/", "earlier briefing")])
    assert [p["url"] for p in trust.other_pages(item, [found, history])] == ["https://other.example.org/1", "https://third.example.net/"]


@pytest.fixture
def checked_horizon(monkeypatch):
    """Horizon's enricher with trust.py installed, answering from a list instead of a model."""
    enricher = trust.ai_enricher.ContentEnricher
    for owner, name in ((enricher, "_complete_model"), (enricher, "_plan_and_execute_tools"), (enricher, "_enrich_item"),
                        (trust.deduplication, "merge_content"), (trust.HorizonOrchestrator, "enrich_items")):
        monkeypatch.setattr(owner, name, inspect.getattr_static(owner, name))  # restored after the test
    trust.install()

    def run(item, profile, *answers):
        asked = []

        async def complete(*, system, user, temperature):
            asked.append(user)
            answer = answers[len(asked) - 1]
            if isinstance(answer, Exception):
                raise answer
            return json.dumps(answer)

        monkeypatch.setattr(tools, "_search_links", lambda query, timeout: [
            {"title": "Statement", "href": "https://www.redhat.com/a", "body": CLAIM}])
        horizon = enricher(SimpleNamespace(complete=complete), ProfileRegistry.load(ROOT / "profiles", "tech-news"), ["zh"])
        item.processing = ProcessingResult(classification=ClassificationResult(profile=profile, method="source_override"),
                                           analysis=ContentAnalysis(score=8, reason="r", summary="s", tags=["t"]))
        asyncio.run(horizon._enrich_item(item))
        return item.processing.artifacts["zh"], asked

    return run


def story(text: str, *more: str) -> dict:
    blocks = [{"id": "summary", "title": "摘要", "content": text}]
    return {"title": "标题", "blocks": blocks + [{"id": name, "title": name, "content": "说明"} for name in more]}


def test_wrong_number_is_sent_back_once_and_the_label_is_added(checked_horizon):
    item = news("https://lava.example.com/1", f"{FOUND} The attack hit 80 sites.")
    result, asked = checked_horizon(item, "tech-news", {"tool_requests": []}, story("攻击影响 90 个站点。", "background"),
                                    story("攻击影响 80 个站点。", "background"), verdict("outsider", LAVA, RED_HAT), {"keep": [1, 2]})
    assert "could not find these numbers in the evidence above: 90." in asked[2]
    assert result.blocks[0].content == "攻击影响 80 个站点。"
    assert result.blocks[-1].title == "可信度" and result.blocks[-1].content == "多方印证。Lava、Red Hat各自给出了依据。"
    assert [source.url for source in result.sources] == ["https://www.redhat.com/a"]


def test_number_that_stays_wrong_is_named_on_the_page(checked_horizon):
    item = news("https://linux.do/t/topic/1", "帖子内容", profile="cn-forum")
    result, asked = checked_horizon(item, "cn-forum", {"tool_requests": []}, story("快了 45%。"), story("快了 46%。"))
    assert len(asked) == 3  # forum posts need no verdict
    assert result.blocks[-1].content.startswith("网友自述。") and "45在原文里没有找到" in result.blocks[-1].content


def test_a_failed_check_never_loses_the_story(checked_horizon, monkeypatch):
    async def fail(*args):
        raise RuntimeError("no verdict")

    monkeypatch.setattr(trust, "judge", fail)
    result, _ = checked_horizon(news("https://a.example.com/1", "text"), "tech-news", {"tool_requests": []}, story("摘要。", "background"))
    assert [block.id for block in result.blocks] == ["summary", "background"]


def test_merged_duplicates_are_remembered(checked_horizon):
    first, second = news("https://a.example.com/1", "one"), news("https://b.example.org/2", "two", title="Same")
    first.metadata["teaser_only"] = True
    trust.deduplication.merge_content(first, second)
    assert first.metadata["also_reported"] == [{"title": "Same", "url": "https://b.example.org/2", "text": "two"}]
    assert "two" in first.content and "teaser_only" not in first.metadata


def test_page_shows_the_label_next_to_the_source(tmp_path):
    text = BRIEFING.replace("**标签**", "**「可信度」** 多方印证。Lava、Red Hat 各自给出了依据。\n\n**标签**")
    text += "\n**「可信度」** 某个没见过的标签。说明。\n"
    source = briefing(tmp_path, "horizon-2026-12-28-zh.md", datetime(2026, 12, 28, 23, 5, tzinfo=timezone.utc), text)
    first, second = page_of(source, tmp_path).select("#news article")
    assert first.select_one("summary i.backed").get_text() == "多方印证" and first.get_text().count("多方印证") == 1
    assert [h5.get_text() for h5 in first.select("h5")] == ["背景", "可信度"] and "各自给出了依据" in first.get_text()
    assert second.i is None and "某个没见过的标签" in second.get_text()


def test_every_label_has_a_style():
    labels = {t[kind][0] for t in trust.TEXT.values() for kind in ("party", "confirmed", "outsider", "press", "forum", "unconfirmed", "disputed")}
    assert labels == set(news_section.TRUST)
    assert {t["title"] for t in trust.TEXT.values()} == news_section.TRUST_BLOCK


ARTICLE = """<header><img src="/hero.png"></header><article><p>short</p></article>
<article><p>The story itself, which is longer.</p>
<img src="/plain.png" alt="A plot"><img src="data:image/gif;base64,R0" data-src="late.jpg" width="100%">
<img src="small.png" srcset="small.png 1x, big.png 2x, https://cdn.example.com/huge,w=9999.png 9999w">
<figure><img src="https://cdn.example.com/a.webp"><figcaption>Figure 1. <b>Speed</b></figcaption></figure>
<img src="/plain.png"><img src="chart.svg"><img src="team-logo.png"><img src="me.jpg" class="author-photo">
<img src="tiny.png" width="48" height="48"><img src="javascript:alert(1)"><img src="http://[bad"><img>
<aside><img src="other-story.png"></aside></article>"""


def test_pictures_are_taken_from_the_article_only():
    found = pictures.candidates(ARTICLE, "https://example.com/blog/post")
    assert [one["url"] for one in found] == ["https://cdn.example.com/a.webp", "https://example.com/plain.png",
                                             "https://example.com/blog/late.jpg", "https://example.com/blog/big.png"]
    assert found[0]["note"] == "Figure 1. Speed; a.webp" and found[1]["note"] == "A plot; plain.png"
    assert len(pictures.candidates("<main>" + "".join(f'<img src="{n}.png">' for n in range(20)) + "</main>", "https://a.example.com")) == pictures.MOST


@pytest.mark.parametrize("srcset, expected", [
    ("a.png 1x, b.png 2x", "b.png"), ("a,b.png 640w, c.png 1280w, d.png 3840w", "c.png"), ("d.png 3840w", "d.png"),
    ("a.png, b.png 1.5x", "b.png"), ("", ""), ("data:image/png;base64,AA 1x", ""),
])
def test_sharp_but_not_huge_versions_are_used(srcset, expected):
    assert pictures.largest(srcset) == expected


def picture(size=(1600, 900), mode="RGB", color=(200, 30, 30), kind="PNG", **options) -> bytes:
    Image = pytest.importorskip("PIL.Image", reason="Pillow is only in the image made by daily-site/Dockerfile")
    from PIL import ImageDraw
    image = Image.new(mode, size, color)
    ImageDraw.Draw(image).rectangle((0, 0, size[0] // 3, size[1] // 2), fill=(20, 90, 200) if mode == "RGB" else (20, 90, 200, 255))
    file = io.BytesIO()
    image.save(file, kind, **options)
    return file.getvalue()


def test_pictures_are_shrunk_flattened_and_stripped():
    Image = pytest.importorskip("PIL.Image")
    exif = Image.Exif()
    exif[0x010F] = "Camera maker"
    from_camera = picture(kind="JPEG", exif=exif)
    assert b"Camera maker" in from_camera
    big, preview, size = pictures.shrink(from_camera)
    with Image.open(io.BytesIO(big)) as saved:
        assert saved.format == "WEBP" and saved.size == size == (1280, 720) and not saved.getexif()
    assert b"Camera maker" not in big + preview
    with Image.open(io.BytesIO(preview)) as shown:
        assert shown.format == "JPEG" and shown.size == (768, 432)
    clear = pictures.shrink(picture((700, 500), "RGBA", (0, 0, 0, 0)))
    with Image.open(io.BytesIO(clear[0])) as saved:
        assert saved.mode == "RGB" and min(saved.getpixel((650, 450))) > 250  # white, not black


@pytest.mark.parametrize("size", [(200, 200), (1200, 100), (1600, 300), (300, 900)])
def test_icons_and_strips_are_no_pictures(size):
    assert pictures.shrink(picture(size)) is None


def test_blank_and_broken_files_are_no_pictures():
    from_pillow = pytest.importorskip("PIL.Image")
    file = io.BytesIO()
    from_pillow.new("RGB", (800, 600), "white").save(file, "PNG")
    assert pictures.shrink(file.getvalue()) is None
    with pytest.raises(OSError):
        pictures.shrink(b"<svg xmlns='http://www.w3.org/2000/svg'/>")
    with pytest.raises(OSError):
        pictures.shrink(picture()[:3000])


def pick(number: int, kind: str = "chart", caption: str = "速度对比图。") -> dict:
    return {"pick": number, "kind": kind, "captions": {"zh": caption}}


@pytest.mark.parametrize("answer, publisher, expected", [
    (pick(1), "press", True), (pick(1, "screenshot"), None, True), (pick(1, "photo"), "party", True), (pick(2, "photo"), "forum", True),
    (pick(1, "photo"), "press", False), (pick(1, "photo"), None, False), (pick(0, "none"), "party", False), (pick(3), "party", False),
    (pick(-1), "party", False), (pick(1, "none"), "party", False),
])
def test_news_photos_and_answers_out_of_range_are_not_used(answer, publisher, expected):
    assert pictures.accepted(pictures.Choice.model_validate(answer), 2, publisher) is expected


def test_captions_do_not_bring_in_new_numbers():
    caption = lambda text: pictures.caption(pictures.Choice.model_validate(pick(1, caption=text)), "zh", "Eight B300 cards")
    assert caption("八块 B300 的分工") == "八块 B300 的分工"
    assert caption("快了 45% 的结果") == caption("") == caption("长" * 201) == "图表"


@pytest.fixture
def illustrated(monkeypatch, tmp_path):
    """Horizon's enricher with pictures.py installed. pages: address -> its pictures, or an error."""
    enricher = pictures.ai_enricher.ContentEnricher

    async def enriched(self, items):
        return "result"

    monkeypatch.setattr(enricher, "enrich_batch", enriched)
    monkeypatch.setattr(pictures, "Image", object())
    monkeypatch.setattr(pictures, "FOLDER", tmp_path / "images")
    pictures.install()

    def run(items, pages, *answers):
        asked, said = [], []

        async def fetch(item, posts, client):
            found = pages[str(item.url)]
            if isinstance(found, Exception):
                raise found
            if isinstance(found, float):
                await asyncio.sleep(found)
            return [{"url": f"https://cdn.example.com/{name}", "note": name, "file": name.encode(), "preview": b"p", "size": (800, 600)} for name in found]

        async def complete(*, system, user, temperature):
            asked.append(user)
            return json.dumps(answers[len(asked) - 1])

        monkeypatch.setattr(pictures, "fetch", fetch)
        for item in items:
            item.processing = ProcessingResult(
                classification=ClassificationResult(profile=item.profile or "tech-news", method="source_override"),
                artifacts={"zh": ContentArtifact(language="zh", title="标题", blocks=[ContentBlock(id="summary", title="摘要", content="内容")])})
        horizon = enricher(SimpleNamespace(complete=complete), ProfileRegistry.load(ROOT / "profiles", "tech-news"), ["zh"],
                           console=SimpleNamespace(print=said.append))
        assert asyncio.run(horizon.enrich_batch(items)) == "result"
        return [[block.content for block in item.processing.artifacts["zh"].blocks[1:]] for item in items], asked, said

    return run


def test_the_chosen_picture_is_saved_and_named_in_the_story(illustrated, tmp_path):
    items = [news("https://a.example.com/1"), news("https://b.example.com/2"), news("https://c.example.com/3")]
    blocks, asked, said = illustrated(items, {"https://a.example.com/1": ["one.png", "two.png"], "https://b.example.com/2": [],
                                              "https://c.example.com/3": ["three.png"]}, pick(2), pick(0, "none"))
    saved, = (tmp_path / "images").iterdir()
    assert saved.read_bytes() == b"two.png" and saved.stat().st_mode & 0o777 == 0o644
    assert blocks == [[f"images/{saved.name} 速度对比图。"], [], []]
    assert [part["type"] for part in asked[0]] == ["text", "text", "image_url", "text", "image_url"]
    assert said[0].startswith("Pictures: 1 stories got one, 2 had any")


def test_a_failed_picture_never_loses_the_story(illustrated, monkeypatch):
    monkeypatch.setattr(pictures, "TOTAL_SECONDS", 1)
    monkeypatch.setattr(pictures.add_pictures, "__defaults__", (0.6,))
    urls = [f"https://{name}.example.com/1" for name in "abcd"]
    blocks, asked, _ = illustrated([news(url) for url in urls], dict(zip(urls, [OSError("down"), 60.0, ["x.png"], ["y.png"]])),
                                   {"pick": "what"}, pick(1))
    assert len(asked) == 2 and sorted(map(len, blocks)) == [0, 0, 0, 1]


def test_a_picture_on_two_pages_belongs_to_the_site(illustrated):
    urls = ["https://a.example.com/1", "https://a.example.com/2"]
    blocks, asked, _ = illustrated([news(url) for url in urls], {urls[0]: ["promo.png"], urls[1]: ["promo.png", "own.png"]}, pick(1))
    assert blocks[0] == [] and len(blocks[1]) == 1 and len(asked) == 1 and "own.png" in str(asked[0])


def test_without_pillow_the_briefing_has_no_pictures(illustrated, monkeypatch):
    monkeypatch.setattr(pictures, "Image", None)
    blocks, asked, said = illustrated([news("https://a.example.com/1")], {})
    assert blocks == [[]] and not asked and "Pillow is not installed" in said[0]


def test_forum_pictures_come_from_the_downloaded_posts(tmp_path, monkeypatch):
    (tmp_path / "a.xml").write_text("<rss><channel><item><link>https://linux.do/t/topic/1</link><description>"
                                    "&lt;img src='https://cdn.example.com/shot.png'&gt;</description></item></channel></rss>", encoding="utf-8")
    (tmp_path / "b.xml").write_text("<rss><broken", encoding="utf-8")
    posts = pictures.forum_posts(tmp_path)
    assert list(posts) == ["https://linux.do/t/topic/1"]
    asked = []

    async def answer(client, method, url, **kwargs):
        asked.append((url, kwargs["headers"]["Referer"]))
        return SimpleNamespace(status_code=200, content=b"file")

    monkeypatch.setattr(pictures, "safe_request", answer)
    monkeypatch.setattr(pictures, "shrink", lambda data: (b"big", b"small", (400, 300)))
    found = asyncio.run(pictures.fetch(news("https://linux.do/t/topic/1"), posts, None))
    assert found[0]["file"] == b"big" and asked == [("https://cdn.example.com/shot.png", "https://linux.do/t/topic/1")]
    assert asyncio.run(pictures.fetch(news("https://linux.do/t/topic/2"), posts, None)) == []  # never asks linux.do itself


def test_page_shows_the_picture_and_its_source(tmp_path):
    name = "2026-12-29-0123456789ab-1280x640.webp"
    text = BRIEFING.replace("**标签**", f"**「配图」** images/{name} 速度\\_对比 \\<b\\> \"图\"。\n\n**标签**")
    source = briefing(tmp_path, "horizon-2026-12-28-zh.md", datetime(2026, 12, 28, 23, 5, tzinfo=timezone.utc), text)
    page = str(page_of(source, tmp_path))
    assert "<figure>" not in page and "配图」" not in page and name not in page  # the file is gone: taken down
    (tmp_path / "images").mkdir()
    (tmp_path / "images" / name).write_bytes(b"x")
    page = page_of(source, tmp_path)
    assert "img-src 'self'" in str(page)
    first, second = page.select("#news article")
    image, credit = first.figure.img, first.figure.figcaption.a
    assert image["src"] == first.figure.a["href"] == f"images/{name}" and (image["width"], image["height"]) == ("1280", "640")
    assert image["alt"].startswith("速度_对比") and image["alt"].endswith('"图"')
    assert credit["href"] == "https://example.com/a?x=1&y=2" and credit.get_text() == "example.com"
    assert "配图" not in first.get_text() and second.figure is None


@pytest.mark.parametrize("name", ["../../config.json", "x.webp", "2026-12-29-0123456789ab-1x1.webp/../../x.webp", "https://evil.example.com/a.webp"])
def test_only_our_own_pictures_are_shown(tmp_path, name):
    text = BRIEFING.replace("**标签**", f"**「配图」** images/{name} 说明\n\n**标签**")
    source = briefing(tmp_path, "horizon-2026-12-28-zh.md", datetime(2026, 12, 28, 23, 5, tzinfo=timezone.utc), text)
    assert "<img" not in str(page_of(source, tmp_path))


def test_picture_titles_match_the_page():
    assert set(pictures.TITLE.values()) == news_section.PICTURE_BLOCK


def test_cloudflare_leaves_package_versions_alone(tmp_path):
    source = briefing(tmp_path, "horizon-2026-12-28-zh.md", datetime(2026, 12, 28, 23, 5, tzinfo=timezone.utc),
                      BRIEFING.replace("另一段摘要", "运行 npm install three@0.162.0"))
    before, _, after = str(page_of(source, tmp_path)).partition("three@0.162.0")
    assert before.rfind("<!--email_off-->") > before.rfind("<!--/email_off-->") and "<!--/email_off-->" in after


# --- forum overview ------------------------------------------------------------------------------

def test_forum_posts_are_read_from_the_feeds(tmp_path):
    path = tmp_path / "feed.xml"
    path.write_text("""<rss><channel>
<item><title>免费额度</title><link>https://linux.do/t/topic/1</link><category>福利羊毛</category><pubDate>Tue, 29 Dec 2026 10:00:00 +0800</pubDate>
<description>&lt;p&gt;每天 &lt;b&gt;100 万&lt;/b&gt;&lt;/p&gt;&lt;p&gt;&lt;small&gt;8 个帖子 - 5 位参与者&lt;/small&gt;&lt;/p&gt;&lt;p&gt;阅读完整话题&lt;/p&gt;</description></item>
<item><title>没了</title><link>https://linux.do/t/topic/2</link><category>搞七捻三</category><pubDate>Tue, 29 Dec 2026 10:00:00 +0800</pubDate>
<description>（话题已被作者删除）</description></item>
<item><title>补货</title><link>https://www.nodeseek.com/post-3-1</link><category>info</category><pubDate>Tue, 29 Dec 2026 02:00:00 GMT</pubDate>
<description>[NodeSeek 版块: 情报] 年付 9 刀</description></item></channel></rss>""", encoding="utf-8")
    first, second = forum.read_feed(path)
    assert (first["site"], first["text"], first["replies"], first["time"]) == ("Linux.do", "每天 100 万", 7, "2026-12-29T02:00:00+00:00")
    assert (second["site"], second["text"], second["replies"]) == ("NodeSeek", "年付 9 刀", None)


def forum_post(title: str, about: str, category: str, value: int = 2, replies: int | None = 0, site: str = "Linux.do") -> dict:
    return {"site": site, "section": "搞七捻三", "title": title, "url": f"https://linux.do/t/topic/{title}", "text": title,
            "time": "2026-12-29T02:00:00+00:00", "replies": replies, "answer": {"about": about, "category": category, "value": value}}


class ForumAI:
    """Answers like the model, from what each post says about itself. `fail` names the steps that go wrong."""

    def __init__(self, posts: list[dict], fail: tuple = (), same: tuple = (), again: tuple = (), empty: tuple = (), most: int = 99):
        self.config = AIConfig(provider="openai", model="m", api_key_env="K")
        self.posts, self.fail, self.same, self.again, self.empty, self.most = posts, fail, same, again, empty, most
        self.asked, self.told = set(), {}

    async def complete(self, system: str, user: str, **_) -> str:
        step = next((name for name in ("LABEL", "FIND", "MERGE", "ASSIGN", "CHECK", "TWICE", "WRITE") if getattr(forum, name) == system), "CHOOSE")
        assert step != "CHOOSE" or system in map(forum.choose_prompt, forum.FORUMS)
        self.asked.add(step)
        self.told[step] = self.told.get(step, "") + user
        if step in self.fail:
            return "sorry"
        about = lambda post: post["answer"]["about"]
        shown = [post for post in self.posts if post["title"] in user]
        numbered = [line.split(". ", 1) for line in user.split("\n") if re.match(r"\d+\. ", line)]
        if step == "LABEL":
            answer = {"posts": [{"id": post["id"], "gist": "一句话", **post["answer"]} for post in shown]}
        elif step == "FIND":
            names = {about(post) for post in shown if about(post)}
            answer = {"topics": [{"name": name, "ids": [post["id"] for post in shown if about(post) == name] + [999]} for name in sorted(names)]}
        elif step == "MERGE":
            answer = {"topics": []}
        elif step == "ASSIGN":
            answer = {"posts": {}}
        elif step == "CHECK":
            answer = {"title": about(shown[0]), "summary": "大家都在说。", "keep": [post["id"] for post in shown]}
        elif step == "CHOOSE":  # everything, with those in `same` as one entry, and some numbers that do not exist
            together = [int(n) for n, text in numbered if any(name in text for name in self.same)]
            alone = [[int(n)] for n, _ in numbered if int(n) not in together]
            answer = {"entries": [{"name": "一件事", "category": "ai-news", "parts": group + [999]} for group in ([together] * bool(together) + alone)[:self.most]]
                      + [{"name": "又一次", "category": "ai-news", "parts": [1]}, {"name": "没有的分类", "category": "life", "parts": [2]}]}
        elif step == "TWICE":
            answer = {"topics": [{"name": "两件事", "parts": [*self.again, 999]}]}
        else:
            answer = {"title": f"{about(shown[0])}的消息", "summary": "写好了。", "keep": [post["id"] for post in shown],
                      "useful": about(shown[0]) not in self.empty}
        return json.dumps(answer, ensure_ascii=False)


@pytest.fixture
def forum_day(monkeypatch):
    async def no_wait(_):
        return None
    monkeypatch.setattr(forum.asyncio, "sleep", no_wait)
    posts = [forum_post("Codex 又重置了", "Codex 重置", "ai-news", 3, 40), forum_post("明天还重置吗", "Codex 重置", "ask", 0, 3),
             forum_post("微信测试云备份", "微信云备份", "news", 1, 5), forum_post("聊天记录能备份了", "微信云备份", "news", 2, 9),
             forum_post("每天送额度", "某额度", "ai-deal", 2, 7), forum_post("随便说说", "某工具", "project", 1, 80),
             forum_post("公司降薪", "降薪", "life", 0, 90), forum_post("我也降薪", "降薪", "life", 3, 2),
             forum_post("买哪台", "某机器", "ask", 0, 1), forum_post("买这台吗", "某机器", "ask", 0, 1)]
    return posts, lambda before=(), **options: asyncio.run(forum.sort_posts(ForumAI(posts, **options), posts, say=lambda _: None, before=before))


def chosen(day: dict) -> dict[str, list[int]]:
    return {topic["title"]: topic["posts"] for topic in day["topics"]}


def test_only_what_is_useful_is_chosen_and_each_thing_once(forum_day):
    posts, sort = forum_day
    # The best post comes first. Thin posts, personal stories, and topics made of questions only are no candidates.
    assert chosen(sort()) == {"Codex 重置的消息": [1, 2], "微信云备份的消息": [4, 3], "某额度的消息": [5]}
    assert [post["value"] for post in posts] == [3, 0, 1, 2, 2, 1, 0, 0, 0, 0]


def test_the_editor_puts_topics_and_posts_together(forum_day):
    topics = forum_day[1](same=("Codex 重置", "每天送额度"))["topics"]
    assert [topic["posts"] for topic in topics] == [[1, 5, 2], [4, 3]] and topics[0]["category"] == "ai-news"


def test_each_forum_has_its_own_part(forum_day, monkeypatch):
    server = [forum_post(f"{name} 测评", f"{name} 套餐", "vps", 2, None, "NodeSeek") for name in ("甲", "乙", "丙")]
    posts = [forum_post("Codex 又重置了", "Codex 重置", "ai-news"), forum_post("重置了", "Codex 重置", "ai-news", site="NodeSeek"),
             forum_post("甲家怎么样", "甲 套餐", "vps"), *server]
    monkeypatch.setitem(forum.FORUMS, "NodeSeek", (2, (), "Servers."))
    ai = ForumAI(posts)
    topics = asyncio.run(forum.sort_posts(ai, posts, say=lambda _: None))["topics"]
    assert {name: len([topic for topic in topics if topic["forum"] == name]) for name in forum.FORUMS} == {"Linux.do": 1, "NodeSeek": 2}
    assert ai.told["CHOOSE"].count("Codex 重置") == ai.told["CHOOSE"].count("甲 套餐") == 1  # what both forums have is shown to one editor


def test_entries_that_still_repeat_become_one(forum_day):
    entry = lambda part, category, name: {"name": name, "category": category, "forum": part, "parts": [name]}
    entries = [entry("Linux.do", "ai-news", "甲"), entry("Linux.do", "vps", "乙"), entry("NodeSeek", "vps", "丙")]
    joined = asyncio.run(forum.join_repeated(forum.Desk(ForumAI([], again=(2, 3))), entries))
    assert [(one["name"], one["forum"], one["parts"]) for one in joined] == [("甲", "Linux.do", ["甲"]), ("两件事", "NodeSeek", ["乙", "丙"])]


@pytest.mark.parametrize("many", [True, False])
def test_too_few_entries_from_many_candidates_are_not_accepted(many):
    found = [{"title": f"第 {n} 件", "summary": "", "category": "vps", "sites": {"NodeSeek"}, "posts": [n], "replies": 0}
             for n in range(forum.ENOUGH if many else forum.ENOUGH - 1)]
    lazy, judge = ForumAI([], most=2), ForumAI([], most=10)
    entries = asyncio.run(forum.choose_part(forum.Desk(ForumAI([]), judge, lazy), "NodeSeek", found, []))
    assert len(entries) == (10 if many else 2) and judge.asked == ({"CHOOSE"} if many else set())


@pytest.mark.parametrize(("sites", "category", "part"), [
    ({"NodeSeek"}, "ai-deal", "NodeSeek"), ({"Linux.do"}, "vps", "Linux.do"),
    ({"Linux.do", "NodeSeek"}, "ai-deal", "Linux.do"), ({"Linux.do", "NodeSeek"}, "vps", "NodeSeek"), ({"Linux.do", "NodeSeek"}, "server", "NodeSeek")])
def test_what_both_forums_have_goes_where_readers_look_for_it(sites, category, part):
    assert forum.home(sites, category) == part


def test_an_entry_with_nothing_in_it_is_dropped(forum_day):
    assert set(chosen(forum_day[1](empty=("某额度",)))) == {"Codex 重置的消息", "微信云备份的消息"}


def test_the_editor_knows_the_last_digest(forum_day):
    posts, _ = forum_day
    usual, editor = ForumAI(posts), ForumAI(posts)
    asyncio.run(forum.sort_posts(usual, posts, say=lambda _: None, editor=editor, before=[{"title": "昨天的事", "summary": "说过了"}]))
    assert editor.asked == {"CHOOSE", "TWICE"} and not editor.asked & usual.asked
    assert "# The last digest\n\n- 昨天的事: 说过了\n\n# Candidates" in editor.told["CHOOSE"]


def test_the_last_digest_is_that_of_an_earlier_day(tmp_path, monkeypatch):
    monkeypatch.setattr(forum, "OUT", tmp_path)
    assert forum.last_digest("2026-12-30") == []
    for day in ("2026-12-28", "2026-12-29", "2026-12-30"):  # the page of today may be made again
        (tmp_path / f"{day}.json").write_text(json.dumps({"topics": [{"title": day, "summary": ""}]}), encoding="utf-8")
    assert forum.last_digest("2026-12-30") == [{"title": "2026-12-29", "summary": ""}]


@pytest.mark.parametrize(("step", "titles"), [
    ("FIND", {"Codex 重置的消息", "微信云备份的消息", "某额度的消息"}), ("MERGE", {"Codex 重置的消息", "微信云备份的消息", "某额度的消息"}),
    ("ASSIGN", {"Codex 重置的消息", "微信云备份的消息", "某额度的消息"}), ("CHECK", {"Codex 重置的消息", "微信云备份的消息", "某额度的消息"}),
    ("WRITE", {"Codex 重置", "微信云备份", "每天送额度"})])
def test_a_failed_step_does_not_lose_the_day(forum_day, step, titles):
    assert set(chosen(forum_day[1](fail=(step,)))) == titles


def test_without_an_editor_there_is_no_overview(forum_day):
    with pytest.raises(SystemExit, match="nothing was chosen"):
        forum_day[1](fail=("CHOOSE",))


def test_without_the_ai_there_is_no_overview(forum_day):
    with pytest.raises(SystemExit, match="could not sort"):
        forum_day[1](fail=("LABEL",))


@pytest.mark.parametrize("fails", [False, True])
def test_other_models_judge_and_edit_while_they_answer(forum_day, fails):
    posts, _ = forum_day
    theirs, said = {"MERGE", "CHECK", "WRITE"}, []
    usual, judge, editor = ForumAI(posts), ForumAI(posts, fail=tuple(theirs) if fails else ()), ForumAI(posts, fail=("CHOOSE", "TWICE") if fails else ())
    day = asyncio.run(forum.sort_posts(usual, posts, say=said.append, judge=judge, editor=editor))
    assert len(day["topics"]) == 3 and editor.asked == {"CHOOSE", "TWICE"}
    assert judge.asked == theirs | (editor.asked if fails else set())  # the judge stands in for the editor
    assert usual.asked & (theirs | editor.asked) == (theirs if fails else set())
    assert ("another model did it" in said[-1]) is fails


def test_the_other_models_are_only_used_where_they_exist():
    go = AIConfig(provider="openai", model="deepseek-v4.1-flash", api_key_env="K", base_url="https://opencode.ai/inference/go/openai/v1", extra_body={"a": 1})
    judge, editor = forum.expert(go, forum.JUDGES), forum.expert(go, forum.EDITORS)
    assert (judge.model, judge.extra_body, judge.api_key_env) == ("muse-ember-1.1", {"reasoning_effort": "minimal"}, "K") and go.extra_body == {"a": 1}
    assert (editor.model, editor.extra_body) == ("kimi-k3.2-flash", {"reasoning_effort": "low"})
    assert forum.expert(AIConfig(provider="openai", model="m", api_key_env="K"), forum.JUDGES) is None


@pytest.mark.parametrize("key, broken, hosts", [
    ("", False, ["opencode.ai"]), ("k", False, ["api.openai.com"]), ("k", True, ["api.openai.com", "opencode.ai"])])
def test_the_overview_can_be_made_at_openai(forum_day, monkeypatch, key, broken, hosts):
    posts, said, asked = forum_day[0], [], []
    monkeypatch.setenv("FORUM_OPENAI_API_KEY", key)
    for number, post in enumerate(posts, start=1):  # ForumAI answers with these numbers
        post["id"] = number

    def connect(ai):
        if forum.host(ai) not in asked:
            asked.append(forum.host(ai))
        return ForumAI(posts, fail=("LABEL",) if broken and forum.host(ai) == "api.openai.com" else ())

    monkeypatch.setattr(forum, "connect", connect)
    go = AIConfig(provider="openai", model="deepseek-v4.1-flash", api_key_env="K", base_url="https://opencode.ai/inference/go/openai/v1")
    assert len(forum.overview(go, posts, [], said.append)["topics"]) == 3
    assert asked == hosts and any("WARNING" in line for line in said) is broken
    assert "category" not in posts[0]  # a second try starts from the posts as they were read


def test_requests_to_openai_have_the_settings_its_models_accept(monkeypatch):
    monkeypatch.setenv("FORUM_OPENAI_API_KEY", "k")
    usual = AIConfig(**forum.OPENAI)
    models = [forum.connect(ai) for ai in (usual, forum.expert(usual, forum.JUDGES), forum.expert(usual, forum.EDITORS))]
    assert [(one.model, one.config.extra_body["reasoning_effort"], one._supports_temperature) for one in models] == [
        ("gpt-6-luna", "none", True), ("gpt-6-luna", "low", False), ("gpt-6.1-terra", "low", False)]
    assert all(one._use_max_completion_tokens and one.client.base_url.host == "api.openai.com" for one in models)
    assert forum.Desk(models[0]).thinking(forum.QUICK).config.extra_body == {"reasoning_effort": "none"}  # not DeepSeek's setting
    assert forum.connect(None) is None


def test_a_topic_lost_in_a_wrong_merge_is_found_again(forum_day, monkeypatch):
    posts = [forum_post(f"{name} {n}", name, "news", 2, 9 - n) for name in ("微信云备份", "国补取消") for n in range(4)]
    for number, post in enumerate(posts, start=1):
        post |= {"id": number}

    async def check(desk, group):  # keeps the posts about what the first one is about
        kept = [post["id"] for post in group if post["answer"]["about"] == group[0]["answer"]["about"]]
        return {"title": group[0]["answer"]["about"], "posts": kept} if len(kept) > 1 else None

    monkeypatch.setattr(forum, "check", check)
    find = lambda *numbers: asyncio.run(forum.check_all(None, [[posts[n - 1] for n in numbers]]))
    assert [topic["posts"] for topic in find(1, 2, 3, 4, 5, 6, 7)] == [[1, 2, 3, 4], [5, 6, 7]]
    assert [topic["posts"] for topic in find(1, 2, 3, 4, 5, 6)] == [[1, 2, 3, 4]]  # two are too few to be sure


def test_two_looks_at_the_topics_are_joined():
    class Judge:
        async def judged(self, model, system, user, effort=None):
            lines = user.split("\n")
            number = lambda name: next(int(line.split(".")[0]) for line in lines if line.endswith(name))
            pairs = [("B", "D")] if lines[0].endswith("D") else [("A", "C"), ("C", "D")]  # in the order given, and by name
            return model(topics=[{"name": a + b, "parts": [number(a), number(b), 99]} for a, b in pairs] + [{"name": "alone", "parts": [number("A")]}])

    assert asyncio.run(forum.same_topics(Judge(), ["D", "B", "C", "A"])) == [("BD", [0, 1, 2, 3])]


def test_requests_with_different_settings_do_not_mix():
    desk = forum.Desk(ForumAI([]))
    quick, careful = desk.thinking(forum.QUICK), desk.thinking(forum.CAREFUL)
    assert (quick.config.extra_body, careful.config.extra_body, desk.client.config.extra_body) == (forum.QUICK, forum.CAREFUL, None)


def test_what_is_shown_and_what_is_skipped_do_not_overlap():
    assert not forum.CATEGORIES.keys() & forum.SKIPPED.keys() and forum.APART < forum.SKIPPED.keys()
    assert forum.HOSTING < forum.CATEGORIES.keys() and all(set(first) <= forum.CATEGORIES.keys() for _, first, _ in forum.FORUMS.values())


@pytest.fixture
def forum_site(tmp_path, monkeypatch, forum_day):
    monkeypatch.chdir(tmp_path)
    posts, sort = forum_day
    posts[4] |= {"title": "<script>alert(1)</script>", "url": 'https://linux.do/t/topic/5"onclick="x'}
    day = {"made": "2026-12-29T07:05:00+08:00", **sort()}
    (tmp_path / "data/forum").mkdir(parents=True)
    (tmp_path / "data/forum/2026-12-29.json").write_text(json.dumps(day), encoding="utf-8")
    briefing(tmp_path / "data/summaries", "horizon-2026-12-28-zh.md", datetime(2026, 12, 28, 23, 10, tzinfo=timezone.utc))
    monkeypatch.setattr(sys, "argv", ["x"])
    return tmp_path / "data/html"


def test_page_shows_only_what_was_chosen_from_the_forums(forum_site):
    assert board.main() == 0
    text = (forum_site / "index.html").read_text(encoding="utf-8")
    page = BeautifulSoup(text, "html.parser")
    assert text == (forum_site / "2026-12-29.html").read_text(encoding="utf-8")
    assert "从 40 条新闻、10 个帖子里选出 5 条" in page.footer.get_text() and "降薪" not in text
    assert len(page.select("#linuxdo article")) == 3
    first = next(one for one in page.select("#linuxdo article") if one.h4.get_text() == "Codex 重置的消息")
    assert first.h4.a["href"].endswith("Codex 又重置了")
    assert first.summary.get_text() == "40 回复另外 1 个相关帖子" and [a.get_text() for a in first.select(".more a")] == ["明天还重置吗"]
    assert not page.find("script") and not page.find(onclick=True)
    assert "没有论坛汇总" in page.select_one("#nodeseek").get_text() and "没有挑选项目" in page.select_one("#projects").get_text()
    assert "没有挑选公众号文章" in page.select_one("#wechat").get_text()


def test_each_forum_has_its_section(forum_site):
    path = Path("data/forum/2026-12-29.json")
    day = json.loads(path.read_text(encoding="utf-8"))
    for topic, (part, category) in zip(day["topics"], [("NodeSeek", "security"), ("Linux.do", "security"), ("NodeSeek", "vps")]):
        topic |= {"forum": part, "category": category, "title": category}
    path.write_text(json.dumps(day), encoding="utf-8")
    board.main()
    page = BeautifulSoup((forum_site / "index.html").read_text(encoding="utf-8"), "html.parser")
    assert types_of(page, "linuxdo") == [["安全", "security"]] and types_of(page, "nodeseek") == [["线路与机器", "vps"], ["安全", "security"]]
    ids = [tag["id"] for tag in page.find_all(id=True)]
    assert len(ids) == len(set(ids)) and {a["href"][1:] for a in page.select(".jump a")} == set(ids)


def test_only_some_of_many_posts_are_listed():
    posts = [forum_post(str(n), "", "news", 2, n) | {"id": n} for n in range(30)]
    text = forum_section.entry_html({"title": "一件事", "summary": "", "category": "news"}, posts)
    assert "另外 29 个相关帖子" in text and "还有 19 个说的是同一件事" in text and text.count("<a ") == 11 and ">29</a>" in text


def test_a_day_without_an_issue_still_has_a_page(forum_site):
    for path in Path("data/summaries").iterdir():
        os.utime(path, (0, 0))  # the briefing of an earlier day
    assert board.main() == 0
    page = BeautifulSoup((forum_site / "index.html").read_text(encoding="utf-8"), "html.parser")
    assert page.title.get_text() == "Horizon 2026-12-29" and "日报没有生成" in page.select_one("#news").get_text() and page.select("#linuxdo article")


# --- servers and lines -----------------------------------------------------------------------------

import lines  # noqa: E402
import machines  # noqa: E402

REPORT_URL = "https://tcpquality.ibsgss.uk/r/lYenpSBXA"  # one more character makes it complete


def report_page(small: list[tuple], large: list[tuple], at: str = "2026-12-31 21:23:01 CST（北京时间）") -> str:
    """A report as the site makes it: for each province the line, delay, and loss of the three carriers, as text in a picture."""
    def panel(name, rows):
        cells = [f'<text x="40" y="{y}">省 {y}</text>' + "".join(
            f'<text x="{x}" y="{y}" text-anchor="end">{text}</text>' for x, text in zip((210, 280, 330, 340, 480, 550, 600, 610, 750, 820, 870), row)) for y, row in enumerate(rows)]
        return f'<section id="{name}" class="panel"><svg><text x="460" y="99" class="title">三网概览</text>{"".join(cells)}</svg></section>'
    flat = lambda rows: [[*a, "/", *b, "/", *c] for a, b, c in rows]
    return f"<html><p>报告时间：{at}</p>{panel('ipv4', flat(small))}{panel('large4', flat(large))}</html>"


def test_a_report_tells_line_delay_and_loss_of_each_carrier():
    good, bad = ("CN2GIA", "150ms", "0%"), ("failed", "failed", "failed")
    small = [(good, ("10099->9929", "160 ms", "0%"), ("<title>CMIN2</title>CMIN2", "170ms", "0%")), (good, ("10099->4837", "164ms", "0%"), ("CMI", "190ms", "0%")),
             (("CTGGIA", "152ms", "0%"), ("9929", "162ms", "0%"), ("CMIN2", "174ms", "0%")), (bad, bad, bad)]
    large = [(good, ("9929", "160ms", "1%"), ("CMIN2", "170ms", "40%")), (good, ("9929", "160ms", "2%"), ("CMIN2", "170ms", "20%"))]
    assert lines.read_report(report_page(small, large)) == {
        "at": "2026-12-31 21:23", "电信": {"line": "CN2 GIA", "ms": 150, "loss": 0}, "联通": {"line": "9929/4837", "ms": 162, "loss": 2}, "移动": {"line": "CMIN2/CMI", "ms": 174, "loss": 30}}
    assert lines.read_report(report_page([(bad, bad, bad)], [])) is None and lines.read_report("<html>报告时间：2026-12-31 21:23</html>") is None


def test_report_addresses_end_where_the_text_goes_on():
    other = "https://tcpquality.org/r/" + "0a" * 16
    assert lines.REPORT.findall(f"报告链接：{REPORT_URL}A感谢 {other}晚高峰 https://tcpquality.ibsgss.uk/rank") == [REPORT_URL + "A", other]


def test_reports_that_cannot_be_read_are_left_out(monkeypatch, capsys):
    row = (("163", "150ms", "3%"),) * 3
    pages = {"a": httpx.Response(200, text=report_page([row], [row])), "b": httpx.Response(404), "c": httpx.Response(200, text="<html></html>")}
    client = httpx.AsyncClient
    monkeypatch.setattr(lines.httpx, "AsyncClient", lambda **options: client(transport=httpx.MockTransport(lambda request: pages[request.url.path[-1]]), **options))
    found = asyncio.run(lines.read_reports({"https://x.test/a", "https://x.test/b", "https://x.test/c"}))
    assert list(found) == ["https://x.test/a"] and found["https://x.test/a"]["url"] == "https://x.test/a" and "x.test/b" in capsys.readouterr().out


def report(at: str, line: str = "163", loss: int = 0, url: str = "u") -> dict:
    return {"url": url, "at": at, "电信": {"line": line, "ms": 150, "loss": loss}}


def test_several_reports_become_one_and_evenings_count():
    assert [lines.evening(f"2026-12-31 {time}") for time in ("18:59", "19:00", "23:59", "00:59", "01:00")] == [False, True, True, True, False]
    day, first, second, third = report("2026-12-31 12:00", "CMI"), report("2026-12-29 21:00", loss=4), report("2026-12-30 21:00", "9929", 40), report("2026-12-31 21:00", loss=8, url="new")
    assert lines.together([day, first, second, third]) == {"url": "new", "at": "2026-12-31 21:00", "count": 3, "电信": {"line": "163", "ms": 150, "loss": 8}}
    assert lines.together([day])["电信"]["line"] == "CMI" and lines.together([]) is None


class ServerAI:
    """Knows what each post is about: {title: (act, paid on top, servers)}. It finds the posts in `late` only when asked again."""
    config = AIConfig(provider="openai", model="m", api_key_env="K")

    def __init__(self, answers: dict, same: tuple = (), late: tuple = (), fail: tuple = ()):
        self.answers, self.same, self.late, self.fail, self.told = answers, same, late, fail, {}

    async def complete(self, system: str, user: str, **_) -> str:
        step = next(name for name in ("READ", "HOSTS", "JOIN", "WRITE") if getattr(machines, name) == system)
        again = step in self.told
        self.told.setdefault(step, []).append(user)
        if step in self.fail:
            return "sorry"
        numbered = re.findall(r"^(\d+)\. (.*?) \|", user, re.M)
        if step == "READ":
            shown = [(int(n), title) for n, title in re.findall(r"^## (\d+)\nSection: .*\nTitle: (.*)$", user, re.M) if title in self.answers and (again or title not in self.late)]
            posts = [(n, *self.answers[title]) for n, title in shown]
            answer = {"posts": [{"id": n, "act": act, "extra": extra, "machines": [dict(zip(("host", "plan", "place"), one)) for one in found]} for n, act, extra, found in posts] + [{"id": 999, "machines": [{"host": "x"}]}]}
        elif step == "HOSTS":
            numbers = {name: int(n) for n, name in numbered}
            answer = {"topics": [{"name": pair[0], "parts": [numbers[name] for name in pair] + [999]} for pair in self.same]}
        elif step == "JOIN":  # a machine for each first word, and one for what names only the host
            words = sorted({name.split(".")[0] for _, name in numbered})
            answer = {"machines": [{"name": word, "general": word == "(only the host)", "parts": [int(n) for n, name in numbered if name.split(".")[0] == word] + [999]} for word in words]}
        else:
            answer = {"price": "$11.9/月", "text": "一核。", "line": "三网优化"}
        return json.dumps(answer, ensure_ascii=False)


@pytest.fixture
def watched(monkeypatch):
    """Runs machines.py on posts given as {title: (author, act, paid on top, servers, text)}."""
    async def no_wait(_):
        return None

    async def read_reports(urls):
        return {url: known[url] for url in urls if url in known}

    known, now = {}, datetime.now(machines.SHANGHAI)
    monkeypatch.setattr(forum.asyncio, "sleep", no_wait)
    monkeypatch.setattr(lines, "read_reports", read_reports)

    def run(posts: dict, before: list[dict] = (), reports: dict | None = None, **options):
        known.update({url: report(f"{now - timedelta(days=days):%Y-%m-%d} 21:00", line, loss, url) for url, (days, line, loss) in (reports or {}).items()})
        found = [{"section": "trade" if act in ("want", "sell") else "review", "author": author, "title": title, "url": f"https://www.nodeseek.com/{title}",
                  "time": "2026-12-31T02:00:00+00:00", "text": "".join(text)} for title, (author, act, _, _, *text) in posts.items()]
        ai = ServerAI({title: (act, extra, servers) for title, (_, act, extra, servers, *_) in posts.items()}, **options)
        return asyncio.run(machines.watch(ai, found, list(before), say=lambda _: None)), ai
    return run


PRO, EB, HOST = [("DMIT", "Pro.TINY", "洛杉矶")], [("DMIT", "EB.WEE", "洛杉矶")], [("DMIT", "", "")]


def dmit(**more) -> dict:
    """Three people are interested in the one machine, and four in the other."""
    return {"出 Pro": ("丁", "sell", 0, PRO), "收 DMIT Pro": ("甲", "want", 300, PRO), "再收 DMIT Pro": ("甲", "want", 200, PRO), "DMIT 怎么样": ("乙", "ask", 0, [("DMIT", "Pro.MINI", "洛杉矶")]),
            "DMIT Pro 实测": ("丙", "test", 0, PRO), **{f"收 EB {who}": (who, "want", 0, EB) for who in "甲乙丙戊"}, "DMIT 又被打了": ("己", "news", 0, HOST), **more}


def test_machines_rank_by_how_many_different_people_are_interested(watched):
    day, ai = watched(dmit(**{"收别家": ("甲", "want", 0, [("别家", "A", "")]), "别家如何": ("乙", "ask", 0, [("别家", "A", "")])}))
    numbers = [(one["host"], one["name"], one["people"], one["want"], one["sell"], one["tests"], one["extra"]) for one in day["machines"]]
    assert numbers == [("DMIT", "EB", 4, 4, 0, 0, []), ("DMIT", "Pro", 3, 1, 1, 1, [200, 200])]  # the seller is not interested; two people are too few
    assert [post["title"] for post in day["machines"][1]["posts"]] == ["DMIT Pro 实测", "DMIT 怎么样", "收 DMIT Pro", "再收 DMIT Pro", "出 Pro"]
    assert day["hosts"] == {"DMIT": 5, "别家": 2} and (day["seen"], day["trades"]) == (12, 8)
    assert not any(name in json.dumps(day, ensure_ascii=False).replace("收 EB 甲", "") for name in ("甲", "author"))  # nobody is named
    assert "offers 300 yuan extra" in ai.told["WRITE"][1] and "# Measured\n\n(none)" in ai.told["WRITE"][1]


def test_a_price_that_no_post_contains_is_not_shown(watched):
    day, _ = watched(dmit(**{"DMIT Pro 月付": ("甲", "ask", 0, PRO, "TINY 11.90 刀")}))
    assert {one["name"]: one["price"] for one in day["machines"]} == {"EB": "", "Pro": "$11.9/月"}


def test_different_spellings_are_one_host(watched):
    posts = {f"{host} {who}": (who, "ask", 0, [(host, "A", "")]) for host, who in (("Nextify", "甲"), ("NextifyNow", "乙"), ("nextify", "丙"), ("datawave", "甲"), ("datewave", "乙"), ("V.PS", "甲"), ("VPS.Town", "乙"))}
    day, _ = watched(posts, same=(("datawave", "datewave"),))
    assert day["hosts"] == {"Nextify": 3, "datawave": 2, "V.PS": 1, "VPS.Town": 1}
    assert [(one["host"], one["name"], one["people"]) for one in day["machines"]] == [("Nextify", "A", 3)]


def test_posts_that_name_a_known_host_or_product_are_read_again(watched):
    """In the title or the text, and however it is written: Pro.TINY is also pro tiny."""
    late = {"漏掉的 dmit": ("庚", "test", 0, PRO), "还能买什么": ("壬", "ask", 0, PRO, "DMIT 行吗"), "溢价收 pro tiny": ("癸", "want", 0, PRO)}
    day, ai = watched(dmit(**late) | {"今天吃什么": ("辛", "talk", 0, [])}, late=tuple(late))
    assert {one["name"]: one["people"] for one in day["machines"]} == {"EB": 4, "Pro": 6} and len(ai.told["READ"]) == 2
    assert all(title in ai.told["READ"][1] for title in late) and "今天吃什么" not in ai.told["READ"][1]


def test_tests_of_the_last_days_count_but_not_older_ones(watched):
    url = lambda end: f"{REPORT_URL}{end}"
    posts = dmit(**{"测 Pro": ("丙", "test", 0, PRO, url("a")), "测两台": ("丙", "test", 0, PRO + EB, url("b")), "旧的 EB": ("丙", "test", 0, EB, url("c"))})
    # Yesterday EB was on the page and somebody else asked about it, the day before one person was too few for the page.
    before = [{"machines": [{"host": "DMIT", "name": "EB"}], "who": {"dmiteb": [machines.who("甲"), machines.who("壬")]}, "tests": [{"machine": "DMIT EB", "people": 9} | report("2026-12-30 21:00", "9929", 7)]},
              {"machines": [], "who": {"dmitpro": [machines.who("癸")]}, "tests": [{"machine": "DMIT EB", "people": 9} | report("2026-12-29 21:00", "4837", 9), {"machine": "别家 A", "people": 1} | report("2026-12-29 21:00", "163", 20)]}]
    day, ai = watched(posts, before, {url("a"): (0, "163/CN2 GT", 30), url("b"): (0, "CMI", 99), url("c"): (30, "CMI", 99)})
    eb, pro = day["machines"]
    assert pro["lines"]["电信"] == {"line": "163/CN2 GT", "ms": 150, "loss": 30} and eb["lines"]["电信"]["line"] == "9929"  # from yesterday
    assert (eb["people"], eb["week"], pro["people"], pro["week"]) == (4, 5, 3, 4) and day["who"]["dmiteb"] == sorted(map(machines.who, "甲乙丙戊"))
    assert [(row["line"], [(test["machine"], test["loss"]) for test in row["tests"]]) for row in day["lines"]["电信"]] == [("9929", [("DMIT EB", 7)]), ("163", [("DMIT Pro", 30), ("别家 A", 20)])]
    assert [test["machine"] for test in day["tests"]] == ["DMIT Pro"]  # what today adds
    assert "电信: 163/CN2 GT, 150 ms, 30% loss" in "".join(ai.told["WRITE"]) and "# Known names\n\nEB\n" in ai.told["JOIN"][0]


@pytest.mark.parametrize(("step", "names"), [("HOSTS", ["EB", "Pro"]), ("JOIN", ["洛杉矶 EB.WEE", "洛杉矶 Pro.TINY"]), ("WRITE", ["EB", "Pro"])])
def test_a_failed_step_does_not_lose_the_machines(watched, step, names):
    posts = dmit(**{"收 Pro 二": ("乙", "want", 0, PRO), "收别家": ("甲", "want", 0, [("别家", "A", "")])})
    day, _ = watched(posts, fail=(step,))
    assert [one["name"] for one in day["machines"]] == names and {one["text"] for one in day["machines"]} == {"" if step == "WRITE" else "一核。"}


def test_without_the_ai_there_are_no_machines(watched):
    with pytest.raises(SystemExit, match="could not read"):
        watched(dmit(), fail=("READ",))
    with pytest.raises(SystemExit, match="nothing was found"):
        watched({"收 Pro": ("甲", "want", 0, PRO)})


def test_only_days_of_the_last_week_are_remembered(tmp_path, monkeypatch):
    monkeypatch.setattr(machines, "OUT", tmp_path)
    for day in ("2026-12-25", "2026-12-26", "2026-12-31", "2027-01-01"):
        (tmp_path / f"{day}.json").write_text(json.dumps(day), encoding="utf-8")
    assert machines.days_before("2027-01-01") == ["2026-12-31", "2026-12-26"]


@pytest.fixture
def server_site(forum_site):
    """A day with two machines, one of them measured, and a forum entry on each."""
    path = Path("data/forum/2026-12-29.json")
    day = json.loads(path.read_text(encoding="utf-8"))
    for topic, category in zip(day["topics"], ("vps", "server", "vps")):
        topic |= {"forum": "NodeSeek", "category": category}
    path.write_text(json.dumps(day), encoding="utf-8")
    url = {post["id"]: post["url"] for post in day["posts"]}
    told = [url[topic["posts"][0]] for topic in day["topics"][:2]]
    post = lambda n, act="test": {"title": f"帖子 <b>{n}", "url": told[n] if n < 2 else f'https://www.nodeseek.com/{n}"x', "time": "", "act": act}
    machine = {"host": "DMIT", "name": "洛杉矶 <i>", "people": 12, "week": 20, "want": 3, "sell": 2, "tests": 1, "extra": [100, 4500], "price": "$11.9/月", "text": "一核 <script>。", "line": "",
               "lines": {"url": "https://tcpquality.ibsgss.uk/r/a", "at": "2026-12-28 21:23", "count": 3, "电信": {"line": "163/CN2 GT", "ms": 165, "loss": 48}, "移动": {"line": "CMIN2", "ms": 83, "loss": 5}}, "posts": [post(n) for n in range(12)]}
    other = machine | {"host": "小店", "name": "香港", "people": 4, "week": 4, "want": 0, "sell": 0, "extra": [], "price": "", "text": "", "line": "三网 <b>", "lines": None, "posts": [post(20, "offer")]}
    test = lambda name, loss: {"machine": name, "loss": loss, "url": f"https://tcpquality.ibsgss.uk/r/{name}"}
    data = {"made": "", "seen": 30, "trades": 7, "machines": [machine, other], "tests": [], "topics": {"163": 2, "CN2 GIA": 21, "家宽": 89, "三网优化": 35}, "hosts": {"DMIT": 111, "小店": 4},
            "lines": {"电信": [{"line": "163", "tests": [test("甲", 48), test("乙", 2), test("丙", 3)]}, {"line": "CN2 GIA", "tests": [test("丁", 0)]}, {"line": "4837", "tests": [test("戊", 0)]}], "联通": [], "移动": []}}
    Path("data/machines").mkdir()
    Path("data/machines/2026-12-29.json").write_text(json.dumps(data), encoding="utf-8")
    return forum_site


def test_nodeseek_begins_with_the_machines_and_explains_the_lines(server_site):
    assert board.main() == 0
    page = BeautifulSoup((server_site / "index.html").read_text(encoding="utf-8"), "html.parser")
    part = page.select_one("#nodeseek")
    text = lambda some: [one.get_text() for one in some]
    assert text(part.select("h3")) == ["大家在盯的机器", "该选哪条线", "商家与网络", "线路与机器"] and not part.find("script")
    assert text(part.select(".type li")[:2]) == ["DMIT 111 人", "小店 4 人"]
    first, second = part.select("article")[:2]
    assert first.h4.get_text() == "DMIT 洛杉矶 <i> $11.9/月12 人" and first.h4.a["href"].startswith("https://linux.do/") and "一核 <script>。" in first.get_text()
    assert text(first.select(".lines div")) == ["电信163/CN2 GT165 ms丢 48%", "移动CMIN283 ms丢 5%"] and text(first.select(".lines b, .lines .doubt")) == ["48%", "CMIN2"]
    assert text(first.select("summary > *")) == ["3 人想收，加价 ¥100 到 4500", "2 人在出", "7 天里 20 人关注", "12月28日晚上实测，3 份报告取中间值", "12 个帖子"]
    assert len(first.select(".more li")) == 11 and "还有 2 个帖子" in first.get_text() and [a["href"] for a in first.select(".ways a")] == ["https://tcpquality.ibsgss.uk/r/a", "https://vpsrestock.com/dmit/"]
    assert text(second.select(".lines dd")) == ["三网 <b>", "还没看到实测"] and not second.select(".ways") and text(second.select("summary > *")) == ["1 个帖子"]
    telecom = next(one for one in part.select("article") if one.h4 and one.h4.get_text() == "电信宽带")
    assert [text(row.select("th, td")) for row in telecom.select("tr")] == [["线路", "测过", "一般丢包", "最差一台"], ["CN2 GIA", "1 台", "0%", "0%"], ["163", "3 台", "3%", "48%"]]  # a line of Unicom's, seen once, is only in the list
    assert text(telecom.select("summary span")) == ["21 人提到 CN2 GIA", "2 人提到 163"] and "戊" in telecom.select_one(".more").get_text()
    assert "5 台机器" in part.get_text() and "89 人提到家宽" in part.get_text()
    # The plan that has its place among the machines is not told again; what happened at the host is.
    assert types_of(page, "nodeseek")[2:] == [["商家与网络", "Codex 重置的消息"], ["线路与机器", "微信云备份的消息"]]
    assert page.select_one('.jump a[href="#nodeseek"] small').get_text() == "4" and "从 40 条新闻、17 个帖子里选出 6 条" in page.footer.get_text()


@pytest.mark.parametrize(("category", "shown", "kept"), [("vps", "bc", False), ("vps", "c", True), ("vps", "", True), ("server", "abc", True)])
def test_a_plan_is_not_told_twice_when_most_of_its_posts_are_above(category, shown, kept):
    """Its first post alone does not tell: that may be somebody who only mentions the plan."""
    day = {"posts": [{"id": n, "url": url, "title": url, "replies": None} for n, url in enumerate("abc")],
           "topics": [{"forum": "NodeSeek", "category": category, "title": "新套餐", "summary": "", "posts": [0, 1, 2]}]}
    assert bool(forum_section.sections(day, set(shown))) is kept


def test_machines_and_forum_do_without_each_other(server_site, capsys):
    read = lambda: BeautifulSoup((server_site / "index.html").read_text(encoding="utf-8"), "html.parser").select_one("#nodeseek")
    Path("data/forum/2026-12-29.json").rename("kept")
    assert board.main() == 0 and [h3.get_text() for h3 in read().select("h3")] == ["大家在盯的机器", "该选哪条线"]
    Path("kept").rename("data/forum/2026-12-29.json")
    Path("data/machines/2026-12-29.json").write_text("{}", encoding="utf-8")
    assert board.main() == 1 and "data/machines/2026-12-29.json: KeyError" in capsys.readouterr().err
    assert [h3.get_text() for h3 in read().select("h3")] == ["商家与网络", "线路与机器"] and len(read().select("article")) == 3


# --- GitHub projects -----------------------------------------------------------------------------

import collect_github as hub  # noqa: E402
import collect_wechat as wechat_feeds  # noqa: E402
import projects as chooser  # noqa: E402
import similar_taste  # noqa: E402
import wechat as reader  # noqa: E402

NOW = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)


def on_github(name: str, stars: int = 50, created: str = "2026-12-20T00:00:00Z", **more) -> dict:
    return {"full_name": name, "description": f"about {name}", "stargazers_count": stars, "language": "C", "created_at": created, "pushed_at": created,
            "topics": [], "fork": False, "archived": False, "license": None, "owner": {"login": name.split("/")[0], "type": "User"}} | more


class FakeGithub:
    """`stars` and `follows` by person, and the projects a search can find. Allows `most` requests."""

    def __init__(self, stars=None, follows=None, repos=(), most=999):
        self.stars, self.follows, self.repos, self.most, self.asked = stars or {}, follows or {}, {r["full_name"].lower(): r for r in repos}, most, []

    def get(self, path, **params):
        if len(self.asked) >= self.most:
            raise hub.Enough("core")
        self.asked.append(params.get("q", path))
        if path.startswith("search/"):
            assert len(params["q"]) <= 256
            names = re.findall(r"repo:(\S+)", params["q"].lower())
            return {"items": [repo for key, repo in self.repos.items() if key in names]} if self.repos.keys() & set(names) else None
        _, name, what = path.split("/")
        if what == "following":
            return [{"login": other} for other in self.follows.get(name, [])]
        return [{"starred_at": at, "repo": repo} for repo, at in self.stars[name]] if name in self.stars else None

    def pages(self, path, most=20):
        return self.get(path) or []

    each = hub.Github.each


RECENT, OLD = "2026-12-29T08:00:00Z", "2026-12-01T08:00:00Z"


@pytest.fixture
def circle(tmp_path, monkeypatch):
    """You follow ann, bob, and cat, and starred author/library. ClickHouse knows nobody."""
    for name, path in {"STATE": "state/github.json", "OUT": "feeds/github.json", "POSTS": "feeds/linuxdo-all.xml", "PAGES": "data/projects"}.items():
        monkeypatch.setattr(hub, name, tmp_path / path)
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "data/projects").mkdir()
    monkeypatch.setattr(similar_taste, "people", lambda starred: {})
    tool, mine, dull, fork = on_github("maker/tool"), on_github("author/library", created="2020-01-01T00:00:00Z"), on_github("x/dull"), on_github("x/copy", fork=True)
    alone, second, thing = on_github("y/alone"), on_github("maker/second", stars=9), on_github("poster/thing", stars=3)
    github = FakeGithub(
        stars={"me": [(mine, OLD)], "ann": [(tool, RECENT), (mine, RECENT), (dull, OLD), (fork, RECENT), (second, RECENT)], "bob": [(tool, RECENT), (fork, RECENT), (mine, RECENT)],
               "cat": [(alone, RECENT), (thing, RECENT)], "author": [(second, RECENT)], "friend": [(tool, RECENT), (dull, OLD)]},
        follows={"me": ["ann", "bob", "cat"], "ann": ["friend", "stranger"], "bob": ["friend", "me"], "cat": ["friend"]},
        repos=[tool, second, thing, fork, mine, on_github("New/Find", stars=70), on_github("me/own")])
    return tmp_path, github, hub.load("me")


def test_the_circle_grows_from_follows_stars_and_shared_follows(circle):
    _, github, state = circle
    hub.run(state, github, NOW)
    assert {name: person["why"] for name, person in state["people"].items()} == {
        "ann": "follow", "bob": "follow", "cat": "follow", "author": "author", "friend": "friend"}  # not "me", and not "stranger" with one follower


def test_without_similar_people_the_circle_stands_in(circle):
    _, github, state = circle
    found = hub.run(state, github, NOW)
    # Not: starred by me, a fork, starred long ago, or by one person only.
    assert [one["name"] for one in found] == ["maker/tool", "maker/second"] and [one["alike"] for one in found] == [0, 0]
    assert found[0]["by"] == {"ann": "follow", "bob": "follow", "friend": "friend"} and found[0]["score"] == .8


@pytest.fixture
def similar(circle, monkeypatch):
    """ClickHouse knows people of a similar taste, among them you and ann."""
    asked = []
    people = {"me": .9, "ann": .1, "eve": .2, "Zoe": .05}
    picks = {"New/Find": (30, 2.5), "maker/tool": (4, .4), "author/library": (9, 1.0), "me/own": (8, .9), "x/copy": (7, .8), "no/such": (3, .3)}
    monkeypatch.setattr(similar_taste, "people", lambda starred: asked.append(("people", starred)) or people)
    monkeypatch.setattr(similar_taste, "picks", lambda people, now: asked.append(("picks", sorted(people))) or dict(picks))
    monkeypatch.setattr(hub, "ALIKE", 3)
    return *circle, asked


def test_what_similar_people_starred_comes_first(similar):
    _, github, state, asked = similar
    found = hub.run(state, github, NOW)
    # Not: mine, starred by me, a fork. maker/second has two people of the circle.
    assert [(one["name"], one["alike"]) for one in found] == [("New/Find", 30), ("maker/tool", 4), ("maker/second", 0)]
    assert found[1]["score"] == round(.4 + (.3 - .1) + .3 + .2, 3)  # ann is of a similar taste too and counts once, for the higher of both
    assert asked == [("people", ["author/library"]), ("picks", ["Zoe", "ann", "eve"])]  # without me
    assert any("repo:New/Find" in question for question in github.asked)  # as it is written: ClickHouse and GitHub's search differ


def test_clickhouse_is_asked_only_a_few_times_a_day(similar):
    _, github, state, asked = similar
    for hour in range(26):
        hub.run(state, github, NOW + timedelta(hours=hour))
    assert [what for what, _ in asked] == ["people"] + ["picks"] * 9 + ["people"]
    assert sum("New/Find" in question for question in github.asked) == 2  # new numbers once a day


def test_old_answers_give_way_to_the_circle(similar, monkeypatch):
    _, github, state, _ = similar
    hub.run(state, github, NOW)

    def silent(*_):
        raise hub.URLError("gone")

    monkeypatch.setattr(similar_taste, "picks", silent)
    said = []
    assert hub.run(state, github, NOW + timedelta(days=1), say=said.append)[0]["name"] == "New/Find" and "GitHub taste: URLError" in said[0]
    assert {one["alike"] for one in hub.run(state, github, NOW + timedelta(days=2, hours=1), say=said.append)} == {0}


def test_a_star_on_ones_own_project_does_not_count(circle):
    _, github, state = circle
    hub.run(state, github, NOW)
    state["repos"]["maker/tool"].update(by={"Maker": hub.day(NOW), "ann": hub.day(NOW)}, threads=[])
    assert [one["name"] for one in hub.candidates(state, NOW)] == ["maker/second"]


def test_a_thread_in_the_forum_counts_like_a_person(circle):
    folder, github, state = circle
    post = "<item><title>我写了个工具</title><link>https://linux.do/t/topic/1</link><description>https://github.com/poster/thing.git，和 https://github.com/topics/x https://github.com/no/such https://github.com/maker/second</description></item>"
    (folder / "feeds/linuxdo-all.xml").write_text(f"<rss><channel>{post}</channel></rss>", encoding="utf-8")
    found = {one["name"]: one for one in hub.run(state, github, NOW)}
    assert [thread["url"] for thread in found["poster/thing"]["threads"]] == ["https://linux.do/t/topic/1"] and found["maker/second"]["score"] == .55
    asked = len([one for one in github.asked if "poster/thing" in one])
    hub.run(state, github, NOW + timedelta(hours=1))
    assert asked == len([one for one in github.asked if "poster/thing" in one]) == 1 and "no/such" in state["asked"]


def test_a_run_that_is_cut_off_goes_on_with_the_next(circle):
    _, github, state = circle
    for hour in range(12):
        github.most = len(github.asked) + 2
        found = hub.run(state, github, NOW + timedelta(hours=hour))
        state = json.loads(json.dumps(state))
    assert [one["name"] for one in found] == ["maker/tool", "maker/second"]


def test_chosen_projects_teach_the_circle(circle):
    folder, github, state = circle
    hub.run(state, github, NOW)
    page = lambda day, name: (folder / f"data/projects/{day}.json").write_text(json.dumps({"projects": [{"name": name, "by": {"friend": "friend"}}]}), encoding="utf-8")
    page("2026-12-29", "maker/tool")
    page("2026-12-30", "maker/second")  # the page of today may be made again
    assert [one["name"] for one in hub.run(state, github, NOW)] == ["maker/second"]
    assert state["people"]["maker"]["why"] == "project" and state["people"]["friend"]["good"] == 1
    hub.run(state, github, NOW)
    assert state["people"]["friend"]["good"] == 1  # each page counts once
    hub.run(state, github, NOW + timedelta(days=hub.TRIAL + 1))
    assert {"friend", "ann", "author"} <= state["people"].keys() and "maker" not in state["people"]
    hub.add_person(state, "maker", "project", NOW)
    assert "maker" not in state["people"]


def test_a_state_of_an_older_version_is_read(circle):
    _, github, state = circle
    hub.write(hub.STATE, json.dumps({"me": "me", "seeds": hub.day(NOW), "whole": hub.day(NOW), "mine": ["author/library"], "trending": "x", "people": {}, "network": {}, "gone": [], "asked": {},
                                     "learned": "", "repos": {"x/dull": hub.add_repo({"repos": {}}, on_github("x/dull")) | {"trending": "2026", "made": ""}}}))
    state = hub.load("me")
    assert "trending" not in state and [one["name"] for one in hub.run(state, github, NOW)] == ["maker/tool", "maker/second"]  # all stars are read again
    assert state["starred"] == ["author/library"] and "x/dull" not in state["repos"]


def test_clickhouse_is_asked_about_projects_and_people_with_safe_names(monkeypatch):
    asked = []

    def ask(sql):
        asked.append(sql)
        if "HAVING common" in sql:
            return [{"person": "eve", "alike": "0.12345"}]
        if "uniq(actor_login)" in sql:
            return [{"repo": "a/rare", "stars": "12"}, {"repo": "b/famous", "stars": "1020"}]
        return [{"repo": "c/new", "people": "3", "alike": 0.5, "newest": "2026-12-30 11:00:00"}]

    monkeypatch.setattr(similar_taste, "ask", ask)
    assert similar_taste.people(["a/rare", "b/famous", "x/'); DROP TABLE x"]) == {"eve": .1235}
    assert "DROP" not in "".join(asked) and "['a/rare', 'b/famous'], [0.2500, 0.1000]" in asked[1]  # what few have says more
    assert similar_taste.picks({"eve": .1235, "o'neil": 1.0}, NOW) == {"c/new": (3, .5)} and "neil" not in asked[2]
    with pytest.raises(ValueError, match="no new stars"):
        similar_taste.picks({"eve": .1}, NOW + timedelta(days=2))


def test_the_state_belongs_to_one_name(circle):
    _, github, state = circle
    hub.run(state, github, NOW, save=lambda state: hub.write(hub.STATE, json.dumps(state)))
    assert hub.load("")["people"] == hub.load("ME")["people"] == state["people"] and hub.load("other")["people"] == {}


def test_github_is_not_asked_beyond_the_limit(monkeypatch):
    class Answer(io.BytesIO):
        headers = {"x-ratelimit-remaining": "11"}

    asked = []
    monkeypatch.setattr(hub, "urlopen", lambda request, timeout: asked.append(request) or Answer(b"[]"))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    github = hub.Github()
    assert github.get("users/ann/starred") == [] and "Authorization" not in asked[0].headers
    Answer.headers = {"x-ratelimit-remaining": "10"}
    github.get("users/ann/starred")
    with pytest.raises(hub.Enough):
        github.get("users/ann/starred")
    assert len(asked) == 2 and github.get("search/repositories", q="x") == []  # another limit


def candidate(name: str, **more) -> dict:
    return {"name": name, "about": "does it", "stars": 12345, "language": "Rust", "created": "2026-12-20T00:00:00Z", "license": "MIT", "topics": ["x"], "author": None,
            "alike": 0, "by": {}, "threads": []} | more


class ProjectAI:
    config = AIConfig(provider="openai", model="m", api_key_env="K")

    def __init__(self, picks, fail=False):
        self.picks, self.fail, self.told = picks, fail, []

    async def complete(self, system: str, user: str, **_) -> str:
        self.told.append(user)
        if system == chooser.CHOOSE:
            return "sorry" if self.fail else json.dumps({"projects": self.picks})
        assert system == chooser.WRITE
        return json.dumps({"title": "能做到的事", "summary": "怎么做到的。", "useful": "空的" not in user}, ensure_ascii=False)


class Web:
    async def get(self, url, timeout):
        if "a/one" in url and url.endswith("README.md"):
            return SimpleNamespace(status_code=200, text="<p align='center'>[![badge](https://x/y.svg)](https://x)</p>\n# One\n\n<!-- hidden -->It  works.")
        return SimpleNamespace(status_code=404, text="")


def test_projects_are_chosen_and_described():
    found = [candidate("a/one", alike=40, by={"ann": "follow", "z": "author"}, author="friend"), candidate("b/two", about="空的"), candidate("c/three", threads=[{"title": "t", "url": "u"}]), candidate("d/four")]
    ai = ProjectAI([{"id": 4, "category": "fun"}, {"id": 1, "category": "reverse"}, {"id": 1, "category": "ai"}, {"id": 2, "category": "ai"}, {"id": 3, "category": "nonsense"}, {"id": 9, "category": "ai"}])
    done = asyncio.run(chooser.make(forum.Desk(ai), Web(), found, say=lambda _: None))
    assert [(one["name"], one["category"], one["title"], one["alike"]) for one in done] == [("a/one", "reverse", "能做到的事", 40), ("d/four", "fun", "能做到的事", 0)]  # in the order of the list
    assert "1. a/one [40 of a similar taste, 1 followed, 1 authors, by an author they know; 12345 stars; Rust; 2026-12-20] does it" in ai.told[0] and "3. c/three [Linux.do 1;" in ai.told[0]
    assert "# One\nIt works." in ai.told[1] and "badge" not in ai.told[1] and "hidden" not in ai.told[1]


def test_without_a_choice_there_is_no_project_page(monkeypatch):
    async def no_wait(_):
        return None
    monkeypatch.setattr(forum.asyncio, "sleep", no_wait)
    with pytest.raises(SystemExit, match="nothing was chosen"):
        asyncio.run(chooser.make(forum.Desk(ProjectAI([], fail=True)), Web(), [candidate("a/one")]))


def test_page_says_how_each_project_was_found(monkeypatch, forum_site):
    Path("data/projects").mkdir()
    more = {"category": "reverse", "title": "<b>标题</b>", "summary": "说明 <script>"}
    projects = [candidate("a/one", **more, by={"w": "author", "x": "friend", "y": "follow", "z": "author"}), candidate("b/two", **more, stars=20000, language=None, alike=48, by={"y": "follow"}, threads=[{"title": "t", "url": 'https://linux.do/t/1"x'}]),
                {key: value for key, value in candidate("c/three", **more | {"category": "fun"}, author="author").items() if key != "alike"} | {"trending": "2026"}]  # as saved in 2026
    Path("data/projects/2026-12-29.json").write_text(json.dumps({"made": "2026-12-29T07:05:00+08:00", "seen": 90, "projects": projects}), encoding="utf-8")
    assert board.main() == 0
    page = BeautifulSoup((forum_site / "index.html").read_text(encoding="utf-8"), "html.parser")
    part = page.select_one("#projects")
    assert not part.find("script") and part.h4.a["href"] == "https://github.com/a/one"
    assert types_of(page, "projects") == [["逆向与安全", "one：<b>标题</b>", "two：<b>标题</b>"], ["硬件与新奇玩法", "three：<b>标题</b>"]]
    facts = [[fact.get_text() for fact in line.select("span")] for line in part.select(".facts")]
    assert facts[0] == ["y、x、w 等 4 人收藏", "★ 1.2 万", "Rust", "创建于 2026-12-20"] and [line[0] for line in facts[1:]] == ["48 个口味相近的人本周收藏，Linux.do 讨论", "GitHub 热榜"]
    assert "90 个项目" in page.footer.get_text()


# --- WeChat accounts -----------------------------------------------------------------------------

def article(title: str, hours: float = 5, text: str = "", intro: str = "", account: str = "看雪学院") -> dict:
    return {"account": account, "title": title, "link": f"https://mp.weixin.qq.com/s/{account}-{title}", "date": NOW - timedelta(hours=hours), "intro": intro, "text": text}


def test_the_account_list_can_be_read():
    listed = wechat_feeds.accounts((SITE / "wechat.txt").read_text(encoding="utf-8"))
    assert len(listed) == len({url for _, url in listed}) == len({name for name, _ in listed}) > 150 and all(name and url.startswith("https://") for name, url in listed)
    assert wechat_feeds.accounts("# x\n\nAndroid 开发者 https://a/b.xml\n") == [("Android 开发者", "https://a/b.xml")]


def wechat_feed(title: str, date: str, description: str, more: str = "") -> bytes:
    return f"<rss><channel><item><title>{title}</title><link>l</link><pubDate>{date}</pubDate><description>{html_escape(description)}</description>{more}</item></channel></rss>".encode()


def test_article_text_without_markup():
    page = wechat_feed("t", "Tue, 29 Dec 2026 17:59:00 +0800", "<style>p{}</style><p>第一&amp;段</p><p><img src='x'>第二<br>行</p>")
    name, (one,) = wechat_feeds.read(("看雪学院", "u"), get=lambda _: page)
    assert one["text"] == "第一&段\n第二\n行" and one["intro"] == "" and one["date"] == datetime(2026, 12, 29, 9, 59, tzinfo=timezone.utc) and one["account"] == "看雪学院"
    assert wechat_feeds.read(("x", "u"), get=lambda _: b"<rss>") == ("x", None)


def test_doonsec_gives_an_intro_and_shanghai_time():
    page = wechat_feed("125 条\\\\x26quot;长相\\\\x26quot;&amp;amp;\u200c规则", "2026-12-29T17:59:00", "拆开  \\\\x26amp;nbsp;AirTag", "<author>黑卷</author>")
    _, (one,) = wechat_feeds.read(("Doonsec", "u"), get=lambda _: page)
    assert (one["account"], one["title"], one["intro"], one["text"]) == ("黑卷", '125 条"长相"&规则', "拆开 AirTag", "")
    same = ("2026-12-29T17:59:00", "2026-12-29T09:59:00+00:00", "Tue, 29 Dec 2026 17:59:00 +0800", "29 Dec 2026 17:59:00 +0800", "Tue, 29 Dec 2026 09:59:00 -0000")
    assert {one["date"], *map(wechat_feeds.when, same)} == {datetime(2026, 12, 29, 9, 59, tzinfo=timezone.utc)}


def test_spaces_that_lost_their_backslash_are_removed():
    assert wechat_feeds.words("还敲xa0rebootxa0毫无作用，QEMU 的xa0CVE-2026-137688xa0漏洞") == "还敲 reboot 毫无作用，QEMU 的 CVE-2026-137688 漏洞"
    assert wechat_feeds.words("地址 0xa0 和 0xa0ff，xa0b1 不动") == "地址 0xa0 和 0xa0ff，xa0b1 不动"


def test_an_account_appears_under_its_present_name():
    page = wechat_feed("t", "Tue, 29 Dec 2026 17:59:00 +0800", "正文").replace(b"<channel>", "<channel><title>看雪学苑</title>".encode())
    assert [one["account"] for one in wechat_feeds.read(("看雪学院", "u"), get=lambda _: page)[1]] == ["看雪学苑"]


def test_slow_feeds_do_not_hold_up_the_issue(tmp_path, monkeypatch, capsys):
    for name, file in {"ACCOUNTS": "wechat.txt", "STATE": "state.json", "OUT": "list.json"}.items():
        monkeypatch.setattr(wechat_feeds, name, tmp_path / file)
    (tmp_path / "wechat.txt").write_text("甲 https://a/1\n乙 https://a/2\n", encoding="utf-8")
    asked = []
    one = article("一篇文章的标题", text="正文") | {"date": datetime.now(timezone.utc) - timedelta(hours=5)}
    monkeypatch.setattr(wechat_feeds, "read", lambda feed: asked.append(feed[0]) or (feed[0], [one]))
    assert wechat_feeds.main() == 0 and set(asked) == {"Doonsec", "Doonsec 精选", "甲", "乙"}
    assert [one["title"] for one in json.loads((tmp_path / "list.json").read_text(encoding="utf-8"))["articles"]] == ["一篇文章的标题"]
    monkeypatch.setattr(wechat_feeds, "GIVE_UP", 0)
    assert wechat_feeds.main() == 0 and len(asked) == 4 and "4 of 4 feeds could not be read" in capsys.readouterr().out


def test_an_intro_that_says_nothing_is_left_out():
    assert [wechat_feeds.intro(text, "【安全圈】华硕驱动提权：官方拒修") for text in ("免责声明《x》内容仅用于学习", "声明：仅供研究", "华硕驱动提权，官方拒修", "", None)] == [""] * 5
    assert wechat_feeds.intro("239 款笔记本受影响。", "华硕驱动提权") == "239 款笔记本受影响。"


def test_an_article_from_several_feeds_is_listed_once():
    found = {"看雪学院": [article("拆开 AirTag：环形 PCB", 5, text="正文")], "Doonsec 精选": [article("拆开AirTag: 环形PCB", 6, intro="简介", account="看雪学苑"), article("周报", 3, account="甲")],
             "Doonsec": [article("拆开AirTag: 环形PCB", 6, account="看雪学苑"), article("周报", 3, account="乙")]}
    first, *others = wechat_feeds.together(found).values()
    assert (first["account"], first["text"], first["intro"], first["date"]) == ("看雪学院", "正文", "简介", NOW - timedelta(hours=6))
    assert [one["account"] for one in others] == ["甲", "乙"]  # a short title may belong to two articles


def test_articles_that_appear_late_are_handed_on_once():
    seen = {}
    names = lambda *found, at=0: [one["title"] for one in wechat_feeds.fresh({"看雪学院": list(found)}, seen, NOW + timedelta(hours=at))]
    first, before = article("第一篇文章的标题", 5), article("第零篇文章的标题", 40)
    assert names(first, before) == [first["title"]]  # the first time only the last day
    late, ancient = article("第二篇文章的标题", 10), article("第三篇文章的标题", 300)
    assert names(first, before, late, ancient, at=24) == [late["title"]]  # published 34 hours ago, found now
    assert names(first, before, late, ancient, at=30) == [late["title"]]  # the page can be made again
    assert names(first, before, late, ancient, article("第三篇文章的标题", -40), at=48) == []  # an old one published again
    assert wechat_feeds.fresh({"看雪学院": None}, seen, NOW + timedelta(hours=49)) == [] and len(seen) == 4  # a broken feed forgets nothing
    names(first, at=50)
    assert len(seen) == 1


class WeChatAI:
    config = AIConfig(provider="openai", model="m", api_key_env="K")

    def __init__(self, picks, write=lambda user: {"title": "拆开看到什么", "summary": "里面有什么。", "useful": "软文" not in user}):
        self.picks, self.write, self.told = picks, write, []

    async def complete(self, system: str, user: str, **_) -> str:
        self.told.append(user)
        return json.dumps({"articles": self.picks} if system == reader.CHOOSE else self.write(user), ensure_ascii=False)


LONG = "正文" * 200


def test_articles_are_chosen_and_described_from_their_text():
    found = [article("拆开 AirTag", text=LONG, intro="一句简介"), article("只有标题和简介", intro="作者写的简介"), article("只有口号", intro="关注我们"), article("推广", text="软文" + LONG), article("没选中的")]
    ai = WeChatAI([{"id": 2, "intro": True}, {"id": 1}, {"id": 1}, {"id": 3, "intro": False}, {"id": 4}, {"id": 77}])
    done = asyncio.run(reader.make(forum.Desk(ai), found, ["glibc 提权漏洞"], say=lambda _: None))
    assert [(one["title"], one["original"], one["summary"], one["intro"]) for one in done] == [
        ("只有标题和简介", "只有标题和简介", "", "作者写的简介"), ("拆开看到什么", "拆开 AirTag", "里面有什么。", ""), ("只有口号", "只有口号", "", "")]
    assert "- glibc 提权漏洞" in ai.told[0] and "2. [看雪学院] 只有标题和简介 — 作者写的简介\n" in ai.told[0] and "5. [看雪学院] 没选中的" in ai.told[0]
    assert len(ai.told) == 3 and all("text" not in one for one in done)  # what has no text is not sent to be read


def test_few_articles_have_nothing_but_a_title():
    found = [article(f"标题 {n}", intro="简介" if n % 2 else "") for n in range(40)]
    ai = WeChatAI([{"id": n, "intro": True} for n in range(1, 19)])
    chosen = asyncio.run(reader.choose(forum.Desk(ai), found, []))
    assert [one["title"] for one in chosen] == [f"标题 {n}" for n in (0, 1, 2, 3, 5, 7, 9, 11, 13, 15, 17)]
    ai = WeChatAI([{"id": n * 2, "intro": True} for n in range(1, 19)])
    assert len(asyncio.run(reader.choose(forum.Desk(ai), found, []))) == reader.MOST


def test_the_editor_sees_how_a_text_begins():
    text = "原创 黑鸟 2026-12-30 23:36 广东\n把扩散模型编译进字体\n网页的输入框里写着一句话。" + LONG
    assert reader.line(3, article("字体作画", text=text)).startswith("3. [看雪学院] 字体作画 — 把扩散模型编译进字体 网页的输入框里写着一句话。正文")
    assert reader.line(4, article("一张图", text="跳转微信打开", intro="简介")) == "4. [看雪学院] 一张图 — 简介" and reader.line(5, article("一张图")) == "5. [看雪学院] 一张图"


def test_an_article_that_could_not_be_described_keeps_its_title(monkeypatch):
    async def no_wait(_):
        return None
    monkeypatch.setattr(forum.asyncio, "sleep", no_wait)
    ai = WeChatAI([{"id": 1, "intro": True}], write=lambda user: "sorry")
    done = asyncio.run(reader.make(forum.Desk(ai), [article("拆开 AirTag", text=LONG, intro="一句简介")], [], say=lambda _: None))
    assert [(one["title"], one["summary"], one["intro"]) for one in done] == [("拆开 AirTag", "", "一句简介")]
    with pytest.raises(SystemExit, match="nothing was chosen"):
        asyncio.run(reader.make(forum.Desk(WeChatAI([])), [article("x")], [], say=lambda _: None))


@pytest.fixture
def wechat_site(forum_site):
    Path("data/wechat").mkdir()
    entry = lambda title, **more: {"account": "黑卷 <b>", "link": 'https://mp.weixin.qq.com/s/1"x', "date": "2026-12-28T17:05:00+00:00", "original": title, "title": title, "summary": "", "intro": ""} | more
    articles = [entry("拆开看到什么", original="拆开 AirTag", summary="里面有 <script>。", intro="不显示"), entry("写了一半", intro="概要是一个漏洞（CWE-416），"), entry("写完整了", intro="改固件后仍能启动。"), entry("只有标题")]
    Path("data/wechat/2026-12-29.json").write_text(json.dumps({"made": "2026-12-29T07:15:00+08:00", "seen": 275, "articles": articles}), encoding="utf-8")
    return forum_site


def test_page_shows_wechat_articles_with_a_summary_or_the_authors_words(wechat_site):
    assert board.main() == 0
    page = BeautifulSoup((wechat_site / "index.html").read_text(encoding="utf-8"), "html.parser")
    part = page.select_one("#wechat")
    assert part.h2.get_text() == "公众号" and not part.find("script") and part.h4.a["href"] == 'https://mp.weixin.qq.com/s/1"x'
    assert [one.select_one(".lead").get_text() if one.select_one(".lead") else "" for one in part.select("article")] == [
        "里面有 <script>。", "原文简介：概要是一个漏洞（CWE-416）……", "原文简介：改固件后仍能启动。", ""]
    assert [fact.get_text() for fact in part.select_one(".facts").select("span")] == ["黑卷 <b>", "12月29日 01:05"]
    assert "275 篇公众号文章" in page.footer.get_text() and [a["href"] for a in page.select(".jump a")][-1] == "#wechat"


def test_the_editor_knows_what_the_page_has(wechat_site, monkeypatch):
    said = reader.headlines("2026-12-29")
    assert "Codex 重置的消息" in said and len(said) == 5  # two stories and three entries from the forums
    monkeypatch.setattr(reader, "OUT", Path("data/wechat"))
    shown = reader.before("2026-12-30")
    assert reader.before("2026-12-29") == [] and [one["title"] for one in reader.unseen([article("拆开AirTag！"), article("写完整了"), article("新的")], shown)] == ["新的"]


def test_wechat_pages_are_not_opened_for_the_news():
    item = ContentItem(id="rss:a:1", source_type="rss", title="t", url="https://mp.weixin.qq.com/s?mid=1", content="转述", published_at=NOW)
    assert asyncio.run(fulltext.add_full_text([item])) == (0, 0) and item.metadata["teaser_only"]  # WeChat's robots.txt keeps programs out
    assert asyncio.run(fulltext.read_page("https://mp.weixin.qq.com/s/x", None)) is None


# --- types ---------------------------------------------------------------------------------------

import kinds as sorter  # noqa: E402


class TypeAI:
    config = AIConfig(provider="openai", model="m", api_key_env="K")

    def __init__(self, **answers):
        self.answers, self.told = answers, {}

    async def complete(self, system: str, user: str, **_) -> str:
        section = "wechat" if "`hole`" in system else "news"
        self.told[section] = user
        return json.dumps({"types": self.answers.get(section)})


def test_news_and_articles_are_sorted_in_the_order_of_the_page(wechat_site):
    path = next(Path("data/summaries").iterdir())
    briefing(path.parent, path.name, datetime(2026, 12, 28, 23, 10, tzinfo=timezone.utc), BRIEFING.replace("另一段摘要。", "**「使用方法」** 装上就能用。"))  # a story without a first paragraph
    some = sorter.entries(board.sources()["2026-12-29"])
    ai = TypeAI(news={"1": "deal", "2": "ai"}, wechat={"1": "tool", "2": "hole", "3": "nonsense", "9": "ai"})
    done = asyncio.run(sorter.make(forum.Desk(ai), some))
    assert [*done["news"].items()] == [("第二条", "AI 动态"), ("第一条 <b>标题</b>", "羊毛")]
    assert [*done["wechat"].items()] == [("写了一半", "漏洞"), ("拆开看到什么", "工具与工程"), ("写完整了", "其他"), ("只有标题", "其他")]
    assert "1. 第一条 <b>标题</b>: 摘要" in ai.told["news"] and ai.told["news"].endswith("\n2. 第二条: 装上就能用。") and ai.told["wechat"].endswith("\n3. 写完整了: 改固件后仍能启动。\n4. 只有标题: ")


def test_a_section_without_an_answer_is_left_as_it_was(wechat_site):
    some = sorter.entries(board.sources()["2026-12-29"])
    done = asyncio.run(sorter.make(forum.Desk(TypeAI(wechat={"1": "reverse", "2": "hole", "3": "reverse", "4": "ai"})), some))
    Path("data/kinds").mkdir()
    Path("data/kinds/2026-12-29.json").write_text(json.dumps(done), encoding="utf-8")
    assert board.main() == 0
    page = BeautifulSoup((wechat_site / "index.html").read_text(encoding="utf-8"), "html.parser")
    assert types_of(page, "news") == [["科技新闻", "第一条 标题"], ["论坛精选", "第二条"]]
    assert types_of(page, "wechat") == [["漏洞", "写了一半"], ["逆向与硬件", "拆开看到什么", "写完整了"], ["AI", "只有标题"]]

    Path("data/kinds/2026-12-29.json").unlink()
    assert board.main() == 0
    page = BeautifulSoup((wechat_site / "index.html").read_text(encoding="utf-8"), "html.parser")
    assert types_of(page, "wechat") == [["", "拆开看到什么", "写了一半", "写完整了", "只有标题"]]


def test_type_names_are_not_used_twice_in_a_section():
    for names in ([name for name, _ in sorter.KINDS["news"].values()], [name for name, _ in sorter.KINDS["wechat"].values()], [name for name, *_ in forum.CATEGORIES.values()], [name for name, *_ in chooser.CATEGORIES.values()]):
        assert len(names) == len(set(names)) and sorter.OTHER not in names
