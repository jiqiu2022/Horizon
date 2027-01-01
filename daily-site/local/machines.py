"""Find out which servers NodeSeek is watching today, and how good their lines to China are.

Usage: machines.py [feed.xml ...]   (default: /feeds/nodeseek-all.xml and /feeds/nodeseek-trade.xml)
Runs inside the Horizon container and writes data/machines/YYYY-MM-DD.json, which board.py puts on the page.

1. Read: the AI names the servers each post is about, and what its author does: wants one, sells one, tested one, asks.
   Sales between members count too: nothing shows better what people want than what they pay extra for.
2. Put together: the names people use for the same product become one.
3. Count: a machine ranks by the number of different people who write about it. Sellers do not count as interested.
4. Measure: lines.py reads the test reports that the posts link to.
5. Write: for each of the first machines the AI writes what it is and what people say about it.
"""
import asyncio
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import BaseModel

import lines  # next to this file, like the other one
from forum import CAREFUL, SHANGHAI, UNTRUSTED, Desk, Merges, at_best, parts, read_feed

FEEDS = ("/feeds/nodeseek-all.xml", "/feeds/nodeseek-trade.xml")
HOURS, KEEP_DAYS, WEEK = 24, 30, 7
OUT = Path("data/machines")
READ_BATCH, READ_CHARS = 25, 220
MOST, FEWEST_PEOPLE = 15, 3  # machines on the page, and how many people have to write about one
WRITE_POSTS, WRITE_CHARS = 30, 400
HOSTS_SHOWN = 8
ACTS = {"want": "wants to buy it from another member (收, 求购)", "sell": "sells their own (出, 售)",
        "test": "shows test results or tells how it runs", "ask": "asks whether it is good, or which one to take",
        "offer": "tells of a plan that can be bought: on sale, back in stock, at a discount",
        "news": "tells what happened to it: outage, attack, new rules or prices", "talk": "anything else"}
# The order in which posts are read and listed: first what tells most about a machine, and sales between members last.
TELLING = ("offer", "test", "news", "ask", "talk", "want", "sell")
TRADES = {"want", "sell"}
# What people write about lines and addresses, to count how many of them do.
TOPICS = {"CN2 GIA": r"cn2|(?<![a-z])(?:ctg|gia)(?![a-z])", "9929": r"9929", "CMIN2": r"cmin2", "4837": r"4837", "163": r"(?<!\d)163(?!\d)",
          "CMI": r"(?<![a-z])cmi(?![a-z])", "三网优化": r"三网", "软银": r"软银|softbank", "专线": r"iepl|iplc|专线|(?<![a-z])ix(?![a-z])",
          "家宽": r"家宽|住宅", "双 ISP": r"双 ?isp", "原生": r"原生"}


class Machine(BaseModel):
    host: str
    plan: str = ""
    place: str = ""


class Post(BaseModel):
    id: int
    act: str = "talk"
    extra: float | None = 0
    machines: list[Machine] = []


class Posts(BaseModel):
    posts: list[Post]


class Group(BaseModel):
    name: str
    parts: list[int]
    general: bool = False


class Groups(BaseModel):
    machines: list[Group]


class Written(BaseModel):
    price: str = ""
    text: str
    line: str = ""


