"""Put everything of a day on one page to scroll through: the news, both forums, open-source projects, and WeChat articles.

Each section has its articles by type: the name of the type at the side, and beside it a grid of articles that fills the
width of the screen. A new type begins in a new row.

Usage: board.py                make the page of the newest day, which is also index.html
       board.py 2026-12-29     make the page of that day again
       board.py all            make all pages again, after a change to the design
Runs inside the Horizon container after horizon_go.py, forum.py, projects.py, wechat.py, and kinds.py, and uses what they
saved: a section whose data is missing says so. The style is in board.css, which becomes part of the page. The page needs
no script.
"""
import base64
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import forum_section  # next to this file, like the others
import machines_section
import news_section
import projects_section
import wechat_section
from parts import WEEKDAYS

REPO = "https://github.com/jiqiu2022/Horizon"  # change this in your own copy
UPSTREAM = "https://github.com/Thysrael/Horizon"
HERE = Path(__file__).resolve().parent
OUT = Path("data/html")
DATE = "????-??-??"
# Cloudflare takes package versions such as three@0.162.0 for email addresses and hides them, unless told not to.
NO_EMAIL = ("<!--email_off-->", "<!--/email_off-->")
DAYS = re.compile(r"<!--days-->.*?<!--/days-->", re.S)
MISSING = {"news": ("新闻", "这一天的日报没有生成。"), "linuxdo": ("Linux.do", "这一天没有论坛汇总。"), "nodeseek": ("NodeSeek", "这一天没有论坛汇总。"),
           "projects": ("开源项目", "这一天没有挑选项目。"), "wechat": ("公众号", "这一天没有挑选公众号文章。")}
ABOUT = f"""<p>内容由 AI 挑选和撰写，引用前请先看原文。可信度标注说明消息是谁说的、有没有别处印证，不保证内容正确。</p>
<p>论坛内容多是网友自述，没有核实。开源项目没有试用过，也没有检查代码，运行前请自己判断是否安全。</p>
<p>公众号文章只在来源提供正文时才有摘要，其余只列标题和原文简介。</p>
<p>配图取自原文，权利归原作者。想撤下配图、帖子、项目或自己的名字，请到源码页提 issue。</p>
<p><a href="{REPO}">源码与反馈</a>，基于 <a href="{UPSTREAM}">Thysrael/Horizon</a>。</p>"""


def sources() -> dict[str, dict[str, Path]]:
    """What there is for each day. Of several briefings the Chinese one counts, and then the newest."""
    days: dict[str, dict[str, Path]] = {}
    for path in sorted(Path("data/summaries").glob("horizon-*.md"), key=lambda p: (news_section.language(p) == "zh", p.stat().st_mtime)):
        days.setdefault(f"{news_section.made_at(path):%Y-%m-%d}", {})["news"] = path
    for kind in ("forum", "machines", "projects", "wechat"):
        for path in Path("data", kind).glob(f"{DATE}.json"):
            days.setdefault(path.stem, {})[kind] = path
    return days


def kinds(day: str, section: str) -> dict[str, str]:
    """The type of each title in a section, or nothing when kinds.py has not sorted it."""
    path = Path("data/kinds") / f"{day}.json"
    return json.loads(path.read_text(encoding="utf-8")).get(section, {}) if path.is_file() else {}


def group_html(name: str, intro: str, articles: list[str]) -> str:
    heading = f"<h3>{name}</h3>" if name else ""
    return f'<div class="type"><div>{heading}{intro}</div><div>{"".join(articles)}</div></div>'


def section_html(section: dict) -> str:
    groups = "".join(group_html(*group) for group in section["groups"]) or f'<p>{section["empty"]}</p>'
    return f'<section id="{section["id"]}"><h2>{section["name"]}</h2>{groups}</section>'


def days_html(day: str, days: list[str]) -> str:
    """The way to other days: the one before, the one after, and a calendar."""
    at = days.index(day)
    near = lambda i, name, rel: f'<a href="{days[i]}.html" rel="{rel}">{name}</a>' if 0 <= i < len(days) else ""
    months: dict[str, str] = {}
    for one in reversed(days):
        year, month, date = one.split("-")
        current = ' aria-current="page"' if one == day else ""
        key = f"{year}年{int(month)}月"
        months[key] = f'<a href="{one}.html"{current}>{int(date)}</a>' + months.get(key, "")
    calendar = "".join(f"<h4>{month}</h4><p>{dates}</p>" for month, dates in months.items())
    return f'<!--days--><nav aria-label="日期">{near(at - 1, "前一天", "prev")}{near(at + 1, "后一天", "next")}<details><summary>往期</summary><div>{calendar}</div></details></nav><!--/days-->'


