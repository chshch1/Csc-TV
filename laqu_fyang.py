#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
定时拉取上游 m3u，另存为仓库根目录的 fy.m3u，并按固定规则重排分组。

上游地址不上代码，只从环境变量读取（GitHub Actions 里是仓库 Secret FY_M3U_URL）：
    FY_M3U_URL='https://...' python3 laqu_fyang.py

注意：频道地址里的 userid / sign / auth_token 是拉流必需的鉴权参数，
      默认原样保留（去掉会导致部分线路播不了）。
      只有在确认上游不校验、自己想公开分享时才加 --strip-credentials。

分组规则（每次抓取后自动应用，幂等，可重复执行）：
    改名：央视→央视频道、卫视→卫视频道、影视→影视频道、
          体育/少儿/综艺/教育/纪实/其他/其他-MCP→其它频道、
          熊猫→熊猫频道、地方→地方频道、
          央视-MCP→稳定央视、卫视-MCP→稳定卫视、AV3A频道→第三央视、
          4K频道→测试频道
    排序：稳定央视 → 稳定卫视 → 央视频道 → 卫视频道 → 地方频道
          → 影视频道 → 第三央视 → 其它频道 → 熊猫频道
    隐藏：测试频道整组不输出（4K频道改名后并入该组，因此一并隐藏）

频道名规则：
    去掉名字里的 “-MCP” 标记；英文全部转大写（tvg-name 默认保留上游写法；EPG 匹配走 tvg-id，
    大小写不影响，需要统一大写加 --upper-tvg-name）。

节目单：
    tvg-id 改写为 epg_id(频道名)（别名表标准名 → canon），头部 #EXTM3U 带 x-tvg-url，
    指向 epg/epg.xml（由 build_epg.py 每天 08:37 / 12:37 合并生成）。

台标规则（复用 laqu_hebei.py 的同一套八级匹配）：
    1) logo 同名 PNG（含去 4K/高清 后缀、别名、-MCP/-AV3A 去标记后再试）
    2) 名称含地市名 -> 地市台标
    3) 分组兜底（fy 无县级分组，实际不触发）
    4) 都不中 -> --logo-fallback 决定：hebei(默认) 用暂无图标v2.png / none 不挂台标 / keep 保留上游原台标
台标只来自 logo：上游 iconList 与上游 m3u 自带的 tvg-logo 一律不用。

安全策略：
    只有响应是合法 m3u（以 #EXTM3U 开头、频道数 >= MIN_CHANNELS）才覆盖 fy.m3u，
    否则保留旧文件并退出码 1，避免上游临时抽风把订阅清空。

用法：
    FY_M3U_URL='...' python3 laqu_fyang.py
    FY_M3U_URL='...' python3 laqu_fyang.py --strip-credentials
    python3 laqu_fyang.py --out other.m3u          # 只做本地重排，不联网
    python3 laqu_fyang.py --no-regroup             # 关掉分组重排
