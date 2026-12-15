#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
拉取三个上游订阅（联通 / 咪咕 / 酒店），合并为仓库根目录的 cj.m3u。

三个上游 txt 订阅是纯文本：分组行 `央视,#genre#`，其后每行 `频道名,地址`；
脚本把每行包装成内部 EXTINF 记录，分组固定为 央视 / 卫视 / 其他；
本脚本给分组加上来源前缀，并按固定顺序输出：
    联通央视、联通卫视、联通其他 → 咪咕央视、咪咕卫视、咪咕其他
    → 酒店央视、酒店卫视、酒店其他

节目单：tvg-id 一律写 canon(频道名)，头部 #EXTM3U 带 x-tvg-url，
        指向 epg/epg.xml（由 build_epg.py 每天 08:37 / 12:37 合并生成）。

台标规则：复用 laqu_hebei.py 里的同一套匹配（同名 → 去后缀 → exact/regex
→ 地市 → 分组兜底），台标只来自 logo：
上游 iconList 与 m3u 内置的上游台标一律不用。
全部落空时统一兜底到 暂无图标v2.png（不留空台标；--logo-fallback none 可关掉）。

失效/存疑链接：写完后立即探测；失效与存疑频道默认一并剔除，--skip-filter 可跳过。

安全策略：条数护栏已全部撤掉（MIN_CHANNELS / MIN_TOTAL / MAX_DROP_RATIO = 0 / 0 / 1.0，
          MIN_SOURCES = 1）——上游给多少写多少。只有抓取层兜底还在：响应为空或不是 m3u
          只跳过该源并打警告，三个源全失败才保留旧 cj.m3u 并退出码 1。

用法：
    python3 laqu_caiji.py
    python3 laqu_caiji.py --out other.m3u
    python3 laqu_caiji.py --from-dir /tmp/cj_src   # 用本地已下载的三个文件重建
    python3 laqu_caiji.py --logo-fallback none      # 兜底时不挂台标
    python3 laqu_caiji.py --skip-filter             # 不探测失效链接
