"""Turn a Horizon briefing (Markdown) into an HTML page. Headline sizes follow the scores.

Usage: make_html.py [briefing.md] [output folder]   (default: newest briefing, data/html)
Runs inside the Horizon container, which has the markdown and beautifulsoup4 packages.
Everything is in the page itself except the pictures, which pictures.py put in images/ next to it.
To take a picture down, delete its file and make the page of that day again.
Without arguments it also updates the website: index.html (newest issue) and archive.html (all issues).
"""
import base64
import hashlib
import html
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import markdown
from bs4 import BeautifulSoup

REPO = "https://github.com/jiqiu2022/Horizon"  # change this in your own copy
UPSTREAM = "https://github.com/Thysrael/Horizon"
SHANGHAI = timezone(timedelta(hours=8))
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
SOURCES = {"hackernews": "Hacker News", "telegram": "Telegram", "github": "GitHub", "reddit": "Reddit",
           "twitter": "X", "bluesky": "Bluesky", "mastodon": "Mastodon", "gdelt": "GDELT", "google_news": "Google News"}
TEXT = {
    "en": {"count": "{n} stories picked from {total}. The bigger the headline, the higher it scored.",
           "expand": "Expand all", "collapse": "Collapse all", "refs": "References", "talk": "Discussion",
           "credit": "Picture: ", "score": "Score {s} out of 10", "sections": "Sections", "empty": "No stories today",
           "made": "Generated {t}, Shanghai time. Summaries are written by AI; open the source before relying on one. "
                   "Credibility labels say who is speaking and whether others back it up, not that a story is true. "
                   "Pictures come from the source and belong to their owners; to have one taken down, open an issue on the source code page.",
           "about": '<a href="{repo}">Source code and feedback</a>. Built on <a href="{upstream}">Thysrael/Horizon</a>.',
           "more": "More", "sep": ", ", "past": "Past issues", "latest": "Latest issue", "forum": "Forum posts", "projects": "Open source",
           "issues": "{n} issues, newest first. Each shows its three highest-scoring stories.", "stories": "{n} stories"},
    "zh": {"count": "从 {total} 条里选出 {n} 条。标题越大，评分越高。",
           "expand": "全部展开", "collapse": "全部收起", "refs": "参考链接", "talk": "讨论",
           "credit": "图片来源：", "score": "评分 {s}，满分 10", "sections": "栏目", "empty": "今天没有入选的内容",
           "made": "生成于上海时间 {t}。摘要由 AI 撰写，引用前请先看原文。可信度标注说明消息是谁说的、有没有别处印证，不保证内容正确。"
                   "配图取自原文，权利归原作者；需要撤下请到源码页提 issue。",
           "about": '<a href="{repo}">源码与反馈</a>，基于 <a href="{upstream}">Thysrael/Horizon</a>。',
           "more": "更多", "sep": "、", "past": "往期日报", "latest": "最新一期", "forum": "论坛汇总", "projects": "开源发现",
           "issues": "共 {n} 期，新的在前。每期列出评分最高的三条。", "stories": "{n} 条"},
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
TALLEST = 26  # rem
# Cloudflare takes package versions such as three@0.162.0 for email addresses and hides them, unless told not to.
NO_EMAIL = ("<!--email_off-->", "<!--/email_off-->")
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
            f'decoding="async" style="width:min(100%,{width}px,{TALLEST * width / height:.1f}rem)"></a>'
            f'<figcaption>{caption}<span>{TEXT[lang]["credit"]}{credit}</span></figcaption></figure>')


