<div align="center">

<img src="https://gcore.jsdelivr.net/gh/chshch1/Csc-TV@main/logo/%E6%B2%B3%E5%8C%97%E5%8D%AB%E8%A7%86.png" width="76" alt="河北卫视" />

# 台标库 · Csc-TV

<p align="center">
  <strong>河北联通 IPTV 组播源 + 多路上游订阅 → 自动生成的 m3u 播放列表</strong>
</p>

<p align="center">
  <a href="#-订阅地址">
    <img src="https://img.shields.io/badge/hb.m3u-m3u-4A5496?style=flat" alt="hb" />
  </a>
  <a href="#-订阅地址">
    <img src="https://img.shields.io/badge/fy.m3u-m3u-2E8B57?style=flat" alt="fy" />
  </a>
  <a href="#-订阅地址">
    <img src="https://img.shields.io/badge/cj.m3u-m3u-C0392B?style=flat" alt="cj" />
  </a>
  <a href="#-目录结构">
    <img src="https://img.shields.io/badge/Logos-logo-3DDC84?style=flat" alt="Logos" />
  </a>
  <a href="#-台标规则数据化">
    <img src="https://img.shields.io/badge/Rules-JSON-E8A33D?style=flat" alt="Rules" />
  </a>
  <a href="#-许可证">
    <img src="https://img.shields.io/badge/License-Personal%20Use%20Only-9AA5B1?style=flat" alt="License" />
  </a>
</p>

</div>

---

## 📖 项目简介

**台标库（Csc-TV）** 是一个「只改一个文本文件、其余全自动」的 IPTV 列表仓库，现在维护 **三份** 列表：

| 列表 | 来源 | 更新方式 |
| :--- | :--- | :--- |
| `hb.m3u` | 河北联通 UDP 组播源（手改 `udp`） | 改列表立即重算 + 海纳思定时任务，产物走 artifact 不入库 |
| `fy.m3u` | 上游订阅（feiyang 线路，地址在 Secret 里） | 同上，产物走 artifact 不入库 |
| `cj.m3u` | 联通 / 咪咕 / 酒店 三路上游订阅合并 | 同上，产物走 artifact 不入库 |

> 各列表的条数以**文件头部统计注释**为准（上游波动大，不写死在文档里）。条数护栏已全部关闭，上游给多少就写多少。
> 时间说明：两个库的 `schedule` 已全部删除（实测 GitHub 在该库不投递，`08:47 / 12:47` 两档当天均为 0 次运行）。现在唯一入口是**海纳思上的 `gh_dispatch.py`**：按本机 crontab（或手动执行）依次 `workflow_dispatch` 三个工作流——EPG → 三份列表 → 台标补齐，跑完再把 hb/fy/cj 拉回 `/var/www/html` 并发企业微信群通知。push 改动脚本或工作流时也会即时跑一轮。

三份列表共用**同一套台标规则**。规则不写在代码里：人工维护的规则总表放在 `bm_bend.json`（`alias` / `regex` / `contains` / `group` / `fallback`）；上游别名收敛表由 `laqu_bm_bd.py` 自动刷新到 `bm_yuan.json`。`laqu_fyang.py` 和 `laqu_caiji.py` 直接 `import laqu_hebei` 复用同一套 `resolve()`，规则只有一份实现。

组播地址改写成 udpxy 单播代理（`http://<udpxy>:4022/udp/...`），手机、电视盒子、电脑播放器都能播；台标走 jsDelivr CDN，中文文件名做百分号编码，严格解析器也不出错。

```text
udp  ──▶  laqu_hebei.py  ──▶  hb.m3u  ──▶  播放器订阅
   （手改）   ↑ bm_bend.json + bm_yuan.json   （Actions 自动跑）

上游订阅(3路) ──▶  laqu_caiji.py  ──▶  cj.m3u
上游订阅(1路) ──▶  laqu_fyang.py  ──▶  fy.m3u
                        ↑ 共用 laqu_hebei.resolve()

上游别名页 / 镜像 ──▶ laqu_bm_bd.py ──▶ bm_yuan.json
```

三个抓取脚本写完后都会就地做一次**失效链接探测**，不再有单独的过滤脚本；其中 `laqu_hebei.py` 对「央视频道」「卫视频道」「高清频道」「河北频道」四组（123 条）整组免测，其余分组照常剔除。