"""
import argparse
import collections
import io
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT = os.path.join(HERE, "cj.m3u")

# 台标规则与 heb 共用同一份实现
sys.path.insert(0, HERE)
import laqu_hebei as hebmod  # noqa: E402

UA = "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Mobile Safari/537.36"
TIMEOUT = 120
MIN_CHANNELS = 0           # 已取消限制：不再按单源条数剔除
MIN_TOTAL = 0              # 已取消限制：不再设合并总数底线
MIN_SOURCES = 1            # 已取消限制：有一个源可用就继续
MAX_DROP_RATIO = 1.0       # 已取消限制：不再按跌幅拒收
MIN_BASELINE = 0           # 已取消限制

# ---------------------------------------------------------------- 屏蔽规则
# 咪咕"其他"里混着大量"某一场比赛"的占位台，名字都是「联赛 对阵 解说 HH:MM」，
# 特征是以时间结尾（如 "NBA 公牛VS火箭 周鹏 06:55"、"斯诺克 第一轮晚场 1号桌 21:00"）。
# 这类台有几百个、天天变、基本没人看，导出会把列表撑得很长，默认屏蔽。
# 判定只认"分组 + 频道名"，不碰地址，误伤面很小（正常频道名不会以 HH:MM 结尾）。
# 想关掉：--keep-sports；想改规则：直接改下面两处。
HIDE_RULES = [
    # (分组, 频道名正则, 说明)
    ("咪咕其他", r"\s\d{1,2}:\d{2}$", "咪咕其他-赛事场次台"),
]
# 额外按名字整串包含屏蔽（写子串即可，不需正则）。默认空；
# 咪咕其他里还有几个体育栏目台属于这一类，需要时把那三个名字填进来：
#   "赛事最经典", "体坛名栏汇", "24小时城市联赛轮播台"
HIDE_EXTRA = []

# 上游聚合基址：从环境变量 CJ_BASE 取（Actions 里由 Secret 注入），仓库不落明文主机名
CJ_BASE = (os.environ.get("CJ_BASE") or "").strip().rstrip("/")

# (前缀, 上游地址, --from-dir 时对应文件名)
SOURCES = [
    ("联通", CJ_BASE + "/sub?iptv=txt", "iptv.txt"),
    ("咪咕", CJ_BASE + "/sub?migu=txt", "migu.txt"),
    ("酒店", CJ_BASE + "/sub?hotel=txt", "hotel.txt"),
]
GROUP_ORDER = ["联通央视", "联通卫视", "联通其他",
               "咪咕央视", "咪咕卫视", "咪咕其他",
               "酒店央视", "酒店卫视", "酒店其他"]

GROUP_RE = re.compile(r'(group-title=")([^"]*)(")')
LOGO_RE = re.compile(r'(tvg-logo=")([^"]*)(")')
NAME_SPLIT_RE = re.compile(r'^(.*")(,)(.*)$', re.S)
CLEAR_SUFFIX = r"(4k|4k高清|高清|普清|超清|标清)"
TECH_RE = re.compile(r"\s*[-–—_]\s*(AV3A|MCP|HDR(?:10|10\+)?|HLG|H\.?26[45]|HEVC|AAC|EAC3|AC3)(?!\w)", re.I)


FETCH_RETRY = 3            # 上游会返回 HTTP 200 + Content-Length: 0，必须重试
FETCH_SLEEP = 15           # 重试间隔（秒）


def fetch(url, retries=FETCH_RETRY, sleep=FETCH_SLEEP):
    last = "未知错误"
    for i in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                data = r.read()
            if data and data.lstrip()[:1] and (
                    data.lstrip().startswith(b"#EXTM3U") or b"," in data):
                return data
            last = "空响应" if not data else "非 m3u/txt 响应"
        except Exception as exc:
            last = "%s: %s" % (type(exc).__name__, exc)
        print("抓取第 %d/%d 次失败（%s）：%s" % (i, retries, url, last))
        if i < retries:
            time.sleep(sleep)
    raise RuntimeError(last)


def normalize(data):
    txt = data.decode("utf-8-sig", "replace").replace("\r\n", "\n").replace("\r", "\n")
    return txt.strip() + "\n"


def parse_records(txt):
    preamble, records, cur = [], [], None
    for line in txt.splitlines():
        if line.strip().startswith("#EXTINF"):
            cur = [line]
            records.append(cur)
        elif cur is None:
            preamble.append(line)
        else:
            cur.append(line)
    for rec in records:
        while len(rec) > 1 and not rec[-1].strip():
            rec.pop()
    return preamble, records


def parse_txt_records(txt):
    """纯文本订阅：`分组,#genre#` 分组行 + `频道名,地址` 行，包装成内部 EXTINF 记录。"""
    records, cur = [], None
    for raw in txt.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        if s.endswith(",#genre#"):
            cur = s[: -len(",#genre#")].strip()
            continue
        if "," not in s:
            continue
        name, url = s.split(",", 1)
        name, url = name.strip(), url.strip()
        group = cur or ""
        records.append(['#EXTINF:-1 group-title="%s",%s' % (group, name), url])
    return [], records


def count_extinf(path):
    if not os.path.exists(path):
        return 0
    with io.open(path, encoding="utf-8", errors="replace") as f:
        return sum(1 for l in f if l.startswith("#EXTINF"))


def record_group(rec):
    m = GROUP_RE.search(rec[0])
    return m.group(2) if m else ""


def classify(group):
    """上游分组 → 央视 / 卫视 / 其他"""
    g = group.strip()
    if g in ("央视", "卫视"):
        return g
    if "卫视" in g:
        return "卫视"
    if "央视" in g or "CCTV" in g.upper() or "中央" in g:
        return "央视"
    return "其他"


def hide_reason(group, name):
    """命中屏蔽规则就返回原因字符串，否则 None"""
    for g, pat, why in HIDE_RULES:
        if group == g and re.search(pat, name):
            return why
    for pat in HIDE_EXTRA:
        if pat in name:
            return "指定屏蔽（%s）" % pat
    return None


LOGO_ATTR_RE = re.compile(r'(tvg-logo=")([^"]*)(")')


def encode_logos(text):
    """把 tvg-logo 的值统一做百分号编码（中文、空格等），已编码的不重复处理"""
    return LOGO_ATTR_RE.sub(lambda m: m.group(1) + hebmod.encode(m.group(2)) + m.group(3), text)


def logo_candidates(name):
    base = re.sub(r"\s+", " ", name).strip()
    out = []

    def add(x):
        x = re.sub(r"\s+", "", x).strip()
        if x and x not in out:
            out.append(x)

    add(base)
    add(TECH_RE.sub("", base).strip())
    add(re.sub(CLEAR_SUFFIX + r"$", "", base, flags=re.I).strip())
    add(re.sub(r"(频道|台)$", "", base).strip())
    return out


def resolve_logo(name, group, logos, repo_base):
    last_url, last_tier = None, "无"
    for cand in logo_candidates(name):
        url, tier = hebmod.resolve(cand, group, logos, repo_base)
        if tier != "兜底暂无图标":
            return url, tier
        last_url, last_tier = url, tier
    return last_url, last_tier


def hebei_fallback_url(logos, repo_base):
    """全部匹配落空时的统一兜底台标：取 bm_bend.json 的 fallback（默认暂无图标）"""
    fb = str(hebmod.get_rules().get("fallback") or "暂无图标v2")
    stem = logos.get(hebmod.norm(fb)) or fb
    return repo_base.rstrip("/") + "/" + hebmod.encode(stem + ".png")


import concurrent.futures
import urllib.error

# ---------------------------------------------------------------- 失效链接剔除
# 生成后立刻探测地址存活：失效与存疑频道默认一并剔除；strict=False 时仅剔除两轮均失效频道。
# 判定三档：有效（2xx/3xx；401/403/429/451 视为地区/防盗链限制，仍保留）/
#           失效（404/410/503、连接被拒绝）/ 存疑（超时、DNS 失败等，strict=True 时剔除）
FILTER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
             "Player")
FILTER_DEAD_CODES = (404, 410, 503)
FILTER_SOFT_CODES = (401, 403, 429, 451)
FILTER_THREADS = 16
FILTER_TIMEOUT = 6
FILTER_MAX_DEAD_RATIO = 0.5     # 三个上游基线本来就有两成左右坏链，超过一半才判为探测端异常


def _probe(url, timeout):
    """返回 alive / dead / unknown；403 类换一个 UA 再试一次"""
    for idx, ua in enumerate(FILTER_UA):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return "alive" if 200 <= r.status < 400 else "unknown"
        except urllib.error.HTTPError as e:
            if 200 <= e.code < 400:
                return "alive"
            if e.code in FILTER_DEAD_CODES:
                return "dead"
            if e.code in FILTER_SOFT_CODES and idx + 1 < len(FILTER_UA):
                continue
            return "unknown"
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", None)
            if isinstance(reason, ConnectionRefusedError) or "refused" in str(reason):
                return "dead"
            return "unknown"
        except Exception:
            return "unknown"
    return "unknown"


def _sweep(urls, threads, timeout):
    """并发探测，返回 {url: 状态}"""
    out = {}
    if not urls:
        return out

    def one(u):
        return u, _probe(u, timeout)

    with concurrent.futures.ThreadPoolExecutor(max_workers=threads) as ex:
        for u, r in ex.map(one, sorted(urls)):
            out[u] = r
    return out


def filter_dead_links(path, strict=True):
    """就地剔除失效及存疑频道，返回保留条数；strict=False 时仅剔除两轮均失效的频道"""
    if not os.path.exists(path):
        print("链接探测：%s 不存在，跳过" % path)
        return 0
    lines = io.open(path, encoding="utf-8", errors="replace").read().split("\n")
    blocks, urls, i = [], [], 0
    while i < len(lines):
        if lines[i].startswith("#EXTINF"):
            j = i + 1
            while j < len(lines) and (not lines[j].strip() or lines[j].startswith("#")):
                j += 1
            if j < len(lines):
                u = lines[j].strip()
                blocks.append((i, j + 1, u))
                urls.append(u)
                i = j + 1
                continue
        i += 1

    uniq = sorted(u for u in set(urls) if u.lower().startswith(("http://", "https://")))
    if not uniq:
        print("链接探测：%s 没有可测的 http(s) 地址，跳过" % os.path.basename(path))
        return len(blocks)

    # 两轮：16 并发初筛 → 非 alive 的降到 8 并发复核；两轮都 dead 才删
    first = _sweep(uniq, FILTER_THREADS, FILTER_TIMEOUT)
    retry = [u for u, r in first.items() if r != "alive"]
    second = _sweep(retry, 8, 8) if retry else {}

    def final_state(u):
        if first[u] == "alive" or second.get(u) == "alive":
            return "alive"
        if first[u] == "dead" and second.get(u) == "dead":
            return "dead"
        return "unknown"

    states = {u: final_state(u) for u in uniq}
    dead = {u for u, r in states.items() if r == "dead"}
    unknown = {u for u, r in states.items() if r == "unknown"}
    if strict:                 # 默认把存疑并入待剔除集合
        dead |= unknown
    dead_n = len(dead)
    retained_unknown = 0 if strict else len(unknown)
    alive_n = len(uniq) - dead_n - retained_unknown
    ratio = dead_n / len(uniq)
    drop_label = "待剔除" if strict else "两轮均失效"
    print("链接探测：%d 个唯一地址 | 有效 %d | %s %d（%.0f%%） | 存疑保留 %d"
          % (len(uniq), alive_n, drop_label, dead_n, ratio * 100, retained_unknown))

    # 失效比例异常高 → 只能是探测端网络受限，本次一条不删
    if dead_n >= len(uniq) or ratio > FILTER_MAX_DEAD_RATIO:
        print("警告：确定失效比例过高（%d/%d），疑似探测端网络受限，本次不删任何频道"
              % (dead_n, len(uniq)))
        dead = set()

    skip, dropped, gone = set(), 0, []
    for s, e, u in blocks:
        if u in dead:
            skip.update(range(s, e))
            dropped += 1
            nm = lines[s].split(",", 1)[1].strip() if "," in lines[s] else ""
            gone.append((nm, u, "存疑超时" if u in unknown else "确认失效"))

    kept = [b for b in blocks if b[2] not in dead]
    logo_n = sum(1 for s, e, u in kept if 'tvg-logo="' in lines[s])
    out = "\n".join(l for k, l in enumerate(lines) if k not in skip)
    out = re.sub(r"共 \d+ 频道", "共 %d 频道" % len(kept), out, count=1)
    out = re.sub(r"有台标 \d+", "有台标 %d" % logo_n, out, count=1)
    out = re.sub(r"无台标 \d+", "无台标 %d" % (len(kept) - logo_n), out, count=1)
    hebmod.atomic_write(path, out)
    print("剔除频道 %d 条，%s 现有 %d 频道" % (dropped, os.path.basename(path), len(kept)))
    if gone:
        hard = sum(1 for g in gone if g[2] == "确认失效")
        print("   被删明细：确认失效 %d / 存疑超时 %d" % (hard, len(gone) - hard))
        for nm, u, st in gone[:40]:
            print("     %s%s  [%s]" % (hebmod._pad_disp(nm or "(未命名)", 20), u[:110], st))
        if len(gone) > 40:
            print("     … 另有 %d 条未列出" % (len(gone) - 40))
    return len(kept)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--from-dir", default=None, help="不从网上拉，改用目录里已下载的三个文件")
    ap.add_argument("--logo-fallback", choices=["hebei", "none"], default="hebei")
    ap.add_argument("--repo-base", default=hebmod.DEFAULT_REPO_BASE)
    ap.add_argument("--no-logos", action="store_true")
    ap.add_argument("--skip-filter", action="store_true", help="不剔除失效链接（默认生成后探测）")
    ap.add_argument("--keep-sports", action="store_true",
                    help="不屏蔽咪咕其他里的赛事场次台（默认屏蔽）")
    args = ap.parse_args()
    if not args.from_dir and not CJ_BASE:
        raise SystemExit("缺少上游聚合基址：设置环境变量 CJ_BASE（形如 http://<host>:端口），或改用 --from-dir")

    logos = {}
    if not args.no_logos:
        logos = hebmod.load_logo_dir()

    rows = []                  # (order_index, group, rec_lines)
    hidden = []                # 被屏蔽的 (原因, 频道名)：只统计、不导出
    source_counts = {}
    tiers = collections.Counter()

    failed = []
    for prefix, url, fname in SOURCES:
        if args.from_dir:
            path = os.path.join(args.from_dir, fname)
            if not os.path.exists(path):
                sys.exit("缺少本地文件 %s（--from-dir 需要 iptv.txt/migu.txt/hotel.txt）" % path)
            with io.open(path, encoding="utf-8", errors="replace") as f:
                txt = normalize(f.read().encode("utf-8"))
        else:
            try:
                data = fetch(url)
            except Exception as exc:
                print("抓取异常（%s）：%s，跳过该源" % (prefix, exc))
                failed.append((prefix, "异常"))
                continue
            if not data:
                print("抓取失败（%s）：响应为空，跳过该源" % prefix)
                failed.append((prefix, "空响应"))
                continue
            txt = normalize(data)

        if txt.startswith("#EXTM3U"):
            _, records = parse_records(txt)
        else:
            _, records = parse_txt_records(txt)

        if len(records) < MIN_CHANNELS:
            print("抓取失败（%s）：只解析到 %d 个频道（少于 %d），跳过该源"
                  % (prefix, len(records), MIN_CHANNELS))
            failed.append((prefix, "频道过少"))
            continue
        source_counts[prefix] = len(records)

        for rec in records:
            m = NAME_SPLIT_RE.match(rec[0])
            if not m:
                continue
            attrs, name = m.group(1), m.group(3).strip()
            newg = prefix + classify(record_group(rec))

            if not args.keep_sports:
                why = hide_reason(newg, name)
                if why:
                    hidden.append((why, name))
                    continue

            if not args.no_logos:
                url_logo, tier = resolve_logo(name, newg, logos, args.repo_base)
                action = "set"
                if tier == "兜底暂无图标":
                    if args.logo_fallback == "none":
                        tier, action = "兜底-无台标", "remove"
                if action == "set" and not url_logo:
                    # 台标名单没拉到 / 规则全落空：也必须给一条，统一暂无图标
                    url_logo = hebei_fallback_url(logos, args.repo_base)
                    tier = "兜底-强制暂无图标"
                if action == "set" and url_logo:
                    if LOGO_RE.search(attrs):
                        attrs = LOGO_RE.sub(lambda x: x.group(1) + url_logo + x.group(3), attrs, count=1)
                    else:
                        attrs = attrs + ' tvg-logo="%s"' % url_logo
                elif action == "remove":
                    attrs = re.sub(r'\s+tvg-logo="[^"]*"', "", attrs, count=1)
                tiers[tier] += 1

            if GROUP_RE.search(attrs):
                attrs = GROUP_RE.sub(lambda x: x.group(1) + newg + x.group(3), attrs, count=1)
            else:
                attrs = attrs + ' group-title="%s"' % newg
            # 纯 txt 上游没有 tvg-name：先补上（显示名与 id 同源），再写 EPG 频道 id
            if 'tvg-name="' not in attrs:
                attrs = attrs.rstrip() + ' tvg-name="%s"' % name.replace('"', '')
            # tvg-id 一律写成本仓 EPG 的频道 id（canon），与 epg/epg.xml 对齐
            attrs = hebmod.set_epg_id(attrs, hebmod.epg_id(name))
            rec[0] = attrs + "," + name
            rows.append((GROUP_ORDER.index(newg), newg, rec))

    if len(source_counts) < MIN_SOURCES:
        sys.exit("可用上游只有 %d 个（少于 %d），保留旧文件：%s"
                 % (len(source_counts), MIN_SOURCES,
                    ", ".join("%s %s" % f for f in failed) or "无"))
    if failed:
        print("警告：以下上游本次被跳过：%s"
              % ", ".join("%s(%s)" % f for f in failed))

    rows.sort(key=lambda x: x[0])       # 稳定排序，同组内保持上游顺序

    if len(rows) < MIN_TOTAL:
        sys.exit("合并后只有 %d 个频道（少于 %d），保留旧文件" % (len(rows), MIN_TOTAL))

    prev = count_extinf(args.out)
    if prev >= MIN_BASELINE and len(rows) < prev * (1 - MAX_DROP_RATIO):
        sys.exit("本次只解析到 %d 条，比现有 %s 的 %d 条少 %.0f%%（阈值 %.0f%%），"
                 "判定上游残缺，保留旧文件：%s"
                 % (len(rows), os.path.basename(args.out), prev,
                    (1 - len(rows) / prev) * 100, MAX_DROP_RATIO * 100,
                    ", ".join("%s %s" % f for f in failed) or "无"))

    if hidden:
        c = collections.Counter(w for w, _ in hidden)
        print("屏蔽 %d 条（%d 个频道）：%s"
              % (len(hidden), len({n for _, n in hidden}),
                 "，".join("%s %d" % (w, n) for w, n in c.items())))

    lines = ['#EXTM3U x-tvg-url="%s"' % hebmod.epg_url("cj")]
    counts = collections.Counter(g for _, g, _ in rows)
    # 头部只放总条数：剔除失效链接后由 filter_dead_links() 同步改写，避免与来源分项对不上
    # 某源本次空响应时 source_counts 里没有该 key，必须用 get 兜 0，否则整轮 KeyError
    ok_src = " / ".join("%s %d" % (p, source_counts.get(p, 0)) for p, _u, _f in SOURCES)
    head2 = "# %s 合并 | 共 %d 频道" % (ok_src, len(rows))
    if hidden:
        head2 += " | 屏蔽赛事台 %d 条" % len(hidden)
    lines.append(head2)
    for _, _, rec in rows:
        lines.extend(rec)

    body = "\n".join(lines).rstrip() + "\n"
    raw_logo_count = len(re.findall(r'tvg-logo="[^"]*"', body))
    body = encode_logos(body)
    cert = len(re.findall(r'tvg-logo="[^"]*[^\x00-\x7f][^"]*"', body))

    hebmod.atomic_write(args.out, body)

    print("已写入:", args.out)
    print("来源:", ", ".join("%s %d" % (p, n) for p, n in source_counts.items()))
    print("频道总数 %d | 体积 %d 字节" % (len(rows), os.path.getsize(args.out)))
    print("台标 URL 编码：共 %d 条，编码后仍含非 ASCII 的 %d 条" % (raw_logo_count, cert))
    print("-- 输出分组 --")
    for g in GROUP_ORDER:
        if counts.get(g):
            print("  %-8s %4d" % (g, counts[g]))
    if tiers:
        print("-- 台标匹配 --")
        for k, v in sorted(tiers.items(), key=lambda x: -x[1]):
            print("  %-22s %4d" % (k, v))

    if not args.skip_filter:
        filter_dead_links(args.out)


if __name__ == "__main__":
    main()
