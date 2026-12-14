#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把河北联通 UDP 组播列表（udp）转成 hb.m3u（带台标，udpxy 地址）。

台标名单不再依赖本地 PNG：从公开仓库 chshch1/Csc-TV 的 logo/ 目录拉文件名清单，
台标 URL 也指向那里，名单与链接永远一致。
节目单同样落在 epg/epg.xml：tvg-id 写 canon(频道名)，头部带 x-tvg-url。

规则只有一个数据文件：bm_bend.json（人工维护，替代原 rules.json）
    alias          普通别名      "睛彩河北" -> "河北睛彩"
    regex          正则别名      "^美丽河北.*$" -> "河北文旅慢直播"
    contains       频道名包含    "承德" -> 承德（可带 exclude 例外词）
    group          分组兜底      "县级高清" -> "河北县级高清"
    fallback       最终兜底      "暂无图标"
另有一个自动刷新的文件：
    bm_yuan.json          由 laqu_bm_bd.py 从 taksssss/tv 刷新

查表顺序（前一级命中即停）：
    1) 本仓 同名 PNG
    2) 去掉 4K/高清 等后缀再查同名
    3) alias_local（上面各段规则）
    4) alias_upstream（上游别名）
    5) regex
    6) contains（地市名，支持 exclude）
    7) group 分组兜底
    8) fallback（暂无图标v2）

同名频道有多个组播地址时，两条同名并列输出，不加 (线路2) 标记。

地址改写:
    rtp://239.253.92.83:8012 -> http://<udpxy>:4022/udp/239.253.92.83:8012

用法:
    python3 laqu_hebei.py
    python3 laqu_hebei.py --prefix http://10.0.0.5:4022/udp/
    python3 laqu_hebei.py --rules ./bm_bend.json --no-upstream-alias
