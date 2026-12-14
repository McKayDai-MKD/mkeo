#!/usr/bin/env python3
"""mkeo-linkgraph — 全站链接图，不做抽样。

    python mkeo-linkgraph.py https://nextjs.org
    python mkeo-linkgraph.py https://vercel.com --max 12000 --out graph.json
    python mkeo-linkgraph.py --from-dir out/            # 本地构建产物，不联网

为什么需要这个工具
------------------
mkeo-check.py 为了跑得完，会从 sitemap 里**抽样**（vercel 9937 页抽 300）。
抽样会把链接图打碎：A 页链 B 页，但 A 不在样本里，这条链就消失了，
于是 B 被算成"零入链"。这个数不能对外说，因为它描述的是样本，不是站点。

链接图的做法不一样：
  1. 拿到 sitemap 里的**全部** URL（不抽样，只做上限保护）；
  2. 每一页只抓 HTML、只抽 <a href>，不算内容；
  3. 在完整图上算入链。
代价是只算链接、不算内容；换来的是"孤岛"这个结论第一次站得住脚。

口径
----
- 只数 <main> 内的链接（与 S1-N1-L01 一致）。没有 <main> 时退化为
  "排除 header/nav/footer"。
- 自链接不算。跨语言/跨域不算（按站点根判定）。
- 抓取失败的页面单独列出，**不计入入链为 0**——没抓到不等于没链进来。
"""
import argparse
import io
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