def story_html(story: dict, anchor: str, made: datetime, lang: str, out: Path) -> str:
    t = TEXT[lang]
    score = story["score"].removesuffix(".0")
    level = min(9, max(5, int(float(story["score"])))) if story["score"] != "?" else 5
    title = inline(story["title"])
    if story["url"]:
        title = f'<a href="{html.escape(html.unescape(story["url"]))}" rel="noopener noreferrer">{re.sub(r"</?a[^>]*>", "", title)}</a>'
    trust = next((block for block in story["blocks"] if block[0] in TRUST_BLOCK), None)
    blocks = [(inline(name), render("\n".join(body).strip())) for name, body in story["blocks"]
              if name not in TRUST_BLOCK | PICTURE_BLOCK]
    lead = render("\n".join(story["lead"]).strip())
    if not lead and blocks:  # engineering posts have no lead paragraph
        lead = blocks.pop(0)[1]
    label = ""
    if trust:
        why = "\n".join(trust[1]).strip()
        name = re.split(r"[。.]", why, maxsplit=1)[0]
        if name in TRUST:
            label = f'<span class="trust {TRUST[name]}">{html.escape(name)}</span>'.replace(' "', '"')
            why = why[len(name) + 1:].strip()
        blocks.insert(0, (inline(trust[0]), render(why)))
    meta = f'<p class="meta">{label}</p>' if label else ""
    if story["meta"]:
        m = story["meta"]
        author = inline(m["author"])
        name = author if m["source"] == "rss" else SOURCES.get(m["source"], html.escape(m["source"]))
        if m["source"] == "telegram" and author:
            name += f" @{author}"
        talk = f'<a href="{html.escape(html.unescape(m["talk"]))}" rel="noopener noreferrer">{t["talk"]}</a>' if m["talk"] else ""
        meta = f'<p class="meta">{label}<span>{name}</span><time>{shanghai_time(m["time"], made, lang)}</time>{talk}</p>'
    refs = []
    for li in BeautifulSoup(story["refs"], "html.parser").find_all("li"):
        a = li.find("a", href=re.compile(r"^https?://"))
        label = html.escape(li.get_text())
        refs.append(f'<li><a href="{html.escape(a["href"])}" rel="noopener noreferrer">{label}</a></li>' if a else f"<li>{label}</li>")
    more = "".join(f"<h4>{name}</h4>{body}" for name, body in blocks)
    names = [re.sub(r"<[^>]+>", "", name) for name, _ in blocks]
    if refs:
        more += f'<h4>{t["refs"]}</h4><ul class="refs">{"".join(refs)}</ul>'
        names.append(t["refs"])
    if story["tags"]:
        more += '<p class="tags">' + "".join(f"<span>{html.escape(tag)}</span>" for tag in story["tags"]) + "</p>"
    details = f'<details><summary>{t["sep"].join(names) or t["more"]}</summary><div class="more">{more}</div></details>' if more else ""
    return (f'<article id="{anchor}" class="s{level}"><p class="score" aria-label="{t["score"].format(s=score)}">{score}</p>'
            f'<div><h3>{title}</h3>{lead}{picture_html(story, out, lang)}{meta}{details}</div></article>')


