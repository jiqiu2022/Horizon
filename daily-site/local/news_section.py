"""The news on the page, from a Horizon briefing (Markdown), see board.py.

Runs inside the Horizon container, which has the markdown and beautifulsoup4 packages.
The pictures are files that pictures.py put in images/ next to the page. To take one down, delete its file and make
the page of that day again.
"""
import html
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import markdown
from bs4 import BeautifulSoup

from parts import SHANGHAI, article, by_type, sort_by  # next to this file

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
SOURCES = {"hackernews": "Hacker News", "telegram": "Telegram", "github": "GitHub", "reddit": "Reddit",
           "twitter": "X", "bluesky": "Bluesky", "mastodon": "Mastodon", "gdelt": "GDELT", "google_news": "Google News"}
TEXT = {
    "en": {"name": "News", "refs": "References", "talk": "Read the discussion", "score": "Score {}", "unfold": "Read on", "credit": "Picture: "},
    "zh": {"name": "新闻", "refs": "参考链接", "talk": "看讨论", "score": "评分 {}", "unfold": "展开全文", "credit": "图片来源："},
}
HEADING = re.compile(r"^#{2,3} (?:\[((?:\\.|[^\\\]])+)\]\((https?://\S+)\)|(.+?)) \u2b50\ufe0f? ([\d.]+|\?)/10\s*$")
GROUP = re.compile(r"^## (?!\[)(.+?)\s*$")
META = re.compile(r"^(\S+) · (.*?) ?·? ?((?:[A-Z][a-z]{2} \d+, |\d+月\d+日 )\d\d:\d\d)(?: · \[[^\]]+\]\((https?://\S+)\))?\s*$")
BLOCK = re.compile(r"^\*\*「(.+?)」\*\*\s*(.*)$")
TAGS = re.compile(r"^\*\*[^*「]+\*\*[:：] *(?=.*`#)(.*)$")
# Labels written by trust.py. Two kinds stand out: backed up by others, and doubtful.
TRUST_BLOCK = {"可信度", "Credibility"}
TRUST = {"多方印证": "backed", "Confirmed by several": "backed",
         "尚未证实": "doubt", "Unconfirmed": "doubt", "说法有争议": "doubt", "Disputed": "doubt",
         "当事方发布": "", "First-hand": "", "第三方披露": "", "Outside finding": "",
         "媒体报道": "", "Press report": "", "网友自述": "", "Forum post": ""}
# Written by pictures.py: the file name, which contains the size, and a caption.
PICTURE_BLOCK = {"配图", "Picture"}
PICTURE = re.compile(r"images/(\d{4}-\d\d-\d\d-[0-9a-f]{12}-(\d+)x(\d+)\.webp) (.+)", re.S)
TALLEST = 20  # rem, once the story is open
ESCAPED_CODE = re.compile(r"\\`([^`]+?)\\`")
ALLOWED = {"p", "a", "code", "em", "strong", "ul", "ol", "li", "br", "blockquote", "pre"}


def plain_code(match: re.Match) -> str:
    """Horizon escapes the backticks around code, which would show them on the page."""
    code = html.unescape(re.sub(r"\\([^\w\s]|_)", r"\1", match[1]))
    return f"`{code}`"


def render(text: str) -> str:
    """Markdown to HTML, keeping only plain text formatting: posts come from strangers."""
    text = ESCAPED_CODE.sub(plain_code, text)
    soup = BeautifulSoup(markdown.markdown(text), "html.parser")
    for tag in soup.find_all(["script", "style", "iframe", "object", "svg"]):
        tag.decompose()
    for tag in soup.find_all(True):
        if tag.name not in ALLOWED:
            tag.unwrap()
            continue
        href = tag.get("href", "")
        tag.attrs = {"href": href, "rel": "noopener noreferrer"} if tag.name == "a" and re.match(r"https?://", href) else {}
    return str(soup)


def inline(text: str) -> str:
    return re.sub(r"^<p>(.*)</p>$", r"\1", render(text), flags=re.S)


def shanghai_time(text: str, made: datetime, lang: str) -> str:
    """Item times are UTC and have no year."""
    m = re.match(r"([A-Z][a-z]{2}) (\d+), (\d\d):(\d\d)|(\d+)月(\d+)日 (\d\d):(\d\d)", text)
    month = MONTHS.index(m[1]) + 1 if m[1] else int(m[5])
    day, hour, minute = (int(x) for x in ((m[2], m[3], m[4]) if m[1] else (m[6], m[7], m[8])))
    year = made.year - 1 if month > made.month else made.year
    t = datetime(year, month, day, hour, minute, tzinfo=timezone.utc).astimezone(SHANGHAI)
    return f"{t.month}月{t.day}日 {t:%H:%M}" if lang == "zh" else f"{MONTHS[t.month - 1]} {t.day}, {t:%H:%M}"


def parse(text: str) -> list[dict]:
    groups: list[dict] = []
    story, in_refs = None, False
    for line in text.split("\n"):
        if m := HEADING.match(line):
            if not groups:
                groups.append({"name": "", "stories": []})
            story = {"title": m[1] or m[3], "url": m[2], "score": m[4], "lead": [], "blocks": [], "refs": "", "tags": [], "meta": None}
            groups[-1]["stories"].append(story)
        elif m := GROUP.match(line):
            groups.append({"name": m[1], "stories": []})
            story = None
        elif story is None or line.strip() == "---" or line.startswith('<a id="'):
            continue
        elif line.startswith("<details>"):
            in_refs = True
        elif in_refs:
            in_refs = not line.startswith("</details>")
            story["refs"] += line if in_refs else ""
        elif story["meta"] is None and (m := META.match(line)):
            story["meta"] = {"source": m[1].replace("\\", ""), "author": m[2], "time": m[3], "talk": m[4]}
        elif m := TAGS.match(line):
            story["tags"] = re.findall(r"`#([^`]+)`", m[1])
        elif m := BLOCK.match(line):
            story["blocks"].append([m[1], [m[2]]])
        else:
            (story["blocks"][-1][1] if story["blocks"] else story["lead"]).append(line)
    return [g for g in groups if g["stories"]]


