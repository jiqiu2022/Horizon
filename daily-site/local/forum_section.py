"""The two forums on the page, from data/forum/YYYY-MM-DD.json (written by forum.py), see board.py."""
import html

from forum import CATEGORIES, FORUMS  # next to this file, like the others
from parts import article, link

SHOWN = 10  # posts listed per entry; the rest say the same


def replies(post: dict) -> str:
    return f"{post['replies']} 回复" if post["replies"] else ""


def entry_html(entry: dict, posts: list[dict]) -> str:
    """The title links to the most useful post, which comes first."""
    main, others = posts[0], sorted(posts[1:], key=lambda post: -(post["replies"] or 0))
    listed = "".join(f"<li>{link(post['url'], post['title'])} <small>{replies(post)}</small></li>" for post in others[:SHOWN])
    if len(others) > SHOWN:
        listed += f"<li>还有 {len(others) - SHOWN} 个说的是同一件事</li>"
    return article(link(main["url"], entry["title"]), f'<div class="lead"><p>{html.escape(entry["summary"])}</p></div>' if entry["summary"] else "",
                   [CATEGORIES[entry["category"]][0], replies(main)], f"<ul>{listed}</ul>" if others else "", f"另外 {len(others)} 个相关帖子")


def sections(day: dict, shown: set[str] = frozenset()) -> list[dict]:
    """One per forum that has something today, without the server plans of which most posts are `shown` on the page already."""
    posts, found = {post["id"]: post for post in day["posts"]}, []
    repeated = lambda entry: entry["category"] == "vps" and 2 * sum(posts[i]["url"] in shown for i in entry["posts"]) >= len(entry["posts"])
    for forum, (_, first, _) in FORUMS.items():
        entries = [entry for entry in day["topics"] if entry["forum"] == forum and not repeated(entry)]
        order = list(dict.fromkeys((*first, *CATEGORIES)))
        entries.sort(key=lambda entry: order.index(entry["category"]))
        if entries:
            articles = [entry_html(entry, [posts[i] for i in entry["posts"]]) for entry in entries]
            found.append({"id": forum.lower().replace(".", ""), "name": forum, "articles": articles})
    return found