CSS = """
:root{--sky:#edf2f6;--ink:#13212d;--soft:#51636f;--line:#c3d0d9;--link:#0a5a86;--dawn:#a82459;color-scheme:light dark}
@media(prefers-color-scheme:dark){:root{--sky:#12202c;--ink:#dde7ee;--soft:#93a7b5;--line:#2c4152;--link:#84c8ee;--dawn:#f28db1}}
*{box-sizing:border-box}
html{scroll-behavior:smooth;-webkit-text-size-adjust:100%}
@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}}
body{margin:0;background:var(--sky);color:var(--ink);font:1.0625rem/1.65 system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;overflow-wrap:anywhere}
a{color:var(--link);text-underline-offset:.18em}
a:focus-visible,summary:focus-visible,button:focus-visible{outline:3px solid var(--dawn);outline-offset:3px;border-radius:2px}
h1,h2,h3,.score{font-family:"Avenir Next Condensed","Roboto Condensed","Arial Narrow","PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;font-weight:700;text-wrap:balance}
.page{max-width:64rem;margin:0 auto;padding:2.5rem 1.5rem 4rem;display:grid;grid-template-columns:15rem minmax(0,42rem);gap:0 4rem}
header{grid-column:1/-1;display:flex;flex-wrap:wrap;align-items:end;justify-content:space-between;gap:.5rem 2rem;padding-bottom:1.25rem;border-bottom:3px solid var(--ink);margin-bottom:2rem}
h1{font-size:clamp(2rem,6vw,3.25rem);line-height:1.05;margin:0}
header p{margin:.6rem 0 0;color:var(--soft)}
button{font:inherit;font-size:.95rem;color:var(--ink);background:none;border:1px solid var(--soft);border-radius:4px;padding:.4rem .85rem;min-height:2.75rem;cursor:pointer}
button:hover{border-color:var(--ink)}
.actions{display:flex;flex-wrap:wrap;align-items:center;gap:.25rem 1.25rem}
.actions a{padding:.6rem 0;font-size:.95rem}
.issues{grid-column:1/-1;max-width:46rem}
.issues ol{list-style:none;margin:0;padding:0}
.issues li{display:grid;grid-template-columns:11rem minmax(0,1fr);gap:.25rem 2rem;padding:1.1rem 0;border-bottom:1px solid var(--line)}
.issues h2{margin:0;border:0}
.issues li>a{font-weight:600;padding:.1rem 0}
.issues li p{margin:0}
.issues li p+p{margin-top:.35rem}
.issues li>a span{display:block;font-weight:400;font-size:.9rem;color:var(--soft)}
nav{position:sticky;top:1.5rem;align-self:start;max-height:calc(100vh - 3rem);overflow:auto;scrollbar-width:thin;scrollbar-color:var(--line) transparent;font-size:.875rem;line-height:1.4}
nav>a{display:block;font-weight:600;color:var(--ink);text-decoration:none;margin:0 0 .4rem}
nav ol{list-style:none;margin:0 0 1.4rem;padding:0}
nav li a{display:block;padding:.22rem 0;color:var(--soft);text-decoration:none}
nav a:hover{color:var(--link);text-decoration:underline}
section+section{margin-top:3.5rem}
h2{font-size:1.25rem;line-height:1.2;margin:0 0 1.5rem;padding-bottom:.5rem;border-bottom:1px solid var(--line);scroll-margin-top:1rem}
article{display:grid;grid-template-columns:3rem minmax(0,1fr);align-items:baseline;scroll-margin-top:1rem}
article+article{margin-top:2.5rem}
h3,.score{margin:0;line-height:1.15;font-size:var(--size)}
h3 a{color:inherit;text-decoration:none}
h3 a:hover{text-decoration:underline;text-decoration-thickness:2px}
.score{color:var(--dawn);font-size:1.55rem;white-space:nowrap}
.s9{--size:2.6rem}.s8{--size:2rem}.s7{--size:1.55rem}.s6{--size:1.28rem}.s5{--size:1.12rem}
article>div>p{margin:.7rem 0 0}
.meta{display:flex;flex-wrap:wrap;gap:0 1.1rem;font-size:.9rem;color:var(--soft)}
.trust{border:1px solid currentColor;border-radius:3px;padding:0 .4em;line-height:1.5;align-self:center}
.trust.backed{background:var(--soft);border-color:var(--soft);color:var(--sky)}
.trust.doubt{color:var(--dawn);border-style:dashed}
figure{margin:1rem 0 .9rem}
figure>a{display:block}
img{display:block;height:auto;border:1px solid var(--line);border-radius:3px;background:#fff}
@media(prefers-color-scheme:dark){img{filter:brightness(.88)}}
figcaption{display:flex;flex-wrap:wrap;gap:0 1.1rem;margin-top:.4rem;font-size:.9rem;line-height:1.5;color:var(--soft)}
details{margin-top:.5rem}
summary{cursor:pointer;font-size:.9rem;color:var(--link);padding:.4rem 0}
.more{padding:.2rem 0 .4rem 1.1rem;border-left:3px solid var(--line);font-size:1rem}
h4{margin:1.1rem 0 .15rem;font-size:1rem}
.more>h4:first-child{margin-top:.3rem}
.more p{margin:.2rem 0 0}
.refs{margin:.2rem 0 0;padding-left:1.1rem;font-size:.9rem}
.more .tags{display:flex;flex-wrap:wrap;gap:.1rem .9rem;margin-top:1rem;font-size:.875rem;color:var(--soft)}
code{font-size:.9em;background:color-mix(in srgb,var(--line) 45%,transparent);padding:.1em .3em;border-radius:3px}
footer p{margin:0 0 .35rem}
footer{grid-column:2;margin-top:3.5rem;padding-top:1rem;border-top:1px solid var(--line);font-size:.9rem;color:var(--soft)}
@media(max-width:60rem){
.page{display:block;padding:1.5rem 1.1rem 3rem}
header{margin-bottom:1rem}
nav{position:static;max-height:none;display:flex;flex-wrap:wrap;gap:0 1.3rem;margin-bottom:1.75rem;font-size:1rem}
nav ol{display:none}
nav>a{margin:0;padding:.6rem 0;color:var(--link);font-weight:500}
main{max-width:42rem;margin:auto}
}
@media(max-width:36rem){
.issues li{grid-template-columns:minmax(0,1fr)}
.s9{--size:2rem}.s8{--size:1.65rem}.s7{--size:1.38rem}.s6{--size:1.2rem}.s5{--size:1.08rem}
article{grid-template-columns:2.4rem minmax(0,1fr)}
.score{font-size:1.25rem}
}
:lang(zh) :is(h1,h2,h3){text-wrap:wrap}
@media print{nav,.actions{display:none}.page{display:block}}
""".strip()

