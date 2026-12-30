"""Put everything of a day on one page: the news, both forums, and the open-source projects.

Usage: board.py                make the page of the newest day, which is also index.html
       board.py 2026-12-29     make the page of that day again
       board.py all            make all pages again, after a change to the design
Runs inside the Horizon container after horizon_go.py, forum.py, and projects.py, and uses what they saved: a column
whose data is missing says so. Style and behaviour are in board.css and board.js, which become part of the page.

All titles are on the page at once, a column per source. The text of an item is inside its <details>; on a wide screen
board.js shows it in the reader in the middle, on a phone it opens in place.
"""
import base64
import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import forum_column  # next to this file, like the others
import news_column
import projects_column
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
           "projects": ("开源项目", "这一天没有挑选项目。")}
ABOUT = f"""<p>内容由 AI 挑选和撰写，引用前请先看原文。可信度标注说明消息是谁说的、有没有别处印证，不保证内容正确。</p>
<p>论坛内容多是网友自述，没有核实。开源项目没有试用过，也没有检查代码，运行前请自己判断是否安全。</p>
<p>配图取自原文，权利归原作者。想撤下配图、帖子、项目或自己的名字，请到源码页提 issue。</p>
<p><a href="{REPO}">源码与反馈</a>，基于 <a href="{UPSTREAM}">Thysrael/Horizon</a>。</p>"""


def sources() -> dict[str, dict[str, Path]]:
    """What there is for each day. Of several briefings the Chinese one counts, and then the newest."""
    days: dict[str, dict[str, Path]] = {}
    for path in sorted(Path("data/summaries").glob("horizon-*.md"), key=lambda p: (news_column.language(p) == "zh", p.stat().st_mtime)):
        days.setdefault(f"{news_column.made_at(path):%Y-%m-%d}", {})["news"] = path
    for kind in ("forum", "projects"):
        for path in Path("data", kind).glob(f"{DATE}.json"):
            days.setdefault(path.stem, {})[kind] = path
    return days


def column_html(column: dict) -> str:
    """The skyline of a column, its name, and its items under their categories."""
    bars, rows = [], []
    for name, items in column["groups"]:
        bars.append("".join(f'<a href="#{one["id"]}" tabindex="-1" style="height:{one["height"]:.0%}"></a>' for one in items))
        rows.append(f"<h3>{name}</h3>" + "".join(
            f'<details id="{one["id"]}" class="l{one["level"]}"><summary><b>{one["number"]}</b><span>{one["title"]}</span></summary>'
            f'<div class="text">{one["body"]}</div></details>' for one in items))
    return (f'<section id="{column["id"]}"><div class="sky" aria-hidden="true">{"<i></i>".join(bars)}</div>'
            f'<h2>{column["name"]}<small>{column["note"]}</small></h2><div class="list">{"".join(rows) or "<p>" + column["empty"] + "</p>"}</div></section>')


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
    calendar = "".join(f"<h3>{month}</h3><p>{dates}</p>" for month, dates in months.items())
    return f'<!--days--><nav aria-label="日期">{near(at - 1, "前一天", "prev")}{near(at + 1, "后一天", "next")}<details class="pop"><summary>往期</summary><div>{calendar}</div></details></nav><!--/days-->'


def total(parts: dict[str, int], chosen: int) -> str:
    read = [f"{n} {what}" for what, n in parts.items() if n]
    return f"从 {'、'.join(read)}里选出 {chosen} 条" if read else ""


def build(day: str, found: dict[str, Path], days: list[str], out: Path) -> tuple[str, list[str]]:
    """The page of a day, and what went wrong."""
    columns, seen, problems = {}, {}, []

    def add(kind, what, make):
        if kind not in found:
            return
        try:
            made, count = make(found[kind])
        except Exception as exc:  # one column must not take the others with it
            problems.append(f"{found[kind]}: {type(exc).__name__}: {exc}")
            return
        columns.update({column["id"]: column for column in made})
        seen[what] = count

    def news(path):
        column, count = news_column.column(path, out)
        return [column], count

    def forums(path):
        data = json.loads(path.read_text(encoding="utf-8"))
        return forum_column.columns(data), len(data["posts"])

    def projects(path):
        data = json.loads(path.read_text(encoding="utf-8"))
        return [projects_column.column(data)], data["seen"]

    add("news", "条新闻", news)
    add("forum", "个帖子", forums)
    add("projects", "个项目", projects)
    chosen = sum(len(items) for column in columns.values() for _, items in column["groups"])
    shown = [columns.get(key) or {"id": key, "name": name, "note": "", "groups": [], "empty": why} for key, (name, why) in MISSING.items()]
    date, script = datetime.strptime(day, "%Y-%m-%d"), (HERE / "board.js").read_text(encoding="utf-8").strip()
    font = base64.b64encode((HERE / "fonts/archivo.woff2").read_bytes()).decode()
    style = (HERE / "board.css").read_text(encoding="utf-8").strip().replace("FONT", f"data:font/woff2;base64,{font}")
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    jump = "".join(f'<a href="#{column["id"]}">{column["name"]}</a>' for column in shown)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';img-src 'self';font-src data:;style-src 'unsafe-inline';script-src 'sha256-{digest}'">
<meta name="referrer" content="no-referrer">
<meta name="robots" content="noindex">
<title>Horizon {day}</title>
<style>{style}</style>
</head>
<body data-day="{day}">
<header class="sky"><h1>{date.month}月{date.day}日<small>星期{WEEKDAYS[date.weekday()]}</small></h1><div>{days_html(day, days)}<p>{total(seen, chosen)}</p></div></header>
<div class="jump">{jump}</div>
{NO_EMAIL[0]}
{"".join(column_html(column) for column in shown)}
<main><article tabindex="-1" aria-label="正文"><p>点标题看内容。</p></article><footer><button type="button" data-step="-1">上一条</button><button type="button" data-step="1">下一条</button><details class="pop"><summary>说明</summary><div>{ABOUT}</div></details></footer></main>
{NO_EMAIL[1]}
<script>{script}</script>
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