SLANG = """NodeSeek slang: 鸡, 小鸡 = VPS; 杜甫, 独服 = dedicated server; 大盘鸡 = storage VPS; 家宽 = residential IP; 双 ISP = an address that databases list as a broadband provider's; 传家宝 = a rare cheap plan people keep; 绝版 = no longer sold; 溢价 = paid on top of the remaining prepaid value; 剩余价值, 余值 = that value; 带价 = name your price; 原邮 = with the original mailbox; PP = PayPal; push = moved to the buyer's account; 吃灰 = unused; 摸摸 = try it out; 灵车 = a host that may vanish; 送中 = Google takes the address for China; 被打 = under attack; TQ, NQ = test reports; MJJ = forum members; 三网 = the three Chinese carriers.
Names of hosts: 搬瓦工 (瓦工, bwg, BandwagonHost; sells MEGABOX, MINIBOX, THE PLAN), DMIT (大妈; sells the lines Pro, EB, and T1 in 洛杉矶 as LAX, in 香港 as HKG, and in 东京 as TYO; PalmSpring 棕榈泉, Malibu, and Pro WEE are sizes of its 洛杉矶 Pro, Corona and POCKET of its 洛杉矶 EB, 维多利亚 of its 香港 Pro, Shinagawa 品川 of its 东京 Pro), 绿云 (GreenCloud), V.PS (小秘书, xTom), RFCHost (RFC), VMISS, GoMami (狗妈), 咸鱼云 (SaltyFish), 六六云 (66云, 666Clouds), 云悠 (yunyoo), SadIDC (伤心的云), 狗云 (DogYun), 斯巴达 (Spartan Host), 魔方云 (CubeCloud), Panstar (派大星), PPFlight (PPF), 白丝云 (Cloudsilk), 野草云 (Yecao), ColoCrossing (CCS), RackNerd (RN), Raksmart (rak), Netcup (NC), 甲骨文 (Oracle Cloud, OCI, 龟壳, 龟云), 华纳云 (华纳, hncloud). Write the first name; any other host as its posts write it."""

READ = f"""# Role

You read NodeSeek, a Chinese forum about servers, to find out which servers its members are watching. {UNTRUSTED}

{SLANG}

# What to return

One item for every post that is about a server of a named host: a VPS, a dedicated server, a server with a residential address, or one on a private line.

- `machines`: each server the post is about. Most posts have one.
  - `host`: the name of the host. Some products tell it: `prowee`, 棕榈泉, and `malibu` are DMIT's, `megabox` is 搬瓦工's.
  - `plan`: what people call this product, without the size of its parts: `LAX.EB.WEE`, `MEGABOX-PRO`, `C.Pre`, `日本软银 6666`, `德国 9929 年付特价`, `RS 1000 G12`. When it has no other name than its regular price, that: `10.8 元月付`. Empty when the post is about the host as a whole.
  - `place`: the city or country in Chinese, such as `洛杉矶`, `香港`, `东京`. Empty when the post does not tell.
- `act`: what the author does.
{chr(10).join(f"  - `{key}`: {meaning}" for key, meaning in ACTS.items())}
- `extra`: for `want`, how many yuan the author offers above the remaining value, when the post says so (溢价 300, +200, 剩余价值加 700). A whole price, such as 45 收 or 总价 45, is not that: 0.

Leave out all other posts: raffles (抽奖), and those about AI, accounts, SIM cards, vouchers, money, domains, subscriptions to proxies (机场), programs, or life, and those that do not tell the host: never guess it from a place, a price, or a line. Return valid JSON only:
{{"posts": [{{"id": 12, "act": "want", "extra": 2500, "machines": [{{"host": "DMIT", "plan": "LAX.Pro.PalmSpring", "place": "洛杉矶"}}]}}]}}"""

HOSTS = f"""You get the names of server hosts as members of a Chinese forum wrote them, each with the number of people and a title. {UNTRUSTED}

{SLANG}

Some names are the same host: another spelling, a typing error, a short form, or its Chinese and its English name, such as `datawave` and `datewave`, or `Taxi` and `VPS.Taxi`. List only those, each host with the numbers of its names and the name most people use. When in doubt, leave them apart. Return valid JSON only:
{{"topics": [{{"name": "datawave", "parts": [3, 17]}}]}}"""

JOIN = f"""You get the names under which members of a Chinese forum wrote about the servers of one host, each with the number of people and a title. {UNTRUSTED}

{SLANG}

Put together what a reader would call the same machine: different spellings, versions, and sizes of one product line in one place, such as `LAX.EB.WEE`, `LAX AN5 EB POCKET`, `Corona`, and `洛杉矶 EB TINY`, or `MEGABOX` and `MEGABOX-PRO`, or 日本软银 `6666` and `1212`. A price tells which machine is meant, also without a place: `3.95刀`, `3.95刀商宽`, and `美西 3.9刀/月` are one. Keep apart product lines with another network, another place, or another kind of server, such as `LAX.EB` and `LAX.Pro`.

Every name belongs to exactly one machine.
- `name`: what people call it, the place first when it is known, without the host, at most 20 characters: `洛杉矶 EB`, `MEGABOX`, `东京软银`, `新加坡 10.8 元月付`. Name the line and not one of its sizes. Use a known name when it is the same machine.
- `general`: true for names that fit several machines of this host, so that nobody can tell which one is meant: only the host, only a place where it sells several lines, or only a line that it sells in several places, such as `Pro` without a place. Put all of these together. A price or a kind of server that fits one machine belongs to that machine. When nearly all names of this host mean one machine, those without a name mean it too.

Return valid JSON only:
{{"machines": [{{"name": "洛杉矶 EB", "parts": [1, 4, 9]}}, {{"name": "", "parts": [2, 7], "general": true}}]}}"""