JS = """
const b=document.querySelector("button"),d=[...document.querySelectorAll("details")];
const label=()=>{b.textContent=d.every(x=>x.open)?b.dataset.collapse:b.dataset.expand};
b.hidden=!d.length;
b.addEventListener("click",()=>{const open=!d.every(x=>x.open);d.forEach(x=>{x.open=open});label()});
d.forEach(x=>x.addEventListener("toggle",label));
""".strip()


def long_date(day: datetime, lang: str) -> str:
    if lang == "zh":
        return f"{day.year}年{day.month}月{day.day}日 星期{'一二三四五六日'[day.weekday()]}"
    return f"{day:%A}, {day:%B} {day.day}, {day.year}"


def head(title: str, lang: str, script: str = "'none'") -> str:
    return f"""<!doctype html>
<html lang="{'zh-CN' if lang == 'zh' else 'en'}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';img-src 'self';style-src 'unsafe-inline';script-src {script}">
<meta name="referrer" content="no-referrer">
<meta name="robots" content="noindex">
<title>{title}</title>
<style>{CSS}</style>
</head>"""


def build(source: Path, out: Path, home: bool = False) -> tuple[str, datetime, str]:
    text = source.read_text(encoding="utf-8")
    lang = "zh" if re.search(r"-zh\b", source.stem) else "en"
    t = TEXT[lang]
    made = datetime.fromtimestamp(source.stat().st_mtime, SHANGHAI)
    groups = parse(text)
    count = sum(len(g["stories"]) for g in groups)
    expected = len(re.findall(r"^#{2,3} .*/10\s*$", text, re.M))
    if count != expected:
        raise SystemExit(f"{source}: found {count} stories, expected {expected}; the briefing format may have changed")
    numbers = [int(n) for n in re.findall(r"\d+", next((x for x in text.split("\n") if x.startswith("> ")), ""))]
    total = max(numbers, default=count)
    day = long_date(made, lang)
    nav, body = [], []
    for gi, group in enumerate(groups, 1):
        links = []
        stories = []
        for si, story in enumerate(group["stories"], 1):
            anchor = f"s{gi}-{si}"
            stories.append(story_html(story, anchor, made, lang, out))
            links.append(f'<li><a href="#{anchor}">{re.sub("<[^>]+>", "", inline(story["title"]))}</a></li>')
        name = inline(group["name"])
        nav.append(f'<a href="#g{gi}">{name}</a><ol>{"".join(links)}</ol>')
        body.append(f'<section><h2 id="g{gi}">{name}</h2>{"".join(stories)}</section>')
    if not count:
        body.append(f'<section><h2>{t["empty"]}</h2></section>')
    digest = base64.b64encode(hashlib.sha256(JS.encode()).digest()).decode()
    links = "" if home else f'<a href="./">{t["latest"]}</a>'
    links += "".join(f'<a href="{page}">{name}</a>' for page, name in same_day(out, f"{made:%Y-%m-%d}", t))
    links += f'<a href="archive.html">{t["past"]}</a>'
    page = f"""{head(f"Horizon {made:%Y-%m-%d}", lang, f"'sha256-{digest}'")}
<body>
<div class="page">
<header><div><h1>{day}</h1><p>{t["count"].format(n=count, total=total)}</p></div><div class="actions">{links}<button type="button" data-expand="{t["expand"]}" data-collapse="{t["collapse"]}">{t["expand"]}</button></div></header>
<nav aria-label="{t["sections"]}">{"".join(nav)}</nav>
<main>{NO_EMAIL[0]}{"".join(body)}{NO_EMAIL[1]}</main>
<footer><p>{t["made"].format(t=f"{made:%H:%M}")}</p><p>{t["about"].format(repo=REPO, upstream=UPSTREAM)}</p></footer>
</div>
<script>{JS}</script>
</body>
</html>
"""
    return page, made, lang


