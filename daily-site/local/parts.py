"""What the columns of the page have in common, see board.py.

A column is {"id", "name", "note", "groups"}: groups are (name, items), and an item is what item() returns.
"""
import html
from datetime import timedelta, timezone

SHANGHAI = timezone(timedelta(hours=8))
WEEKDAYS = "一二三四五六日"


def link(url: str, text: str, kind: str = "") -> str:
    kind = f' class="{kind}"' if kind else ""
    return f'<a{kind} href="{html.escape(url)}" rel="noopener noreferrer">{html.escape(text)}</a>'


def item(anchor: str, number: str, height: float, title: str, body: str, level: int = 0) -> dict:
    """`number` stands before the title, `height` (0 to 1) is how high the item rises above the horizon.
    `title` and `body` are HTML. The higher the level, the larger the title."""
    return {"id": anchor, "number": number, "height": min(1, max(.06, height)), "title": title, "body": body, "level": level}
