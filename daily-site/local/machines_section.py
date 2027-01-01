"""The machines NodeSeek is watching and the lines to choose from, as parts of its section on the page, see board.py.

The machines and the tests come from data/machines/YYYY-MM-DD.json (written by machines.py). What is said about the lines
and addresses was checked in January 2027 against the registries (RIPEstat, PeeringDB) and several guides.
"""
import html
from statistics import median

from lines import CARRIERS, GOOD, PLAIN, evening  # next to this file, like the others
from parts import article, link

POSTS = 10  # listed per machine
HEAVY = 5  # percent lost: more than this is felt
ACTS = {"offer": "上新", "test": "测", "news": "消息", "ask": "问", "talk": "聊", "want": "收", "sell": "出"}
TOOL = "https://github.com/ibsgss/TcpQuality"
STOCK = {  # the hosts whose stock vpsrestock.com checks every few minutes
    "搬瓦工": "bandwagonhost", "DMIT": "dmit", "VMISS": "vmiss", "绿云": "greencloudvps", "V.PS": "xtom", "ByteVirt": "bytevirt", "ZgoCloud": "zgocloud",
    "HostDare": "hostdare", "GoMami": "gomami", "Akile": "akilecloud", "咸鱼云": "saltyfish", "ZoroCloud": "zorocloud", "六六云": "666clouds", "AkkoCloud": "akkocloud",
    "RFCHost": "rfchost", "GigsGigsCloud": "gigsgigscloud", "斯巴达": "spartanhost", "魔方云": "cubecloud", "BuyVM": "buyvm", "DigitalVirt": "digitalvirt", "PPFlight": "ppflight"}

# For each carrier what to take, and how to tell its lines apart.
LINES = {
    "电信": ("想晚上也稳，选 CN2 GIA。家里宽带默认走 163，人最多，晚上 8 点到 11 点最容易丢包。", {
        "CN2 GIA": "电信的精品网（AS4809）。路由进了国内仍是 59.43 开头的地址，不和 163 挤，最稳也最贵。",
        "CN2 GT": "只有国外那段走 CN2，刚进国内就转到 202.97，也就是 163，晚上跟着一起堵。",
        "163": "电信默认的骨干网（AS4134），路由里只有 202.97 开头的地址。",
        "CTGNet": "电信国际公司的网（AS23764），只管国外那段。进国内后走 59.43 还是 202.97，决定它算 GIA 还是 GT。"}),
    "联通": ("选 9929。默认的 4837 平时也不差，晚上好不好要看机房。", {
        "9929": "联通的精品网（AS9929），也叫 CUII、A 网，用的人少。路由里是 218.105 或 210.51 开头的地址。",
        "4837": "联通默认的骨干网（AS4837），也叫 169。路由里是 219.158 开头的地址。",
        "10099": "联通国际公司的网（AS10099），只管国外那段。进国内后接 9929 还是 4837，才决定好坏。"}),
    "移动": ("选 CMIN2。默认的 CMI 离得近时也不差，比如香港、日本。", {
        "CMIN2": "移动的国际精品网（AS58807）。",
        "CMI": "移动默认的国际网（AS58453）。两张网的地址混在一起，都有 223.119、223.120 开头的，只能看 AS 号来分。"})}
ADDRESSES = {
    "家宽": "运营商分给家庭宽带的地址，最像真人在用，也最贵。有的其实是公司用的商业宽带，多查几个 IP 库再信。",
    "双 ISP": "地址在机房里，但 IP 库把网段和公司都标成宽带运营商。",
    "原生": "登记的国家和机房一致，看视频、用 AI 时不容易认错地区。不一致的叫广播 IP。"}
WORDS = """<ul><li><b>三网优化</b>：三家宽带回国都走了优化线路。不一定都是精品网，要看有没有写 CN2 GIA、9929、CMIN2。</li>
<li><b>软银、IIJ、NTT</b>：日本的运营商，不是回国线路。回国多半还是接到 163、4837 和 CMI，晚上好不好看实测。</li>
<li><b>BGP</b>：同时接了几家运营商，自动选路。只写 BGP 的，回国多半走普通线路。</li>
<li><b>IEPL、IPLC</b>：运营商的跨境专线，不经过公网出口，晚上也稳。按流量卖，同样的流量贵得多。</li>
<li><b>IX</b>：本意是互联网交换中心，这里指借它出境的线路。家里的宽带连不上，要先有一台指定的国内云服务器中转，也就是“前置”。</li></ul>"""
TESTING = """<ul><li><b>看回程</b>：回程是服务器发到你家的那段路，下载和看视频都靠它。在自己电脑上 tracert 看到的是去程，两个方向可能不是一条线。</li>
<li><b>看 AS 号</b>：在服务器上运行 <code>nexttrace 你家的公网 IP</code>，看经过哪张网。电信宽带就测电信的地址，才看得出是不是 GIA。</li>
<li><b>晚上 8 点到 11 点测</b>：丢包 2% 以内算正常，超过 5% 就能感觉到卡。</li>
<li><b>用大包测</b>：下载用的是大包。有的线路小包一个不丢，大包丢三成，所以这里列的都是大包的丢包。</li></ul>"""


def lost(percent: int) -> str:
    return f"<i class=doubt>{percent}%</i>" if percent > HEAVY else f"{percent}%"


def strong(line: str) -> str:
    """The best line of a carrier stands out."""
    return f"<b>{html.escape(line)}</b>" if line in GOOD else html.escape(line)


