"""Tests for the scripts in daily-site/, which are run as files and are not part of the package."""

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup

from src.ai import client as ai_client
from src.models import AIConfig, Config, ContentItem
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


make_html = load("local/make_html.py")
horizon_go = load("local/horizon_go.py")
collector = load("collect_nodeseek.py")
fulltext = load("local/fulltext.py")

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


def test_page_keeps_stories_and_drops_unsafe_markup(tmp_path):
    source = briefing(tmp_path, "horizon-2026-12-28-zh.md", datetime(2026, 12, 28, 23, 5, tzinfo=timezone.utc))
    page, made, lang = make_html.build(source)
    soup = BeautifulSoup(page, "html.parser")

    assert lang == "zh" and f"{made:%Y-%m-%d}" == "2026-12-29"  # the reader's date, not UTC
    assert soup.h1.get_text() == "2026年12月29日 星期二"
    assert [a.h3.get_text() for a in soup.find_all("article")] == ["第一条 标题", "第二条"]
    assert soup.article.h3.a["href"] == "https://example.com/a?x=1&y=2"
    assert "12月29日 07:30" in soup.article.time.get_text()
    assert len(soup.find_all("script")) == 1 and "alert(1)" not in page.split("<script>")[1]
    assert "javascript:" not in page and "https://example.com/ok" in page
    assert make_html.REPO in soup.footer.a["href"]


def test_page_fails_loudly_when_the_briefing_format_changes(tmp_path):
    when = datetime(2026, 12, 28, tzinfo=timezone.utc)
    source = briefing(tmp_path, "horizon-2026-12-28-zh.md", when, BRIEFING.replace("⭐️", "*"))
    with pytest.raises(SystemExit, match="expected 2"):
        make_html.build(source)


def test_site_has_newest_issue_and_archive(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["make_html.py"])
    summaries = tmp_path / "data/summaries"
    briefing(summaries, "horizon-2026-11-29-zh.md", datetime(2026, 11, 29, 23, tzinfo=timezone.utc))
    make_html.main()
    briefing(summaries, "horizon-2026-12-28-zh.md", datetime(2026, 12, 28, 23, tzinfo=timezone.utc))
    make_html.main()

    out = tmp_path / "data/html"
    assert "2026年12月29日" in (out / "index.html").read_text(encoding="utf-8")
    archive = BeautifulSoup((out / "archive.html").read_text(encoding="utf-8"), "html.parser")
    assert [a["href"] for a in archive.select(".issues li > a")] == [
        "horizon-2026-12-29-zh.html",
        "horizon-2026-11-30-zh.html",
    ]
    assert not list(out.glob("*.tmp"))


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
    assert make_html.inline(text) == "PHP 会执行 <code>user_admin.php</code>，<code>get_page()</code> 返回 <code>&lt;b&gt;</code>"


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


def test_feed_pages_are_merged_and_repeats_dropped(tmp_path):
    first = feed(tmp_path / "news.xml", "a", "b")
    second = feed(tmp_path / "news-2.xml", "b", "c")
    top = feed(tmp_path / "top.xml", "c", "d")
    missing = tmp_path / "news-3.xml"  # a failed download
    subprocess.run([sys.executable, SITE / "local/merge_feeds.py", first, second, missing], check=True)
    assert links(first) == ["a", "b", "c"] and not second.exists()
    subprocess.run([sys.executable, SITE / "local/drop_repeats.py", top, first], check=True)
    assert links(top) == ["d"]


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
    assert "cn-forum" in {source.profile for source in config.sources.rss}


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
    assert asyncio.run(fulltext.add_full_text(list(items.values()))) == (2, 4)
    assert items["headline"].content == article
    assert items["teaser"].content.startswith("一句话\n\n[Full text") and article in items["teaser"].content
    assert items["broken"].content == items["notice"].content == "原来的内容"
    assert sorted(pages.asked) == [f"https://a.example.com/{n}" for n in (1, 2, 5, 6)]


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
