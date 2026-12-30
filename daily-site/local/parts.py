"""What the sections of the page have in common, see board.py.

A section is {"id", "name", "count", "groups"}, and a group is (name, HTML of its articles).
"""
import html
from datetime import timedelta, timezone

SHANGHAI = timezone(timedelta(hours=8))
WEEKDAYS = "一二三四五六日"


def link(url: str, text: str) -> str:
    return f'<a href="{html.escape(url)}" rel="noopener noreferrer">{html.escape(text)}</a>'


def article(title: str, lead: str, facts: list[str], more: str = "", unfold: str = "", level: int = 0) -> str:
    """Title, text, and a line of facts; `more` opens with that line, which then ends in `unfold`. All of it is HTML.
    The higher the level, the larger the title."""
    line = "".join(f"<span>{fact}</span>" for fact in facts if fact)
    end = f'<p class="facts">{line}</p>' if line else ""
    if more:
        end = f'<details><summary>{line}<b>{unfold}</b></summary><div class="more">{more}</div></details>'
    return f'<article class="l{level}"><h4>{title}</h4>{lead}{end}</article>'
