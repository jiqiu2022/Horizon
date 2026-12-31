"""Find the people whose GitHub stars have most in common with yours, and what they starred this week.

Since July 2026 GitHub tells only the owner of a project who starred it. The events are also in ClickHouse's public
copy, https://play.clickhouse.com, which needs no login and is a few minutes behind. It is a free demonstration that
may end any day, so collect_github.py goes on with its own circle when there is no answer from here.

The questions name the projects you starred, which GitHub shows to everyone, but not you.
"""
import json
import math
import re
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen

from collect_nodeseek import USER_AGENT

URL = "https://play.clickhouse.com/?user=play"
SECONDS = 30
STARS = "FROM github_events WHERE event_type = 'WatchEvent'"
COMMON = 4  # so many of your projects someone must have starred too
PEOPLE = 3000  # the nearest
DAYS = 7
PICKS = 300
SAFE = re.compile(r"[\w.\[\]/-]+", re.A)


def ask(sql: str) -> list[dict]:
    request = Request(URL, data=f"{sql} FORMAT JSONEachRow".encode(), headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=SECONDS) as response:
        return [json.loads(line) for line in response.read().splitlines()]  # an error in the middle is no JSON


def listed(names) -> str:
    return ", ".join(f"'{name}'" for name in names if SAFE.fullmatch(name))


def value(column: str, values: dict[str, float]) -> str:
    """SQL that turns a name into the number given for it."""
    known = {name: number for name, number in values.items() if SAFE.fullmatch(name)}
    return f"transform({column}, [{listed(known)}], [{', '.join(f'{number:.4f}' for number in known.values())}], 0.0)"


def people(starred: list[str]) -> dict[str, float]:
    """The nearest people and how near they are. A rare project in common says more than a famous one, and someone who
    stars everything is near to nobody."""
    counts = ask(f"SELECT repo_name AS repo, uniq(actor_login) AS stars {STARS} AND repo_name IN ({listed(starred)}) GROUP BY repo")
    rare = {row["repo"]: 1 / math.log2(4 + int(row["stars"])) for row in counts}
    if not rare:
        return {}
    rows = ask(f"""WITH near AS (SELECT actor_login, count() AS common, sum({value('repo_name', rare)}) AS shared
FROM (SELECT DISTINCT actor_login, repo_name {STARS} AND repo_name IN ({listed(rare)})) GROUP BY actor_login HAVING common >= {COMMON})
SELECT near.actor_login AS person, any(near.shared) / sqrt(uniq(repo_name) + 50) AS alike
FROM github_events INNER JOIN near ON github_events.actor_login = near.actor_login
WHERE event_type = 'WatchEvent' GROUP BY person ORDER BY alike DESC LIMIT {PEOPLE}""")
    return {row["person"]: round(float(row["alike"]), 4) for row in rows}


def picks(people: dict[str, float], now: datetime) -> dict[str, tuple[int, float]]:
    """What at least two of them starred this week: how many did, and how near they are together. Popularity is left
    as it is: in a test on three months of stars, taking it out of the score found fewer of the projects people went on to star."""
    rows = ask(f"""SELECT repo_name AS repo, count() AS people, sum({value('actor_login', people)}) AS alike, max(last) AS newest
FROM (SELECT actor_login, repo_name, max(created_at) AS last {STARS} AND actor_login IN ({listed(people)})
AND created_at > now() - INTERVAL {DAYS} DAY AND actor_login != splitByChar('/', repo_name)[1] GROUP BY actor_login, repo_name)
GROUP BY repo HAVING people >= 2 ORDER BY alike DESC LIMIT {PICKS}""")
    newest = max((row["newest"] for row in rows), default="never")
    if newest < f"{now.astimezone(timezone.utc) - timedelta(days=1):%Y-%m-%d %H:%M:%S}":
        raise ValueError(f"ClickHouse has no new stars, the last: {newest}")
    return {row["repo"]: (int(row["people"]), round(float(row["alike"]), 4)) for row in rows}
