#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成 bm_yuan.json（上游别名表），供 laqu_hebei.py 的第二级别名查询使用。

自建别名在 bm_bend.json 里（人工维护，本脚本不碰）；本脚本只管上游那份，定期刷新即可。
匹配顺序：同名 → 去后缀 → alias_local（自建）→ alias_upstream（本脚本产出）→ regex
→ contains → group → iconList → 兜底。

取材：默认只走上游镜像
    https://raw.githubusercontent.com/taksssss/tv/main/ku9/alias.json
拿不到就保留现有 bm_yuan.json 不动。
112114 官方别名页在云主机上长期 503，默认不抓；需要时加 --from-official，失败自动退回镜像。

产出的是「别名 → 标准频道名」的扁平表，且只保留目标在 logo 里真实存在的条目
（否则映射过去也是死链）。同一条目在多个频道下重复出现时，取第一个。

安全阀：新表条数少于现有表的 80%，判为上游抖动，不覆盖。

用法:
    python3 laqu_bm_bd.py                  # 生成/更新 bm_yuan.json
    python3 laqu_bm_bd.py --dry-run        # 只看统计不落盘
    python3 laqu_bm_bd.py --from-official  # 先试官方别名页，失败退回镜像
"""
import argparse
import io
import json
import os
import re
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "bm_yuan.json")

OFFICIAL_URL = "https://epg.112114.xyz/alias"
MIRROR_URL = "https://raw.githubusercontent.com/taksssss/tv/main/ku9/alias.json"
NAMES_URL = "https://api.github.com/repos/chshch1/Csc-TV/git/trees/main?recursive=1"
KEEP_TXT_URL = "https://raw.githubusercontent.com/chshch1/Csc-TV/main/logo/keep.txt"

UA = {"User-Agent": "Mozilla/5.0 (compatible; Csc-TV/1.0)"}
# 长度 <=2 的纯字母数字、或单字符别名基本是噪声（"1"、"aa"、"每"），会误配到无关键道
NOISE = re.compile(r"^(?:[0-9a-z]{1,2}|.)$")
# 上游别名常带 3~4 位编号前缀（"001民視第一"），去掉；"4K超清" 这种不受影响
NUM_PREFIX = re.compile(r"^\d{3,4}(?=[\u4e00-\u9fa5A-Za-z])")


def clean_alias(a):
    a = str(a).replace("\u200b", "").replace("&nbsp;", " ").strip()
    a = NUM_PREFIX.sub("", a).strip()
    return a


def norm(s):
    s = re.sub(r"\s+", "", str(s).strip().lower())
    return s.replace("（", "(").replace("）", ")")


def get(url, timeout=40):
    req = urllib.request.Request(url, headers=dict(UA))
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token and "api.github.com" in url:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def logo_stems():
    """logo 里真实存在的文件名主干集合（归一化）

    优先读 git trees 接口（logo 真实文件清单）（无需 token），失败才退回 keep.txt 快照。
    注意 raw.githubusercontent 与 api.github.com 是两套限流，前者基本不会 403。
    """
    try:
        data = json.loads(get(NAMES_URL).decode("utf-8"))
        if isinstance(data, dict) and "tree" in data:
            names = [str(it.get("path", "")).rsplit("/", 1)[-1][:-4]
                     for it in data["tree"]
                     if it.get("type") == "blob" and str(it.get("path", "")).lower().endswith(".png")]
        else:
            names = [str(it["name"])[:-4] for it in data
                     if isinstance(it, dict) and str(it.get("name", "")).lower().endswith(".png")]
        if names:
            print("台标清单来源：git trees（logo 实际文件 %d 个）" % len(names))
            return {norm(n) for n in names}
        raise ValueError("文件树为空")
    except Exception as e:
        print("文件树接口不可用（%s），退回 keep.txt 快照（只含列表引用过的名）" % e)

    txt = get(KEEP_TXT_URL).decode("utf-8-sig")
    names = [l.strip() for l in txt.splitlines()
             if l.strip() and not l.strip().startswith("#")]
    names = [n[:-4] if n.lower().endswith(".png") else n for n in names]
    if not names:
        raise ValueError("keep.txt 为空")
    print("台标清单来源：keep.txt 快照 %d 个" % len(names))
    return {norm(n) for n in names}

def from_official():
    """解析官方别名页：<p> 内每行形如 '别名 --> 频道'"""
    html = get(OFFICIAL_URL).decode("utf-8", "ignore")
    if "<p" not in html.lower():
        raise ValueError("页面结构不符（疑似错误页）")
    pairs = re.findall(r"([^\s<>]{1,40})\s*-{1,3}>\s*([^\s<>]{1,40})", html)
    if len(pairs) < 100:
        raise ValueError("只解析到 %d 条，判为异常" % len(pairs))
    out = {}
    for alias, chan in pairs:
        alias, chan = clean_alias(alias), clean_alias(chan)
        if alias and chan and norm(alias) != norm(chan):
            out.setdefault(norm(alias), chan)
    return out, "官方别名页"


def from_mirror():
    """上游镜像：{标准频道名: "别名1,别名2,别名3"}（值是逗号分隔的字符串，不是列表）"""
    raw = json.loads(get(MIRROR_URL).decode("utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError("镜像结构不是字典")
    out = {}
    for chan, blob in raw.items():
        chan = str(chan).strip()
        if isinstance(blob, (list, tuple)):
            items = blob
        else:
            items = str(blob).split(",")
        for a in items:
            a = clean_alias(a)
            if a and norm(a) != norm(chan):
                out.setdefault(norm(a), chan)
    if len(out) < 100:
        raise ValueError("镜像只得到 %d 条，判为异常" % len(out))
    return out, "上游镜像"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--from-official", action="store_true",
                    help="先试 112114 官方别名页（云主机常 503），失败自动退回 taksssss/tv 镜像")
    args = ap.parse_args()

    try:
        stems = logo_stems()
        print("logo 清单：%d 个" % len(stems))
    except Exception as e:
        print("台标清单获取失败（%s），放弃本次更新以免生成死链" % e)
        return 1

    table, source = None, ""
    order = [from_official, from_mirror] if args.from_official else [from_mirror]
    for fn in order:
        try:
            table, source = fn()
            print("取材成功：%s，%d 条" % (source, len(table)))
            break
        except Exception as e:
            print("取材失败（%s）：%s" % (fn.__name__, e))
    if not table:
        print("取材全部失败，保留现有 bm_yuan.json 不动")
        return 1

    # 只保留目标在台标库里存在、且不是噪声的条目
    kept, drop_noise, drop_miss = {}, 0, 0
    for k, v in table.items():
        if NOISE.match(k):
            drop_noise += 1
            continue
        if norm(v) not in stems:
            drop_miss += 1
            continue
        kept[k] = v

    print("过滤结果：保留 %d | 噪声 %d | 目标不存在 %d" % (len(kept), drop_noise, drop_miss))

    old = {}
    if os.path.exists(args.out):
        try:
            old = json.load(io.open(args.out, encoding="utf-8-sig")) or {}
        except Exception:
            old = {}
    if len(old) and len(kept) < len(old) * 0.8:
        print("新表 %d 条不足旧表 %d 条的 80%%，判为上游抖动，不覆盖" % (len(kept), len(old)))
        return 1
    if old == kept:
        print("与现有 bm_yuan.json 一致，无需改动")
        return 0
    if args.dry_run:
        print("dry-run：未写盘")
        return 0

    with io.open(args.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(kept, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
    print("已写入 %s（%d 条，%d 字节）" % (args.out, len(kept), os.path.getsize(args.out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