**EPG 由本仓统一提供**：三份列表给每个频道写 `tvg-id`（值 = 别名表标准名过 `canon()`），头部带 `x-tvg-url`，固定指向 `https://gcore.jsdelivr.net/gh/chshch1/Csc-TV@main/epg/epg.xml.gz`，并在末尾追加唯一 query `?v=YYYYMMDD-hb|fy|cj`，按北京时间每天换代、三份各不相同；播放器按 URL 记账，地址一变就重新下节目单，用来绕开客户端把旧 EPG 缓存住的问题；同一天内多次构建保持同一个值，想要每次构建都变就给工作流加环境变量 `EPG_STAMP`；gz 版体积小、国内可达；jsDelivr 对 `@main` 有 12 小时缓存，由本仓 `laqu_epg.yml` 每次提交后调 purge 刷掉；112114 + fanmingming 两源合并，同频道择一源不混时间轴，由 `build_epg.py` 随海纳思的定时调度生成一轮。

---

## 🌐 订阅地址

**三份 m3u 不入库**，仓库里没有 `hb.m3u` / `fy.m3u` / `cj.m3u`。每轮 Actions 生成后作为 artifact 上传（名称 `lists`，保留 30 天），由海纳思上的 `gh_dispatch.py` 带 PAT 取回：

```text
GET https://api.github.com/repos/chshch1/Csc-TV/actions/artifacts?name=lists
GET https://api.github.com/repos/chshch1/Csc-TV/actions/artifacts/<id>/zip
```

**`laqu_epg.yml` 与 `laqu_logo.yml` 也读这份 artifact**：两个工作流各多一步「取三份列表」，下载解压到临时目录后用 `build_epg.py --lists` / `sync_icons.py --lists` 传入——列表不入库，`raw.githubusercontent.com` 那条路现在会 404。

同库读自己的 artifact 用自带的 `GITHUB_TOKEN` 就够，但 `permissions` 里要显式写 `actions: read`（一旦写了 `permissions` 块，默认权限会被收窄）。不需要额外 Secret，也不需要细粒度 token。

拉到 `/var/www/html` 之后，播放器订阅海纳思的本地 HTTP：

```text
http://<海纳思地址>/hb.m3u
http://<海纳思地址>/fy.m3u
http://<海纳思地址>/cj.m3u
```

> **为什么不入库**：`fy.m3u` 每条地址都带上游账号的 `userid` 与签名，`hb.m3u` 每行都是自家 udpxy 代理地址，`cj.m3u` 是几千个上游线路——提交进公开仓库等于把线路和凭证一起交出去。列表只走 artifact，仓库里只留脚本与规则表。
>
> 台标也在本仓：PNG 放在 `logo/`，走 `https://gcore.jsdelivr.net/gh/chshch1/Csc-TV@main/logo/<文件名>.png`。

---

## ✨ 功能

### 组播转单播（hb.m3u）

- 逐行解析 `分组名,#genre#` + `频道名,rtp://地址:端口`，空行与 `#` 注释自动跳过，兼容 UTF-8 BOM。
- `rtp://` / `udp://` 统一改写为 `--prefix` 指定的 udpxy 地址；缺省取环境变量 `UDP_PREFIX`（Actions 里来自 Secret，仓库不落明文）。
- 同名频道有多个组播地址时，两条都按原名输出，不加 `(线路2)` 之类的后缀；`tvg-name` 与显示名完全一致。

### 上游订阅转存（fy.m3u）

- 只从 Secret `FY_M3U_URL` 读上游地址，代码里不含任何凭证。
- 抓完自动做三件事：**分组改名排序 / 频道名清理 / 台标按 heb 规则重配**（详见「fy.m3u 规则」）。
- 台标匹配键优先取上游 `tvg-name`；`tvg-name` 缺失时才退回逗号后的显示名。显示名本身仍独立保留，不反写回 `tvg-name`。
- 默认**保留**频道地址里的 `userid` / `sign` / `auth_token`——实测去掉这些参数会有线路播不了，只有确定上游不校验时才加 `--strip-credentials`。

### 三源合并（cj.m3u）

