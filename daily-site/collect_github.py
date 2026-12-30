#!/usr/bin/env python3
"""Find GitHub projects through people, and keep widening the circle.

Usage: collect_github.py YOUR_GITHUB_NAME   (every hour from cron)
run.sh runs it once more, without the name, when the posts of the day are there.

The circle starts with the people you follow and the authors of what you starred. It grows by those whom several of
the people you follow also follow, and by the authors of projects that made it onto the page (local/projects.py).
Those who came in that way and have not helped to find a project for two months leave it again.

Candidates are what the circle starred in the last days, its own new projects, projects linked on Linux.do, and
GitHub's trending list. Without a token GitHub answers 60 requests an hour, so each run does a part of the work:
whoever has waited longest. With GITHUB_TOKEN set, the limit is 5000. Writes feeds/github.json.
"""
import fcntl
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from collect_nodeseek import USER_AGENT, write

ROOT = Path(__file__).resolve().parent
STATE, OUT, POSTS, PAGES = ROOT / "state/github.json", ROOT / "feeds/github.json", ROOT / "feeds/linuxdo-all.xml", ROOT.parent / "data/projects"
TRENDING = "https://mshibanami.github.io/GitHubTrendingRSS/daily/all.xml"
RESERVE = {"core": 10, "search": 0}  # requests left for others: Horizon itself reads GitHub too
MOST_SECONDS = 600
AT_ONCE = 8
FRIENDS = 3  # so many of the people you follow must follow someone
MOST_PEOPLE = 900
KEEP = 4  # days a star, a link, or a place on the trending list counts
NEW = 14  # days a project of someone in the circle counts as new
FEWEST_STARS = 5  # for new projects nobody has starred yet
TRIAL = 60  # days
CANDIDATES = 120
SHANGHAI = timezone(timedelta(hours=8))  # pages are named by this date
WEIGHT = {"follow": 3, "friend": 2, "author": 1.5, "project": 1}  # a star by, or a project of, such a person
STARS_EVERY = {"follow": 1, "friend": 2, "author": 3, "project": 3}  # days
LINK = re.compile(r"github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]+)")
NOT_PEOPLE = {"about", "apps", "collections", "features", "login", "marketplace", "orgs", "search", "settings", "sponsors", "topics", "trending",
              "user-attachments"}


class Enough(Exception):
    """GitHub's limit for this hour, or the time for this run, is used up."""


class Github:
    def __init__(self, now=time.monotonic):
        self.left, self.now, self.end = {}, now, now() + MOST_SECONDS

    def get(self, path: str, **params):
        """The answer, or None when there is no such thing."""
        kind = "search" if path.startswith("search/") else "core"
        if self.left.get(kind, 99) <= RESERVE[kind] or self.now() > self.end:
            raise Enough(kind)
        headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github.star+json" if path.endswith("/starred") else "application/vnd.github+json"}
        if token := os.environ.get("GITHUB_TOKEN"):
            headers["Authorization"] = f"Bearer {token}"
        try:
            with urlopen(Request(f"https://api.github.com/{path}?{urlencode(params)}", headers=headers), timeout=20) as response:
                self.note(kind, response.headers)
                return json.load(response)
        except HTTPError as exc:
            self.note(kind, exc.headers)
            if exc.code in (403, 429):
                self.left[kind] = 0
                raise Enough(kind) from None
            if exc.code in (404, 409, 422, 451):
                return None
            raise

    def note(self, kind: str, headers) -> None:
        if (left := headers.get("x-ratelimit-remaining")) is not None:
            self.left[kind] = int(left)

    def each(self, people: list[dict], what: str, **params):
        """The same question about many people, a few at once. Stops when the limit is reached."""
        def ask(person):
            try:
                return person, self.get(f"users/{person['name']}/{what}", **params), None
            except (Enough, URLError, TimeoutError, json.JSONDecodeError) as exc:
                return person, None, exc
        with ThreadPoolExecutor(AT_ONCE) as pool:
            for start in range(0, len(people), AT_ONCE):
                answers = list(pool.map(ask, people[start:start + AT_ONCE]))
                yield from ((person, answer) for person, answer, wrong in answers if wrong is None)
                if used_up := next((wrong for *_, wrong in answers if isinstance(wrong, Enough)), None):
                    raise used_up

    def pages(self, path: str, most: int = 20) -> list:
        found = []
        for page in range(1, most + 1):
            got = self.get(path, per_page=100, page=page) or []
            found += got
            if len(got) < 100:
                break
        return found


