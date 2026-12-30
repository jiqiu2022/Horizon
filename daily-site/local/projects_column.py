"""The column of open-source projects, from data/projects/YYYY-MM-DD.json (written by projects.py), see board.py."""
import html
import math
from datetime import datetime

from parts import item, link  # next to this file, like the others
from projects import CATEGORIES

NAMES = 3  # people named per project


def number(stars: int) -> str:
    return f"{stars / 10000:.1f}万".replace(".0", "") if stars >= 10000 else str(stars)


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


def project_item(project: dict, anchor: str) -> dict:
    url, name = f"https://github.com/{project['name']}", project["name"].split("/")[1]
    facts = [f"★ {number(project['stars'])}", html.escape(project["language"] or ""), f"创建于 {datetime.fromisoformat(project['created']):%Y-%m-%d}"]
    heading = f"{name} {project['title']}"
    body = (f'<h2>{link(url, heading)}</h2><p class="meta"><span>{html.escape(project["name"])}</span>{"".join(f"<span>{fact}</span>" for fact in facts if fact)}'
            f'{link(url, "打开 GitHub", "open")}</p><div class="lead"><p>{html.escape(project["summary"])}</p></div><p class="found">{found(project)}</p>')
    return item(anchor, number(project["stars"]), math.log10(project["stars"] + 1) / 5, f"<strong>{html.escape(name)}</strong> {html.escape(project['title'])}", body)


def column(day: dict) -> dict:
    projects = [project | {"anchor": f"p{n}"} for n, project in enumerate(day["projects"], start=1)]
    groups = [(name, [project_item(one, one["anchor"]) for one in projects if one["category"] == key]) for key, (name, _) in CATEGORIES.items()]
    return {"id": "projects", "name": "开源项目", "note": f"{len(projects)} 个，数字是星标", "groups": [group for group in groups if group[1]]}
