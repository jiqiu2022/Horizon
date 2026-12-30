"""Turn data/forum/YYYY-MM-DD.json (written by forum.py) into the forum page of the website.

Usage: forum_page.py [day.json] [output folder]   (default: newest file, data/html)
Without arguments it also updates forum.html, the newest one. Run it before make_html.py, which links to the page
of the same day. The style is the same as that of the daily page.
"""
import html
import json
import sys
from datetime import datetime
from pathlib import Path

from forum import CATEGORIES  # next to this file, like make_html.py
from make_html import NO_EMAIL, REPO, SHANGHAI, head, long_date, write

SHOWN = 10  # posts listed per entry; the rest say the same

CSS = """
article{display:block}
article+article{margin-top:2rem}
article>p{margin:.5rem 0 0}
article .from{margin-top:.35rem;color:var(--soft);font-size:.9rem}
.posts{list-style:none;margin:0;padding:0}
.posts li{padding:.35rem 0;line-height:1.5}
.posts small{color:var(--soft);font-size:.82rem;margin-left:.6rem;white-space:nowrap}
""".strip()


def source(post: dict) -> str:
    return post["site"] + (f" {post['replies']} 回复" if post["replies"] else "")


def link(post: dict, text: str) -> str:
    return f'<a href="{html.escape(post["url"])}" rel="noopener noreferrer">{html.escape(text)}</a>'


def entry_html(entry: dict, posts: list[dict], anchor: str) -> str:
    """The title links to the most useful post, which comes first."""
    main, others = posts[0], sorted(posts[1:], key=lambda post: -(post["replies"] or 0))
    more = ""
    if others:
        label = f"另外 {len(others)} 个相关帖子" + (f"，列出 {SHOWN} 个" if len(others) > SHOWN else "")
        listed = "".join(f"<li>{link(post, post['title'])}<small>{source(post)}</small></li>" for post in others[:SHOWN])
        more = f'<details><summary>{label}</summary><ol class="posts">{listed}</ol></details>'
    summary = f"<p>{html.escape(entry['summary'])}</p>" if entry["summary"] else ""
    return f'<article id="{anchor}" class="s6"><h3>{link(main, entry["title"])}</h3>{summary}<p class="from">{source(main)}</p>{more}</article>'


def build(day: dict, daily: str | None = None) -> str:
    made = datetime.fromisoformat(day["made"])
    posts = {post["id"]: post for post in day["posts"]}
    entries = [entry | {"anchor": f"t{number}"} for number, entry in enumerate(day["topics"], start=1)]
    nav, body = [], []
    for key, (name, _) in CATEGORIES.items():
        mine = [entry for entry in entries if entry["category"] == key]
        if not mine:
            continue
        titles = "".join(f'<li><a href="#{entry["anchor"]}">{html.escape(entry["title"])}</a></li>' for entry in mine)
        nav.append(f'<a href="#{key}">{name}</a><ol>{titles}</ol>')
        stories = "".join(entry_html(entry, [posts[i] for i in entry["posts"]], entry["anchor"]) for entry in mine)
        body.append(f'<section><h2 id="{key}">{name}</h2>{stories}</section>')
    links = (f'<a href="{daily}">当天日报</a>' if daily else "") + '<a href="archive.html">往期</a>'
    page = head(f"论坛汇总 {made:%Y-%m-%d}", "zh").replace("</style>", f"\n{CSS}</style>")
    return f"""{page}
<body>
<div class="page">
<header><div><h1>论坛汇总</h1><p>{long_date(made, "zh")}，从过去 24 小时的 {len(posts)} 个帖子里选出 {len(entries)} 条。</p></div><div class="actions">{links}</div></header>
<nav aria-label="分类">{"".join(nav)}</nav>
<main>{NO_EMAIL[0]}{"".join(body)}{NO_EMAIL[1]}</main>
<footer><p>生成于上海时间 {made:%H:%M}。帖子来自 Linux.do 和 NodeSeek（不含交易和拼车版块）。挑选、合并和说明由 AI 完成，内容多是网友自述，没有核实，以原帖为准。</p><p><a href="{REPO}">源码与反馈</a>。如果你是作者，希望去掉某个帖子，请到源码页提 issue。</p></footer>
</div>
</body>
</html>
"""


def issue(day: str, out: Path) -> str | None:
    """The page of the daily issue of that day, which may be about to be made: briefings are named by UTC date."""
    made = {path.name for path in out.glob(f"horizon-{day}-*.html")}
    for path in Path("data/summaries").glob("horizon-*-*.md"):
        if f"{datetime.fromtimestamp(path.stat().st_mtime, SHANGHAI):%Y-%m-%d}" == day:
            made.add(f"horizon-{day}-{path.stem.rsplit('-', 1)[1]}.html")
    return max(made, default=None)  # Chinese (zh) before English (en)


def main() -> None:
    args = sys.argv[1:]
    out = Path(args[1]) if len(args) > 1 else Path("data/html")
    source = Path(args[0]) if args else max(Path("data/forum").glob("????-??-??.json"))
    out.mkdir(parents=True, exist_ok=True)
    page = build(json.loads(source.read_text(encoding="utf-8")), issue(source.stem, out))
    names = [f"forum-{source.stem}.html"] + ([] if args else ["forum.html"])
    for name in names:
        write(out / name, page)
        print(f"{source} -> {out / name} ({len(page) // 1024} KB)")


if __name__ == "__main__":
    main()
