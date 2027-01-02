"""What the sections of the page have in common, see board.py.

A section is {"id", "name", "count", "groups"}. The groups keep what is of one type apart from the rest: each is
(heading, introduction, articles), all of it HTML, and the first two may be empty.
"""
import html
from datetime import timedelta, timezone
from itertools import groupby

SHANGHAI = timezone(timedelta(hours=8))
WEEKDAYS = "一二三四五六日"
OTHER = "其他"


def link(url: str, text: str) -> str:
    return f'<a href="{html.escape(url)}" rel="noopener noreferrer">{html.escape(text)}</a>'


def article(title: str, lead: str, facts: list[str], more: str = "", unfold: str = "") -> str:
    """Title, text, and a line of facts; `more` opens with that line, which then ends in `unfold`. All of it is HTML."""
    line = "".join(f"<span>{fact}</span>" for fact in facts if fact)
    end = f'<p class="facts">{line}</p>' if line else ""
    if more:
        end = f'<details><summary>{line}<b>{unfold}</b></summary><div class="more">{more}</div></details>'
    return f"<article><h4>{title}</h4>{lead}{end}</article>"


def sort_by(kinds: dict[str, str], entries: list[dict]) -> list[tuple[str, dict]]:
    """(type, entry) in the order of the types. `kinds` has the type of each title, see kinds.py."""
    order = [*dict.fromkeys(kinds.values()), OTHER]
    return sorted(((kinds.get(entry["title"], OTHER), entry) for entry in entries), key=lambda pair: order.index(pair[0]))


def by_type(key: str, name: str, articles: list[tuple[str, str]]) -> dict:
    """A section from (type, article) pairs in the order of the page."""
    groups = [(heading, "", [one for _, one in some]) for heading, some in groupby(articles, key=lambda pair: pair[0])]
    return {"id": key, "name": name, "count": len(articles), "groups": groups}
