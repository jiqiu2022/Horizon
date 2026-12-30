# 每日新闻网站

在 [Horizon](https://github.com/Thysrael/Horizon) 的基础上，每天自动生成一份中文日报，并发布成网站。

在线阅读：https://news.runtimeforge.de ，每天早上 7 点（上海时间）开始更新。

## 比上游多了什么

| 内容 | 位置 |
|---|---|
| 收录 Linux.do 和 NodeSeek | `run.sh`、`collect_linuxdo.py`、`collect_nodeseek.py` |
| 论坛汇总：从一天的帖子里选出有用的，说同一件事的合成一条 | `local/forum.py` |
| 开源发现：顺着你在 GitHub 上关注和收藏的人找项目 | `collect_github.py`、`local/projects.py` |
| 收录微信公众号 | `collect_wechat.py`、`wechat.txt`、`local/wechat.py` |
| 论坛帖子的评分和写作规则 | [`profiles/cn-forum/`](../profiles/cn-forum/) |
| 网页：一天的内容全在一屏，见[网页](#网页) | `local/board.py`、`board.css`、`board.js`、`*_column.py` |
| 只读的网页容器 | `web/` |
| 支持 OpenCode Go | `local/horizon_go.py` |
| 先读原文再写摘要，转载帖链接到原始出处 | `local/fulltext.py` |
| 更多新闻来源，新闻每天最多 20 条 | `config.example.json` |
| 可信度标注，数字自动和原文核对 | `local/trust.py` |
| 从原文里选图表、截图或实物图，每条最多一张 | `local/pictures.py`、`Dockerfile`、`compose.yml` |

上游的程序代码没有改动。改过的上游文件只有科技新闻的写作规则（[`profiles/tech-news/`](../profiles/tech-news/)），合并上游更新时留意这里的冲突。

## 自己部署一份

需要一台装了 Docker 和 Python 3 的 Linux 服务器，以及一个大模型的 API Key。以下命令都在仓库根目录执行。

**1. 写配置**

```bash
cp daily-site/config.example.json data/config.json
```

```bash
cp .env.example .env
```

示例配置用的是 OpenCode Go，在 `.env` 里加一行 `OPENCODE_API_KEY=你的密钥`。换成别家模型时，改 `data/config.json` 的 `ai` 一节，写法见[配置说明](../docs/configuration.md)。不用的密钥行请删掉或留空。

容器以 uid 10001 运行，要能读 `.env`、能写 `data/`：

```bash
sudo chown 10001 .env data && chmod 640 .env
```

**2. 试跑一次**

```bash
docker compose build && daily-site/run.sh --hours 24
```

成功后，网页在 `data/html/`：`index.html` 是最新一天，`2026-12-29.html` 这样的文件是每一天，`images/` 是配图。

`run.sh` 第一次运行时会在 Horizon 的镜像上加装处理图片用的 Pillow，以后镜像更新了才重装。装不上也照常出日报，只是没有配图。

**3. 每天自动运行**

把下面三行加进 `crontab -e`，路径和 GitHub 用户名换成你自己的。不要「开源发现」就去掉第二行。服务器时区是 UTC 时，23:00 就是上海时间 7:00。

```
*/5 * * * * /usr/bin/python3 /path/to/Horizon/daily-site/collect_nodeseek.py >> /path/to/Horizon/daily-site/logs/nodeseek.log 2>&1
7 * * * * /usr/bin/python3 /path/to/Horizon/daily-site/collect_github.py 你的GitHub用户名 >> /path/to/Horizon/daily-site/logs/github.log 2>&1
0 23 * * * /path/to/Horizon/daily-site/daily.sh
```

NodeSeek 的 RSS 只保留最新 20 帖，所以每 5 分钟收集一次，否则一天的帖子大多会漏掉。Linux.do 可以往回翻页，每天出日报前一次取完，大约 2 分钟。

**4. 发布成网站**

`web/` 里的容器只提供网页，HTTPS 由你自己的反向代理负责。先告诉它反向代理所在的 Docker 网络：

```bash
echo 'PROXY_NETWORK=你的网络名' > daily-site/web/.env
```

```bash
docker compose -f daily-site/web/compose.yml up -d
```

再让反向代理转发到 `daily-site-web:8080`。用 Caddy 的话：

```
news.example.com {
	encode zstd gzip
	reverse_proxy daily-site-web:8080
}
```

`local/board.py` 开头的 `REPO` 是「说明」里的源码链接，请改成你自己的仓库。网页默认不让搜索引擎收录，想被收录就去掉 `web/Caddyfile` 里的 `X-Robots-Tag` 和 `board.py` 里的 `robots` 标签。

## 网页

一天的新闻、Linux.do、NodeSeek 和开源项目都在同一个页面上，每个来源一栏，正文在中间。

- **大屏**：全部标题同时可见，字号自动取能放下的最大值。屏幕太小放不下时，各栏单独滚动。平板是左右两栏，手机是一栏，正文在标题下面展开。
- **天际线**：每条内容是顶上的一根柱子，高度是评分、帖数或星标，和标题前的数字一致。点柱子也能打开那一条。
- **连续阅读**：正文按顺序接在一起，往下滚动时，对应的标题和柱子会亮起来。`J`、`K` 或上下键换一条，左右键换一栏。
- **往期**：点日期旁边的「往期」选一天，页面样子不变。读过的标题会变淡，记录只存在自己的浏览器里。

改了样式后，用下面的命令重新生成所有日期：

```bash
docker compose run --rm -T -v "$PWD/daily-site/local:/local:ro" --entrypoint .venv/bin/python horizon /local/board.py all
```

西文和数字用的是 [Archivo](https://github.com/Omnibus-Type/Archivo)（OFL 许可，见 `local/fonts/OFL.txt`），只留了常用字符，嵌在页面里。

## 新闻从哪里来

- **综合**：Hacker News 热门前 200 条、The Register、Ars Technica、Solidot、Telegram 频道「在花」、Linux.do 前沿快讯。
- **安全和开源**：The Hacker News、LWN.net、Phoronix。
- **论坛**：Linux.do 热门帖、NodeSeek。
- **微信公众号**：看雪学院、黑鸟、机器之心、腾讯技术工程等 36 个，名单在 `wechat.txt`，每天最多 8 条。

Hacker News、Telegram 和只有简介的条目，会先打开链接读完正文再写摘要。Linux.do 的转载帖如果带有原文链接，日报会直接链接到原文，帖子放在「讨论」里。有些网站不允许程序读取，这时只能依据来源给出的简介。

日报一次运行大约 6 到 10 分钟、80 万到 155 万 token，看当天新闻多少，其中公众号约 20 万。论坛汇总同时进行，另用约 90 万 token。想少用一些，可以在 `data/config.json` 里调低 `fetch_top_stories`，或减少 `rss` 来源。

微信公众号没有 RSS，这里用的是 [Wechat2RSS](https://wechat2rss.xlab.app) 免费公开的 RSS。要增减公众号，改 `wechat.txt`：从[它的列表](https://wechat2rss.xlab.app/list/all)里复制名称和地址，一行一个。列表里没有的公众号可以[请它收录](https://github.com/ttttmr/Wechat2RSS/issues)。文章常常发布一天后才出现在那里，所以 `collect_wechat.py` 会记住读过哪些，晚到的也不会漏。日报只写摘要，并链接到公众号原文。

## 开源发现怎么来的

「开源发现」每天从一百来个候选项目里选出最多 16 个，介绍各自能做什么、有什么条件和限制。

候选项目来自一个会自己扩大的圈子：

- **起点**：你在 GitHub 上关注的人，和你收藏过的项目的作者。
- **扩大**：至少 3 个你关注的人都关注了某人，他就加入。项目登上页面后，作者也加入。
- **缩小**：后来加入的人如果两个月都没有带来登上页面的项目，就退出，不再加入。

圈里的人最近 4 天收藏的项目、两周内新发布的项目，加上 Linux.do 帖子里链接的项目和 [GitHub 热榜](https://github.com/mshibanami/GitHubTrendingRSS)，按「谁推荐的、有几个人推荐」排序。你已经收藏的和以前登过的不再出现。然后由 AI 从中挑选，读过项目说明再写介绍。它没有试用过项目，也没有检查代码。

`collect_github.py` 每小时运行一次。GitHub 对没有登录的程序每小时只回答 60 次，所以每次只读一部分人，圈子有六百多人时，第一轮大约要 12 小时，之后每人每 1 到 3 天读一次。想快一些，可以在 crontab 里设置 `GITHUB_TOKEN`，用不带任何权限的 token 就够。名单和进度存在 `state/github.json`，不会公开；页面上会写出是谁收藏了某个项目，这在 GitHub 上本来就是公开的。

每天大约用 5 万 token，用的模型和论坛汇总在 OpenCode Go 上的一样。

## 论坛汇总怎么来的

论坛汇总从过去 24 小时的两三千个帖子里，选出值得知道的事，每件事只写一次。两个论坛各占一块，各有侧重：

- **Linux.do**，最多 20 条：AI 动态、AI 羊毛，以及破甲、逆向和安全。
- **NodeSeek**，最多 16 条：值得买的线路和服务器，以及商家的变化。

两边都在说的事只出现一次：和服务器有关的放 NodeSeek，其余放 Linux.do。读取的是 Linux.do 所有版块，以及 NodeSeek 除「交易」和「拼车」以外的版块。

1. **筛选**：AI 给每个帖子选一个分类，写一句要点，再判断它对没逛论坛的人有没有用。闲聊、个人经历、广告、抽奖和邀请码到此为止。求助帖不会单独入选，但会用来看出有多少人遇到同一个问题。
2. **归并**：找出多个帖子在说的同一件事，合成一条，再重读一遍，去掉不相关的。
3. **挑选**：由一个模型充当编辑，按论坛各看一遍全部候选，把读者会觉得重复的再并到一起，然后按这个论坛的侧重点挑选。它也会看上一期，说过的事没有新进展就不再收。选完再整体查一次重复。
4. **写作**：重读入选的帖子，写出价格、条件、期限、做法这类具体内容。读完发现没有内容的，直接去掉。

用 OpenCode Go 时，挑选交给 Kimi K3.2 Flash，合并、复核和写作交给 Muse Ember 1.1，其余用 `data/config.json` 里的模型。它们不可用，或用的是别家服务时，全部由配置里的模型完成。对应的设置是 `local/forum.py` 里的 `EDITORS` 和 `JUDGES`。

论坛汇总也可以单独用 OpenAI，日报不受影响：在 `.env` 里加一行 `FORUM_OPENAI_API_KEY=你的密钥`，删掉这行就恢复原样。这时挑选交给 GPT-6.1 Terra，其余交给 GPT-6 Luna，按 2026 年 12 月的价格每次约 0.17 美元。OpenAI 出错，或 10 分钟还没做完时，当天的汇总改由上面的模型重做。

| 分类 | 内容 |
|---|---|
| AI 羊毛 | 现在谁都能领的 AI 额度、会员、试用和折扣 |
| AI 动态 | 新模型、价格、额度、故障、降智、封号和付款规则 |
| 破甲 | 哪个模型的限制还能不能绕过、厂商怎么收紧、无审查模型 |
| 经验教程 | 可以照着做的方法、对比和实测 |
| 工具项目 | 能直接用的程序、网站和开源项目 |
| 逆向 | 拆解应用、协议、固件和 AI 客户端，手机越狱，相关工具 |
| 安全 | 漏洞和补丁、入侵、数据或密钥泄露、木马、投毒 |
| 新闻资讯 | AI 以外的公司、产品、政策和数码消息 |
| 预警避坑 | 诈骗、跑路、数据丢失、产品里的坑 |
| 线路与机器 | 能买到的服务器和线路：套餐、价格、补货、测评 |
| 商家与网络 | 商家和网络的变化：涨价、改规则、故障、停业 |
| 其他羊毛 | 流量套餐、游戏、云服务等优惠 |

每个论坛收多少条、侧重什么、哪些分类排在前面，都在 `local/forum.py` 的 `FORUMS` 里改。分类在 `CATEGORIES` 里改，不收的类型在 `SKIPPED` 里，论坛黑话的对照表是 `SLANG`。没入选的帖子不上网页，但会和分类一起在 `data/forum/` 里保留 30 天，方便检查漏了什么。邀请码、兑换码、密钥和联系方式不会出现在正文里。逆向、安全和破甲只写涉及什么产品或模型、有什么结论、受影响的人该怎么办，不写具体做法，想细看可以点进原帖。

Linux.do 只取 `robots.txt` 允许的「最新帖子」列表，每页之间停 2.5 秒，也不打开单个帖子，所以概要依据的是首帖和标题，不含回复。NodeSeek 用它公开的 RSS，里面只有每个帖子开头的一百多个字，所以机器测评只能写到商家、价格和线路，跑分结果要点进原帖看。

## 可信度标注是什么意思

标注说明一条消息是谁说的、有没有别处印证。它不是打分，也不保证内容正确。

| 标注 | 含义 |
|---|---|
| 多方印证 | 至少两个互相独立的人或机构各自给出了依据，展开后会列出名字 |
| 当事方发布 | 公司、项目或作者自己发布的消息，效果和评价也是它自己的说法 |
| 第三方披露 | 研究者、安全公司等外部人士自己的发现，没有查到别处印证 |
| 媒体报道 | 媒体的报道，展开后会写明它依据的是谁 |
| 网友自述 | 论坛帖子，没有核实 |
| 尚未证实 | 原文自己就说是传闻、泄露，或只引用匿名人士 |
| 说法有争议 | 当事方否认，或来源之间互相矛盾 |

标注由 AI 判断，但它必须摘出对方的原话，程序会检查这句话和这个名字确实出现在那个网页上，再复核一次各方是否独立。只是转述别人的网站不算印证。拿不准时会少标，所以没有「多方印证」不代表消息不可靠。

文中的数字由程序和原文核对。对不上时让 AI 改一次，还对不上就在「可信度」里写明是哪个数字。测试中，三位以上的数字改错一位，约九成能发现；个位数容易碰巧在原文别处出现，漏掉的较多。

## 配图怎么选

大多数新闻没有配图。只有原文里的图能补充文字说不清的内容时才放，每条最多一张：

- **会用**：数据图表和原理图、软件或网页截图、设备和现场的实物照片。
- **不用**：商标、封面、宣传图、插画、AI 生成的图、广告、人物照片，以及带二维码、邀请码或个人信息的图。
- **新闻网站的照片不用**，因为版权多半属于图片社，只取它们的图表和截图。判断不了原文是谁写的时候，也按新闻网站处理。

程序先按尺寸和文件名去掉图标、头像之类，再由 AI 看图挑选并写一句图说。图说里如果出现原文没有的数字，就只写「图表」或「截图」。

图片缩小后存在自己的服务器上，读者的浏览器不会访问来源网站，拍摄地点等隐藏信息也会去掉。每张图都写明来源并链接到原文。

要撤下某张图，删掉 `data/html/images/` 里的文件，再重新生成那天的网页，图和图说会一起消失。日期换成那一天的：

```bash
docker compose run --rm -T -v "$PWD/daily-site/local:/local:ro" --entrypoint .venv/bin/python horizon /local/board.py 2026-12-29
```

## 出问题时看哪里

- 每天的运行日志：`daily-site/logs/daily-日期.log`，保留 30 天。其中 `Read the full text of X of Y linked pages` 是读到原文的数量，`Credibility` 是各种标注的条数，`Pictures` 是有配图的条数。
- 论坛汇总的日志也在里面，以 `Forum:` 开头。它和日报同时生成，失败时其他内容照常发布，那两栏会写明没有生成。
- 开源发现的日志同样在里面，以 `Projects:` 开头。收集候选的日志是 `daily-site/logs/github.log`，每小时一行，写着圈子的人数和候选数。
- 公众号的日志以 `WeChat:` 开头，会写明有几个读不了。
- NodeSeek 收集日志：`daily-site/logs/nodeseek.log`，没有内容就是正常。`GAP` 表示那 5 分钟里新帖超过 20 个，漏掉了一部分。
- 某一项生成失败时，页面上那一栏会写明没有生成，其他栏照常更新。全部失败时，网站停在上一天。

## 维护

`main` 分支就是线上运行的版本。改动先跑测试（没有 Pillow 时会跳过处理图片的几项）：

```bash
uv run --locked --extra dev --with pillow==13.0.0 pytest
```

跟进上游更新：

```bash
git fetch upstream && git merge upstream/main
```

第一次需要先执行 `git remote add upstream https://github.com/Thysrael/Horizon.git`。合并后跑测试，再在服务器上试跑一次，然后推送。Horizon 本身的问题请提给上游，好处是所有人都能用上。

## 内容说明

摘要由 AI 撰写，可能有错，每条都附有原文链接。原文和配图的版权归作者和来源网站所有。如果你是作者，希望更正或撤下某条内容或图片，请提 [issue](https://github.com/jiqiu2022/Horizon/issues)。

代码沿用上游的 [MIT 许可证](../LICENSE)，感谢 Thysrael 和 Horizon 的所有贡献者。
