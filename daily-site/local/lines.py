"""The lines from a server back to China, as measured by the tests that people post on NodeSeek.

They run TcpQuality (https://github.com/ibsgss/TcpQuality) on their server and post the link to the report. It has one
table for small packets and one for large ones, which show a full line sooner: for 31 provinces and the three carriers
the line, the delay, and the loss. Most of the page is the picture of these tables, so the text is taken out of that.
"""
import asyncio
import html
import re
from collections import Counter, defaultdict
from statistics import mean, median

import httpx

USER_AGENT = "Horizon/2.1.0 (+https://github.com/Thysrael/Horizon)"
# Posts often go on right behind the address, so its length counts.
REPORT = re.compile(r"https://(?:tcpquality\.ibsgss\.uk/r/[A-Za-z0-9_-]{10}|tcpquality\.org/r/[0-9a-f]{32})")
CARRIERS = ("电信", "联通", "移动")
# The best line of each carrier, then the one most people have. A server can also reach one carrier over the line of another.
GOOD, PLAIN = ("CN2 GIA", "9929", "CMIN2"), ("CN2 GT", "163", "4837", "CMI")
NAMES = {"CN2GIA": "CN2 GIA", "CTGGIA": "CN2 GIA", "CN2GT": "CN2 GT"}
UNKNOWN = {"failed", "Hidden", "NoData", ""}
AT_ONCE, SECONDS = 3, 20


def line_name(label: str) -> str:
    """`10099->9929` is Unicom abroad and 9929 at home: the last part decides how good it is."""
    last = label.split("->")[-1].strip()
    return NAMES.get(last, last)


def table(page: str, name: str) -> dict[str, list[tuple[str, int, float]]]:
    """Line, delay, and loss for every province, by carrier."""
    part = re.search(rf'<section id="{name}"[^>]*>(.*?)</section>', page, re.S)
    rows = defaultdict(list)
    for x, y, cell in re.findall(r'<text x="([\d.]+)" y="([\d.]+)"[^>]*>(.*?)</text>', part[1] if part else "", re.S):
        text = html.unescape(re.sub(r"<title>.*?</title>|<[^>]+>", "", cell, flags=re.S)).strip()
        if text != "/":
            rows[float(y)].append((float(x), text))
    found = {carrier: [] for carrier in CARRIERS}
    for row in rows.values():
        cells = [text for _, text in sorted(row)]
        if len(cells) != 1 + 3 * len(CARRIERS) or not re.fullmatch(r"-?\d+ ?ms", cells[2]):
            continue
        for carrier, (label, delay, loss) in zip(CARRIERS, (cells[i:i + 3] for i in (1, 4, 7))):
            if re.fullmatch(r"\d+ ?ms", delay) and re.fullmatch(r"[\d.]+%", loss):
                found[carrier].append((label, int(re.sub(r"\D", "", delay)), float(loss[:-1])))
    return found


def read_report(page: str) -> dict | None:
    """What a report says about each carrier, or None when it has no such table."""
    small, large = table(page, "ipv4"), table(page, "large4")
    when = re.search(r"报告时间：(\d{4}-\d\d-\d\d \d\d:\d\d)", page)
    found = {}
    for carrier in CARRIERS:
        rows = small[carrier] or large[carrier]
        known = Counter(line_name(label) for label, _, _ in rows if label not in UNKNOWN)
        if known:
            (first, _), *others = known.most_common(2)
            mixed = [name for name, count in others if 3 * count >= known.total()]  # some provinces get another line
            found[carrier] = {"line": "/".join([first, *mixed]), "ms": round(median(ms for _, ms, _ in rows)),
                              "loss": round(mean(loss for _, _, loss in large[carrier] or rows))}
    return {"at": when[1], **found} if when and found else None


async def read_reports(urls: set[str]) -> dict[str, dict]:
    limit, found = asyncio.Semaphore(AT_ONCE), {}

    async def one(client: httpx.AsyncClient, url: str) -> None:
        try:
            async with limit:
                answer = (await client.get(url)).raise_for_status()
            if report := read_report(answer.text):
                found[url] = {"url": url, **report}
        except httpx.HTTPError as exc:
            print(f"Lines: no report from {url} ({type(exc).__name__})")

    async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=SECONDS, follow_redirects=True) as client:
        await asyncio.gather(*(one(client, url) for url in sorted(urls)))
    return found


def evening(at: str) -> bool:
    """Most people are at home and online, so lines are at their fullest."""
    return "19:00" <= at[11:] or at[11:] < "01:00"


def together(reports: list[dict]) -> dict | None:
    """What several reports on one machine say, only those from an evening if there are any: a single one can be off."""
    used = sorted([one for one in reports if evening(one["at"])] or reports, key=lambda one: one["at"], reverse=True)
    if not used:
        return None
    found = {}
    for carrier in CARRIERS:
        if rows := [one[carrier] for one in used if carrier in one]:
            found[carrier] = {"line": Counter(row["line"] for row in rows).most_common(1)[0][0]} | {name: round(median(row[name] for row in rows)) for name in ("ms", "loss")}
    return {"url": used[0]["url"], "at": used[0]["at"], "count": len(used), **found}
