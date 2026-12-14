#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每日增量补齐 logo/：只补「列表用到、本地没有」的图标，从不删文件。

流程：
    1) 若配了 REPO_TOKEN：拉 Csc-TV 的 hb/fy/cj 三份 m3u，重新生成 keep.txt。
       清单口径 = 列表里已引用的台标名 ∪ 列表里的频道名（后者只保留上游有图的）。
       否则会出现死循环：库里没图 -> 生成器只敢用库里有的 -> keep 里不出现新名字
       -> 永远补不进来。改成先把图补上，下一轮出列表时生成器才能命中。
       — 任一份拉不下来就沿用旧 keep.txt，不覆盖、不报错退出
       未配 REPO_TOKEN：直接用现有 keep.txt
    2) 只在 keep 范围内补缺失图标；无 keep.txt 时退化为上游全表补齐
    3) 已有同名（忽略空格/横线/下划线/大小写）一律跳过，不覆盖、不重下
    4) 从不删除 logo/ 里已有的 PNG
    5) 运行摘要只打印到 Actions 日志，不落盘；keep.txt 随提交入库
"""
import argparse
import base64
import concurrent.futures
import io
import json
import os
import re
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ICON_DIR = HERE
KEEP_FILE = os.path.join(HERE, "keep.txt")

LIST_URL = "https://raw.githubusercontent.com/taksssss/tv/main/iconList_default.json"
CDN = "https://gcore.jsdelivr.net/gh/taksssss/tv/icon/"
RAW = "https://raw.githubusercontent.com/taksssss/tv/main/icon/"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
UA = "Mozilla/5.0 (compatible; Csc-TV-icon-sync)"

REPO_NAME = "chshch1/Csc-TV"
HEB_LISTS = ("hb.m3u", "fy.m3u", "cj.m3u")
GH_API = "https://api.github.com/repos/" + REPO_NAME
LOGO_RE = re.compile(r'tvg-logo="([^"]+)"')


def norm(s):
    return s.replace(" ", "").replace("-", "").replace("_", "").lower()


def safe(name):
    if not name or len(name) > 120:
        return False
    return not any(c in name for c in "/\\\x00") and name not in (".", "..")


def fetch(url, timeout=30, headers=None):
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def load_list():
    for attempt in range(3):
        try:
            return json.loads(fetch(LIST_URL, 60).decode("utf-8-sig"))
        except Exception as e:
            print("清单拉取失败（%d/3）: %s" % (attempt + 1, str(e)[:80]))
            time.sleep(3)
    raise SystemExit("上游清单拉不下来，本次跳过")


def load_keep():
    if not os.path.exists(KEEP_FILE):
        return None
    out = set()
    for line in io.open(KEEP_FILE, encoding="utf-8"):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.lower().endswith(".png"):
            s = s[:-4]
        out.add(norm(s))
    return out or None


def gh_json(url, token):
    raw = fetch(url, 60, {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    return json.loads(raw.decode("utf-8"))


def extract_names(text):
    """从一份 m3u 里抽出引用了本仓 logo 的文件名（不含 .png）"""
    out = set()
    for u in LOGO_RE.findall(text):
        u = u.split("?")[0].split("#")[0]
        if "/logo/" not in u or "chshch1/Csc-TV" not in u:
            continue
        fn = urllib.parse.unquote(u.rsplit("/", 1)[-1])
        if not fn.lower().endswith(".png"):
            continue
        out.add(fn[:-4])
    return out


def extract_titles(text):
    """从一份 m3u 里抽出频道名：逐行取 #EXTINF 行最后一个逗号片段。

    不用正则：归一化后的行尾有时带 \r，^...$ 的写法容易整行都不匹配；
    实测用 re.M 跑真实列表会返回 0 条，按行切分稳得多。
    """
    out = set()
    for line in text.splitlines():
        if not line.startswith("#EXTINF"):
            continue
        parts = line.split(",")
        if len(parts) < 2:
            continue
        t = parts[-1].strip()
        if t and safe(t):
            out.add(t)
    return out


def read_lists_dir(d):
    """从本地目录读三份 m3u 重算 keep。

    2026-12-14 起 hb/fy/cj 不再进 Csc-TV 仓库，由 workflow 把其 actions artifact
    下载解压后传 --lists 进来，因此这里不再需要调 git trees / blobs 接口。
    """
    names, titles = set(), set()
    for f in HEB_LISTS:
        path = os.path.join(d, f)
        if not os.path.exists(path):
            raise RuntimeError("目录里没有 " + f)
        text = io.open(path, encoding="utf-8-sig", errors="replace").read()
        got = extract_names(text)
        if not got:
            raise RuntimeError(f + " 没解析出任何台标引用")
        got_titles = extract_titles(text)
        print("  %s -> %d 个台标引用 | %d 个频道名 %s"
              % (f, len(got), len(got_titles), sorted(got_titles)[:3]))
        names |= got
        titles |= got_titles
    return names, titles


def fetch_heb_keep(token):
    """拉三份列表重算 keep，返回（已引用台标名, 频道名）；任何一份不成即抛异常"""
    tree = gh_json(GH_API + "/git/trees/main", token)
    if tree.get("truncated"):
        raise RuntimeError("tree 被截断")
    blobs = {e["path"]: e["sha"] for e in tree.get("tree", [])
             if e.get("type") == "blob" and e.get("path") in HEB_LISTS}
    miss = [f for f in HEB_LISTS if f not in blobs]
    if miss:
        raise RuntimeError("列表缺失: " + ",".join(miss))
    names = set()
    titles = set()
    for f in HEB_LISTS:
        blob = gh_json(GH_API + "/git/blobs/" + blobs[f], token)
        if blob.get("encoding") != "base64":
            raise RuntimeError(f + " 编码异常")
        text = base64.b64decode(blob.get("content", "")).decode("utf-8", "replace")
        got = extract_names(text)
        if not got:
            raise RuntimeError(f + " 没解析出任何台标引用")
        got_titles = extract_titles(text)
        print("  %s -> %d 个台标引用 | %d 个频道名 %s"
              % (f, len(got), len(got_titles), sorted(got_titles)[:3]))
        names |= got
        titles |= got_titles
    return names, titles


def write_keep(names):
    lines = [
        "# 由 sync_icons.py 根据 Csc-TV 的 hb/fy/cj 三份列表自动刷新，勿手工改",
        "# 每行一个台标名：列表已引用的 + 列表频道名中上游有图的；仅用于判断补哪些，不用于删除",
    ]
    lines += sorted(names, key=lambda s: (s.lower(), s))
    with io.open(KEEP_FILE, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


def existing():
    if not os.path.isdir(ICON_DIR):
        os.makedirs(ICON_DIR)
        return set()
    return {norm(f[:-4]) for f in os.listdir(ICON_DIR) if f.lower().endswith(".png")}


def download(item):
    name, q = item
    last = "unknown"
    for src in (CDN, RAW):
        for attempt in range(2):
            try:
                data = fetch(src + q, 25)
            except Exception as e:
                last = str(e)[:60]
                if attempt == 0:
                    time.sleep(0.4)
                    continue
                break
            if not data.startswith(PNG_MAGIC):
                last = "not-png"
                break
            try:
                with io.open(os.path.join(ICON_DIR, name + ".png"), "wb") as f:
                    f.write(data)
            except Exception as e:
                last = "write:" + str(e)[:40]
                break
            return name, "ok", len(data)
    return name, last, 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--lists", default=None,
                    help="本地三份 m3u 所在目录；给了就从这里读，不再调 GitHub API")
    args = ap.parse_args()

    keep = load_keep()
    source = "沿用旧 keep.txt"
    data = load_list()
    table = {norm(k): k for k in data}
    token = (os.environ.get("REPO_TOKEN") or "").strip()
    if args.lists or token:
        try:
            if args.lists:
                fresh_names, fresh_titles = read_lists_dir(args.lists)
            else:
                fresh_names, fresh_titles = fetch_heb_keep(token)
            cand = {t for t in fresh_titles if norm(t) in table}
            keys = fresh_names | cand
            write_keep(keys)
            keep = {norm(n) for n in keys}
            source = "按列表刷新"
            print("keep.txt 已刷新: %d 条（已引用台标 %d + 上游有图的频道名 %d）"
                  % (len(keys), len(fresh_names), len(cand)))
        except Exception as e:
            print("刷新 keep 失败，沿用旧清单: %s" % str(e)[:140])
            source = "刷新失败，沿用旧 keep.txt"
    else:
        print("没给 --lists 也没给 token，不刷新 keep.txt")

    if keep is None:
        source = "无清单，全量模式"

    haven = existing()
    print("上游清单 %d 条 | logo 现有 %d 个 | keep %s（%s）"
          % (len(data), len(haven), ("%d 条" % len(keep)) if keep else "未启用", source))

    todo, bad = [], []
    for n, name in table.items():
        if n in haven:
            continue
        if keep is not None and n not in keep:
            continue
        if not safe(name):
            bad.append(name)
            continue
        todo.append((name, urllib.parse.quote(name + ".png")))

    print("待补 %d 个 | 非法名跳过 %d 个" % (len(todo), len(bad)))
    if keep is not None:
        lack = sorted(keep - haven - set(table))
        if lack:
            print("清单内但上游没有图（生成器只能落兜底）%d 个: %s" % (len(lack), " ".join(lack[:12])))

    ok = fail = total_bytes = 0
    fails = []
    if todo and not args.dry_run:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
            for name, st, size in ex.map(download, todo):
                if st == "ok":
                    ok += 1
                    total_bytes += size
                else:
                    fail += 1
                    fails.append((name, st))

    now = len([f for f in os.listdir(ICON_DIR) if f.lower().endswith(".png")]) if os.path.isdir(ICON_DIR) else 0
    lines = [
        time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "keep %s | 上游 %d | keep %s | 新增 %d (%.2f MB) | 失败 %d | logo 共 %d"
        % (source, len(data), len(keep) if keep else "-",
           ok, total_bytes / 1048576.0, fail, now),
    ]
    for n, st in fails[:40]:
        lines.append("  失败 %s -> %s" % (n, st))
    print("\n".join(lines))


if __name__ == "__main__":
    main()
