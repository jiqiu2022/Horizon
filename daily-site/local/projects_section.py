"""The open-source projects on the page, from data/projects/YYYY-MM-DD.json (written by projects.py), see board.py."""
import html
from datetime import datetime

from parts import article, link  # next to this file, like the others
from projects import CATEGORIES

NAMES = 3  # people named per project


def number(stars: int) -> str:
    return f"{stars / 10000:.1f} 万".replace(".0 ", " ") if stars >= 10000 else str(stars)


def found(project: dict) -> str:
    """How the project was found. Until the end of 2026 only by people of the circle and by GitHub's list of the day."""
    order = ("follow", "friend", "author", "project")  # the nearest first
    people = sorted(project["by"], key=lambda name: order.index(project["by"][name]))
    said = []
    if alike := project.get("alike"):
        said.append(f"{alike} 个口味相近的人本周收藏")
    elif people:
        names = "、".join(link(f"https://github.com/{name}", name) for name in people[:NAMES])
        said.append(f"{names} 等 {len(people)} 人收藏" if len(people) > NAMES else f"{names} 收藏")
    if project["threads"]:
        said.append(link(project["threads"][0]["url"], "Linux.do 讨论"))
    if project.get("trending"):
        said.append("GitHub 热榜")
    return "，".join(said) or "圈内作者的新项目"


def project_html(project: dict) -> str:
    name = project["name"].split("/")[1]
    facts = [CATEGORIES[project["category"]][0], found(project), f"★ {number(project['stars'])}", html.escape(project["language"] or ""), f"创建于 {datetime.fromisoformat(project['created']):%Y-%m-%d}"]
    return article(link(f"https://github.com/{project['name']}", f"{name}：{project['title']}"), f'<div class="lead"><p>{html.escape(project["summary"])}</p></div>', facts)


def section(day: dict) -> dict:
    """By category, and in it as projects.py had them: what most people of a similar taste starred first."""
    order = list(CATEGORIES)
    projects = sorted(day["projects"], key=lambda project: order.index(project["category"]))
    return {"id": "projects", "name": "开源项目", "articles": [project_html(project) for project in projects]}