- 拉 `?iptv=txt`、`?migu=txt`、`?hotel=txt` 三路上游纯文本订阅，各自给分组加来源前缀（联通 / 咪咕 / 酒店）。
- 按固定顺序合并成一份 `cj.m3u`，同组内保持上游原顺序；头部只写总条数，来源明细只打印在日志里（因为探测剔除后各来源条数会变）。
- 三个上游地址本身不带凭证，只共享一个基址：基址从环境变量 `CJ_BASE` 取（Actions 里来自 Secret `CJ_BASE`），仓库里只留 `/sub?iptv=txt` 这类路径。
- 条数护栏已全部关闭，上游给多少写多少，不再因骤降保留旧文件；各常量的含义、当前值和恢复方法见「cj.m3u 规则 → 条数护栏现状」。

### 台标自动匹配

八级链式匹配，前一级命中就停（三份列表共用同一份 `resolve()`）：

- 先查本仓 `logo/` 的同名 PNG，再去掉 `4K / 4K高清 / 高清 / 普清 / 超清 / 标清` 后缀重查。
- 然后走规则：`alias` 精确别名 → 上游别名表 → `regex` 正则别名 → `contains` 地市名 → `group` 分组兜底。
- 仍无则落 `fallback`（`暂无图标v2.png`）。
- **台标只从本仓 `logo/` 出**：上游 m3u 自带的 `tvg-logo`、以及上游 `iconList_default` 里的图标，一律不用，全部落 `fallback`。

### 失效链接剔除

- **`hb` 的「央视频道」「卫视频道」「高清频道」「河北频道」四组整组免测**（`laqu_hebei.py` 的 `PROTECT_GROUPS`）。这四组合计 123 条（25 / 41 / 21 / 36），是本地组播的骨干台，大多只有一个源，公网 runner 上偶尔一次探不到，整个台就会被抹掉；而它们恰恰是最不该消失的。其余分组（县级高清 / 县级普清 / 特色 / 经典 / 测试，共 201 条）照常剔除，那些组里失效的多是真停播。
- 想整轮都不探测加 `--skip-filter`（产物为上游全量）。
- 探测只测 `http/https`，`udp/rtp` 不参与：16 并发初筛 + 8 并发复核，**两轮都失效才删**。
- 失效占比超过阈值（fy 30 %，cj 50 %）时判为探测端网络受限，这一轮一条不删，写回的文件与原来一致。
- 删完后同步改写头部统计，并在日志里逐条打印被删频道，标注「确认失效」（连接被拒 / 404 / 410 / 503）还是「存疑超时」，便于区分真死与探测端抖动。

### 别名表自动刷新

- 112114 的别名收敛表不再手抄，`laqu_bm_bd.py` 每轮作业先跑一次，三级取材降级：官方别名页 → 上游镜像 `ku9/alias.json` → 保留现有 `bm_yuan.json` 不动。
- 只保留「目标在 logo 里真实存在」的条目，从源头杜绝把台标指向不存在的文件。
- 条数骤降超过 20% 时判为上游抖动，不覆盖；噪声别名（单字符、`1`/`aa` 这类短串）和 `001` 编号前缀会被滤掉。

### 自动重算

- 改完 `udp` 提交，Actions 跑脚本、比对 `hb.m3u`，有变化才提交。
- 订阅类列表由海纳思定时触发拉取，内容没变化就跳过提交，不堆噪音。
- 输出头部带一行统计注释：频道总数 / 有台标 / 无台标 / 当前地址前缀。

### 本地可复现

- 脚本只依赖 Python 3 标准库，无第三方包。
- `--prefix`、`--repo-base`、`--src`、`--out`、`--rules`、`--no-upstream-alias`、`--skip-filter` 全部可命令行覆盖。
- 没网也能跑：本地 `logo/` 里有 PNG 就直接用，一个都没有才依次尝试 git trees 接口、`keep.txt`，再不行落 `fallback`，不会崩。

---

## 🧩 台标匹配规则

八级，前一级命中即停（实现见 `laqu_hebei.resolve()`，规则数据见 `bm_bend.json`）：

| 优先级 | 规则 | 命中示例 | 落到哪个 PNG |
| :---: | :--- | :--- | :--- |
| 1 | 本仓同名 | `CCTV5` | `CCTV5.png` |
| 2 | 同名（去清晰度后缀） | `CCTV164K` | `CCTV16.png` |
| 3 | `alias` 精确别名 | `睛彩河北` | `河北睛彩.png` |
| 4 | 上游别名表 | `CCTV5P` | `CCTV5+.png` |
| 5 | `regex` 正则别名 | `美丽河北01…26` | `河北文旅慢直播.png` |
| 6 | 频道名包含地市名 | `邯郸科技教育` | `邯郸.png` |
| 7 | `group` 分组兜底 | `唐县综合`（县级高清） | `河北县级高清.png` |
| 8 | `fallback` 最终兜底 | `动漫频道` | `暂无图标v2.png` |

