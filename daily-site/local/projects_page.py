"""Turn data/projects/YYYY-MM-DD.json (written by projects.py) into the page of open-source projects.

Usage: projects_page.py [day.json] [output folder]   (default: newest file, data/html)
Without arguments it also updates projects.html, the newest one. Run it before make_html.py, like forum_page.py.
"""
import html
import json
import sys
from datetime import datetime
from pathlib import Path

from forum_page import issue  # next to this file, like the others
from make_html import NO_EMAIL, REPO, head, long_date, write
from projects import CATEGORIES

NAMES = 3  # people named per project

CSS = """
article{display:block}
h3{font-size:1.28rem;line-height:1.25}
h3 a:hover{text-decoration-thickness:2px}
article .repo{margin:0 0 .2rem;font-size:.95rem;color:var(--soft)}
article .repo a{color:var(--soft)}
article>p{margin:.5rem 0 0}
article .from{margin-top:.35rem;color:var(--soft);font-size:.9rem}
""".strip()


def link(url: str, text: str) -> str:
    return f'<a href="{html.escape(url)}" rel="noopener noreferrer">{html.escape(text)}</a>'


def number(stars: int) -> str:
    return f"{stars / 10000:.1f} 万".replace(".0 ", " ") if stars >= 10000 else str(stars)


def found(project: dict) -> str:
    """How the project was found: the nearest people first."""
    order = ("follow", "friend", "author", "project")
    people = sorted(project["by"], key=lambda name: order.index(project["by"][name]))
    said = []
    if people:
        names = "、".join(link(f"https://github.com/{name}", name) for name in people[:NAMES])
        said.append(f"{names} 等 {len(people)} 人收藏" if len(people) > NAMES else f"{names} 收藏")
    if project["threads"]:
        said.append(link(project["threads"][0]["url"], "Linux.do 讨论"))
    if project["trending"]:
        said.append("GitHub 热榜")
    return "，".join(said) or "圈内作者的新项目"


def entry_html(project: dict, anchor: str) -> str:
    url = f"https://github.com/{project['name']}"
    facts = " · ".join(filter(None, [f"★ {number(project['stars'])}", project["language"] and html.escape(project["language"]),
                                     f"创建于 {datetime.fromisoformat(project['created']):%Y-%m-%d}"]))
    return (f'<article id="{anchor}"><p class="repo">{link(url, project["name"])}</p><h3>{link(url, project["title"])}</h3>'
            f'<p>{html.escape(project["summary"])}</p><p class="from">{facts}<br>{found(project)}</p></article>')


def build(day: dict, daily: str | None = None) -> str:
    made, nav, body = datetime.fromisoformat(day["made"]), [], []
    projects = [project | {"anchor": f"p{n}"} for n, project in enumerate(day["projects"], start=1)]
    for key, (name, _) in CATEGORIES.items():
        mine = [project for project in projects if project["category"] == key]
        if mine:
            titles = "".join(f'<li><a href="#{one["anchor"]}">{html.escape(one["name"].split("/")[1])}</a></li>' for one in mine)
            nav.append(f'<a href="#{key}">{name}</a><ol>{titles}</ol>')
            body.append(f'<section><h2 id="{key}">{name}</h2>{"".join(entry_html(one, one["anchor"]) for one in mine)}</section>')
    links = (f'<a href="{daily}">当天日报</a>' if daily else "") + '<a href="archive.html">往期</a>'
    page = head(f"开源发现 {made:%Y-%m-%d}", "zh").replace("</style>", f"\n{CSS}</style>")
    return f"""{page}
<body>
<div class="page">
<header><div><h1>开源发现</h1><p>{long_date(made, "zh")}，从 {day["seen"]} 个候选项目里选出 {len(projects)} 个。</p></div><div class="actions">{links}</div></header>
<nav aria-label="分类">{"".join(nav)}</nav>
<main>{NO_EMAIL[0]}{"".join(body)}{NO_EMAIL[1]}</main>
<footer><p>生成于上海时间 {made:%H:%M}。候选来自一批开发者近几天公开收藏和发布的项目、Linux.do 的帖子和 GitHub 热榜。挑选和介绍由 AI 根据项目说明完成，没有试用过，也没有检查代码，运行前请自己判断是否安全。</p><p><a href="{REPO}">源码与反馈</a>。如果你不希望自己的名字或项目出现在这里，请到源码页提 issue。</p></footer>
</div>
</body>
</html>
"""


def main() -> None:
    args = sys.argv[1:]
    out = Path(args[1]) if len(args) > 1 else Path("data/html")
    source = Path(args[0]) if args else max(Path("data/projects").glob("????-??-??.json"))
    out.mkdir(parents=True, exist_ok=True)
    page = build(json.loads(source.read_text(encoding="utf-8")), issue(source.stem, out))
    for name in [f"projects-{source.stem}.html"] + ([] if args else ["projects.html"]):
        write(out / name, page)
        print(f"{source} -> {out / name} ({len(page) // 1024} KB)")


if __name__ == "__main__":
    main()