# --- the circle and what it found ----------------------------------------------------------------

def day(moment: datetime, days: float = 0) -> str:
    return (moment + timedelta(days=days)).isoformat(timespec="seconds")


def add_person(state: dict, name: str, why: str, now: datetime) -> None:
    """Someone new, or someone known for a better reason now."""
    known = state["people"].get(name.lower())
    if known and WEIGHT[known["why"]] >= WEIGHT[why] or name.lower() == state["me"].lower() or why in ("friend", "project") and name.lower() in state["gone"]:
        return
    if not known and why in ("friend", "project") and len(state["people"]) >= MOST_PEOPLE:
        return
    state["people"][name.lower()] = {"name": name, "since": day(now), "stars": "", "new": "", "network": "", "good": 0} | (known or {}) | {"why": why}


def add_repo(state: dict, info: dict) -> dict:
    """What GitHub says about a project, kept together with who pointed to it."""
    known = state["repos"].setdefault(info["full_name"].lower(), {"by": {}, "threads": [], "trending": "", "made": ""})
    known.update({"name": info["full_name"], "about": (info.get("description") or "")[:400], "stars": info["stargazers_count"], "language": info.get("language"),
                  "created": info["created_at"], "pushed": info.get("pushed_at"), "topics": (info.get("topics") or [])[:12], "fork": info["fork"],
                  "archived": info.get("archived", False), "license": (info.get("license") or {}).get("spdx_id"), "owner": info["owner"]["login"],
                  "org": info["owner"].get("type") == "Organization"})
    return known


def look_up(state: dict, github: Github, names: list[str]) -> list[dict]:
    """Several projects with one request: a search may name as many as fit into 256 characters."""
    found = []
    while names:
        query, names = "fork:true", list(names)
        while names and len(query) + len(names[0]) + 6 <= 250:
            query += f" repo:{names.pop(0)}"
        if query == "fork:true":
            names.pop(0)  # too long to ask for
            continue
        found += (github.get("search/repositories", q=query, per_page=30) or {}).get("items", [])
    return [add_repo(state, info) for info in found]


# --- the steps of a run, the most useful first ---------------------------------------------------

def seeds(state: dict, github: Github, now: datetime) -> None:
    """Once a day: the people you follow and what you starred. The first time, and once a week, all your stars."""
    if state["seeds"] > day(now, -1):
        return
    follows = {person["login"] for person in github.pages(f"users/{state['me']}/following")}
    whole = state["whole"] < day(now, -7)
    stars = github.pages(f"users/{state['me']}/starred", most=20 if whole else 1)
    for person in [p for p in state["people"].values() if p["why"] == "follow" and p["name"] not in follows]:
        person["why"] = "friend"  # no longer followed: stays as long as it helps
    for name in follows:
        add_person(state, name, "follow", now)
    state["mine"] = sorted(set(() if whole else state["mine"]) | {star["repo"]["full_name"].lower() for star in stars})
    for star in stars:
        add_person(state, star["repo"]["owner"]["login"], "author", now)
        state["people"].get(star["repo"]["owner"]["login"].lower(), {})["org"] = star["repo"]["owner"].get("type") == "Organization"
    state["seeds"] = day(now)
    if whole:
        state["whole"] = day(now)


def links(state: dict, github: Github, now: datetime) -> None:
    """Projects linked in the posts of the last day on Linux.do."""
    if not POSTS.exists():
        return
    threads: dict[str, list] = {}
    for post in ET.parse(POSTS).iterfind("channel/item"):
        text = (post.findtext("title") or "") + " " + (post.findtext("description") or "")
        for owner, repo in {(owner, re.sub(r"(\.git)?\.*$", "", repo)) for owner, repo in LINK.findall(text) if owner.lower() not in NOT_PEOPLE}:
            if repo:
                threads.setdefault(f"{owner}/{repo}".lower(), []).append({"title": post.findtext("title"), "url": post.findtext("link")})
    asked = state["asked"] = {name: when for name, when in state["asked"].items() if when > day(now, -7)}
    unknown = [name for name in threads if name not in asked and name not in state["repos"]]
    for start in range(0, len(unknown), 6):
        look_up(state, github, unknown[start:start + 6])
        asked.update(dict.fromkeys(unknown[start:start + 6], day(now)))
    for name, found in threads.items():
        if repo := state["repos"].get(name):
            old = {thread["url"] for thread in repo["threads"]}
            repo["threads"] += [thread | {"at": day(now)} for thread in found if thread["url"] not in old]


