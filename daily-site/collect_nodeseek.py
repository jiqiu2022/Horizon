#!/usr/bin/env python3
"""Keep a rolling day of NodeSeek posts, because its RSS feed only holds the newest 20.

Run every few minutes from cron. Writes three feeds, which run.sh hands on:
  feeds/nodeseek.xml       for Horizon, without chat, private trading and plain questions
  feeds/nodeseek-all.xml   for the forum overview (local/forum.py), only without private trading
  feeds/nodeseek-trade.xml sales between members, to see which servers they want (local/machines.py)
"""
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STORE, FEED = ROOT / "state/nodeseek.json", ROOT / "feeds/nodeseek.xml"
ALL, SALES = ROOT / "feeds/nodeseek-all.xml", ROOT / "feeds/nodeseek-trade.xml"
URL = "https://rss.nodeseek.com/"
USER_AGENT = "Horizon/2.1.0 (+https://github.com/Thysrael/Horizon)"
KEEP_HOURS = 26
MAX_POSTS = 300  # upper limit on posts handed to Horizon per run
SECTIONS = {"tech": "技术", "info": "情报", "review": "测评", "promotion": "推广", "dev": "开发", "expose": "曝光"}
PRIVATE = {"trade", "carpool"}  # single sales between members
QUESTION = re.compile(r"[?？吗呢么]\s*$|求推荐|求助|求教|求问|求购|请教|请问|问一下|问下|有没有|有人|有无|谁有|咨询")
DUMP = re.compile(r"^\W*(基本信息|硬件质量|网络质量|IP质量)")  # pasted benchmark output with no commentary
FIRST = re.compile(r"漏洞|被黑|入侵|后门|跑路|泄露|倒闭|宕机|涨价|停售|开源|教程|脚本|项目|实测|对比|攻略")
TRADE = re.compile(r"^\W*(收|出|求|售|换|租)(?![a-z])")


def write(path: Path, text: str) -> None:
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def wanted(post: dict) -> bool:
    if DUMP.search(post["text"]):
        return False
    return post["section"] in SECTIONS and not QUESTION.search(post["title"]) and not TRADE.search(post["title"])


def save(path: Path, posts: dict[str, dict]) -> None:
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    for tag, text in (("title", "NodeSeek"), ("link", "https://www.nodeseek.com"), ("description", "NodeSeek, last day")):
        ET.SubElement(channel, tag).text = text
    for guid, p in sorted(posts.items(), key=lambda kp: parsedate_to_datetime(kp[1]["date"]), reverse=True):
        item = ET.SubElement(channel, "item")
        section = SECTIONS.get(p["section"], p["section"])
        for tag, text in (("title", p["title"]), ("link", p["link"]), ("author", p["author"]), ("category", p["section"]),
                          ("pubDate", p["date"]), ("description", f"[NodeSeek 版块: {section}] {p['text']}")):
            ET.SubElement(item, tag).text = text
        ET.SubElement(item, "guid", isPermaLink="false").text = guid
    write(path, '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss, encoding="unicode"))


def main() -> int:
    now = datetime.now(timezone.utc)
    posts = json.loads(STORE.read_text(encoding="utf-8")) if STORE.exists() else {}
    error = None
    try:
        body = subprocess.run(["curl", "-fsS", "-m", "30", "--retry", "2", "-A", USER_AGENT, URL],
                              capture_output=True, check=True).stdout
        items = ET.fromstring(body).findall("channel/item")
        if not items:
            raise ValueError("feed has no posts")
        fresh = {}
        for item in items:
            get = lambda tag: (item.findtext(tag) or "").strip()
            fresh[get("guid")] = {
                "title": get("title"), "link": get("link"), "text": get("description"), "section": get("category"),
                "author": (item.findtext("{http://purl.org/dc/elements/1.1/}creator") or "").strip(),
                "date": get("pubDate"),
            }
        if posts and not fresh.keys() & posts.keys():
            print(f"{now:%F %T} GAP: no overlap with the last check, some posts were missed")
        posts.update(fresh)
    except subprocess.CalledProcessError as exc:
        error = exc.stderr.decode(errors="replace").strip()
    except (ET.ParseError, ValueError) as exc:
        error = str(exc)
    if error:
        print(f"{now:%F %T} ERROR: {error}")

    limit = now - timedelta(hours=KEEP_HOURS)
    posts = {k: p for k, p in posts.items() if parsedate_to_datetime(p["date"]) > limit}
    write(STORE, json.dumps(posts, ensure_ascii=False))

    chosen = [(k, p) for k, p in posts.items() if wanted(p)]
    if len(chosen) > MAX_POSTS:  # likely useful titles first, then an even spread over the day
        first = [kp for kp in chosen if FIRST.search(kp[1]["title"])][-MAX_POSTS:]
        rest = [kp for kp in chosen if not FIRST.search(kp[1]["title"])]
        room = MAX_POSTS - len(first)
        chosen = first + [rest[i * len(rest) // room] for i in range(min(room, len(rest)))]
    save(FEED, dict(chosen))
    save(ALL, {k: p for k, p in posts.items() if p["section"] not in PRIVATE})
    save(SALES, {k: p for k, p in posts.items() if p["section"] == "trade"})
    if "-v" in sys.argv:
        print(f"{len(posts)} posts kept, {len(chosen)} passed to Horizon")
        for _, p in sorted(posts.items(), reverse=True):
            print("  KEEP" if wanted(p) else "  drop", p["section"], "|", p["title"][:70], "|", p["text"][:60].replace("\n", " "))
    return 1 if error else 0


if __name__ == "__main__":
    sys.exit(main())
