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

from forum import CATEGORIES, FORUMS  # next to this file, like make_html.py
from make_html import NO_EMAIL, REPO, SHANGHAI, head, long_date, write

SHOWN = 10  # posts listed per entry; the rest say the same

CSS = """
.forum+.forum{margin-top:4rem}
.forum>h2{font-size:1.9rem;margin:0 0 1.6rem;padding:0;border:0}
.forum>h2 small{display:block;margin-top:.3rem;font:400 1rem/1.5 system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;color:var(--soft)}
.forum section+section{margin-top:2.6rem}
h3{font-size:1.12rem;margin:0 0 1.2rem;padding-bottom:.45rem;border-bottom:1px solid var(--line);scroll-margin-top:1rem}
h4{font-size:1.28rem;line-height:1.2;margin:0}
h4 a{color:inherit;text-decoration:none}
h4 a:hover{text-decoration:underline;text-decoration-thickness:2px}
nav p{margin:0 0 .6rem;font-size:1.15rem;font-weight:700}
nav ol+p{margin-top:2rem}
article{display:block}
article+article{margin-top:2rem}
article>p{margin:.5rem 0 0}
article .from{margin-top:.35rem;color:var(--soft);font-size:.9rem}
.posts{list-style:none;margin:0;padding:0}
.posts li{padding:.35rem 0;line-height:1.5}
.posts small{color:var(--soft);font-size:.82rem;margin-left:.6rem;white-space:nowrap}
@media(max-width:60rem){nav p{flex-basis:100%;margin:.4rem 0 0}nav ol+p{margin-top:.4rem}}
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
    return f'<article id="{anchor}"><h4>{link(main, entry["title"])}</h4>{summary}<p class="from">{source(main)}</p>{more}</article>'


def build(day: dict, daily: str | None = None) -> str:
    made = datetime.fromisoformat(day["made"])
    posts = {post["id"]: post for post in day["posts"]}
    entries = [entry | {"anchor": f"t{number}"} for number, entry in enumerate(day["topics"], start=1)]
    nav, body = [], []
    for part, (forum, (focus, _, first, _)) in enumerate(FORUMS.items(), start=1):
        sections = []
        for key in dict.fromkeys((*first, *CATEGORIES)):
            mine = [entry for entry in entries if (entry["forum"], entry["category"]) == (forum, key)]
            if not mine:
                continue
            name, anchor = CATEGORIES[key][0], f"f{part}-{key}"
            titles = "".join(f'<li><a href="#{entry["anchor"]}">{html.escape(entry["title"])}</a></li>' for entry in mine)
            sections.append((f'<a href="#{anchor}">{name}</a><ol>{titles}</ol>',
                             f'<section><h3 id="{anchor}">{name}</h3>{"".join(entry_html(entry, [posts[i] for i in entry["posts"]], entry["anchor"]) for entry in mine)}</section>'))
        if sections:
            nav.append(f"<p>{forum}</p>" + "".join(links for links, _ in sections))
            body.append(f'<section class="forum"><h2>{forum}<small>{focus}</small></h2>{"".join(section for _, section in sections)}</section>')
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