def trending(state: dict, github: Github, now: datetime) -> None:
    """GitHub's trending list of the day. It has no API, so this takes the feed someone makes of it."""
    if state["trending"] > day(now, -0.5):
        return
    with urlopen(Request(TRENDING, headers={"User-Agent": USER_AGENT}), timeout=20) as response:
        found = [match[0] for item in ET.parse(response).iterfind("channel/item") if (match := re.search(r"[^/\s]+/[^/\s]+$", item.findtext("link") or ""))]
    for repo in look_up(state, github, found):
        repo["trending"] = day(now)
    state["trending"] = day(now)


def new_projects(state: dict, github: Github, now: datetime) -> None:
    """What people of the circle published lately, several people with one request."""
    waiting = sorted((p for p in state["people"].values() if p["new"] < day(now, -1)), key=lambda p: (p["new"], -WEIGHT[p["why"]]))
    for _ in range(6):
        query, asked = f"created:>={day(now, -NEW)[:10]}", []
        while waiting and len(query) + len(waiting[0]["name"]) + 6 <= 250:
            asked.append(waiting.pop(0))
            query += f" user:{asked[-1]['name']}"
        if not asked:
            return
        for info in (github.get("search/repositories", q=query, sort="stars", per_page=50) or {}).get("items", []):
            if info["stargazers_count"] >= FEWEST_STARS:
                add_repo(state, info)["made"] = day(now)
        for person in asked:
            person["new"] = day(now)


def network(state: dict, github: Github, now: datetime) -> None:
    """Whom the people you follow follow, a few of them each run, everyone about every two weeks."""
    waiting = sorted((p for p in state["people"].values() if p["why"] == "follow" and p["network"] < day(now, -14)), key=lambda p: p["network"])
    for person, others in github.each(waiting[:None if os.environ.get("GITHUB_TOKEN") else 6], "following", per_page=100):
        state["network"][person["name"]] = [other["login"] for other in others or []]
        person["network"] = day(now)
    follows = {p["name"] for p in state["people"].values() if p["why"] == "follow"}
    counts: dict[str, int] = {}
    for name, others in state["network"].items():
        for other in others if name in follows else ():
            counts[other] = counts.get(other, 0) + 1
    for name, count in sorted(counts.items(), key=lambda one: -one[1]):
        if count >= FRIENDS:
            add_person(state, name, "friend", now)


def stars(state: dict, github: Github, now: datetime) -> None:
    """What the circle starred lately. This takes what is left of the hour's requests."""
    due = lambda p: p["stars"] and day(datetime.fromisoformat(p["stars"]), STARS_EVERY["follow" if p["good"] else p["why"]])
    waiting = [p for p in state["people"].values() if not p.get("org") and (not p["stars"] or due(p) <= day(now))]
    for person, got in github.each(sorted(waiting, key=lambda p: (due(p), -WEIGHT[p["why"]])), "starred", per_page=30):
        person["stars"] = day(now)
        if got is None:  # renamed or gone
            person["org"] = True
        for star in got or []:
            if star["starred_at"][:19] > day(now, -KEEP)[:19]:
                add_repo(state, star["repo"])["by"][person["name"]] = star["starred_at"]


# --- what comes out ------------------------------------------------------------------------------