def same_day(out: Path, day: str, t: dict) -> list[tuple[str, str]]:
    """The other pages of that day: file and name."""
    return [(page, t[kind]) for kind in ("forum", "projects") if (out / (page := f"{kind}-{day}.html")).exists()]


def archive(out: Path, lang: str) -> str:
    """List every issue in the output folder, one per day, in the site's language when there is a choice."""
    t = TEXT[lang]
    issues: dict[str, Path] = {}
    for path in sorted(out.glob("horizon-????-??-??-??.html")):
        day = path.stem[8:18]
        if day not in issues or path.stem.endswith("-" + lang):
            issues[day] = path
    months: dict[str, list[str]] = {}
    for day, path in sorted(issues.items(), reverse=True):
        date = datetime.strptime(day, "%Y-%m-%d")
        stories = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser").find_all("article")
        score = lambda a: float(re.sub(r"[^\d.]", "", a.find(class_="score").get_text()) or 0)
        top = "".join(f"<p>{html.escape(a.h3.get_text())}</p>" for a in sorted(stories, key=score, reverse=True)[:3])
        month = f"{date.year}年{date.month}月" if lang == "zh" else f"{date:%B} {date.year}"
        label = f"{date.month}月{date.day}日 星期{'一二三四五六日'[date.weekday()]}" if lang == "zh" else f"{date:%a}, {date:%b} {date.day}"
        more = "　".join(f'<a href="{page}">{name}</a>' for page, name in same_day(out, day, t))
        more = f"<p>{more}</p>" if more else ""
        months.setdefault(month, []).append(
            f'<li><a href="{path.name}">{label}<span>{t["stories"].format(n=len(stories))}</span></a><div>{top}{more}</div></li>')
    body = "".join(f"<section><h2>{month}</h2><ol>{''.join(rows)}</ol></section>" for month, rows in months.items())
    return f"""{head(f"Horizon {t['past']}", lang)}
<body>
<div class="page">
<header><div><h1>{t["past"]}</h1><p>{t["issues"].format(n=len(issues))}</p></div><div class="actions"><a href="./">{t["latest"]}</a></div></header>
<main class="issues">{body}</main>
</div>
</body>
</html>
"""


def main() -> None:
    args = sys.argv[1:]
    out = Path(args[1]) if len(args) > 1 else Path("data/html")
    out.mkdir(parents=True, exist_ok=True)
    if args:
        return save(Path(args[0]), out)
    newest = max(Path("data/summaries").glob("horizon-*.md"), key=lambda p: p.stat().st_mtime)
    for source in sorted(newest.parent.glob(newest.stem.rsplit("-", 1)[0] + "-*.md")):  # every language of that day
        save(source, out)
    save(newest, out, "latest.html")
    write(out / "archive.html", archive(out, "zh" if newest.stem.endswith("-zh") else "en"))
    save(newest, out, "index.html")


def write(path: Path, page: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(page, encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def save(source: Path, out: Path, name: str | None = None) -> None:
    page, made, lang = build(source, out, home=name is not None)
    # Named by the Shanghai date, which is the reader's date for a 07:00 run.
    name = name or f"horizon-{made:%Y-%m-%d}-{lang}.html"
    write(out / name, page)
    print(f"{source} -> {out / name} ({len(page) // 1024} KB)")


if __name__ == "__main__":
    main()