def total(parts: dict[str, int], chosen: int) -> str:
    read = [f"{n} {what}" for what, n in parts.items() if n]
    return f"这一天从 {'、'.join(read)}里选出 {chosen} 条。" if read else ""


def build(day: str, found: dict[str, Path], days: list[str], out: Path) -> tuple[str, list[str]]:
    """The page of a day, and what went wrong."""
    sections, seen, problems, watched = {}, {}, [], set()

    def add(kind, what, make):
        if kind not in found:
            return
        try:
            made, count = make(found[kind])
        except Exception as exc:  # one section must not take the others with it
            problems.append(f"{found[kind]}: {type(exc).__name__}: {exc}")
            return
        sections.update({section["id"]: section for section in made})
        seen[what] = seen.get(what, 0) + count

    def news(path):
        section, count = news_section.section(path, out, kinds(day, "news"))
        return [section], count

    def machines(path):
        data = json.loads(path.read_text(encoding="utf-8"))
        groups = machines_section.groups(data)
        watched.update(post["url"] for machine in data["machines"] for post in machine["posts"])
        return [{"id": "nodeseek", "name": "NodeSeek", "count": len(groups[0][2]), "groups": groups}], data["trades"]

    def forums(path):
        data = json.loads(path.read_text(encoding="utf-8"))
        made = forum_section.sections(data, watched)
        for section in made:
            if first := sections.get(section["id"]):  # NodeSeek begins with the machines
                section |= {"count": first["count"] + section["count"], "groups": first["groups"] + section["groups"]}
        return made, len(data["posts"])

    def projects(path):
        data = json.loads(path.read_text(encoding="utf-8"))
        return [projects_section.section(data)], data["seen"]

    def articles(path):
        data = json.loads(path.read_text(encoding="utf-8"))
        return [wechat_section.section(data, kinds(day, "wechat"))], data["seen"]

    add("news", "条新闻", news)
    add("machines", "个帖子", machines)
    add("forum", "个帖子", forums)
    add("projects", "个项目", projects)
    add("wechat", "篇公众号文章", articles)
    shown = [sections.get(key) or {"id": key, "name": name, "count": 0, "groups": [], "empty": why} for key, (name, why) in MISSING.items()]
    date = datetime.strptime(day, "%Y-%m-%d")
    font = base64.b64encode((HERE / "fonts/archivo.woff2").read_bytes()).decode()
    style = (HERE / "board.css").read_text(encoding="utf-8").strip().replace("FONT", f"data:font/woff2;base64,{font}")
    jump = "".join(f'<a href="#{one["id"]}">{one["name"]}<small>{one["count"] or ""}</small></a>' for one in shown)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';img-src 'self';font-src data:;style-src 'unsafe-inline'">
<meta name="referrer" content="no-referrer">
<meta name="robots" content="noindex">
<title>Horizon {day}</title>
<style>{style}</style>
</head>
<body>
<header><h1>{date.month}月{date.day}日<small>星期{WEEKDAYS[date.weekday()]}</small></h1>
<nav class="jump" aria-label="栏目">{jump}</nav>
{days_html(day, days)}</header>
<main>{NO_EMAIL[0]}{"".join(section_html(one) for one in shown)}{NO_EMAIL[1]}
<footer><p>{total(seen, sum(one["count"] for one in shown))}</p>{ABOUT}</footer></main>
</body>
</html>
""", problems


def write(path: Path, page: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(page, encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def main() -> int:
    found = sources()
    if not found:
        raise SystemExit("board.py: there is nothing to show yet")
    OUT.mkdir(parents=True, exist_ok=True)
    kept = {path.stem for path in OUT.glob(f"{DATE}.html")}  # a page may outlive its data
    days = sorted(kept | found.keys())
    wrong, asked = [], sys.argv[1:] or [max(found)]
    for day in sorted(found) if asked == ["all"] else asked:
        if day not in found:
            raise SystemExit(f"board.py: there is nothing saved for {day}")
        page, problems = build(day, found[day], days, OUT)
        wrong += problems
        write(OUT / f"{day}.html", page)
        print(f"{day}: {', '.join(sorted(found[day]))} -> {OUT / day}.html ({len(page) // 1024} KB)")
        if day == days[-1]:
            write(OUT / "index.html", page)
    for day in days:  # the other pages learn about the new day
        path = OUT / f"{day}.html"
        if path.exists() and (new := DAYS.sub(lambda _: days_html(day, days), old := path.read_text(encoding="utf-8"))) != old:
            write(path, new)
    for problem in wrong:
        print(f"WARNING: {problem}", file=sys.stderr)
    return bool(wrong)


if __name__ == "__main__":
    sys.exit(main())