地市名清单（11 个，包含即匹配）：

```text
石家庄  沧州  秦皇岛  唐山  保定  廊坊  邯郸  邢台  衡水  张家口  承德
```

例外：`承德县` 不算作承德市台——`承德县电视` 落到县级高清兜底（`河北县级高清.png`），`承德新闻综合`、`承德旅游文化` 仍用 `承德.png`。这个例外词写在 `bm_bend.json` 的 `contains[].exclude` 里。

`alias` 别名表（`bm_bend.json` 人工维护）覆盖：

| 频道名 | 台标 |
| :--- | :--- |
| `睛彩河北` | `河北睛彩.png` |
| `聚鲨环球` | `聚鲨环球精选.png` |
| `九屏直播` | `河北九屏直播.png` |
| `测试专用` | `河北测试.png` |
| `CETV早期教育` | `CETV3.png` |
| `CGTN英文记录` | `CGTN纪录.png` |
| `中国农林卫视` | `农林卫视.png` |
| `cctv5p` | `CCTV5+.png` |
| `cctv4k` | `CCTV4K.png` |
| `cctv8k` | `CCTV8K.png` |
| `cctv164k` | `CCTV16.png` |
| `cgtnar` / `cgtnalby` | `CGTN阿拉伯语.png` |
| `cgtnfr` / `cgtnfrench` | `CGTN法语.png` |
| `cgtnru` | `CGTN俄语.png` |
| `cgtnsp` | `CGTN西班牙语.png` |
| `cgtndoc` / `cgtn外语纪录` | `CGTN纪录.png` |
| `cgtnen` | `CGTN.png` |

`regex` 别名表：

| 正则 | 台标 |
| :--- | :--- |
| `^临时直播0?\d+$` | `河北临时直播.png` |
| `^美丽河北.*$` | `河北文旅慢直播.png` |
| `^熊猫频道\s*\d*\s*(高清|超清|标清)?$` | `熊猫.png` |

> 注意：`CETV早期教育` 通过 `alias` 指向 `CETV3.png`；logo 目录同时保留 `CETV早期教育.png`，作为未命中别名时的同名兜底。

---

## 🧱 台标规则数据化

台标匹配以前全部硬编码在 `laqu_hebei.py` 里，改一条规则要动代码、还要小心别碰坏另外两份列表。现在拆成三层：

| 文件 | 角色 | 谁维护 |
| :--- | :--- | :--- |
| `bm_bend.json` | 唯一规则来源：`alias` / `regex` / `contains` / `group` / `fallback` | 手改 |
| `bm_yuan.json` | 上游别名收敛表：归一化别名 → 标准频道名 | `laqu_bm_bd.py` 自动生成 |
| `laqu_hebei.py` | 查表执行器 + 规则自检 | 代码 |

**哪些能数据化、哪些不能**，边界很明确：

- 能数据化：「名字 → 固定名字」的映射。`alias`（频道名 → 目标台标）、`regex`（模式 → 固定名）、`contains`（子串 → 固定名）、`group`（分组名 → 固定名）都是这一类，加规则不用改代码。
- 不能数据化：「去后缀再查同名」这种**算子**（`CLEAR_SUFFIX` 正则仍留在代码里），以及「同名 PNG」这类**索引**——它们不是规则，是数据源。

**规则自检**：每次生成会先校验一遍，问题直接打出来而不是静默落兜底——

- `regex` 能否编译；
- `alias` / `contains` / `group` / `fallback` 的目标名是否真在 logo 里；
- `alias` 归一化后是否重复键。

---

## 📊 fy.m3u 规则

### 分组改名与输出顺序

| 上游分组 | 输出分组 |
| :--- | :--- |
| 央视-MCP | 稳定央视 |
| 卫视-MCP | 稳定卫视 |
| 央视 | 央视频道 |
| 卫视 | 卫视频道 |
| 地方 | 地方频道 |
| 影视 | 影视频道 |
| AV3A频道 | 第三央视 |
| 体育 / 少儿 / 综艺 / 教育 / 纪实 / 其他 / 其他-MCP | 其它频道（合并） |
| 熊猫 | 熊猫频道 |
| 4K频道 | 测试频道（**整组隐藏，不输出**） |