"""
import argparse
import collections
import io
import os
import re
import sys
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT = os.path.join(HERE, "fy.m3u")

# 台标规则与 heb 共用同一份实现（同目录下的 laqu_hebei.py）
sys.path.insert(0, HERE)
import laqu_hebei as hebmod  # noqa: E402

UA = "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Mobile Safari/537.36"
MIN_CHANNELS = 0           # 已取消限制
TIMEOUT = 60
ENV_KEY = "FY_M3U_URL"
# 可选的去参清单（仅 --strip-credentials 时生效）
CRED_PARAMS = {"userid", "sign", "auth_token", "token", "key", "pwd"}

# ---- 分组改名表（上游原名 → 目标名）----
GROUP_MAP = {
    "央视": "央视频道",
    "卫视": "卫视频道",
    "影视": "影视频道",
    "体育": "其它频道",
    "少儿": "其它频道",
    "综艺": "其它频道",
    "教育": "其它频道",
    "纪实": "其它频道",
    "其他": "其它频道",
    "其他-MCP": "其它频道",
    "熊猫": "熊猫频道",
    "地方": "地方频道",
    "央视-MCP": "稳定央视",
    "卫视-MCP": "稳定卫视",
    "AV3A频道": "第三央视",
    "4K频道": "测试频道",
}
# ---- 输出顺序（未列出的分组排在最后）----
GROUP_ORDER = ["稳定央视", "稳定卫视", "央视频道", "卫视频道", "地方频道",
               "影视频道", "第三央视", "其它频道", "熊猫频道"]
# ---- 整组隐藏，不写入输出文件 ----
HIDDEN_GROUPS = {"测试频道"}

GROUP_RE = re.compile(r'(group-title=")([^"]*)(")')
# 名字里的 -MCP / -AV3A 标记（含全角连字符/下划线变体），显示名和 tvg-name 都会去掉
MARK_RE = re.compile(r'\s*[-–—_]\s*(MCP|AV3A)(?![A-Za-z])', re.I)
MCP_RE = MARK_RE
# 台标匹配前额外去掉的流类型标记（与上面同一套；保留别名兼容旧调用）
TECH_RE = MARK_RE
# EXTINF 尾部 “,显示名” 的切分：属性段以引号结束
NAME_SPLIT_RE = re.compile(r'^(.*")(,)(.*)$', re.S)
ATTR_NAME_RE = re.compile(r'(tvg-name=")([^"]*)(")')
ATTR_LOGO_RE = re.compile(r'(tvg-logo=")([^"]*)(")')
ATTR_ID_RE = re.compile(r'(tvg-id=")([^"]*)(")')


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read()


def normalize(data):
    """统一换行、去 BOM、去尾部空白，返回 str"""
    txt = data.decode("utf-8-sig", "replace").replace("\r\n", "\n").replace("\r", "\n")
    return txt.strip() + "\n"


def strip_credentials(url):
    """去掉 userid/sign/auth_token 等参数，其余参数原样保留"""
    parts = urllib.parse.urlsplit(url)
    if not parts.query:
        return url
    kept = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
            if k.lower() not in CRED_PARAMS]
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                                    urllib.parse.urlencode(kept), parts.fragment))


def clean_list(txt):
    """逐行清洗：只处理地址行，其它行原样保留"""
    out, hit = [], 0
    for line in txt.splitlines():
        s = line.strip()
        if s.lower().startswith(("http://", "https://")) and strip_credentials(s) != s:
            out.append(strip_credentials(s))
            hit += 1
        else:
            out.append(line)
    return "\n".join(out) + "\n", hit


def parse_records(txt):
    """返回 (preamble, records)；records 每条是 [#EXTINF 行, 地址行, ...]"""
    preamble, records = [], []
    cur = None
    for line in txt.splitlines():
        if line.strip().startswith("#EXTINF"):
            cur = [line]
            records.append(cur)
        elif cur is None:
            preamble.append(line)
        else:
            cur.append(line)
    # 去掉每条记录尾部空行
    for rec in records:
        while len(rec) > 1 and not rec[-1].strip():
            rec.pop()
    return preamble, records


def record_group(rec):
    m = GROUP_RE.search(rec[0])
    return m.group(2) if m else ""


def regroup(txt):
    """按 GROUP_MAP 改名、按 GROUP_ORDER 排序、丢弃 HIDDEN_GROUPS"""
    preamble, records = parse_records(txt)

    before = collections.Counter(record_group(r) for r in records)
    kept, dropped = [], 0
    for rec in records:
        g = record_group(rec)
        newg = GROUP_MAP.get(g, g)
        if newg in HIDDEN_GROUPS:
            dropped += 1
            continue
        if newg != g:
            rec[0] = GROUP_RE.sub(lambda m: m.group(1) + newg + m.group(3), rec[0], count=1)
        kept.append((newg, rec))

    def key(item):
        g = item[0]
        return GROUP_ORDER.index(g) if g in GROUP_ORDER else len(GROUP_ORDER)

    kept.sort(key=key)  # 稳定排序：同组内保持上游原顺序

    # 确保头部只有一个 #EXTM3U
    header = [l for l in preamble if l.strip().startswith("#EXTM3U")]
    other_head = [l for l in preamble if not l.strip().startswith("#EXTM3U")]
    lines = [header[0] if header else "#EXTM3U"]
    lines.extend(other_head)
    for _, rec in kept:
        lines.extend(rec)

    after = collections.Counter(g for g, _ in kept)
    return "\n".join(lines).rstrip() + "\n", before, after, dropped


def strip_mcp(name):
    """去掉名字里的 -MCP 标记"""
    return MCP_RE.sub("", name).strip()


def upper_ascii(s):
    """只把英文字母转大写；中文、数字原样"""
    return "".join(ch.upper() if ("a" <= ch <= "z" or "A" <= ch <= "Z") else ch for ch in s)


LOGO_ATTR_RE2 = re.compile(r'(tvg-logo=")([^"]*)(")')


def encode_logos(text):
    """把 tvg-logo 的值统一做百分号编码（中文、空格等），已编码的不重复处理"""
    return LOGO_ATTR_RE2.sub(lambda m: m.group(1) + hebmod.encode(m.group(2)) + m.group(3), text)


def logo_candidates(name):
    """台标匹配的候选名：原名 → 去 -MCP/-AV3A → 去 HDR/编码等流标记 → 去类别后缀/频道尾字"""
    base = re.sub(r"\s+", " ", strip_mcp(name)).strip()
    out = []

    def add(x):
        x = re.sub(r"\s+", "", x).strip()
        if x and x not in out:
            out.append(x)

    add(base)
    tech = TECH_RE.sub("", base).strip()
    add(tech)
    stream = re.sub(r"\s*[-–—_]\s*((?:HDR(?:10|10\+)?)|HLG|H\.?26[45]|HEVC|AAC|EAC3|AC3|MPEG4|\d+FPS)(?!\w)",
                    "", tech, flags=re.I).strip()
    add(stream)
    for x in (stream, tech, base):
        add(re.sub(r"(综合|财经|综艺|中文国际|体育赛事|体育|电影|电视剧|纪录|科教|戏曲|社会与法|"
                   r"新闻|国防军事|外语纪录|少儿|音乐|农业农村|欧美洲|文旅|高清|超清|标清)$", "", x).strip())
        add(re.sub(r"(频道|台)$", "", x).strip())
    return out


# 台标别名（CCTV5P / CCTV4K / CGTN* 等 13 条）与熊猫频道正则已统一维护在
# bm_bend.json（alias 段 + regex 段），本文件不再保留私有别名表。


def resolve_logo(name, group, logos, repo_base):
    """先走 fy 别名，再按 heb 的同一套规则，返回 (url, tier)"""
    last_url, last_tier = None, "无"
    for cand in logo_candidates(name):
        # 别名与熊猫正则全在 bm_bend.json，hebmod.resolve 会统一处理
        url, tier = hebmod.resolve(cand, group, logos, repo_base)
        if tier != "兜底暂无图标":
            return url, tier
        last_url, last_tier = url, tier
    return last_url, last_tier


def restyle(txt, logos, repo_base, fallback="keep", upper_tvg=False, want_logo=True):
    """频道名去 -MCP 标记 + 英文大写；台标匹配键优先 tvg-name，缺失时退回显示名"""
    preamble, records = parse_records(txt)
    tiers = collections.Counter()
    logo_urls = {}

    for rec in records:
        m = NAME_SPLIT_RE.match(rec[0])
        if not m:
            continue
        attrs, _, name = m.group(1), m.group(2), m.group(3)
        attrs = re.sub(r'^(#EXTINF:[-0-9]+)\s+', r'\1 ', attrs, count=1)   # 上游有两处空格，压成一个
        group = record_group(rec)

        tvg_match = ATTR_NAME_RE.search(attrs)
        match_name = tvg_match.group(2).strip() if tvg_match else ""
        if not match_name:
            match_name = name

        if want_logo:
            url, tier = resolve_logo(match_name, group, logos, repo_base)
            action = "set"
            if tier == "兜底暂无图标":
                if fallback == "keep":
                    tier, action = "兜底-保留上游台标", "keep"
                elif fallback == "none":
                    tier, action = "兜底-无台标", "remove"
                # fallback == "hebei" 时继续用暂无图标v2.png
        else:
            url, tier, action = None, "未处理", "keep"
        tiers[tier] += 1

        if action == "set" and url:
            logo_urls[url] = logo_urls.get(url, 0) + 1
            if ATTR_LOGO_RE.search(attrs):
                attrs = ATTR_LOGO_RE.sub(lambda x: x.group(1) + url + x.group(3), attrs, count=1)
            elif " group-title=" in attrs:
                attrs = attrs.replace(" group-title=", ' tvg-logo="%s" group-title=' % url, 1)
            else:
                attrs = attrs + ' tvg-logo="%s"' % url
        elif action == "remove":
            attrs = re.sub(r'\s+tvg-logo="[^"]*"', "", attrs, count=1)

        newname = re.sub(r"\s+", " ", strip_mcp(name)).strip()
        newname = upper_ascii(newname)

        def fix_name(x):
            v = strip_mcp(x.group(2)).strip()
            return x.group(1) + (upper_ascii(v) if upper_tvg else v) + x.group(3)

        attrs = ATTR_NAME_RE.sub(fix_name, attrs, count=1)
        # tvg-id 一律改成本仓 EPG 的频道 id（canon），与 epg/epg.xml 对齐
        attrs = hebmod.set_epg_id(attrs, hebmod.epg_id(newname))

        rec[0] = attrs + "," + newname

    header = [l for l in preamble if l.strip().startswith("#EXTM3U")]
    other_head = [l for l in preamble if not l.strip().startswith("#EXTM3U")]
    # 头部只认本仓 EPG：上游自带的 x-tvg-url 先剥掉，再写自己的
    hdr = header[0] if header else "#EXTM3U"
    hdr = re.sub(r'\s*x-tvg-url="[^"]*"', "", hdr).rstrip()
    hdr = hdr + ' x-tvg-url="%s"' % hebmod.epg_url("fy")
    lines = [hdr]
    lines.extend(other_head)
    for rec in records:
        lines.extend(rec)
    return "\n".join(lines).rstrip() + "\n", tiers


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
FILTER_MAX_DEAD_RATIO = 0.3     # 失效超过 30% 判为探测端异常，本轮不删任何频道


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
    ap.add_argument("--url", default=None, help="临时覆盖用；默认只读环境变量 %s" % ENV_KEY)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--strip-credentials", action="store_true",
                    help="抹掉地址里的 userid/sign/auth_token（默认保留，去掉会导致播不了）")
    ap.add_argument("--no-regroup", action="store_true", help="跳过分组改名/排序/隐藏")
    ap.add_argument("--no-logos", action="store_true", help="不改台标（保留上游 tvg-logo）")
    ap.add_argument("--logo-fallback", choices=["keep", "hebei", "none"], default="hebei",
                    help="命不中时：keep 保留上游台标 / hebei 用暂无图标v2.png（默认）/ none 不挂台标")
    ap.add_argument("--upper-tvg-name", action="store_true", help="tvg-name 也一起转大写（可能影响 EPG 匹配）")
    ap.add_argument("--repo-base", default=hebmod.DEFAULT_REPO_BASE, help="logo/ 的公开访问根地址")
    ap.add_argument("--skip-filter", action="store_true", help="不剔除失效链接（默认生成后探测）")
    args = ap.parse_args()

    url = (args.url or os.environ.get(ENV_KEY) or "").strip()
    if url:
        data = fetch(url)
        if not data:
            sys.exit("抓取失败：响应为空，保留原文件")
        txt = normalize(data)
        if not txt.startswith("#EXTM3U"):
            sys.exit("抓取失败：响应不是 m3u（可能鉴权失效），保留原文件")
        n = txt.count("#EXTINF")
        if n < MIN_CHANNELS:
            sys.exit("抓取失败：只解析到 %d 个频道（少于 %d），保留原文件" % (n, MIN_CHANNELS))
        src_note = "已抓取: %s" % url.split("?")[0]
    else:
        # 无 URL 时退化为：只对现有 --out 文件做本地重排
        if not os.path.exists(args.out):
            sys.exit("缺少环境变量 %s：上游订阅地址不写在代码里，请放到仓库 Secret %s"
                     % (ENV_KEY, ENV_KEY))
        with io.open(args.out, encoding="utf-8", errors="replace") as f:
            txt = normalize(f.read().encode("utf-8"))
        n = txt.count("#EXTINF")
        src_note = "未提供 %s，仅本地重排现有文件" % ENV_KEY

    hits = 0
    if args.strip_credentials:
        txt, hits = clean_list(txt)

    dropped = 0
    if args.no_regroup:
        before = after = collections.Counter()
    else:
        txt, before, after, dropped = regroup(txt)

    # 频道名清理（-MCP）+ 英文大写 + 台标换成 heb 规则
    logos = {}
    if not args.no_logos:
        logos = hebmod.load_logo_dir()
    txt, tiers = restyle(txt, logos, args.repo_base,
                         fallback=args.logo_fallback,
                         upper_tvg=args.upper_tvg_name,
                         want_logo=not args.no_logos)

    txt = encode_logos(txt)
    hebmod.atomic_write(args.out, txt)

    print(src_note)
    print("已写入:", args.out)
    print("频道数 %d → %d | 隐藏 %d | 体积 %d 字节 | 凭证参数：%s"
          % (n, txt.count("#EXTINF"), dropped, len(txt.encode("utf-8")),
             ("已抹掉 %d 条（--strip-credentials）" % hits) if args.strip_credentials else "保留"))
    if args.no_regroup:
        if not args.skip_filter:
            filter_dead_links(args.out)
        return
    print("-- 分组（上游 → 输出）--")
    for g in sorted(before, key=lambda x: -before[x]):
        print("  %-12s %3d → %s %d" % (g, before[g], GROUP_MAP.get(g, g),
                                       after.get(GROUP_MAP.get(g, g), 0)))
    print("-- 输出分组顺序 --")
    for g in GROUP_ORDER:
        if after.get(g):
            print("  %-12s %3d" % (g, after[g]))
    for g in after:
        if g not in GROUP_ORDER:
            print("  %-12s %3d  (未在顺序表内，排在最后)" % (g, after[g]))
    print("-- 台标匹配（共 %d 条）--" % sum(tiers.values()))
    for k, v in sorted(tiers.items(), key=lambda x: -x[1]):
        print("  %-22s %3d" % (k, v))


    if not args.skip_filter:
        filter_dead_links(args.out)

if __name__ == "__main__":
    main()