UA = "Mozilla/5.0 (compatible; mkeo-linkgraph/1.0; +https://mkeo.io/usage/)"
TIMEOUT = 30
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch(url, retries=2):
    for _ in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with _OPENER.open(req, timeout=TIMEOUT) as r:
                raw = r.read()
                return r.status, raw.decode(r.headers.get_content_charset() or "utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, ""
        except Exception:
            continue
    return 0, ""


def sitemap_urls(base, cap):
    """展开 sitemap（含一层 sitemapindex），返回 (全部页面 URL, 是否被截断)。"""
    st, body = fetch(base.rstrip("/") + "/sitemap.xml")
    if st != 200:
        return [], f"sitemap.xml 返回 {st}"
    locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body)
    subs = [u for u in locs if u.lower().split("?")[0].endswith(".xml")]
    if subs:
        out = []
        for s in subs[:40]:
            st2, b2 = fetch(s)
            if st2 == 200:
                out.extend(re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", b2))
        pages = [u for u in out if not u.lower().split("?")[0].endswith(".xml")]
    else:
        pages = [u for u in locs if not u.lower().split("?")[0].endswith(".xml")]
    pages = sorted(set(pages))
    truncated = len(pages) > cap
    return pages[:cap], ("截断到 %d 条（原 %d）" % (cap, len(pages)) if truncated else None)


class LinkParser:
    """只抽 <a href>，并记录是否在 <main> 内。"""
    def __init__(self):
        self.has_main = False
        self.links = []

    def parse(self, html):
        self.has_main = bool(re.search(r"<main[\s>]", html, re.I))
        if self.has_main:
            segs = re.findall(r"<main[\s>].*?</main>", html, re.I | re.S)
            body = " ".join(segs)
        else:
            body = re.sub(r"<(header|nav|footer)[\s>].*?</\1>", " ", html, flags=re.I | re.S)
        for m in re.finditer(r'<a\s[^>]*href="([^"]+)"', body, re.I):
            self.links.append(m.group(1))
        return self


def canon(path):
    """统一的路径规范：去尾斜杠、合并重复斜杠。

    ★ 这里踩过一个坑：sitemap 里的 URL 常常没有尾斜杠
      （/docs/messages/x），而页面里的 <a href> 常带（/docs/messages/x/）。
      两边不做归一，1150 页之间就只剩 15 条边、1163 页"零入链"——
      看着像一个惊人的发现，其实是字符串没对齐。
      链接图这类统计，**先保证两端用同一种写法，再谈结论**。
    """
    if not path:
        return "/"
    path = re.sub(r"/{2,}", "/", path)
    if len(path) > 1:
        path = path.rstrip("/")
    return path


def norm(href, base_url, host):
    if not href or href[0] in "#" or href.startswith(("mailto:", "javascript:", "tel:", "data:")):
        return None
    try:
        u = urllib.parse.urljoin(base_url, href)
    except Exception:
        return None
    p = urllib.parse.urlparse(u)
    if p.netloc and p.netloc.lower() != host:
        return None
    path = p.path or "/"
    if re.search(r"\.(txt|xml|json|png|jpe?g|svg|webp|ico|pdf|zip|css|js|woff2?)$", path, re.I):
        return None
    return canon(path)


def run_local(a):
    """本地目录模式：把 DIR/**/index.html 当成站点，同一套口径算链接图。"""
    import os
    root = a.from_dir
    if not os.path.isdir(root):
        print(f"目录不存在: {root}", file=sys.stderr)
        return 2
    pages = {}
    for dirpath, _, files in os.walk(root):
        if "index.html" not in files:
            continue
        full = os.path.join(dirpath, "index.html")
        rel = os.path.relpath(full, root).replace(os.sep, "/")
        path = "/" if rel == "index.html" else "/" + rel[: -len("index.html")]
        pages[canon(path)] = full
    if not pages:
        print("目录里没有 index.html", file=sys.stderr)
        return 2
    print(f"本地目录: {len(pages)} 页", file=sys.stderr)

    out = {}
    for path, full in pages.items():
        try:
            html = io.open(full, encoding="utf-8").read()
        except Exception:
            continue
        p = LinkParser().parse(html)
        outs = set()
        for h in p.links:
            n = norm(h, "https://local" + path, "local")
            if n and n != path and n in pages:
                outs.add(n)
        out[path] = sorted(outs)

    # ★★ 先判断这份图有没有意义，再算入链。
    #   2026-12-14 跑 figma.com 时踩到：它返回的是 202（已接受、正在处理）的
    #   空壳页，抓成 1374 页、边却是 0，而脚本照常报"零入链 1373 个"——
    #   又一个"没测成却给出了数"。这类结果比报错危险得多，因为看起来像发现。
    total_edges = sum(len(v) for v in out.values())
    if not out:
        print("\n无法测量：目录里没有可读的 index.html")
        return 2
    if total_edges == 0:
        print(f"\n无法测量：读到 {len(out)} 页，但它们之间没有任何链接——"
              f"检查路径形态是否一致（尾斜杠）")
        return 2

    inbound = {p: 0 for p in out}
    for src, outs in out.items():
        for t in outs:
            if t in inbound:
                inbound[t] += 1
    orphans = sorted(p for p, n in inbound.items() if n == 0 and p != "/")
    thin = sorted(p for p, n in inbound.items() if n < 2 and p != "/")

    print(f"\nMKEO link graph (local) · {root}")
    print("-" * 62)
    print(f"  页面数            {len(out)}")
    print(f"  边（去重后）      {sum(len(v) for v in out.values())}")
    print(f"  零入链页          {len(orphans)}")
    print(f"  <2 条入链的页     {len(thin)}")
    if orphans:
        print(f"\n  零入链：{', '.join(orphans[:10])}")
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump({"mode": "local", "root": root, "pages": len(out),
                       "edges": sum(len(v) for v in out.values()),
                       "orphans": orphans, "thin": thin, "inbound": inbound},
                      f, ensure_ascii=False, indent=1)
        print(f"\n  写出 {a.out}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?")
    # ★ --from-dir：直接读本地已构建的目录。两个用途：
    #   ① 断网时也能验证工具本身对不对（不需要抓任何东西）；
    #   ② 审计自己的站时比抓线上更准 —— 不受 CDN 改写 HTML 影响
    #      （Cloudflare 会把 mailto: 改写成 /cdn-cgi/l/email-protection）。
    ap.add_argument("--from-dir", default=None, metavar="DIR",
                    help="本地目录模式：读 DIR 下的 index.html，不联网")
    ap.add_argument("--max", type=int, default=20000, help="URL 上限（默认 20000）")
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    if a.from_dir:
        return run_local(a)

    if not a.url:
        ap.error("需要 url 或 --from-dir")
    base = a.url if a.url.startswith(("http://", "https://")) else "https://" + a.url
    host = urllib.parse.urlparse(base).netloc.lower()

    t0 = time.time()
    pages, note = sitemap_urls(base, a.max)
    if not pages:
        print(f"no pages: {note or 'sitemap 为空'}", file=sys.stderr)
        return 2
    print(f"sitemap: {len(pages)} 页" + (f"（{note}）" if note else ""), file=sys.stderr)

    # 已知页面集合：按 path 建索引
    known = {canon(urllib.parse.urlparse(u).path or "/"): u for u in pages}

    def one(u):
        st, html = fetch(u)
        path = canon(urllib.parse.urlparse(u).path or "/")
        if st != 200 or not html:
            return path, st, []
        p = LinkParser().parse(html)
        outs = set()
        for h in p.links:
            n = norm(h, u, host)
            if n and n != path and n in known:
                outs.add(n)
        return path, st, sorted(outs)

    fetched, failed, out = 0, [], {}
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for i, (path, st, outs) in enumerate(ex.map(one, pages), 1):
            if st == 200:
                fetched += 1
                out[path] = outs
            else:
                failed.append((path, st))
            if i % 200 == 0:
                print(f"  {i}/{len(pages)} … {time.time()-t0:.0f}s", file=sys.stderr)

    # 入链统计（只在抓取成功的页面之间）
    inbound = {p: 0 for p in out}
    for src, outs in out.items():
        for t in outs:
            if t in inbound:
                inbound[t] += 1
    orphans = sorted(p for p, n in inbound.items() if n == 0 and p != "/")
    thin = sorted(p for p, n in inbound.items() if n < 2 and p != "/")

    print(f"\nMKEO link graph · {base}")
    print("-" * 62)
    print(f"  sitemap 页数        {len(pages)}")
    print(f"  抓取成功            {fetched}")
    print(f"  抓取失败            {len(failed)}" + ("（不计入孤岛）" if failed else ""))
    print(f"  图里的边（去重后）  {sum(len(v) for v in out.values())}")
    print(f"  零入链页            {len(orphans)}")
    print(f"  <2 条入链的页       {len(thin)}")
    if failed:
        print(f"\n  抓取失败示例：{', '.join(f'{p}({s})' for p, s in failed[:5])}")
    if orphans:
        print(f"\n  零入链示例：{', '.join(orphans[:8])}")

    data = {"url": base, "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "sitemap_pages": len(pages), "fetched": fetched,
            "failed": [{"path": p, "status": s} for p, s in failed],
            "edges": sum(len(v) for v in out.values()),
            "orphans": orphans, "thin": thin, "inbound": inbound}
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        print(f"\n  写出 {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
