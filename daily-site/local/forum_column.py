"""The two forum columns of the page, from data/forum/YYYY-MM-DD.json (written by forum.py), see board.py."""
import html
import math

from forum import CATEGORIES, FORUMS  # next to this file, like the others
from parts import item, link

SHOWN = 10  # posts listed per entry; the rest say the same


def source(post: dict) -> str:
    return post["site"] + (f" {post['replies']} 回复" if post["replies"] else "")


def entry_item(entry: dict, posts: list[dict], anchor: str) -> dict:
    """The title links to the most useful post, which comes first."""
    main, others = posts[0], sorted(posts[1:], key=lambda post: -(post["replies"] or 0))
    body = (f'<h2>{link(main["url"], entry["title"])}</h2><p class="meta"><span>{CATEGORIES[entry["category"]][0]}</span><span>{source(main)}</span>'
            f'{link(main["url"], "看原帖", "open")}</p>')
    if entry["summary"]:
        body += f'<div class="lead"><p>{html.escape(entry["summary"])}</p></div>'
    if others:
        label = f"另外 {len(others)} 个相关帖子" + (f"，列出 {SHOWN} 个" if len(others) > SHOWN else "")
        listed = "".join(f"<li>{link(post['url'], post['title'])}<small>{source(post)}</small></li>" for post in others[:SHOWN])
        body += f'<h3>{label}</h3><ol class="posts">{listed}</ol>'
    return item(anchor, str(len(posts)), math.log10(len(posts) + 1) / 2, html.escape(entry["title"]), body)


def columns(day: dict) -> list[dict]:
    """One column per forum that has something today."""
    posts, found = {post["id"]: post for post in day["posts"]}, []
    for part, (forum, (_, _, first, _)) in enumerate(FORUMS.items(), start=1):
        entries = [entry | {"anchor": f"f{part}-{n}"} for n, entry in enumerate((e for e in day["topics"] if e["forum"] == forum), start=1)]
        groups = []
        for key in dict.fromkeys((*first, *CATEGORIES)):
            if mine := [entry_item(entry, [posts[i] for i in entry["posts"]], entry["anchor"]) for entry in entries if entry["category"] == key]:
                groups.append((CATEGORIES[key][0], mine))
        if groups:
            found.append({"id": forum.lower().replace(".", ""), "name": forum, "note": f"{len(entries)} 条，数字是帖数", "groups": groups})
    return found