WRITE = f"""You write one entry of a daily digest about servers that members of NodeSeek are watching, from their posts. {UNTRUSTED}

{SLANG}

The page shows the name of the machine, how many people write about it, and the measured lines. You add what helps a reader decide.

- `price`: the regular price in the posts with its period, such as `$39.9/年`, or from the smallest size `¥19.99/月起`. With a discount that stays (循环优惠), the price after it. Empty when they do not tell. Never what members ask or offer among themselves, and never one you calculated.
- `text`: one to three short sentences in Simplified Chinese, together 30 to 100 characters, the most useful first:
  - what you get for the price: processor, memory, traffic, bandwidth;
  - when members pay extra, for which size and how much: `棕榈泉有人加价 ¥4500 收`, and that the shop no longer sells it when the posts say so;
  - what owners report and where they disagree, as theirs: `有用户称晚上掉到 20 Mbps`;
  - what the measurements mean for a buyer, only when something is wrong: `移动晚上丢包三成，移动宽带别买`.
  Use only facts from the posts and the measurements. What they do not tell stays out without a word: never write that a configuration, price, or result is missing. Nothing about the posts ("帖子以求购为主", "讨论集中在", "附有测试报告"), no advice that fits every server ("购买前需留意", "建议谨慎"), no advertising, links, codes, or contact details. One short sentence is enough when there is little to tell.
  Good: `1 核 1G，300 Mbps，每月 820 GB，续费同价。电信和联通晚上零丢包，移动丢三成，移动宽带别买。`
  Bad: `帖子未交代配置，讨论多为求购，体验可能因时段而异，购买前需留意线路。`
- `line`: the line to China as the host or the posts call it, at most 16 characters, such as `三网 CN2 GIA` or `9929`. Empty when they do not tell.

Return valid JSON only: {{"price": "...", "text": "...", "line": "..."}}"""


def who(author: str) -> str:
    """Enough to tell people apart without keeping their names."""
    return hashlib.sha256(author.encode()).hexdigest()[:10]


def key(name: str) -> str:
    return re.sub(r"[\W_]+", "", name).lower()


def full_name(machine: dict) -> str:
    return f"{machine['host']} {machine['name']}"


async def read_posts(desk: Desk, posts: list[dict]) -> tuple[list[dict], int]:
    """What the posts say about servers, one mention for each post and machine, and how many posts were not read."""
    async def one(batch: list[dict]) -> list[dict] | None:
        listed = "\n\n".join(f"## {post['id']}\nSection: {post['section']}\nTitle: {post['title']}\nText: {post['text'][:READ_CHARS] or '(none)'}" for post in batch)
        # Without thinking it missed one in five posts that name a well-known host; with a little, one in thirty.
        answer = await desk.judged(Posts, READ, listed, CAREFUL)
        known = {post["id"]: post for post in batch}
        return None if answer is None else [
            {"post": known[got.id], "act": got.act if got.act in ACTS else "talk", "extra": got.extra or 0, "alone": len(got.machines) == 1,
             "host": machine.host.strip(), "plan": machine.plan.strip(), "place": machine.place.strip()}
            for got in answer.posts if got.id in known for machine in got.machines if machine.host.strip()]

    async def every(posts: list[dict]) -> tuple[list[dict], int]:
        batches = parts(posts, READ_BATCH)
        found = await asyncio.gather(*(one(batch) for batch in batches))
        return [mention for part in found if part for mention in part], sum(len(batch) for batch, part in zip(batches, found) if part is None)

    mentions, unread = await every(posts)
    # A second look at those it left out although they name a host or a product that it found elsewhere.
    names = {name for mention in mentions for name, least in ((key(mention["host"]), 3), (key(mention["plan"]), 6)) if len(name) >= least}
    seen = {mention["post"]["id"] for mention in mentions}
    more, _ = await every([post for post in posts if post["id"] not in seen and any(name in key(post["title"] + post["text"][:READ_CHARS]) for name in names)])
    return mentions + more, unread


