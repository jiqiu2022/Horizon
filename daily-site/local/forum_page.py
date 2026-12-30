"""Turn data/forum/YYYY-MM-DD.json (written by forum.py) into the forum page of the website.

Usage: forum_page.py [day.json] [output folder]   (default: newest file, data/html)
Without arguments it also updates forum.html, the newest one. Run it before make_html.py, which links to the page
of the same day. The style is the same as that of the daily page.
"""
import html
import json
import sys
from statistics import median
from datetime import datetime
from pathlib import Path

from forum import APART, CATEGORIES  # next to this file, like make_html.py
from make_html import NO_EMAIL, REPO, SHANGHAI, head, long_date, write

OPEN = 6  # single posts shown per category before a click
HOTTEST = 8

CSS = """
.hot{margin:0 0 3rem;padding:0;list-style:none}
.hot li{display:grid;grid-template-columns:3rem minmax(0,1fr);align-items:baseline;padding:.3rem 0}
.count{color:var(--dawn);font-weight:700;font-family:"Avenir Next Condensed","Roboto Condensed","Arial Narrow","PingFang SC","Microsoft YaHei",sans-serif}
.hot .count{font-size:1.25rem}
.hot a{color:inherit;text-decoration:none;font-weight:600}
.hot a:hover{text-decoration:underline}
nav.plain a{display:flex;justify-content:space-between;gap:1rem;margin:0;padding:.3rem 0;font-weight:500}
nav.plain span{color:var(--soft);font-weight:400}
h2 span{font-weight:400;font-size:.95rem;color:var(--soft);margin-left:.6rem}
article .score small{display:block;font-size:.75rem;font-weight:400;color:var(--soft);line-height:1.3}
article+article{margin-top:1.9rem}
.posts{list-style:none;margin:0;padding:0}
.posts li{padding:.55rem 0;border-bottom:1px solid var(--line);line-height:1.5}
.posts li:last-child{border-bottom:0}
.posts a{text-decoration:none}
.posts a:hover{text-decoration:underline}
.posts a:visited{color:var(--soft)}
.posts p{margin:.1rem 0 0;font-size:.95rem}
.posts small{color:var(--soft);font-size:.82rem;margin-left:.6rem;white-space:nowrap}
.more .posts li{padding:.35rem 0;border:0}
article+.posts,article+details,.posts+details{margin-top:1.4rem}
@media(max-width:60rem){nav.plain{display:flex;gap:0 1.3rem}nav.plain a{gap:.35rem;padding:.5rem 0}}
@media(max-width:36rem){.hot li{grid-template-columns:2.4rem minmax(0,1fr)}}
""".strip()


def most_discussed(posts: list[dict]) -> list[dict]:
    """By replies. NodeSeek's feed does not tell them, so its posts take a place in the middle."""
    usual = median([post["replies"] for post in posts if post["replies"] is not None] or [0])
    return sorted(posts, key=lambda post: -(usual if post["replies"] is None else post["replies"]))


def post_html(post: dict, gist: bool = True) -> str:
    details = [post["site"]] + ([f"{post['replies']} 回复"] if post["replies"] else [])
    text = f"<p>{html.escape(post['gist'])}</p>" if gist and post["gist"] else ""
    return (f'<li><a href="{html.escape(post["url"])}" rel="noopener noreferrer">{html.escape(post["title"])}</a>'
            f'<small>{" ".join(details)}</small>{text}</li>')


def posts_html(posts: list[dict], gist: bool = True) -> str:
    return f'<ol class="posts">{"".join(post_html(post, gist) for post in posts)}</ol>'


def topic_html(topic: dict, posts: list[dict], anchor: str) -> str:
    level = 8 if len(posts) >= 15 else 7 if len(posts) >= 6 else 6
    summary = f"<p>{html.escape(topic['summary'])}</p>" if topic["summary"] else ""
    return (f'<article id="{anchor}" class="s{level}"><p class="score">{len(posts)}<small>帖</small></p><div><h3>{html.escape(topic["title"])}</h3>'
            f'{summary}<details><summary>看这 {len(posts)} 个帖子</summary><div class="more">{posts_html(posts, gist=False)}</div></details></div></article>')


def build(day: dict, daily: str | None = None) -> str:
    made = datetime.fromisoformat(day["made"])
    posts = {post["id"]: post for post in day["posts"]}
    topics = [topic | {"members": most_discussed([posts[i] for i in topic["posts"]])} for topic in day["topics"]]
    topics.sort(key=lambda topic: (-len(topic["members"]), -sum(post["replies"] or 0 for post in topic["members"])))
    for number, topic in enumerate(topics, start=1):
        topic["anchor"] = f"t{number}"
    grouped = {post["id"] for topic in topics for post in topic["members"]}
    nav, body = [], []
    for key, (name, _) in CATEGORIES.items():
        mine = [topic for topic in topics if topic["category"] == key]
        single = [post for post in posts.values() if post["category"] == key and post["id"] not in grouped]
        single = sorted(most_discussed(single), key=lambda post: post["question"])  # questions last
        total = len(single) + sum(len(topic["members"]) for topic in mine)
        if not total:
            continue
        shown = 0 if key in APART else OPEN if len(single) > OPEN + 2 else len(single)
        parts = [topic_html(topic, topic["members"], topic["anchor"]) for topic in mine]
        if shown:
            parts.append(posts_html(single[:shown]))
        if rest := single[shown:]:
            label = f"还有 {len(rest)} 帖" if parts else f"看这 {len(rest)} 帖"
            parts.append(f"<details><summary>{label}</summary>{posts_html(rest)}</details>")
        nav.append(f'<a href="#{key}">{name}<span>{total}</span></a>')
        body.append(f'<section><h2 id="{key}">{name}<span>{total} 帖</span></h2>{"".join(parts)}</section>')
    hot = "".join(f'<li><span class="count">{len(topic["members"])}</span><a href="#{topic["anchor"]}">{html.escape(topic["title"])}</a></li>'
                  for topic in topics[:HOTTEST])
    hot = f'<section><h2>聊得最多<span>数字是帖子数</span></h2><ol class="hot">{hot}</ol></section>' if hot else ""
    links = (f'<a href="{daily}">当天日报</a>' if daily else "") + '<a href="archive.html">往期</a>'
    page = head(f"论坛汇总 {made:%Y-%m-%d}", "zh").replace("</style>", f"\n{CSS}</style>")
    return f"""{page}
<body>
<div class="page">
<header><div><h1>论坛汇总</h1><p>{long_date(made, "zh")}，过去 24 小时的 {len(posts)} 个帖子。同一件事合成一条，共 {len(topics)} 件。</p></div><div class="actions">{links}</div></header>
<nav class="plain" aria-label="分类">{"".join(nav)}</nav>
<main>{NO_EMAIL[0]}{hot}{"".join(body)}{NO_EMAIL[1]}</main>
<footer><p>生成于上海时间 {made:%H:%M}。帖子来自 Linux.do 和 NodeSeek（不含交易和拼车版块）。分类、归并和说明由 AI 完成，可能有错，以原帖为准。</p><p><a href="{REPO}">源码与反馈</a>。如果你是作者，希望去掉某个帖子，请到源码页提 issue。</p></footer>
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
