#!/usr/bin/env python3
"""mkeo-check — audit any URL against MKEO's machine-decidable rules; exits with a verdict.

Built for agents. No site profile needed, just a URL.

    python mkeo-check.py https://example.com
    python mkeo-check.py https://example.com --json     # machine-readable
    python mkeo-check.py https://example.com --quiet    # verdict line only
    python mkeo-check.py https://example.com --questions questions-v1.json
        # adds the support-gap count (MKEO-S2-N5). Without the file that check
        # reports "could not measure" -- which is not the same as passing.

Exit codes (an agent should gate on these):
    0  every MACHINE-DECIDABLE check passed -- not "every MKEO node passed"
    1  something failed (details in the output)
    2  could not measure (timeout, unreachable) -- NOT the same as failing

Scope warning: this script judges a subset of the registry. It covers all of
S1 plus two prerequisites of S2 (a <main> container, one H1 per page). It does
NOT judge passage self-sufficiency, entity signals, corroboration or
correction -- those are printed as MANUAL and never scored. Reporting "exit 0"
as "every node passes" is wrong.

Design rule: only checks that have a definite machine answer. Items that need
a human reader (is this paragraph self-sufficient? does this number have a source?)
are reported as MANUAL and never scored. Blank beats a confident guess.

---

mkeo-check — 对任意网址跑 MKEO 的机器可判定项，用退出码表态。
给智能体用，不需要预建档，只要一个网址。

退出码：0 机器可判定项全部通过（≠ 全部节点达标）/ 1 有不通过项 / 2 没测成（超时、连不上，不等于失败）

作用域：本脚本只判注册表的一个子集——S1 全部，外加 S2 的两项前置（有无 <main>、是否恰好一个 H1）。
段落自足性、实体信号、互证、纠错一律不判，标 MANUAL 打分。把"退出码 0"报成"全部节点全过"是错的。

设计原则：只查机器能给出确定答案的项。判不了的标 MANUAL 拒绝打分——
宁可留白，不要假完成。

零第三方依赖，Python 3.9+。
"""
import argparse
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser

UA = ("Mozilla/5.0 (compatible; mkeo-check/1.0; "
      "+https://mkeo.io/usage/)")
TIMEOUT = 25
MAX_PAGES = 300
# ★ 大站怎么办：vercel.com 的 sitemap 有 9937 条，gitlab.com 有 20590 条。
#   「取前 300 条」是最坏的选择——sitemap 通常按目录/时间排，前 300 条几乎
#   全是同一类页面，审出来的结论是在说那 300 页，而不是那个站。
#   改成等距抽样：整张 sitemap 从头到尾均匀取 300 条，覆盖各类页面。
#   2026-12-14 审计 5 个知名站时踩到：vercel 直接跑到超时。


# ---------------------------------------------------------------- 抓取
_CTX = ssl.create_default_context()

# ★ 不走环境变量里的 HTTP(S)_PROXY。
#   本机代理对部分域名 TLS 握手会失败（返回 000），但站点本身是好的；
#   带着代理跑会把"代理不通"误报成"站点抓不到"，进而让智能体去修一个
#   根本不存在的故障。要代理时显式传 --proxy。
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch(url, retries=2):
    """返回 (status, text, headers)。失败返回 (0, '', {})。

    ★ 重试很重要：偶发超时若直接算 fail，同一站点每次跑结果都不一样，
      智能体会去"修"一个根本不存在的问题。
    """
    last = (0, "", {})
    for _ in range(retries + 1):
        last = _fetch_once(url)
        if last[0] != 0:
            return last
    return last


# 抓取后端：auto / urllib / curl
# ★ 为什么要 curl 这个后备：某些网络对 Python(OpenSSL) 的 TLS 握手直接重置，
#   而系统 curl 能正常访问同一站点。这不是站点故障，是本地 TLS 栈的差异。
#   若把这种情况算成"站点抓不到"，智能体会去修一个不存在的问题。
FETCH_BACKEND = "auto"


def _fetch_curl(url):
    """用系统 curl 抓（--noproxy '*'，避免被本机代理的 TLS 问题影响）。"""
    import shutil
    import subprocess
    exe = shutil.which("curl")
    if not exe:
        return None
    try:
        p = subprocess.run(
            [exe, "-sS", "--noproxy", "*", "--max-time", str(TIMEOUT),
             "-A", UA, "-w", "\n@@CODE@@%{http_code}", url],
            capture_output=True, timeout=TIMEOUT + 10,
        )
        out = p.stdout.decode("utf-8", "replace")
        if "@@CODE@@" not in out:
            return None
        body, _, code = out.rpartition("@@CODE@@")
        try:
            c = int(code.strip())
        except ValueError:
            return None
        return c, body, {}
    except Exception:
        return None