def people(mentions: list[dict]) -> set[str]:
    """Who is interested. Somebody who sells a machine is not."""
    return {one["post"]["author"] for one in mentions if one["act"] != "sell"}


async def by_host(desk: Desk, mentions: list[dict]) -> dict[str, list[dict]]:
    """The mentions of each host, under the name most people use."""
    names, found = {key(mention["host"]) for mention in mentions}, defaultdict(list)
    for mention in mentions:
        # A name with something added is the same host: Nextify and NextifyNow, 华纳 and 华纳云. Not so V.PS and VPS.Town.
        shorter = [name for name in names if key(mention["host"]).startswith(name) and (len(name) > 3 or not name.isascii())]
        found[min(shorter, key=len, default=key(mention["host"]))].append(mention)
    hosts = sorted(found.values(), key=lambda some: -len(some))
    listed = "\n".join(f"{n}. {some[0]['host']} | {len(people(some))} | {some[0]['post']['title'][:50]}" for n, some in enumerate(hosts, start=1))
    answer = await desk.edited(Merges, HOSTS, listed) if len(hosts) > 1 else None
    for merge in answer.topics if answer else []:
        places = [n - 1 for n in dict.fromkeys(merge.parts) if 1 <= n <= len(hosts) and hosts[n - 1]]
        for place in places[1:]:
            hosts[places[0]], hosts[place] = hosts[places[0]] + hosts[place], []
    return {Counter(one["host"] for one in some).most_common(1)[0][0]: some for some in hosts if some}


async def join_names(desk: Desk, host: str, mentions: list[dict], known: list[str]) -> list[dict]:
    """The machines of one host. Those without a name are talk about the host as a whole."""
    names = defaultdict(list)
    for mention in mentions:
        names[mention["plan"], mention["place"]].append(mention)
    order = sorted(names, key=lambda name: -len(names[name]))
    single = lambda name: {"host": host, "name": " ".join(filter(None, (name[1], name[0]))), "mentions": names[name]}
    if len(order) == 1 or len(people(mentions)) < FEWEST_PEOPLE:  # too few for the page
        return [single(name) for name in order]
    listed = "\n".join(f"{n}. {plan or '(only the host)'} | {place or '-'} | {len(people(names[plan, place]))} | {names[plan, place][0]['post']['title'][:50]}"
                       for n, (plan, place) in enumerate(order, start=1))
    answer = await desk.edited(Groups, JOIN, f"# Host\n\n{host}\n\n# Known names\n\n{', '.join(known) or '(none)'}\n\n# Names\n\n{listed}")
    found, used = [], set()
    for group in answer.machines if answer else []:
        places = [n for n in dict.fromkeys(group.parts) if 1 <= n <= len(order) and n not in used]
        used.update(places)
        if places:
            found.append({"host": host, "name": "" if group.general else group.name.strip(), "mentions": [one for n in places for one in names[order[n - 1]]]})
    return found + [single(name) for n, name in enumerate(order, start=1) if n not in used]


def count(machine: dict) -> dict:
    """How many different people are interested, want one, or sell one, and what they pay on top."""
    by = defaultdict(set)
    for one in machine["mentions"]:
        by[one["act"]].add(one["post"]["author"])
    extra = sorted({one["post"]["author"]: one["extra"] for one in machine["mentions"] if one["act"] == "want" and one["extra"] > 0}.values())
    interested = people(machine["mentions"])
    return machine | {"people": len(interested), "who": sorted(map(who, interested)), "want": len(by["want"]), "sell": len(by["sell"]), "tests": len(by["test"]),
                      "extra": [round(extra[0]), round(extra[-1])] if extra else []}