"""
import argparse
import io
import json
import os
import re
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LOGO_DIR = os.path.join(HERE, "logo")
DEFAULT_SRC = os.path.join(HERE, "udp")
DEFAULT_OUT = os.path.join(HERE, "hb.m3u")
# 规则总表：别名 + regex/contains/group/fallback 全在这一个文件里
DEFAULT_RULES = os.path.join(HERE, "bm_bend.json")
# 别名分两级：自建（bm_bend.json，先查）→ 上游（taksssss/tv，后查）
DEFAULT_ALIAS_UPSTREAM = os.path.join(HERE, "bm_yuan.json")
# udpxy 前缀：从环境变量 UDP_PREFIX 取（Actions 里由 Secret 注入），仓库不落明文主机名。
# 本地手动跑就 export UDP_PREFIX=http://<你的udpxy>:4022/udp/，或直接 --prefix 传。
DEFAULT_PREFIX = (os.environ.get("UDP_PREFIX") or "").strip()

# 台标 PNG 的公开访问根地址（PNG 就在本仓 logo/，随仓库一起走）
DEFAULT_REPO_BASE = "https://gcore.jsdelivr.net/gh/chshch1/Csc-TV@main/logo"
# 台标文件名清单（git trees 接口，目录超过 1000 项也能拿全）
DEFAULT_NAMES_URL = "https://api.github.com/repos/chshch1/Csc-TV/git/trees/main?recursive=1"
# 同一份清单的纯文本版（公开，无需 token，优先用它；git trees 接口匿名常被 403 限流）
KEEP_TXT_URL = "https://raw.githubusercontent.com/chshch1/Csc-TV/main/logo/keep.txt"

# 合并后的节目单（epg/epg.xml，由 build_epg.py 生成）
# 频道 id 口径 = canon(频道名)，与那份 XMLTV 里的 <channel id> 同源。
# 地址固定用 gcore @main 的 gz 版：播出端拿到的传输体积小（明文 1MB → gz 约 84KB），
# 国内访问 jsDelivr 的可用性也明显好于 raw.githubusercontent。
# 注意 jsDelivr 对 @main 的 s-maxage 是 43200（12 小时），靠本仓 laqu_epg.yml 在每次
# 实际提交后调 purge.jsdelivr.net 主动刷缓存（epg.xml.gz / epg.xml 两条都刷），否则会读到旧版。
EPG_URL = "https://gcore.jsdelivr.net/gh/chshch1/Csc-TV@main/epg/epg.xml.gz"

# x-tvg-url 防缓存：末尾追加唯一 query，播放器按 URL 记账，看到新地址才会重新下节目单。
# 默认按天换代（v=hb20261214），同一天内多次构建保持同一个值，不制造无意义提交；
# 想让每次构建都变（例如上游 EPG 一天刷多次），工作流里加环境变量 EPG_STAMP=${{ github.run_id }}。
EPG_STAMP_ENV = "EPG_STAMP"


def epg_url(tag=""):
    """带防缓存参数的 EPG 地址；tag 用来区分 hb / fy / cj，避免播放器把三份当成同一条链接。"""
    stamp = (os.environ.get(EPG_STAMP_ENV) or "").strip()
    if not stamp:
        # 固定按北京时间取日期：runner 是 UTC，直接用 localtime 会在早上 8 点前落到前一天
        stamp = time.strftime("%Y%m%d", time.gmtime(time.time() + 8 * 3600))
    q = "%s-%s" % (stamp, tag) if tag else stamp
    return "%s%sv=%s" % (EPG_URL, "&" if "?" in EPG_URL else "?", q)

# 规则文件缺失时的最小兜底
FINAL_FALLBACK = "暂无图标v2"
CLEAR_SUFFIX = r"(8k高清|4k高清|8k|4k|fhd|hdr|高清|普清|超清|标清|hd|sd)"

# 源文件：新版叫 udp，老名字保留作兼容（改名过渡期跑不挂）
SRC_CANDIDATES = ["udp", "udp列表.txt"]


def norm(s):
    s = re.sub(r"\s+", "", s.strip().lower())
    return s.replace("（", "(").replace("）", ")")


def canon(s):
    """EPG 频道 id：与 epg/build_epg.py 的 canon 完全一致

    去空白/短横/点号 → 剥 4K/高清/普清 后缀 → 小写。EPG 侧常写 CCTV-13、列表侧写 CCTV13，
    不去短横就对不上；CCTV4K 剥完只剩 cctv，会和真叫 CCTV 的台撞，这类保留原样。
    """
    s = re.sub(r"\s+", "", str(s).strip().lower()).replace("（", "(").replace("）", ")")
    s = re.sub(r"[\-_·・.]+", "", s)
    t = s
    for _ in range(4):          # 后缀可能叠着写：cctv164k-hdr → cctv164khdr → cctv16
        t2 = re.sub(CLEAR_SUFFIX + r"$", "", t)
        if t2 == t or t2 in ("cctv", "cgtn", "cctv+", ""):
            break               # 剥到裸 cctv 会和真叫 CCTV 的台撞，停在上一级
        t = t2
    return s if t in ("cctv", "cgtn", "cctv+", "") else t


ATTR_ID_ATTR_RE = re.compile(r'(tvg-id=")([^"]*)(")')
ATTR_NAME_ATTR_RE = re.compile(r'(tvg-name=")([^"]*)(")')


def set_epg_id(attrs, id_val):
    """把 tvg-id 写成 EPG 频道 id

    有 tvg-id 就覆盖；没有就插在 tvg-name 前；连 tvg-name 都没有（cj 那种纯 txt 订阅）
    就追加到属性段末尾。插入时必须自带前后空格，否则会粘成 tvg-id="x"tvg-name=。
    """
    if ATTR_ID_ATTR_RE.search(attrs):
        return ATTR_ID_ATTR_RE.sub(lambda m: m.group(1) + id_val + m.group(3), attrs, count=1)
    if ATTR_NAME_ATTR_RE.search(attrs):
        return ATTR_NAME_ATTR_RE.sub(lambda m: 'tvg-id="%s" %s' % (id_val, m.group(0)), attrs, count=1)
    return attrs.rstrip() + ' tvg-id="%s"' % id_val


def alias_target(name, rules=None):
    """别名表里的标准名（自建优先、上游其次）；没命中返回 None"""
    r = rules if rules is not None else get_rules()
    k = norm(name)
    for key in ("alias_local_n", "alias_upstream_n"):
        v = r.get(key, {}).get(k)
        if v:
            return str(v)
    return None


def epg_id(name, rules=None):
    """EPG 频道 id：优先用别名表标准名（如 CCTV5P → CCTV5+ → cctv5+），其次原名"""
    return canon(alias_target(name, rules) or name)


def atomic_write(path, text):
    """先写 .tmp 再 rename：进程被杀也不会留下半截列表"""
    tmp = path + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def find_src():
    for rel in SRC_CANDIDATES:
        p = os.path.join(HERE, rel)
        if os.path.exists(p):
            return p
    raise SystemExit("找不到 UDP 列表：udp 或 udp列表.txt")


def _fetch_logo_names(url, timeout=30):
    """从本仓 logo/ 目录拿 PNG 文件名清单（远端兜底，正常走本地目录）"""
    req = urllib.request.Request(url, headers={
        "User-Agent": "Csc-TV",
        "Accept": "application/vnd.github+json",
    })
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    # 树接口：目录超过 1000 项也能拿全（Contents API 会截断）
    if isinstance(data, dict) and "tree" in data:
        out = []
        for it in data["tree"]:
            path = str(it.get("path", ""))
            if (it.get("type") == "blob" and path.lower().endswith(".png")
                    and path.replace("\\", "/").startswith("logo/")):
                out.append(path.rsplit("/", 1)[-1][:-4])
        if data.get("truncated"):
            print("警告：文件树被截断，台标名单可能不全")
        return out
    if not isinstance(data, list):
        raise ValueError("响应不是目录或树")
    return [it["name"][:-4] for it in data
            if isinstance(it, dict) and str(it.get("name", "")).lower().endswith(".png")]


def load_logo_dir(names_url=None):
    """返回 {归一化名: 文件名主干}。

    本地 logo/ 有 PNG 就用本地（离线可跑）；一个都没有才去远端目录清单拉。
    远端也拉不到时返回空表，后续降级到 group / 兜底台标，不崩。
    """
    out = {}
    if os.path.isdir(LOGO_DIR):
        for f in sorted(os.listdir(LOGO_DIR)):
            if f.lower().endswith(".png"):
                out[norm(f[:-4])] = f[:-4]
        if out:
            return out
    try:
        for stem in _fetch_logo_names(names_url or DEFAULT_NAMES_URL):
            out[norm(stem)] = stem
        if out:
            print("台标名单：git trees 取到 %d 个（logo 实际文件）" % len(out))
            return out
        raise ValueError("文件树为空")
    except Exception as e:
        print("文件树接口不可用（%s），退回 keep.txt 快照（只含列表引用过的名）" % e)
    try:
        req = urllib.request.Request(KEEP_TXT_URL, headers={"User-Agent": "Csc-TV"})
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = r.read().decode("utf-8-sig")
        stems = [l.strip() for l in txt.splitlines()
                 if l.strip() and not l.strip().startswith("#")]
        stems = [s[:-4] if s.lower().endswith(".png") else s for s in stems]
        if not stems:
            raise ValueError("keep.txt 为空")
        for s in stems:
            out[norm(s)] = s
        print("台标名单：keep.txt 快照取到 %d 个" % len(out))
        return out
    except Exception as e:
        print("警告：本仓 台标清单拉取失败（%s），仅用兜底台标" % e)
    return out



def encode(url):
    """非 ASCII 字符百分号编码，ASCII 部分不动"""
    return urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%~")


# ---------------------------------------------------------------- 规则

def _read_json(path):
    """读 JSON；不存在或坏掉都返回 None，由调用方降级"""
    if not os.path.exists(path):
        return None
    try:
        return json.load(io.open(path, encoding="utf-8-sig"))
    except Exception as e:
        print("警告：%s 解析失败（%s）" % (os.path.basename(path), e))
        return None


def _alias_map(raw):
    """别名表兼容两种写法：{"alias": {...}} 或直接平铺 {"别名": "标准名"}"""
    if not isinstance(raw, dict):
        return {}
    inner = raw.get("alias")
    src = inner if isinstance(inner, dict) else raw
    return {str(k): v for k, v in src.items()
            if isinstance(v, str) and not str(k).startswith("_")}


def _norm_map(m):
    """键归一化后的查表副本（同名保留第一个）"""
    out = {}
    for k, v in m.items():
        out.setdefault(norm(k), v)
    return out


def read_rules(path=None, use_upstream=True):
    """裸读规则（resolve 被 import 复用时也走这里）

    规则全部集中在 bm_bend.json：
        alias / alias_groups / regex / contains / group / fallback
    上游别名单独一份 bm_yuan.json，由 laqu_bm_bd.py 定期刷新。
    """
    rules = {"alias_local": {}, "alias_upstream": {}, "regex": [], "contains": [],
             "group": {}, "fallback": FINAL_FALLBACK,
             "alias_local_n": {}, "alias_upstream_n": {}}
    path = path or DEFAULT_RULES
    raw = _read_json(path)
    if not isinstance(raw, dict):
        print("警告：规则文件 %s 不存在或不可读，只用兜底台标" % path)
        raw = {}

    base = os.path.dirname(os.path.abspath(path))

    # 自建别名：只从本次传入的规则文件读，--rules 换文件才真的换规则
    local = {}
    mine = _alias_map(raw)
    if mine:
        local.update(mine)
        print("自建别名表：%s %d 条" % (os.path.basename(path), len(mine)))
    rules["alias_local"] = local

    # 上游别名：bm_yuan.json（由 laqu_bm_bd.py 定期刷新）
    if use_upstream:
        up = _alias_map(_read_json(os.path.join(base, os.path.basename(DEFAULT_ALIAS_UPSTREAM))))
        src = "bm_yuan.json"
        rules["alias_upstream"] = up
        if up:
            print("上游别名表：%s %d 条" % (src, len(up)))

    rules["alias_local_n"] = _norm_map(rules["alias_local"])
    rules["alias_upstream_n"] = _norm_map(rules["alias_upstream"])

    if isinstance(raw.get("group"), dict):
        rules["group"] = raw["group"]
    if isinstance(raw.get("regex"), list):
        rules["regex"] = [(str(p), str(t)) for p, t in raw["regex"]]
    if isinstance(raw.get("contains"), list):
        rules["contains"] = raw["contains"]
    if raw.get("fallback"):
        rules["fallback"] = str(raw["fallback"])
    return rules


def check_rules(rules, logos):
    """规则自检：写错的东西在这里暴露，而不是静默落兜底"""
    warns = []
    for pat, _ in rules.get("regex", []):
        try:
            re.compile(pat)
        except re.error as e:
            warns.append("regex %r 无法编译：%s" % (pat, e))
    for label, key in (("自建别名", "alias_local"), ("上游别名", "alias_upstream")):
        bad = [(k, v) for k, v in rules.get(key, {}).items() if norm(v) not in logos]
        if bad:
            warns.append("%s 有 %d 条目标不在 logo，例：%s"
                         % (label, len(bad), "、".join("%s→%s" % x for x in bad[:3])))
    for c in rules.get("contains", []):
        if norm(str(c.get("target", ""))) not in logos:
            warns.append("contains[%s] 目标 %s 不在 logo" % (c.get("name"), c.get("target")))
    for g, v in rules.get("group", {}).items():
        if norm(v) not in logos:
            warns.append("group[%s] 目标 %s 不在 logo" % (g, v))
    seen, dup = set(), []
    for k in rules.get("alias_local", {}):
        nk = norm(k)
        if nk in seen:
            dup.append(k)
        seen.add(nk)
    if dup:
        warns.append("自建别名归一化后重复：%s" % dup[:5])
    if norm(str(rules.get("fallback", ""))) not in logos:
        warns.append("fallback %s 不在 logo" % rules.get("fallback"))

    for w in warns[:12]:
        print("规则告警：%s" % w)
    if len(warns) > 12:
        print("规则告警：……共 %d 条" % len(warns))
    return warns


_MODULE_RULES = None


def get_rules():
    """模块级懒加载：laqu_fyang.py / laqu_caiji.py import 本模块复用时自动生效"""
    global _MODULE_RULES
    if _MODULE_RULES is None:
        _MODULE_RULES = read_rules(DEFAULT_RULES, use_upstream=True)
        print("台标规则：自建别名 %d + 上游别名 %d + regex %d + contains %d + group %d"
              % (len(_MODULE_RULES["alias_local"]), len(_MODULE_RULES["alias_upstream"]),
                 len(_MODULE_RULES["regex"]), len(_MODULE_RULES["contains"]),
                 len(_MODULE_RULES["group"])))
    return _MODULE_RULES


# ---------------------------------------------------------------- 匹配

def resolve(name, group, logos, repo_base, rules=None):
    """返回 (台标 URL 或 None, 匹配方式)"""
    r = rules if rules is not None else get_rules()
    k = norm(name)
    stem = None
    tier = ""

    if k in logos:
        stem, tier = logos[k], "logo同名"
    else:
        t = re.sub(CLEAR_SUFFIX + r"$", "", k)
        if t in logos:
            stem, tier = logos[t], "logo去后缀"
        else:
            # 别名两级：自建先查，目标不可用再退到上游，最后才走正则/地市
            for _key, _label in (("alias_local_n", "自建别名"), ("alias_upstream_n", "上游别名")):
                _v = r.get(_key, {}).get(k)
                if _v is not None and norm(_v) in logos:
                    stem, tier = logos[norm(_v)], _label
                    break
            if stem is None:
                for pat, rep in r.get("regex", []):
                    if re.search(pat, k) and norm(rep) in logos:
                        stem, tier = logos[norm(rep)], "logo别名"
                        break
                if stem is None:
                    # 频道名“带”地市名即用地市台标（不限定在开头），命中例外词则跳过
                    for c in r.get("contains", []):
                        cn = norm(str(c.get("name", "")))
                        tg = norm(str(c.get("target", "")))
                        if not cn or cn not in k or tg not in logos:
                            continue
                        if any(x in k for x in c.get("exclude", ())):
                            continue
                        stem, tier = logos[tg], "logo地市"
                        break

    if stem is None and group in r.get("group", {}):
        gj = norm(r["group"][group])
        if gj in logos:
            stem, tier = logos[gj], "分组兜底"

    if stem is not None:
        return repo_base.rstrip("/") + "/" + encode(stem + ".png"), tier

    # 台标只来自 logo：上游 iconList 与 m3u 自带的 tvg-logo 一律不用，直接兜底
    fb = norm(str(r.get("fallback") or FINAL_FALLBACK))
    if fb in logos:
        return repo_base.rstrip("/") + "/" + encode(logos[fb] + ".png"), "兜底暂无图标"

    return None, "无"


# ---------------------------------------------------------------- 主流程

import concurrent.futures
import urllib.error

# ---------------------------------------------------------------- 失效链接剔除
# 生成后立刻探测地址存活：失效与存疑频道默认一并剔除；strict=False 时仅剔除两轮均失效频道。
# 注意 strict=True（默认）下"存疑"（超时 / DNS 失败）只探到一次就删，只有"确定失效"
# 才走两轮复核——udpxy 抖动时宁可多删，也不要带一堆放不出的台。
# 判定三档：有效（2xx/3xx；401/403/429/451 视为地区/防盗链限制，仍保留）/
#           失效（404/410/503、连接被拒绝）/ 存疑（超时、DNS 失败等，strict=True 时剔除）
FILTER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
             "Player")
FILTER_DEAD_CODES = (404, 410, 503)
FILTER_SOFT_CODES = (401, 403, 429, 451)
FILTER_THREADS = 16
FILTER_TIMEOUT = 6
# 这四组不参与失效探测：央视频道 / 卫视频道 / 高清频道 / 河北频道 都是本地组播的骨干台，探到假死会把整台删掉
PROTECT_GROUPS = ("央视频道", "卫视频道", "高清频道", "河北频道")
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


def _pad_disp(s, width):
    """按终端显示宽度左对齐（中日韩字符按 2 列计），用于日志里的频道名对齐"""
    n = sum(2 if ord(c) > 0x2E80 else 1 for c in s)
    return s + " " * max(1, width - n)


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


def filter_dead_links(path, strict=True, skip_groups=()):
    """就地剔除失效及存疑频道，返回保留条数；strict=False 时仅剔除两轮均失效的频道。
    skip_groups 里的分组整组不参与探测，也就不可能被删。"""
    if not os.path.exists(path):
        print("链接探测：%s 不存在，跳过" % path)
        return 0
    lines = io.open(path, encoding="utf-8", errors="replace").read().split("\n")
    blocks, urls, grps, i = [], [], [], 0
    while i < len(lines):
        if lines[i].startswith("#EXTINF"):
            j = i + 1
            while j < len(lines) and (not lines[j].strip() or lines[j].startswith("#")):
                j += 1
            if j < len(lines):
                u = lines[j].strip()
                mm = re.search(r'group-title="([^"]*)"', lines[i])
                blocks.append((i, j + 1, u))
                urls.append(u)
                grps.append(mm.group(1) if mm else "")
                i = j + 1
                continue
        i += 1

    guard = set(skip_groups)
    protected = {u for u, g in zip(urls, grps) if g in guard}
    uniq = sorted(u for u in set(urls)
                  if u.lower().startswith(("http://", "https://")) and u not in protected)
    if protected:
        print("链接探测：跳过分组 %s | %d 条不参与探测（整组保留）"
              % (" / ".join(skip_groups), len(protected)))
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

    # 失效比例异常高 → 只能是探测端网络受限（udpxy 半挂等），本次一条不删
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
    atomic_write(path, out)
    print("剔除频道 %d 条，%s 现有 %d 频道" % (dropped, os.path.basename(path), len(kept)))
    if gone:
        hard = sum(1 for g in gone if g[2] == "确认失效")
        print("   被删明细：确认失效 %d / 存疑超时 %d" % (hard, len(gone) - hard))
        for nm, u, st in gone[:40]:
            print("     %s%s  [%s]" % (_pad_disp(nm or "(未命名)", 20), u[:110], st))
        if len(gone) > 40:
            print("     … 另有 %d 条未列出" % (len(gone) - 40))
    return len(kept)


def parse_udp(path):
    rows, cur = [], None
    with io.open(path, encoding="utf-8-sig") as f:
        for raw in f:
            s = raw.strip()
            if not s or s.startswith("#"):
                continue
            if s.endswith(",#genre#"):
                cur = s[: -len(",#genre#")].strip()
                continue
            if "," not in s:
                continue
            name, url = s.split(",", 1)
            rows.append((cur or "未分组", name.strip(), url.strip()))
    return rows


def rewrite(url, prefix):
    m = re.match(r"(rtp|udp)://(.+)$", url, re.I)
    if m:
        return prefix.rstrip("/") + "/" + m.group(2)
    return url


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=None)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--prefix", default=DEFAULT_PREFIX)
    ap.add_argument("--repo-base", default=DEFAULT_REPO_BASE)
    ap.add_argument("--names-url", default=DEFAULT_NAMES_URL, help="台标文件名清单接口")
    ap.add_argument("--rules", default=DEFAULT_RULES, help="规则总表 JSON（默认 bm_bend.json）")
    ap.add_argument("--no-upstream-alias", action="store_true",
                    help="不并入上游别名表（只用自建别名 + 自有规则）")
    ap.add_argument("--skip-filter", action="store_true",
                    help="整轮跳过失效探测（含 %s，产物保留全量）" % " / ".join(PROTECT_GROUPS))
    args = ap.parse_args()
    if not args.prefix:
        raise SystemExit("缺少 udpxy 前缀：设置环境变量 UDP_PREFIX，或加 --prefix http://<host>:4022/udp/")

    src = args.src or find_src()
    logos = load_logo_dir(args.names_url)
    rules = read_rules(args.rules, use_upstream=not args.no_upstream_alias)
    if logos:
        check_rules(rules, logos)
    print("台标规则：自建别名 %d + 上游别名 %d + regex %d + contains %d + group %d | fallback %s"
          % (len(rules["alias_local"]), len(rules["alias_upstream"]), len(rules["regex"]),
             len(rules["contains"]), len(rules["group"]), rules["fallback"]))
    print("EPG 地址：%s" % epg_url("hb"))

    rows = parse_udp(src)

    lines = ['#EXTM3U x-tvg-url="%s"' % epg_url("hb")]
    tiers = {}
    miss = []

    for group, name, url in rows:
        logo, tier = resolve(name, group, logos, args.repo_base, rules)
        tiers[tier] = tiers.get(tier, 0) + 1
        if not logo:
            miss.append((group, name))

        info = '#EXTINF:-1 tvg-id="%s" tvg-name="%s"' % (epg_id(name, rules), name)
        if logo:
            info += ' tvg-logo="%s"' % logo
        info += ' group-title="%s",%s' % (group, name)
        lines.append(info)
        lines.append(rewrite(url, args.prefix))

    lines.insert(1, "# 河北联通IPTV | 共 %d 频道 | 有台标 %d | 无台标 %d | 地址前缀 %s"
                 % (len(rows), len(rows) - len(miss), len(miss), args.prefix))

    atomic_write(args.out, "\n".join(lines) + "\n")

    print("已生成:", args.out)
    print("频道总数 %d | 有台标 %d | 无台标 %d" % (len(rows), len(rows) - len(miss), len(miss)))
    for k, v in sorted(tiers.items(), key=lambda x: -x[1]):
        print("   %-22s %d" % (k, v))
    if miss:
        print("无台标频道:")
        for g, n in miss:
            print("   [%s] %s" % (g, n))


    if args.skip_filter:
        print("链接探测：已按 --skip-filter 跳过，产物保留上游全量 %d 条" % len(rows))
    else:
        filter_dead_links(args.out, skip_groups=PROTECT_GROUPS)

if __name__ == "__main__":
    main()