def _fetch_via_urllib(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as r:
            raw = r.read()
            enc = r.headers.get_content_charset() or "utf-8"
            try:
                text = raw.decode(enc, "replace")
            except LookupError:
                text = raw.decode("utf-8", "replace")
            return r.status, text, dict(r.headers)
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        return e.code, body, dict(e.headers or {})
    except Exception:
        return 0, "", {}


def _fetch_once(url):
    """按 FETCH_BACKEND 调度；auto 时先 urllib，失败再 curl。"""
    global FETCH_BACKEND
    if FETCH_BACKEND == "curl":
        return _fetch_curl(url) or (0, "", {})
    r = _fetch_via_urllib(url)
    if r[0] != 0:
        return r
    if FETCH_BACKEND == "urllib":
        return r
    # auto：urllib 不通就试 curl，成功一次后就一直用它（同一环境里不会再变）
    c = _fetch_curl(url)
    if c and c[0] != 0:
        FETCH_BACKEND = "curl"
        return c
    return r


# ---------------------------------------------------------------- 解析
class Doc(HTMLParser):
    """抽 title / meta / h1 / canonical / hreflang / json-ld / main 区链接。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.h1 = []
        self.meta = {}
        self.canonical = None
        self.alts = []
        self.links = []          # (href, in_main)
        self.jsonld = []
        self._in = set()
        self._buf = []
        self._main = 0
        self._chrome = 0        # header/nav/footer 嵌套深度
        self.has_main = False
        self._ld = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "main":
            self._main += 1
            self.has_main = True
        elif tag in ("header", "nav", "footer"):
            self._chrome += 1
        elif tag in ("title", "h1", "script"):
            self._in.add(tag)
            self._buf = []
            if tag == "script" and (a.get("type") or "").lower() == "application/ld+json":
                self._ld = True
        if tag == "meta":
            n = (a.get("name") or a.get("property") or "").lower()
            if n:
                self.meta[n] = a.get("content") or ""
        elif tag == "link":
            rel = (a.get("rel") or "").lower()
            if rel == "canonical":
                self.canonical = a.get("href")
            elif rel == "alternate" and a.get("hreflang"):
                self.alts.append((a["hreflang"].lower(), a.get("href") or ""))
        elif tag == "a":
            # in_body：有 <main> 就只认 <main> 内；没有 <main> 时退化为
            # "排除 header/nav/footer 之后的部分"，并单独报告缺 <main>。
            in_body = (self._main > 0) if self.has_main else (self._chrome == 0)
            self.links.append((a.get("href") or "", in_body))

    def handle_endtag(self, tag):
        if tag == "main" and self._main:
            self._main -= 1
        if tag in ("header", "nav", "footer") and self._chrome:
            self._chrome -= 1
        if tag in self._in:
            txt = "".join(self._buf).strip()
            if tag == "title":
                self.title = txt
            elif tag == "h1":
                self.h1.append(txt)
            elif tag == "script" and self._ld:
                self.jsonld.append(txt)
                self._ld = False
            self._in.discard(tag)

    def handle_data(self, d):
        if self._in:
            self._buf.append(d)


def parse(html):
    d = Doc()
    try:
        d.feed(html)
    except Exception:
        pass
    return d


# ★ Cloudflare 的邮箱混淆是**响应时**注入的：源站 HTML 里是 mailto:，
#   经过 CF 代理后变成 /cdn-cgi/l/email-protection#<hex>。
#   这个路径不是页面，服务端也拿不到（它是 CF 的边缘端点），
#   不排除就会把每一个被保护过的邮箱报成死链 —— 站点没坏，是代理改写了 HTML。
CF_EDGE = ("/cdn-cgi/",)

NON_PAGE = (".txt", ".xml", ".json", ".png", ".jpg", ".jpeg", ".svg",
            ".webp", ".ico", ".pdf", ".zip", ".css", ".js", ".woff", ".woff2")


def norm_path(href, base, origin=None):
    """把 href 归一成站内【HTML 页面】路径；不是页面就返回 None。

    origin：允许的站点根（scheme+host）。sitemap 里的 <loc> 通常是绝对地址，
    而测试时 base 可能是 127.0.0.1 —— 此时应把绝对地址按 origin 对齐到被测站点，
    否则整张 sitemap 会被判成"站外"而全部丢弃（本地自检时踩过）。

    ★ 只对页面做入链与死链统计：/llms.txt、/sitemap.xml、图片这类
      不是"内容页"，把它们算进内链会把统计带偏，也会把正常资源误报成死链。
    """
    if not href or href.startswith(("#", "mailto:", "javascript:", "tel:", "data:")):
        return None
    try:
        u = urllib.parse.urljoin(base, href)
    except Exception:
        return None
    b = urllib.parse.urlparse(base)
    p = urllib.parse.urlparse(u)
    allowed = {b.netloc}
    if origin:
        o = urllib.parse.urlparse(origin)
        if o.netloc:
            allowed.add(o.netloc)
    if p.netloc and p.netloc not in allowed:
        return None
    path = p.path or "/"
    low = path.lower()
    if any(low.startswith(x) for x in CF_EDGE):
        return None
    if low.endswith(NON_PAGE):
        return None
    if not path.endswith("/") and "." not in path.rsplit("/", 1)[-1]:
        path += "/"
    return path


# ---------------------------------------------------------------- 检查
def check_site(base, questions=None):
    """返回 (results, pages_meta)。results 每项：id/name/status/detail/verify"""
    log, fail = [], []

    def rec(node, name, status, detail, verify):
        log.append({"id": node, "name": name, "status": status,
                    "detail": detail, "verify": verify})
        if status == "fail":
            fail.append(node)

    b = base.rstrip("/") + "/"

    # --- S1-N1 抓取可达：首页能不能拿到、能不能不靠 JS 看到内容
    st, home, _ = fetch(b)
    if st == 0:
        rec("MKEO-S1-N1", "抓取可达", "fail",
            f"首页抓取失败（{b} 无响应）", "curl -sI " + b)
        return log, {}
    # ★ 301/302 要跟随，而不是判失败。
    #   绝大多数站有 www↔裸域、域迁移（notion.so → notion.com）这类跳转，
    #   把跳转判成"抓不到"会误伤一大批正常的站。跟随之后要看最终落在哪 —
    #   如果换了域名，审的其实是新域名，这件事必须在范围说明里写清楚。
    redirect_note = None
    if st in (301, 302, 303, 307, 308):
        loc = (_[0] if False else "").strip()
        from urllib.parse import urljoin
        # 重新取一次拿 Location
        try:
            req = urllib.request.Request(b, headers={"User-Agent": UA})
            with _OPENER.open(req, timeout=TIMEOUT) as r2:
                final_url = r2.geturl()
                raw = r2.read()
                home = raw.decode(r2.headers.get_content_charset() or "utf-8", "replace")
                st = r2.status
                if final_url.rstrip("/") != b.rstrip("/"):
                    redirect_note = final_url
        except Exception:
            pass
    if st != 200:
        rec("MKEO-S1-N1", "抓取可达", "fail",
            f"首页返回 {st}" + (f"（跳转到 {redirect_note}）" if redirect_note else ""),
            "curl -sIL " + b + " 看最终落在哪")
        return log, {}
    if redirect_note:
        rec("MKEO-S1-N3-scope", "审计范围", "stat",
            f"{b} 跳转到 {redirect_note} —— 本报告审的是跳转后的站",
            "确认跳转是否为本意；域迁移要在 sitemap / canonical 里同步")

    hd = parse(home)
    body_text = re.sub(r"<[^>]+>", " ", home)
    body_text = re.sub(r"\s+", " ", body_text).strip()
    rec("MKEO-S1-N1", "抓取可达", "pass" if len(body_text) > 500 else "fail",
        f"服务端渲染正文约 {len(body_text)} 字符",
        "关掉 JavaScript 再打开首页，正文是否还在")

    # --- 语义容器（MKEO-S2-N3 的前置条件）：没有 <main>，任何"正文区"判定都做不了
    rec("MKEO-S2-N3", "段落自足性 / 语义容器",
        "pass" if hd.has_main else "fail",
        "有 <main>" if hd.has_main else
        "整页没有 <main> —— 正文区无法与导航区分，段落自足性无法机器判定",
        "在 HTML 里搜 <main；没有就说明正文没有语义边界")

    # --- S1-N3 sitemap
    sm_st, sm, sm_h = fetch(b + "sitemap.xml")
    urls = []
    nested = 0
    if sm_st == 200:
        urls = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", sm)
        # ★ sitemap 里又列着 sitemap（<sitemapindex>，或 .xml 结尾的 loc）时，
        #   要去展开一层，否则那些 .xml 会被当网页抓，全部失败。
        #   2026-12-14 审 figma.com 踩到：它的 sitemap.xml 是索引，
        #   17 条 loc 全是 */sitemaps/index.xml —— 结果只"审"了 1 页还报 pass。
        subs = [u for u in urls if u.lower().split("?")[0].endswith(".xml")]
        if subs:
            nested = len(subs)
            expanded = []
            for sub in subs[:20]:
                st5, body5, _ = fetch(sub)
                if st5 == 200:
                    expanded.extend(re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body5))
            pages_only = [u for u in expanded if not u.lower().split("?")[0].endswith(".xml")]
            if pages_only:
                urls = sorted(set(pages_only))
                # 展开后可能上万条（figma 是多语言站），抽样前先截断到 5 倍上限，
                # 这样等距抽样仍然覆盖整站，但不会因为集太大而超时。
                if len(urls) > MAX_PAGES * 5:
                    step5 = len(urls) / float(MAX_PAGES * 5)
                    urls = [urls[int(i * step5)] for i in range(MAX_PAGES * 5)]
        has_flag = re.findall(r"<lastmod>(\d{4}-\d{2}-\d{2})</lastmod>", sm)
        same = len(has_flag) > 3 and len(set(has_flag)) == 1
        rec("MKEO-S1-N3", "URL 与 sitemap 卫生", "fail" if same else "pass",
            f"sitemap {len(urls)} 条"
            + (f"（原文件是索引，展开 {nested} 个子 sitemap）" if nested else "")
            + ("，但所有 lastmod 是同一天（爬虫会忽略 lastmod）" if same else ""),
            "看 sitemap 里 lastmod 是否每页不同")
    else:
        # 404 是真问题（根本没 sitemap）；超时/5xx 是没测成，不能算站点有问题
        st_kind = "fail" if sm_st in (404, 410) else "error"
        rec("MKEO-S1-N3", "URL 与 sitemap 卫生", st_kind,
            f"sitemap.xml 返回 {sm_st}" + ("（没有 sitemap）" if st_kind == "fail" else "（抓取失败，未测成）"),
            "curl -s " + b + "sitemap.xml")

    # --- 逐页：canonical / h1 / title / desc / 正文内链
    # sitemap 里的 <loc> 多为绝对地址；把 origin 对齐到被测 base，
    # 这样本地自检会抓本地，线上审计会抓线上。
    origin = None
    if urls:
        o = urllib.parse.urlparse(urls[0])
        origin = f"{o.scheme}://{o.netloc}"
    urls = [urllib.parse.urljoin(b, urllib.parse.urlparse(u).path or "/") for u in urls]
    # 等距抽样而不是取前 N 条：见 MAX_PAGES 处的说明
    if len(urls) > MAX_PAGES:
        step = len(urls) / float(MAX_PAGES)
        targets = [urls[int(i * step)] for i in range(MAX_PAGES)]
    else:
        targets = urls[:] or [b]
    if not targets:
        targets = [b]
    # ★ 审计范围必须说清。没有 sitemap 时这里只有首页一页，
    #   于是"入链 0/1 页为 0"看起来像通过，其实是"只测了一页"。
    #   把样本数带上，并单独报一条范围说明。
    single_page = not urls
    rec("MKEO-S1-N3-scope", "审计范围", "stat",
        (f"没有 sitemap，只审首页 1 页 —— 入链/孤岛/同簇三项在这里没有意义"
         if single_page else f"按 sitemap 审 {len(targets)} 页"),
        "没有 sitemap 时先修 sitemap，否则站点级结论无从谈起")

    def one(u):
        # ★ 页面的键必须是"路径"（/xx/），不能是完整 URL：
        #   链接归一化出来的是路径，两边不一致会导致所有入链都算不进去。
        p = norm_path(u, b) or "/"
        st2, h2, _ = fetch(u)
        return p, st2, h2

    pages = {}
    with ThreadPoolExecutor(max_workers=16) as ex:
        for p, st2, h2 in ex.map(one, targets):
            pages[p] = {"status": st2, "html": h2}

    ok = {p: v for p, v in pages.items() if v["status"] == 200}

    # ★★ 一页都没抓到，绝不能继续往下判定。
    #   2026-12-14 审计 notion.so 时踩到：站点 301 到 notion.com（抓取不跟随），
    #   抓取结果是 0 页，而脚本把这当成"没有页面有缺陷"，最后 exit 0 PASS。
    #   这是全套里最坏的一种假通过：**没测到被当成了没问题**。
    #   抓取失败必须报 error（没测成），而不是 pass。
    if not ok:
        rec("MKEO-S1-N1", "抓取可达", "error",
            f"一个页面也没抓到（sitemap 里 {len(targets)} 条目标全部抓取失败）。"
            f"常见原因：站点改了域名但返回 301，或整站反爬。这不是站点没缺陷，是没测成",
            "curl -sI 目标页看是否 301；若已迁域，直接审新域名")
        return log, {"total": 0, "unreachable": [t for t in targets[:5]]}

    # canonical
    no_canon = [p for p, v in ok.items() if not parse(v["html"]).canonical]
    rec("MKEO-S1-N2", "索引选择（canonical）",
        "fail" if no_canon else "pass",
        f"{len(no_canon)}/{len(ok)} 页缺 canonical" if no_canon else f"{len(ok)} 页均有 canonical",
        "任取一页，看 <head> 里有没有 rel=canonical")

    # h1 / title / description
    no_h1, multi_h1, no_desc = [], [], []
    for p, v in ok.items():
        d = parse(v["html"])
        if not d.h1:
            no_h1.append(p)
        elif len(d.h1) > 1:
            multi_h1.append(p)
        if len((d.meta.get("description") or "").strip()) < 50:
            no_desc.append(p)
    rec("MKEO-S2-N1", "答案单元（H1 与描述）",
        "fail" if (no_h1 or multi_h1) else "pass",
        f"缺 H1 {len(no_h1)} 页 / 多 H1 {len(multi_h1)} 页 / 描述过短 {len(no_desc)} 页",
        "任取一页，检查是否恰好一个 h1、description ≥50 字符")

    # ★ S1-N1-L01 正文内链：只数 <main> 内
    inbound = {p: 0 for p in ok}
    whole = {p: 0 for p in ok}
    has_main = {}
    for p, v in ok.items():
        d = parse(v["html"])
        has_main[p] = "<main" in v["html"].lower()
        for href, in_main in d.links:
            t = norm_path(href, urllib.parse.urljoin(b, p.lstrip("/")))
            if t and t in ok and t != p:
                whole[t] += 1
                if in_main:
                    inbound[t] += 1

    orphan = sorted(p for p, n in inbound.items() if n == 0 and p != "/")
    thin = sorted(p for p, n in inbound.items() if n < 2 and p != "/")
    # ★ 抓取不全时不能判 fail：sitemap 有 63 页，只抓到 40 页就去判"入链不足"，
    #   报出来的是抓取失败，不是站点缺陷。这种情况报 error（没测成），不报 fail。
    incomplete = len(ok) < max(1, int(len(targets) * 0.9))
    too_small = len(ok) < 3   # 单页或两页：入链统计没有意义，不许判 pass
    rec("MKEO-S1-N1-L01", "两条入链（只算正文）",
        "stat" if too_small else ("error" if (thin and incomplete) else ("fail" if thin else "pass")),
        f"正文入链 <2 的页 {len(thin)} 个；其中为 0 的 {len(orphan)} 个"
        + (f"｜但只抓到 {len(ok)}/{len(targets)} 页，这次判定不作数" if incomplete else "")
        + (f"｜样本只有 {len(ok)} 页，不判 —— 站点级结论需要整站" if too_small else "")
        + (f"｜示例：{', '.join(orphan[:3])}" if orphan else ""),
        "抓页面，只数 <main> 内的 <a href>；整页计数会把导航算进去，永远通过")

    # ★ S1-N1-L02 零正文入链即孤岛（sitemap 不算豁免）
    rec("MKEO-S1-N1-L02", "零正文入链即孤岛",
        "stat" if too_small else ("fail" if orphan else "pass"),
        f"{len(orphan)} 页正文入链为 0" + (f"：{', '.join(orphan[:5])}" if orphan else "")
        + (f"｜样本只有 {len(ok)} 页，不判" if too_small else ""),
        "同样的正文计数，找出入链为 0 的页，逐个补一条相关内链")

    # 死链
    internal = set()
    for p, v in ok.items():
        for href, _ in parse(v["html"]).links:
            t = norm_path(href, urllib.parse.urljoin(b, p.lstrip("/")))
            if t:
                internal.add(t)
    dead = sorted(t for t in internal if t not in ok)
    sampled = dead[:40]

    def probe_dead(t):
        st3, _, _ = fetch(urllib.parse.urljoin(b, t.lstrip("/")))
        return t, st3

    real_dead = []
    unreached = 0
    if sampled:
        with ThreadPoolExecutor(max_workers=8) as ex:
            for t, st3 in ex.map(probe_dead, sampled):
                if st3 >= 400:
                    real_dead.append((t, st3))
                elif st3 == 0:
                    unreached += 1        # 超时=没测成，不算死链
    l03 = "fail" if real_dead else ("error" if unreached == len(sampled) and sampled else "pass")
    rec("MKEO-S1-N1-L03", "指向不存在路径的链接不是链接",
        l03,
        f"抽查 {len(sampled)} 条站内指向，{len(real_dead)} 条真死链"
        + (f"：{', '.join(t for t, _ in real_dead[:3])}" if real_dead else "")
        + (f"；{unreached} 条超时未测成" if unreached else ""),
        "对页面里的站内链接逐个请求，非 200 即死链")

    # ★ S2-N5-L01 有效入链：剔除锚定页、路标列表、同簇兄弟后还剩几条
    #   为什么必须单独一条：正文入链只数 <main> 还不够。首页与列表页会链到
    #   每一个节点，这两条对任何站都成立，"≥2 条"因此永远通过、永远不报警。
    #   真正能区分的，是"有没有人因为需要而链过来"。
    #   ⚠ 本项是**统计**，不判 pass/fail：判定依赖"簇"的定义，而簇要人来划。
    structural, effective, clusters = _inbound_roles(ok, inbound)
    eff_zero = sorted(p for p, n in effective.items() if n == 0 and p != "/")
    thick = sorted(effective.items(), key=lambda kv: -kv[1])[:3]
    eff_detail = (
        f"{len(eff_zero)}/{len(effective)} 页有效入链为 0"
        + (f"；最厚三页：" + "、".join(f"{p} {n} 条" for p, n in thick if n) if any(n for _, n in thick) else "")
    )
    rec("MKEO-S2-N5-L01", "有效入链（剔除锚定页/路标页/同簇兄弟）", "stat",
        eff_detail, "角色见 /framework/answer-path-coverage/；簇按同一面或同一产品划")

    # ★ S2-N5 同簇入链占比：>70% 说明这些链是模板给的，不是推荐
    skewed = []
    for p, n in inbound.items():
        if p == "/" or n == 0:
            continue
        own = structural.get(p, 0) + clusters.get(p, 0)
        if own / n > 0.7 and n >= 2:
            skewed.append((p, round(own / n * 100)))
    skewed.sort(key=lambda kv: -kv[1])
    rec("MKEO-S2-N5", "同簇入链占比（>70% 视为导航的延伸）", "stat",
        (f"{len(skewed)} 页同簇占比 >70%"
         + (f"：" + "、".join(f"{p} {v}%" for p, v in skewed[:3]) if skewed else ""))
        if inbound else "无可统计的入链",
        "剔掉首页/列表页/同簇兄弟后，看还剩几条真正为读者写的链")

    # ★ S2-N5-L04 外链：可信度靠能打开的一手来源，不靠自家域名循环
    ext = {}
    for p, v in ok.items():
        for href, in_main in parse(v["html"]).links:
            if not in_main:
                continue
            h = (href or "").strip()
            if not h.startswith(("http://", "https://")):
                continue
            host = urllib.parse.urlparse(h).netloc.lower()
            self_hosts = {urllib.parse.urlparse(b).netloc.lower()}
            if urllib.parse.urlparse(b).hostname:
                self_hosts.add(urllib.parse.urlparse(b).hostname.lower())
            if host and host not in self_hosts and not host.endswith(".mkeo.io"):
                ext.setdefault(p, []).append(h)
    ext_urls = sorted({u for us in ext.values() for u in us})[:40]

    def probe_ext(u):
        st4, _, _ = fetch(u, retries=1)
        return u, st4

    ext_dead = []
    if ext_urls:
        with ThreadPoolExecutor(max_workers=6) as ex:
            for u, st4 in ex.map(probe_ext, ext_urls):
                # 403/429 是被挡不是死链；0 是没测成
                if st4 in (404, 410, 500, 502, 503):
                    ext_dead.append((u, st4))
    rec("MKEO-S2-N5-L04", "正文对外引用（一手来源、链接能打开）", "stat",
        f"{len(ext)} 页有正文外链，去重 {len(set(u for us in ext.values() for u in us))} 个目标，{len(ext_dead)} 个打不开"
        + (f"：{ext_dead[0][0]} ({ext_dead[0][1]})" if ext_dead else ""),
        "每条统计/外部事实链到一手来源；不引二手聚合，不为自己域名凑数")

    # ★ S2-N5 支持缝隙：只有给了问题清单才判，没给一律报"无法测量"。
    #   ★★ 这是全套规则里最容易被造假的一道门：
    #      分母是人写的清单，所以「缝隙=0」可以是真做到，也可以是把清单写小。
    #      故此：① 清单必须带版本号与冻结日期；② 没给清单时报 error 不报 pass；
    #      ③ 每条问题的 source 必须能在站上找到（否则是编的题）。
    # ★ S2-N2 有一半是机器能判的：清单是否存在、是否带版本号、是否可公开下载。
    #   另一半（这些题是不是买家真的会问）仍然需要人，所以这项报 stat 而不是 pass。
    if questions:
        qs2, qe2 = _load_questions(questions)
        rec("MKEO-S2-N2", "问题清单（可下载、带版本号）", "stat",
            f"清单可读，版本 {qs2[0].get('version') if qs2 else '?'}，共 {len(qs2 or [])} 条"
            if not qe2 else f"清单有问题：{qe2}",
            "问题清单是否公开可下载、带版本号；题目是不是买家真会问的仍需人判")
    else:
        rec("MKEO-S2-N2", "问题清单", "manual",
            "未提供清单；S2-N2 的门是「每个产品线一份、带版本号」——传 --questions 才算",
            "清单是否覆盖买家真会问的问题——需品类知识")

    if not questions:
        rec("MKEO-S2-N5", "答案路径覆盖（支持缝隙）", "manual",
            "未提供问题清单 —— 无法测量。传 --questions <文件> 才算这道门",
            "没有分母的门不判；报 pass 等于用「没查」冒充「通过」")
    else:
        qs, qerr = _load_questions(questions)
        if qerr:
            rec("MKEO-S2-N5", "答案路径覆盖（支持缝隙）", "error",
                f"问题清单读不了：{qerr}", "检查文件是否为合法 JSON 且含 version/questions")
        else:
            gaps, fake = [], []
            for q in qs:
                if q.get("kind") != "support":
                    continue
                land = q.get("landing")
                if not land:
                    gaps.append((q.get("id"), q.get("q", {}).get("zh", "?")[:28],
                                 q.get("support_type", "?")))
                    continue
                # 落点必须真的存在于站上，**锚点也要真的存在**。
                # ★ 只校验页面存在是不够的：2026-12-13 实测有 8 条问题的锚点
                #   是编出来的（#exit-codes / #org 都不存在），页面能打开、
                #   跳过去却没有位置。这种"看起来补齐了"的清单最危险，
                #   因为它让缝隙数归零，而读者仍然落空。
                bad_land = None
                for lang_key, target in land.items():
                    page, _, frag = target.partition("#")
                    if page not in ok:
                        bad_land = f"{target} 页面不存在"
                        break
                    if frag and f'id="{frag}"' not in ok[page]["html"]:
                        bad_land = f"{target} 锚点不存在"
                        break
                if bad_land:
                    gaps.append((q.get("id"), f"{q.get('id')} 落点无效：{bad_land}",
                                 q.get("support_type", "?")))
                    continue
                # source 必须站上能找到，否则这条题是编的
                src = (q.get("source") or "").split("#")[0]
                if src and src not in ok:
                    fake.append((q.get("id"), src))
            by_type = {}
            for _, _, t in gaps:
                by_type[t] = by_type.get(t, 0) + 1
            tmap = {"S-A": "怎么开始", "S-B": "出问题", "S-C": "和谁比", "S-D": "凭什么信"}
            detail = (f"支持类问题 {sum(1 for q in qs if q.get('kind') == 'support')} 条，缝隙 {len(gaps)} 条"
                      + (("：" + "、".join(f"{k}({tmap.get(k, k)})×{v}" for k, v in sorted(by_type.items())))
                         if gaps else "")
                      + (f"；清单里有 {len(fake)} 条 source 在站上找不到（疑似编题）：{fake[:2]}" if fake else "")
                      + f"；清单版本 {qs[0].get('version', '?') if isinstance(qs, list) and qs else '?'}")
            rec("MKEO-S2-N5", "答案路径覆盖（支持缝隙）", "stat", detail,
                "逐条把支持类问题的落点打开；落点可以是锚点，不要求独立页")

    # --- 需人工的项（不判，只列出）
    for nid, nm, why in [

        ("MKEO-S3-N4", "有出处的论断", "每个数字是否有来源——需读内容"),

        ("MKEO-S2-N5", "答案路径覆盖（落点是否齐全）", "读者路径上有没有零落点——需读内容，落点可以是锚点"),
    ]:
        rec(nid, nm, "manual", why, "见 /framework/ 对应节点")

    return log, {"total": len(ok), "orphan": orphan, "thin": thin,
                 "dead": [t for t, _ in real_dead],
                 "no_canonical": no_canon, "no_h1": no_h1,
                 "effective_zero": eff_zero,
                 "cluster_skewed": skewed,
                 "external_dead": [u for u, _ in ext_dead]}


def _load_questions(path):
    """读问题清单，返回 (questions 列表, 错误信息)。

    ★ 接受两种形状：{"version":..., "questions":[...]} 或直接一个列表。
      version 缺失也报错——S2-N2 的门就是「带版本号、公开、不许事后悄悄加题」，
      一份没版本号的清单，下个月改了什么没人说得清。
    """
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except Exception as e:
        return None, str(e)
    if isinstance(d, list):
        return None, "缺 version 字段 —— 没有版本号的清单无法比较两期"
    qs = d.get("questions")
    if not isinstance(qs, list) or not qs:
        return None, "没有 questions 数组或为空"
    if not d.get("version"):
        return None, "缺 version 字段"
    # 把 version 打进每条，供 detail 显示
    for q in qs:
        q.setdefault("version", d["version"])
    return qs, None


ANCHOR_PATHS = ("/", "/zh/", "/en/")


def _top(p):
    """簇的判定：/framework/<slug>/ 取 slug 所属的「面」（MKEO-S1..S5 / O）。

    ★ 这里踩过一个坑，记下来：最初用「第一段路径」当簇，结果 /framework/ 下
      所有节点全被算成同一簇，跨面链接（S1→S2、S3→S4）一律被当成同簇吃掉，
      有效入链永远是 0。簇的粒度必须是「面」，不是「目录」。
      面由 slug 在注册表里的 parent 决定；注册表读不到时退化为目录。
    """
    parts = [x for x in p.split("/") if x]
    if parts and parts[0] in ("zh", "en", "ja", "de", "fr", "es"):
        parts = parts[1:]
    # /framework/<slug>/ → 用 slug 查 parent（面）
    if len(parts) >= 2 and parts[0] == "framework" and _SURFACE_OF:
        return _SURFACE_OF.get(parts[1], parts[0])
    return parts[0] if parts else ""


_SURFACE_OF = {}


_SURFACES_LOADED = [False]


def _load_surfaces():
    """尽力从同目录的 framework.yaml 读 slug→面；读不到就退化为目录级簇。

    ★ 本脚本承诺零第三方依赖，所以**不能 import yaml**。
      这里用正则扫 "  - id: X" / "    slug: s" / "    parent: P" 三条就够——
      注册表的节点格式是稳定的，正则比引入依赖划算得多。
    """
    global _SURFACE_OF
    if _SURFACES_LOADED[0]:
        return
    _SURFACES_LOADED[0] = True
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        for cand in ("../site/framework.yaml", "framework.yaml", "../framework.yaml"):
            fp = os.path.normpath(os.path.join(here, cand))
            if not os.path.exists(fp):
                continue
            cur, got = {}, {}
            slug = parent = None
            with open(fp, encoding="utf-8") as f:
                for line in f:
                    m = re.match(r"^  - id: (\S+)\s*$", line)
                    if m:
                        if slug and parent:
                            got[slug] = parent
                        slug = parent = None
                        continue
                    m = re.match(r"^    slug: ([a-z0-9-]+)\s*$", line)
                    if m:
                        slug = m.group(1)
                        continue
                    m = re.match(r"^    parent: (MKEO-\w+)\s*$", line)
                    if m:
                        parent = m.group(1)
            if slug and parent:
                got[slug] = parent
            if got:
                _SURFACE_OF = got
                return
    except Exception:
        return


def _inbound_roles(ok, inbound):
    """按链接来源的角色拆入链：structural（首页/顶层列表）、cluster（同簇）、effective（其余）。

    ★ 这里对"簇"的判断是最保守的版本：只把**同一顶层路径**当同簇
      （/framework/x/ 与 /framework/y/ 同簇，/metrics/ 则不同）。
      它一定会高估同簇、低估有效入链——这是有意的：这项是警报，
      宁可多报几页"需要人看"，也不要漏报成"一切正常"。
    """
    _load_surfaces()
    structural, effective, clusters = {}, {}, {}
    page_urls = list(ok.keys())

    # 谁链到了谁（只在正文内）
    out = {}
    for p, v in ok.items():
        seen = set()
        for href, in_main in parse(v["html"]).links:
            if not in_main:
                continue
            t = norm_path(href, "https://x" + p)
            if t and t in ok and t != p and t not in seen:
                seen.add(t)
                out.setdefault(t, set()).add(p)

    # ★ 哪些页面算"锚定页/路标页"（结构来源，不算推荐）：
    #   ① 锚定页：各语言的首页；
    #   ② 路标页：深度 <= 1 的索引页（/framework/、/usage/、/zh/metrics/ 这类列表），
    #      它们的作用就是把所有子页列出来 —— 从列表页来的链对每一页都成立，等于导航。
    #   剔除这两类之后，剩下的才是"有人因为需要而链过来"的。
    def is_structural(src):
        if src in ANCHOR_PATHS:
            return True
        segs = [x for x in src.split("/") if x]
        if segs and segs[0] in ("zh", "en", "ja", "de", "fr", "es"):
            segs = segs[1:]
        return len(segs) <= 1

    for target in page_urls:
        srcs = out.get(target, set())
        n_struct = sum(1 for s in srcs if is_structural(s))
        n_cluster = sum(1 for s in srcs
                        if not is_structural(s) and _top(s) == _top(target))
        structural[target] = n_struct
        clusters[target] = n_cluster
        effective[target] = max(0, len(srcs) - n_struct - n_cluster)
    return structural, effective, clusters


# ---------------------------------------------------------------- 输出
ICON = {"pass": "PASS", "fail": "FAIL", "manual": "MANUAL", "error": "ERROR",
        "stat": "STAT"}


def main():
    ap = argparse.ArgumentParser(
        description="Audit a URL against MKEO's machine-decidable rules (exit 0 pass / 1 fail / 2 could not measure)")
    ap.add_argument("url")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--quiet", action="store_true", help="verdict line only")
    ap.add_argument("--questions", metavar="FILE",
                    help="question inventory questions-v<n>.json -- required to judge the "
                         "support-gap check (MKEO-S2-N5). Without it that check reports "
                         "could not measure, never a pass. / 问题清单；给了才算「支持缝隙」")
    a = ap.parse_args()

    base = a.url if a.url.startswith(("http://", "https://")) else "https://" + a.url
    log, meta = check_site(base, questions=a.questions)

    fails = [r for r in log if r["status"] == "fail"]
    errs = [r for r in log if r["status"] == "error"]
    # meta 为空 = 首页就没抓成；或有检查项没测成 → 2（没测成，不等于测出问题）
    code = 2 if (not meta or errs) else (0 if not fails else 1)

    if a.json:
        print(json.dumps({"url": base, "exit": code, "results": log,
                          "summary": meta}, ensure_ascii=False, indent=1))
        return code

    if not a.quiet:
        print(f"\nMKEO check · {base}\n" + "-" * 66)
        for r in log:
            print(f"  [{ICON[r['status']]:<6}] {r['id']:<18} {r['name']}")
            print(f"           {r['detail']}")
        print("-" * 66)

    npass = sum(1 for r in log if r["status"] == "pass")
    nfail = len(fails)
    nman = sum(1 for r in log if r["status"] == "manual")
    nstat = sum(1 for r in log if r["status"] == "stat")
    verdict = "PASS" if code == 0 else ("ERROR" if code == 2 else "FAIL")
    print(f"{verdict} · 通过 {npass} · 不通过 {nfail} · 需人工 {nman} · 仅统计 {nstat}")
    # ★ 退出码 0 的作用域必须说清，否则智能体会把"机器可判定项通过"报告成
    #   "全部节点达标"。这两件事差得很远：本脚本只能判 S1 全部 + S2 的两项前置。
    if code == 0:
        print(f"范围：退出码 0 只代表「机器可判定项通过」（本脚本共判 {npass} 项）。"
              f"它不是「MKEO 全部节点达标」——S2 的段落自足性、S3 的实体与出处、"
              f"S4 的互证、S5 的纠错，本脚本一律不判（见上面 MANUAL 行）。")
    if nfail:
        print("不通过项：" + ", ".join(r["id"] for r in fails))
        print("修完重跑本命令，机器可判定项全 PASS 才算收工（需人工项另计）。")
    if nman:
        print("需人工项不要自动判定——留给能读内容的人。")
    if nstat:
        print("★ 仅统计项（STAT）不进退出码，也不判 pass/fail：它们依赖「簇怎么划」这类"
              "需要人先决定的前提。把 STAT 的 0 报成「通过」是错的——它只说明没有警报，"
              "不说明内链写对了。")
    # ★ 提醒：管道会吃掉退出码。
    #   `python mkeo-check.py x | tail` 的 $? 是 tail 的，永远是 0，
    #   智能体会误以为通过了。要拿真实退出码就别接管道，或用 ${PIPESTATUS[0]}。
    if not a.json:
        print(f"[exit {code}]  不要用 head/tail 接管道，管道会让 $? 变成 0；"
              f"需要截取请用 ${'{'}PIPESTATUS[0]{'}'}")
    return code


if __name__ == "__main__":
    sys.exit(main())