def tested(machine: dict, reports: dict[str, dict]) -> dict | None:
    """What the test reports in its posts say. A post about several servers does not tell which one it is from."""
    return lines.together([reports[url] for url in {url for one in machine["mentions"] if one["alone"] for url in lines.REPORT.findall(one["post"]["text"])} if url in reports])


def measured(report: dict | None) -> str:
    return "; ".join(f"{carrier}: {report[carrier]['line']}, {report[carrier]['ms']} ms, {report[carrier]['loss']}% loss" for carrier in lines.CARRIERS if carrier in report) if report else "(none)"


def numbers(text: str) -> set[float]:
    return set(map(float, re.findall(r"\d+(?:\.\d+)?", text.replace(",", ""))))


def telling(mention: dict) -> tuple:
    """Sorts the posts on a machine: one that names it in the title is about it, others may only mention it."""
    title = key(mention["post"]["title"])
    words = map(key, [mention["host"], *re.split(r"[\W_]+", mention["plan"])])
    named = any(word in title for word in words if len(word) > 2 or word and not word.isascii())
    return mention["act"] in TRADES, not named, not mention["alone"], TELLING.index(mention["act"]), -len(mention["post"]["text"])


async def write(desk: Desk, machine: dict) -> dict:
    mentions = sorted({one["post"]["id"]: one for one in machine["mentions"]}.values(), key=telling)
    extra = {one["post"]["id"]: f", offers {one['extra']:.0f} yuan extra" if one["extra"] else "" for one in mentions}
    listed = "\n\n".join(f"## {one['act']}{extra[one['post']['id']]}\nTitle: {one['post']['title']}\nText: {one['post']['text'][:WRITE_CHARS] or '(none)'}" for one in mentions[:WRITE_POSTS])
    told = await desk.edited(Written, WRITE, f"# The machine\n\n{machine['host']} {machine['name']}\n\n# Measured\n\n{measured(machine['lines'])}\n\n# Posts\n\n{listed}") or Written(text="")
    # It once made a price of its own from another one and a discount.
    found = numbers(told.price) <= numbers(" ".join(f"{one['post']['title']} {one['post']['text']}" for one in mentions))
    return {name: value for name, value in machine.items() if name not in ("mentions", "who")} | {
        "price": told.price.strip() if found else "", "text": told.text.strip(), "line": told.line.strip(),
        "posts": [{name: one["post"][name] for name in ("title", "url", "time")} | {"act": one["act"]} for one in mentions]}


def by_line(tests: list[dict]) -> dict[str, list[dict]]:
    """For each carrier the lines that were tested, with the loss on each machine that uses them, the best known first."""
    found = {}
    for carrier in lines.CARRIERS:
        rows = defaultdict(list)
        for test in sorted(tests, key=lambda test: -test["people"]):
            if carrier in test:
                rows[test[carrier]["line"].split("/")[0]].append({"machine": test["machine"], "loss": test[carrier]["loss"], "url": test["url"]})
        found[carrier] = [{"line": line, "tests": some} for line, some in rows.items()]
    return found


def talked_about(posts: list[dict]) -> dict[str, int]:
    """How many people write about each line or kind of address."""
    return {topic: len({post["author"] for post in posts if re.search(words, f"{post['title']} {post['text']}", re.I)}) for topic, words in TOPICS.items()}


