"""Tests for the scripts in daily-site/, which are run as files and are not part of the package."""

import asyncio
import importlib.util
import inspect
import io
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


make_html = load("local/make_html.py")
horizon_go = load("local/horizon_go.py")
collector = load("collect_nodeseek.py")
sys.path.insert(0, str(SITE / "local"))  # trust.py imports the file next to it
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


def test_page_keeps_stories_and_drops_unsafe_markup(tmp_path):
    source = briefing(tmp_path, "horizon-2026-12-28-zh.md", datetime(2026, 12, 28, 23, 5, tzinfo=timezone.utc))
    page, made, lang = make_html.build(source, tmp_path)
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
        make_html.build(source, tmp_path)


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
    first, second = BeautifulSoup(make_html.build(source, tmp_path)[0], "html.parser").find_all("article")
    assert first.find(class_="meta").find(class_="trust").get_text() == "多方印证"
    assert first.find(class_="more").h4.get_text() == "可信度" and "各自给出了依据" in first.find(class_="more").get_text()
    assert "多方印证" not in first.find(class_="more").get_text()
    assert second.find(class_="trust") is None and "某个没见过的标签" in second.get_text()


def test_every_label_has_a_style():
    labels = {t[kind][0] for t in trust.TEXT.values() for kind in ("party", "confirmed", "outsider", "press", "forum", "unconfirmed", "disputed")}
    assert labels == set(make_html.TRUST)
    assert {t["title"] for t in trust.TEXT.values()} == make_html.TRUST_BLOCK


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
    page = make_html.build(source, tmp_path)[0]
    assert "<figure>" not in page and "配图」" not in page and name not in page  # the file is gone: taken down
    (tmp_path / "images").mkdir()
    (tmp_path / "images" / name).write_bytes(b"x")
    page = make_html.build(source, tmp_path)[0]
    assert "img-src 'self'" in page
    first, second = BeautifulSoup(page, "html.parser").find_all("article")
    image, credit = first.figure.img, first.figure.figcaption.a
    assert image["src"] == first.figure.a["href"] == f"images/{name}" and (image["width"], image["height"]) == ("1280", "640")
    assert image["alt"].startswith("速度_对比") and image["alt"].endswith('"图"')
    assert credit["href"] == "https://example.com/a?x=1&y=2" and credit.get_text() == "example.com"
    assert "配图" not in first.find(class_="more").get_text() and second.figure is None


@pytest.mark.parametrize("name", ["../../config.json", "x.webp", "2026-12-29-0123456789ab-1x1.webp/../../x.webp", "https://evil.example.com/a.webp"])
def test_only_our_own_pictures_are_shown(tmp_path, name):
    text = BRIEFING.replace("**标签**", f"**「配图」** images/{name} 说明\n\n**标签**")
    source = briefing(tmp_path, "horizon-2026-12-28-zh.md", datetime(2026, 12, 28, 23, 5, tzinfo=timezone.utc), text)
    assert "<img" not in make_html.build(source, tmp_path)[0]


def test_picture_titles_match_the_page():
    assert set(pictures.TITLE.values()) == make_html.PICTURE_BLOCK


def test_cloudflare_leaves_package_versions_alone(tmp_path):
    source = briefing(tmp_path, "horizon-2026-12-28-zh.md", datetime(2026, 12, 28, 23, 5, tzinfo=timezone.utc),
                      BRIEFING.replace("另一段摘要", "运行 npm install three@0.162.0"))
    before, _, after = make_html.build(source, tmp_path)[0].partition("three@0.162.0")
    assert before.rfind("<!--email_off-->") > before.rfind("<!--/email_off-->") and "<!--/email_off-->" in after