输出顺序：`稳定央视 → 稳定卫视 → 央视频道 → 卫视频道 → 地方频道 → 影视频道 → 第三央视 → 其它频道 → 熊猫频道`

### 频道名处理

- 去掉名字里的 `-MCP` 和 `-AV3A`（`cctv1-MCP` → `CCTV1`，`cctv1-AV3A` → `CCTV1`）。
- 英文字母统一转大写。
- 列表的 `tvg-id` 先取别名表的标准名（如 `CCTV5P → CCTV5+`），再过 `canon()`，与 `epg/epg.xml` 的 `<channel id>` 同源；`canon()` 会剥离 `HD/SD/FHD/HDR/4K/8K/高清/普清/超清/标清`（支持叠写，如 `CCTV164K-HDR → cctv16`），`--upper-tvg-name` 保留只为兼容旧调用。

### 当前构成

条数与分组分布随上游波动，每轮由脚本打印在 Actions 日志里，不写死在文档里；分组顺序固定见上表，`测试频道` 整组隐藏。

---

## 📊 cj.m3u 规则

| 来源 | 上游地址 |
| :--- | :--- |
| 联通 | `<CJ_BASE>/sub?iptv=txt` |
| 咪咕 | `<CJ_BASE>/sub?migu=txt` |
| 酒店 | `<CJ_BASE>/sub?hotel=txt` |

上游分组只有 `央视 / 卫视 / 其他` 三种，直接加来源前缀，按固定顺序输出（`联通央视 → 联通卫视 → 联通其他 → 咪咕… → 酒店其他`）。

每轮条数、各来源条数、失效剔除数、屏蔽条数都打在 Actions 日志里；文件头部只写「共 N 频道」，因为剔除后分项与总数对不上。台标未命中专属频道的统一落到 `fallback`，宁可兜底也不使用上游自带的不一致台标。

**屏蔽规则**：咪咕「其他」分组里混着几百个「某一场比赛」的占位台，名字形如 `NBA 公牛VS火箭 周鹏 06:55`、`斯诺克 第一轮晚场 1号桌 21:00`，特征是以 `HH:MM` 结尾。这类台由 `HIDE_RULES` 在导出前剔除（正常量级下约 280 个名字 / 560 行），头部记为「屏蔽赛事台 N 条」；上游只给残缺数据时赛事台占比会明显偏高，屏蔽数一度接近留守条数，属正常现象。正常频道（`CETV1`、`体育休闲频道`、`熊猫频道` 等）不受影响；要整份导出加 `--keep-sports`，要调整规则改 `HIDE_RULES` / `HIDE_EXTRA` 两处即可。

### 条数护栏现状

| 常量 | 管什么 | 当前值 | 原值 |
| :--- | :--- | :---: | :---: |
| `MIN_CHANNELS` | 单个上游最少多少条才算成功 | `0` | `50` |
| `MIN_TOTAL` | 三源合并后总数底线 | `0` | `200` |
| `MIN_SOURCES` | 至少几路拿到数据才继续 | `1` | `3` |
| `MAX_DROP_RATIO` | 相对现有文件允许跌多少 | `1.0` | `0.20` |
| `MIN_BASELINE` | 现有文件多小就停用跌幅判断 | `0` | `300` |
| `FILTER_MAX_DEAD_RATIO` | 死链占比超过多少放弃剔除 | `1.0` | `0.5` |

全部置为不限制后，上游抖动时不再保留旧文件，直接按当轮拿到的数据重建。抓取层面的兜底仍然保留：单源响应为空、fy 的响应不以 `#EXTM3U` 开头、cj 三路全部拿不到数据时，都还是保留旧文件，不会写出空列表。

`MIN_BASELINE` 原来还有个隐蔽副作用——一旦 `cj.m3u` 被写小到 300 条以下，跌幅判断就会整体失效，后续残缺数据会一路畅通。`fy.m3u` / `hb.m3u` 原本也只有 `MIN_CHANNELS = 50` 和死链占比这一道。

---

## 🏗️ 目录结构