def picture_html(story: dict, out: Path, lang: str) -> str:
    """The picture of a story with a link to where it comes from, if it has one and the file is still there."""
    body = next(("\n".join(body) for name, body in story["blocks"] if name in PICTURE_BLOCK), "")
    m = PICTURE.fullmatch(BeautifulSoup(render(body), "html.parser").get_text().strip())
    if not m or not (out / "images" / m[1]).is_file():
        return ""
    width, height, caption = int(m[2]), int(m[3]), html.escape(m[4].strip().rstrip("。."))
    url = html.unescape(story["url"] or "")
    site = (urlsplit(url).hostname or "").removeprefix("www.")
    if site == "github.com":  # name the owner
        site = "/".join([site, *urlsplit(url).path.split("/")[1:3]])
    credit = f'<a href="{html.escape(url)}" rel="noopener noreferrer">{html.escape(site)}</a>'
    return (f'<figure><a href="images/{m[1]}"><img src="images/{m[1]}" alt="{caption}" width="{width}" height="{height}" loading="lazy" '
            f'decoding="async" style="--full:min(100%,{width}px,{TALLEST * width / height:.1f}rem)"></a>'
            f'<figcaption><b>{caption}</b><span>{TEXT[lang]["credit"]}{credit}</span></figcaption></figure>')


def story_html(story: dict, made: datetime, lang: str, out: Path) -> str:
    t = TEXT[lang]
    title = re.sub(r"</?a[^>]*>", "", inline(story["title"]))
    if story["url"]:
        title = f'<a href="{html.escape(html.unescape(story["url"]))}" rel="noopener noreferrer">{title}</a>'
    trust = next((block for block in story["blocks"] if block[0] in TRUST_BLOCK), None)
    blocks = [(inline(name), render("\n".join(body).strip())) for name, body in story["blocks"]
              if name not in TRUST_BLOCK | PICTURE_BLOCK]
    lead = render("\n".join(story["lead"]).strip())
    if not lead and blocks:  # engineering posts have no lead paragraph
        lead = blocks.pop(0)[1]
    facts, talk = [], ""
    if trust:
        why = "\n".join(trust[1]).strip()
        name = re.split(r"[。.]", why, maxsplit=1)[0]
        if name in TRUST:
            facts.append(f'<i class="{TRUST[name]}">{html.escape(name)}</i>' if TRUST[name] else html.escape(name))
            why = why[len(name) + 1:].strip()
        blocks.append((inline(trust[0]), render(why)))
    if story["meta"]:
        m = story["meta"]
        author = inline(m["author"])
        name = author if m["source"] == "rss" else SOURCES.get(m["source"], html.escape(m["source"]))
        if m["source"] == "telegram" and author:
            name += f" @{author}"
        facts += [name, f'<time>{shanghai_time(m["time"], made, lang)}</time>']
        if m["talk"]:
            talk = f'<p><a href="{html.escape(html.unescape(m["talk"]))}" rel="noopener noreferrer">{t["talk"]}</a></p>'
    facts.append(t["score"].format(story["score"].removesuffix(".0")))
    more = "".join(f"<h5>{name}</h5>{body}" for name, body in blocks) + talk
    refs = []
    for li in BeautifulSoup(story["refs"], "html.parser").find_all("li"):
        a = li.find("a", href=re.compile(r"^https?://"))
        label = html.escape(li.get_text())
        refs.append(f'<li><a href="{html.escape(a["href"])}" rel="noopener noreferrer">{label}</a></li>' if a else f"<li>{label}</li>")
    if refs:
        more += f'<h5>{t["refs"]}</h5><ul>{"".join(refs)}</ul>'
    return article(title, picture_html(story, out, lang) + f'<div class="lead">{lead}</div>', facts, more, t["unfold"])


def language(source: Path) -> str:
    return "zh" if re.search(r"-zh\b", source.stem) else "en"


def made_at(source: Path) -> datetime:
    """Briefings are named by UTC date; the reader's date is that of the file in Shanghai."""
    return datetime.fromtimestamp(source.stat().st_mtime, SHANGHAI)


def section(source: Path, out: Path, kinds: dict[str, str]) -> tuple[dict, int]:
    """The section, and how many items the stories were chosen from. In each type the highest score comes first."""
    text, lang, made = source.read_text(encoding="utf-8"), language(source), made_at(source)
    groups = parse(text)
    count = sum(len(g["stories"]) for g in groups)
    expected = len(re.findall(r"^#{2,3} .*/10\s*$", text, re.M))
    if count != expected:
        raise ValueError(f"{source}: found {count} stories, expected {expected}; the briefing format may have changed")
    numbers = [int(n) for n in re.findall(r"\d+", next((x for x in text.split("\n") if x.startswith("> ")), ""))]
    stories = sorted((story for g in groups for story in g["stories"]), key=lambda story: -float(story["score"].replace("?", "0")))
    kinds = kinds or {story["title"]: html.escape(group["name"]) for group in groups for story in group["stories"]}
    return by_type("news", TEXT[lang]["name"], [(kind, story_html(story, made, lang, out)) for kind, story in sort_by(kinds, stories)]), max(numbers, default=count)