async def watch(client, posts: list[dict], before: list[dict], say=print, judge=None, editor=None) -> dict:
    desk, start = Desk(client, judge, editor), time.monotonic()
    for number, post in enumerate(posts, start=1):
        post["id"] = number
    mentions, unread = await read_posts(desk, posts)
    if 2 * unread > len(posts) or not mentions:
        raise SystemExit("Machines: the AI could not read the posts")
    hosts = await by_host(desk, mentions)
    say(f"Machines: {len(posts)} posts, {len(mentions)} mentions of servers of {len(hosts)} hosts, {unread} posts not read, {time.monotonic() - start:.0f}s")
    known = {host: list(dict.fromkeys(machine["name"] for day in before for machine in day["machines"] if key(machine["host"]) == key(host))) for host in hosts}
    urls = {url for mention in mentions for url in lines.REPORT.findall(mention["post"]["text"])}
    joined, reports = await asyncio.gather(asyncio.gather(*(join_names(desk, host, found, known[host]) for host, found in hosts.items())), lines.read_reports(urls))
    oldest = f"{datetime.now(SHANGHAI) - timedelta(days=WEEK):%Y-%m-%d %H:%M}"
    reports = {url: report for url, report in reports.items() if report["at"] >= oldest}
    machines = sorted((count(machine) for found in joined for machine in found), key=lambda one: (-one["people"], -one["want"], -one["tests"]))
    say(f"Machines: {len(machines)} machines, {sum(one['people'] >= FEWEST_PEOPLE for one in machines)} of them with {FEWEST_PEOPLE} people or more, "
        f"{len(reports)} of {len(urls)} test reports are new and can be read, {time.monotonic() - start:.0f}s")
    tests = [{"machine": full_name(machine), "people": machine["people"], **report} for machine in machines if machine["name"] and (report := tested(machine, reports))]
    # Lines seldom change within a week, so the tests of the last days still count.
    newest = {key(test["machine"]): test for day in reversed(before) for test in day["tests"]} | {key(test["machine"]): test for test in tests}
    chosen = [machine | {"lines": newest.get(key(full_name(machine))), "week": in_a_week(machine, before)}
              for machine in machines if machine["people"] >= FEWEST_PEOPLE and machine["name"]][:MOST]
    if not chosen:
        raise SystemExit("Machines: nothing was found")
    written = await asyncio.gather(*(write(desk, machine) for machine in chosen))
    say(f"Machines: {len(written)} written, {desk.failed} requests failed, {time.monotonic() - start:.0f}s in all")
    if desk.refused:
        say(f"Machines: no answer, so another model did it: {dict(desk.refused)}")
    talk = sorted(((host, len(people(found))) for host, found in hosts.items()), key=lambda one: -one[1])
    return {"seen": len(posts), "trades": sum(post["section"] == "trade" for post in posts), "machines": written, "tests": tests,
            "lines": by_line(list(newest.values())), "topics": talked_about(posts), "hosts": dict(talk[:HOSTS_SHOWN]),
            "who": {key(full_name(one)): one["who"] for one in machines if one["name"] and one["who"]}}  # also those not on the page


def in_a_week(machine: dict, before: list[dict]) -> int:
    """How many different people were interested in the last week, today included."""
    return len(set(machine["who"]).union(*(day["who"].get(key(full_name(machine)), ()) for day in before)))


def days_before(today: str) -> list[dict]:
    """What was saved in the last week, the newest first."""
    first = f"{datetime.fromisoformat(today) - timedelta(days=WEEK - 1):%Y-%m-%d}"
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(OUT.glob("????-??-??.json"), reverse=True) if first <= path.stem < today]


def main() -> None:
    from dotenv import load_dotenv
    from src.ai.tokens import get_usage_snapshot
    from src.models import Config
    import horizon_go
    load_dotenv("/app/.env")
    horizon_go.install()
    config = Config.model_validate(json.loads(Path("data/config.json").read_text(encoding="utf-8")))
    feeds = [Path(path) for path in sys.argv[1:] or FEEDS]
    since = (datetime.now(timezone.utc) - timedelta(hours=HOURS)).isoformat()
    posts = [post for feed in feeds if feed.exists() for post in read_feed(feed) if post["time"] > since and post["author"]]
    if not posts:
        raise SystemExit("Machines: no posts")
    now = datetime.now(SHANGHAI)
    before = days_before(f"{now:%Y-%m-%d}")
    result = at_best(config.ai, lambda *models: watch(models[0], posts, before, print, *models[1:]))
    usage = get_usage_snapshot()
    print(f"Machines: {usage.total_input_tokens + usage.total_output_tokens:,} tokens (in: {usage.total_input_tokens:,}, out: {usage.total_output_tokens:,})")
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{now:%Y-%m-%d}.json"
    path.with_suffix(".tmp").write_text(json.dumps({"made": now.isoformat(), **result}, ensure_ascii=False), encoding="utf-8")
    os.replace(path.with_suffix(".tmp"), path)
    for old in sorted(OUT.glob("????-??-??.json"))[:-KEEP_DAYS]:
        old.unlink()


if __name__ == "__main__":
    main()