```text
Csc-TV/
├── udp                        ← 日常只改这个文件（分组 + 组播地址）
├── bm_bend.json               ← 唯一规则来源（alias / regex / contains / group / fallback），人工维护
├── bm_yuan.json               ← 上游别名表，由 laqu_bm_bd.py 生成，勿手改
├── laqu_hebei.py              生成脚本 + 规则查表器（纯标准库，另两份脚本复用）
├── laqu_bm_bd.py              拉上游别名页/镜像 → 生成 bm_yuan.json
├── laqu_fyang.py              上游订阅抓取脚本（地址只读 Secret `FY_M3U_URL`）
├── laqu_caiji.py              三源合并脚本（联通 / 咪咕 / 酒店）
├── （hb.m3u / fy.m3u / cj.m3u 不入库）
│                              由 Actions 生成后作为 artifact `lists` 上传，海纳思拉取
├── epg/                       节目单（走本仓 jsDelivr：@main/epg/epg.xml.gz）
│   ├── build_epg.py           合并 EPG
│   ├── epg.xml.gz             产物，gz 版，播放器与列表头部直接用
│   └── epg.xml                产物，明文版，给不认 .gz 的播放器
├── logo/                      台标（走本仓 jsDelivr：@main/logo/<文件名>.png）
│   ├── sync_icons.py          补齐缺的台标
│   ├── keep.txt               台标清单（由 sync_icons.py 刷新）
│   └── *.png                  354 个台标
└── .github/workflows/
    ├── laqu_m3u.yml           hb → fy → cj 依次重建 + 上传 artifact `lists`
    ├── laqu_epg.yml           合并 EPG（列表取自 artifact）
    └── laqu_logo.yml          补台标（列表取自 artifact）
```

台标 PNG 就放在本仓库的 `logo/` 下（2026-12-14 从 `chshch1/TV-Store` 搬回，并从原先单一的 `tvlogo/` 拆成 `logo/` 与 `epg/`），跑脚本时目录就在手边。台标清单**优先**直接读本地 `logo/`；本地一个 PNG 都没有时才退到 git trees 接口（带 `GITHUB_TOKEN`，匿名限流会 403），再不行退回 `keep.txt` 快照（只含列表引用过的名）。

脚本分工：

```text
laqu_hebei.py    解析 udp → resolve() 定台标 → rewrite() 换地址 → 写 hb.m3u → 剔失效链接（央视/河北两组免测）
laqu_bm_bd.py    官方别名页 / 上游镜像 → 过滤 → 写 bm_yuan.json
laqu_fyang.py    拉 Secret 里的上游 → 分组改名排序 → 名字清理 → 台标重配 → 写 fy.m3u → 剔失效链接
laqu_caiji.py    拉三路上游 → 加来源前缀 → 排序 → 台标重配 → 写 cj.m3u → 剔失效链接
```

---

## 🛠️ 技术栈

| 模块 | 方案 |
| :--- | :--- |
| 语言 | Python 3（标准库 `re` / `io` / `json` / `concurrent.futures` / `urllib.parse` / `urllib.request`） |
| 输入 | 纯文本 `udp` + 上游 txt / m3u 订阅 + 规则 JSON |
| 输出 | m3u / m3u8（`#EXTM3U` + `#EXTINF` + 地址行） |
| 台标托管 | jsDelivr：`https://gcore.jsdelivr.net/gh/chshch1/Csc-TV@main/logo/<文件名>.png` |
| 组播代理 | udpxy（`http://<host>:4022/udp/<组播地址>:<端口>`） |
| 自动化 | GitHub Actions（`on: push` + `workflow_dispatch`；`on: schedule` 已删除） |

---

## 🚀 本地生成

```bash
# 默认：读 udp，写 hb.m3u，udpxy 前缀取自环境变量 UDP_PREFIX
export UDP_PREFIX=http://<你的udpxy>:4022/udp/
python3 laqu_hebei.py

# 跳过失效链接探测（只生成）
python3 laqu_hebei.py --skip-filter

# 换一台 udpxy 中转
python3 laqu_hebei.py --prefix http://10.0.0.5:4022/udp/

# 换台标源（例如指向别的公开仓库）
python3 laqu_hebei.py --repo-base https://gcore.jsdelivr.net/gh/chshch1/Csc-TV@main/logo

# 换规则文件 / 临时关掉上游别名表对比效果
python3 laqu_hebei.py --rules ./bm_bend.json --no-upstream-alias

# 只刷新别名表（不动列表）
python3 laqu_bm_bd.py --dry-run

# 指定输入输出
python3 laqu_hebei.py --src ./udp --out ./hb.m3u

# fy.m3u：上游地址不内置，只走环境变量
FY_M3U_URL='https://...' python3 laqu_fyang.py

# fy.m3u：不联网，只对现有 fy.m3u 做本地重排
python3 laqu_fyang.py --out fy.m3u

# cj.m3u：三源合并（联网）
python3 laqu_caiji.py

# cj.m3u：用本地已下载的 iptv.txt / migu.txt / hotel.txt 重建
python3 laqu_caiji.py --from-dir /tmp/cj_src
```