def learn(state: dict, now: datetime) -> set[str]:
    """Take the authors of chosen projects into the circle, remember who pointed to them, and let go of who never did.
    Returns every project that was on a page before today: the page of today may be made again."""
    shown, today = set(), f"{now.astimezone(SHANGHAI):%Y-%m-%d}"
    for path in sorted(PAGES.glob("????-??-??.json")):
        if path.stem >= today:
            break
        projects = json.loads(path.read_text(encoding="utf-8"))["projects"]
        shown |= {project["name"].lower() for project in projects}
        if path.stem <= state["learned"]:
            continue
        for project in projects:
            add_person(state, project["name"].split("/")[0], "project", now)
            for name in project["by"]:
                if person := state["people"].get(name.lower()):
                    person["good"] += 1
        state["learned"] = path.stem
    for key, person in list(state["people"].items()):
        if person["why"] in ("friend", "project") and not person["good"] and person["since"] < day(now, -TRIAL):
            del state["people"][key]
            state["gone"].append(key)
    return shown


def candidates(state: dict, shown: set[str], now: datetime) -> list[dict]:
    """The projects somebody pointed to in the last days, the best supported first."""
    since, found = day(now, -KEEP)[:19], []
    for key, repo in list(state["repos"].items()):
        repo["by"] = {name: at for name, at in repo["by"].items() if at[:19] > since and name.lower() != repo["owner"].lower()}  # not one's own
        repo["threads"] = [thread for thread in repo["threads"] if thread["at"][:19] > since]
        author = state["people"].get(repo["owner"].lower())
        reasons = [WEIGHT[p["why"]] for name in repo["by"] if (p := state["people"].get(name.lower()))]
        if len(repo["threads"]):
            reasons.append(min(1 + len(repo["threads"]) / 2, 3))
        if repo["trending"][:19] > since:
            reasons.append(1)
        if repo["made"][:19] > since and author:
            reasons.append(WEIGHT[author["why"]])
        if not reasons:
            del state["repos"][key]
            continue
        if key in shown or key in state["mine"] or repo["fork"] or repo["archived"] or repo["owner"].lower() == state["me"].lower():
            continue
        age = (now - datetime.fromisoformat(repo["created"])).days
        score = sum(reasons) + (1 if author else 0) + (1.5 if age < 60 else -1.5 if age > 730 else 0)
        found.append(repo | {"score": score, "author": author["why"] if author else None, "by": {name: state["people"][name.lower()]["why"] for name in repo["by"]
                                                                                                if name.lower() in state["people"]}})
    return sorted(found, key=lambda repo: (-repo["score"], -repo["stars"]))[:CANDIDATES]


def load(me: str) -> dict:
    """What earlier runs found. Starts anew for another name; without one it goes on with the last."""
    empty = {"me": me, "seeds": "", "whole": "", "trending": "", "learned": "", "mine": [], "gone": [], "people": {}, "network": {}, "repos": {}, "asked": {}}
    if not STATE.exists():
        return empty
    state = empty | json.loads(STATE.read_text(encoding="utf-8"))
    return state if not me or state["me"].lower() == me.lower() else empty


def run(state: dict, github: Github, now: datetime, say=print, save=lambda state: None) -> list[dict]:
    shown = learn(state, now)
    for step in (seeds, links, trending, new_projects, network, stars):
        try:
            step(state, github, now)
        except Enough:
            pass  # the next run goes on; another step may use another limit
        except (HTTPError, URLError, TimeoutError, ET.ParseError, json.JSONDecodeError) as exc:
            say(f"WARNING: GitHub {step.__name__}: {type(exc).__name__}: {exc}")
        save(state)
    return candidates(state, shown, now)


def main() -> int:
    me = sys.argv[1] if len(sys.argv) == 2 else ""
    if not me and not STATE.exists():
        print(__doc__, file=sys.stderr)
        return 2
    STATE.parent.mkdir(exist_ok=True)
    with open(STATE.with_suffix(".lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0  # the last run is still going
        now, state, github = datetime.now(timezone.utc), load(me), Github()
        save = lambda state: write(STATE, json.dumps(state, ensure_ascii=False))
        found = run(state, github, now, save=save)
        save(state)
        write(OUT, json.dumps({"made": day(now), "projects": found}, ensure_ascii=False))
        people = [p["why"] for p in state["people"].values()]
        waiting = sum(not p["stars"] and not p.get("org") for p in state["people"].values())
        print(f"{day(now)} {len(people)} people ({', '.join(f'{people.count(why)} {why}' for why in WEIGHT)}), {waiting} not read yet, {len(found)} candidates, requests left {github.left}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