def lines_html(machine: dict) -> str:
    """What was measured for each carrier, or else what the host says."""
    if report := machine["lines"]:
        cells = [(carrier, strong(seen["line"]), f"{seen['ms']} ms", f"丢 {lost(seen['loss'])}") for carrier in CARRIERS if (seen := report.get(carrier))]
    elif machine["line"]:
        cells = [("线路", html.escape(machine["line"]), "还没看到实测")]
    else:
        return ""
    return '<dl class="lines">' + "".join(f"<div><dt>{name}</dt>{''.join(f'<dd>{cell}</dd>' for cell in rest)}</div>" for name, *rest in cells) + "</dl>"


def when(report: dict) -> str:
    at, count = report["at"], report["count"]
    return f"{int(at[5:7])}月{int(at[8:10])}日{'晚上' if evening(at) else '白天'}实测" + (f"，{count} 份报告取中间值" if count > 1 else "")


def extra(machine: dict) -> str:
    low, high = machine["extra"] or (0, 0)
    return "" if not high else f"，加价 ¥{low}" if low == high else f"，加价 ¥{low} 到 {high}"


def machine_html(machine: dict) -> str:
    report, posts = machine["lines"], machine["posts"]
    facts = [f"{machine['want']} 人想收{extra(machine)}" if machine["want"] else "", f"{machine['sell']} 人在出" if machine["sell"] else "",
             f"7 天里 {machine['week']} 人关注" if machine["week"] > machine["people"] else "", when(report) if report else ""]
    price = f" <small>{html.escape(machine['price'])}</small>" if machine["price"] else ""
    listed = "".join(f"<li>{link(post['url'], post['title'])} <small>{ACTS[post['act']]}</small></li>" for post in posts[:POSTS])
    if len(posts) > POSTS:
        listed += f"<li>还有 {len(posts) - POSTS} 个帖子</li>"
    ways = [link(report["url"], "测试报告") if report else "", link(f"https://vpsrestock.com/{STOCK[machine['host']]}/", "有没有货") if machine["host"] in STOCK else ""]
    return article(f"<span>{link(posts[0]['url'], machine['host'] + ' ' + machine['name'])}{price}</span><b>{machine['people']} 人</b>",
                   (f'<div class="lead"><p>{html.escape(machine["text"])}</p></div>' if machine["text"] else "") + lines_html(machine), facts,
                   f"<ul>{listed}</ul>" + (f'<p class="ways">{"".join(ways)}</p>' if any(ways) else ""), f"{len(posts)} 个帖子", level=4)


def mentioned(words, topics: dict[str, int]) -> list[str]:
    """How many people write about each of them, the most popular first."""
    found = sorted((word for word in words if topics.get(word)), key=lambda word: -topics[word])
    return [f"{topics[word]} 人提到{' ' if word[0].isascii() else ''}{word}" for word in found]


def explained(words: dict[str, str]) -> str:
    return "<ul>" + "".join(f"<li><b>{word}</b>：{what}</li>" for word, what in words.items()) + "</ul>"


def carrier_html(carrier: str, rows: list[dict], topics: dict[str, int]) -> str:
    """The lines of one carrier as they were measured, and folded up how to tell them apart."""
    lead, known = LINES[carrier]
    order = [*GOOD, *PLAIN]
    rows = sorted(rows, key=lambda row: order.index(row["line"]) if row["line"] in order else len(order))
    cells = "".join(f"<tr><th>{strong(row['line'])}</th><td>{len(row['tests'])} 台</td><td>{lost(round(median(test['loss'] for test in row['tests'])))}</td>"
                    f"<td>{lost(max(test['loss'] for test in row['tests']))}</td></tr>" for row in rows if row["line"] in known or len(row["tests"]) > 1)
    table = f"<table><tr><th>线路</th><th>测过</th><th>一般丢包</th><th>最差一台</th></tr>{cells}</table>" if cells else ""
    tested = "".join(f"<li><b>{html.escape(row['line'])}</b>：" + "、".join(f"{link(test['url'], test['machine'])} {lost(test['loss'])}" for test in sorted(row["tests"], key=lambda test: test["loss"])) + "</li>"
                     for row in rows)
    return article(f"{carrier}宽带", f'<div class="lead"><p>{lead}</p></div>{table}', mentioned(known, topics),
                   explained(known) + (f"<h5>测过的机器</h5><ul>{tested}</ul>" if tested else ""), "怎么分辨，测了哪些机器", level=4)


def groups(data: dict) -> list[tuple[str, str, list[str]]]:
    """Two parts of the section: the machines, and the lines."""
    hosts = "、".join(f"{html.escape(host)} {count} 人" for host, count in data["hosts"].items())
    reports = len({test["url"] for rows in data["lines"].values() for row in rows for test in row["tests"]})
    return [
        ("大家在盯的机器", f"按一天里有多少人发帖在聊、在测、想收来排，卖家不算。商家合计：{hosts}。", [machine_html(machine) for machine in data["machines"]]),
        ("该选哪条线", f"丢包来自最近 7 天网友用 {link(TOOL, 'TcpQuality')} 测的 {reports} 台机器，有晚上的结果就只看晚上。", [
            *(carrier_html(carrier, data["lines"][carrier], data["topics"]) for carrier in CARRIERS),
            article("IP 选哪种", '<div class="lead"><p>线路决定快慢，IP 决定网站怎么看你，要分开挑。</p></div>', mentioned(ADDRESSES, data["topics"]), explained(ADDRESSES), "分别是什么", level=4),
            article("看懂商家的说法", '<div class="lead"><p>只写“优化”或“BGP”的，不代表走精品网。</p></div>', mentioned(("三网优化", "软银", "专线"), data["topics"]), WORDS, "分别是什么", level=4),
            article("买到手先测一遍", '<div class="lead"><p>看回程，不看去程。晚上测，白天的不算数。</p></div>', [], TESTING, "怎么测，怎么看结果", level=4)])]