跑完会打印匹配分布，便于核对规则有没有跑偏：

```text
台标名单：本地 logo/ 实际文件数
台标规则：自建别名 N + 上游别名（见 bm_yuan.json）+ regex 3 + contains 11 + group 2 | fallback 暂无图标
链接探测：N 个唯一地址 | 有效 … | 两轮均失效 … | 存疑 …
剔除频道 … 条，hb.m3u 现有 … 频道
```

加 `--skip-filter` 时不会打印链接探测那两行。若规则写错（目标名不在 logo、正则编译失败、alias 键重复），会在生成前打印 `规则告警：…`，一眼能看出是哪一条。

---

## ⚙️ 自动更新

| 工作流 | 触发 | 作用 |
| :--- | :--- | :--- |
| `laqu_m3u.yml` | 推 `main`（命中 `udp` / `laqu_*.py` / `bm_*.json` / 工作流自身）、海纳思定时 dispatch、手动 | 刷别名表 → hb → fy → cj 依次生成（各脚本生成后自剔除失效链接，`tvg-id` / `x-tvg-url` 由脚本直接写入）→ 三份列表作为 artifact `lists` 上传，不进 git；只有 `bm_yuan.json` 仍会提交 |
| `laqu_epg.yml` | 推 `main`（命中 `epg/build_epg.py` / `laqu_hebei.py` / 自身）、海纳思 dispatch、手动 | 取最新 `lists` artifact → 合并 112114 + fanmingming → 写 `epg/epg.xml.gz` 与 `epg/epg.xml` → purge gcore 缓存 |
| `laqu_logo.yml` | 推 `main`（命中 `logo/sync_icons.py` / 自身）、海纳思 dispatch、手动 | 取最新 `lists` artifact → 刷新 `logo/keep.txt`、补齐列表用到但本地缺的 PNG（已有同名一律保留）→ purge gcore 缓存 |

只改台标 PNG 不会触发重算（PNG 文件名没变，台标链接就不变）；要新增台标对应的频道，改 `udp` 即可。要改匹配规则，只改 `bm_bend.json` 并提交，下一轮自动生效。

**安全阀**：

- **条数地板已撤**：原来「单源少于 50 条、合并后少于 200 条、跌幅超 20% 就不覆盖」的判断全部关闭，现在上游给多少写多少。仅保留抓取层兜底——响应为空、fy 响应不是 `#EXTM3U`、cj 三路全失败时仍保留旧文件。要恢复保护，按「cj.m3u 规则 → 条数护栏现状」里的原值改回常量。
- `bm_yuan.json` 条数骤降超过 20% 判为上游抖动，不覆盖；别名表刷新步骤失败不阻断本轮生成，只是这一轮没有新别名可用。
- 想临时补跑一轮，在 Actions 里点 `Run workflow` 即可，不必等下一次定时。

本仓要配三个 Secret，都在 `Settings → Secrets and variables → Actions → New repository secret` 里加：

| Secret | 用途 | 值的样子 |
| :--- | :--- | :--- |
| `FY_M3U_URL` | fy 上游订阅地址 | 完整订阅链接 |
| `UDP_PREFIX` | hb 的 udpxy 前缀 | `http://<你的udpxy>:4022/udp/` |
| `CJ_BASE` | cj 三源聚合基址 | `http://<host>:端口`（不带路径） |

`UDP_PREFIX` 与 `CJ_BASE` 只是把主机名从公开仓库里挪走——**三份 m3u 里仍然是明文**，任何人拿到列表都能看到地址，Secret 挡的是「爬虫/搜索索引直接命中源码」这一层，挡不住产物本身。

未配置 Secret `FY_M3U_URL` 时，工作流的 fy 步骤只打一条 warning 并跳过本次抓取，不会把地址写进代码。添加方法：`Settings → Secrets and variables → Actions → New repository secret`，Name 填 `FY_M3U_URL`，Secret 填完整订阅链接。

---

## 🩺 失效链接自动剔除

