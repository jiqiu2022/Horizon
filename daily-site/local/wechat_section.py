"""The WeChat articles on the page, from data/wechat/YYYY-MM-DD.json (written by wechat.py), see board.py."""
import html
from datetime import datetime

from parts import SHANGHAI, article, by_type, link, sort_by  # next to this file


def article_html(one: dict) -> str:
    """With our summary, or else with what the author says about it, marked as such."""
    text = html.escape(one["summary"])
    if not text and one["intro"]:
        cut = "" if one["intro"][-1] in "。！？!?…”」）)" else "……"
        text = f"原文简介：{html.escape(one['intro'].rstrip('，,、；;：:'))}{cut}"
    at = datetime.fromisoformat(one["date"]).astimezone(SHANGHAI)
    return article(link(one["link"], one["title"]), f'<div class="lead"><p>{text}</p></div>' if text else "",
                   [html.escape(one["account"]), f"<time>{at.month}月{at.day}日 {at:%H:%M}</time>"])


def section(day: dict, kinds: dict[str, str]) -> dict:
    some = sort_by(kinds, day["articles"]) if kinds else [("", one) for one in day["articles"]]
    return by_type("wechat", "公众号", [(kind, article_html(one)) for kind, one in some])
