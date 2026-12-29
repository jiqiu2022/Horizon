"""Tests for the scripts in daily-site/, which are run as files and are not part of the package."""

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup

from src.ai import client as ai_client
from src.models import AIConfig, Config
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