三份列表每次自动更新后都会对频道地址做一次存活探测，连不上的频道直接删掉：

- 只测 `http/https` 地址；`udp/rtp` 等协议不参与探测。
- 判定口径：能连上并返回 2xx/3xx 即为有效；403/429/451 视为地区或防盗链限制，保留。
- 两遍探测：16 并发初筛，不确定项降到 8 并发复核。**确定失效**（404 / 410 / 503、连接被拒）要两轮都失败才删；**存疑**（超时、DNS 失败，两轮都没连上）同样删除——宁可少几条，也不留一堆放不出的台。想只删确定失效，把 `filter_dead_links(..., strict=False)` 传成 `False`。
- 失效比例超过阈值时判定为探测端网络受限（例如 udpxy 半挂），本次一条不删，生成结果照常提交——避免一次抖动把整份列表剃光再覆盖到播放器端。阈值按列表分开定：hb / fy 是 30 %（`FILTER_MAX_DEAD_RATIO = 0.3`），cj 是 50 %——cj 三个公网上游本来就有两成左右的坏链，阈值压太低会天天误触发，等于放弃剔除。
- 被删的频道多为上游线路临时失效，上游恢复后下一次更新会自动回来。
- 探测逻辑内置在 `laqu_hebei.py` / `laqu_fyang.py` / `laqu_caiji.py`；本地想跳过探测加 `--skip-filter`。

---

## 🔍 排查速记

| 现象 | 常见原因 |
| :--- | :--- |
| 播放器里所有频道都播不动 | udpxy 没起、`UDP_PREFIX` 里的主机名解析不到或 4022 端口不通，或路由器把组播 IGMP 关了 |
| 播放器拉列表 404 | 三份 m3u 已不入库，仓库里的 raw 链接一律 404；先确认海纳思把 artifact 拉到了 `/var/www/html` |
| 频道少了 / 分组错乱 | `udp` 里的 `分组名,#genre#` 行被删掉或写错，后面频道会挂到上一组 |
| 某频道没台标 | 八级匹配全落空；看脚本输出里该频道是否算进了「无台标」，再往 `bm_bend.json` 补 `alias` 条目 |
| 补了规则还是不生效 | 看生成日志里的 `规则告警：自建别名 有 N 条目标不在 logo`——目标文件名写错了；专属同名台标也会先于别名命中 |
| 台标一片空白 | 台标链接 404：确认 PNG 在本仓 `logo/` 里、文件名与频道名一致，且 jsDelivr 已收录 |
| cj.m3u 打开很慢 | 条数看文件头部（完整量级约 6000 条 / 1.6 MB，上游残缺时会明显变小），电视端首次解析会慢，播放本身不受影响 |
| 同一频道出现两条 | 源里本来就有两个地址（hb 的双组播、fy 的 MCP 与 AV3A、cj 的不同来源），属预期行为 |
| fy 里频道名重复 | 去掉 `-MCP` / `-AV3A` 后，同一频道在稳定央视与第三央视各有一条，靠分组区分 |

---

## ⚠️ 免责声明

仓库只收录公开的组播地址与台标图片，仅用于个人学习与自用，不提供、不转发任何流媒体内容，无任何担保。台标版权归各频道方所有，如权利人要求可随时删除。

---

## 🤝 致谢

- [taksssss/tv](https://github.com/taksssss/tv)：别名表 `ku9/alias.json` 的上游镜像（112114 别名收敛表）。
- [112114 EPG](https://epg.112114.xyz/)：别名收敛表的原始来源，也是本仓合并节目单的主源（优先于其余两源）。
- [jsDelivr](https://www.jsdelivr.com/)：台标与订阅的 CDN 分发。
- [udpxy](http://www.udpxy.com/)：组播转单播的代理实现。

---

## 📄 许可证

本项目未采用开源许可证，保留所有权利，仅供个人学习与自用。

---

## 🌐 友情链接

- [软件商店 · TV-Store](https://github.com/chshch1/TV-Store) —— 同作者的 Android TV 侧载工具。
- [小米桌面 · MiTV](https://github.com/chshch1/TV-Launcher) —— 同作者的 Android TV 桌面。
- [实时公交 · CzBus](https://github.com/chshch1/Csc-Bus) —— 同作者的另一个 Android 项目。
- [LINUX DO](https://linux.do/) —— 真诚分享、友好讨论的技术社区。
