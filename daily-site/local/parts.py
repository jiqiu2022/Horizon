"""What the sections of the page have in common, see board.py.

A section is {"id", "name", "articles"}, the last of which is a list of HTML.
"""
import html
from datetime import timedelta, timezone

SHANGHAI = timezone(timedelta(hours=8))
WEEKDAYS = "一二三四五六日"


def link(url: str, text: str) -> str:
    return f'<a href="{html.escape(url)}" rel="noopener noreferrer">{html.escape(text)}</a>'


def article(title: str, lead: str, facts: list[str], more: str = "", unfold: str = "") -> str:
    """Title, text, and a line of facts; `more` opens with that line, which then ends in `unfold`. All of it is HTML."""
    line = "".join(f"<span>{fact}</span>" for fact in facts if fact)
    end = f'<p class="facts">{line}</p>' if line else ""
    if more:
        end = f'<details><summary>{line}<b>{unfold}</b></summary><div class="more">{more}</div></details>'
    return f"<article><h3>{title}</h3>{lead}{end}</article>"
