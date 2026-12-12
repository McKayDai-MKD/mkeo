#!/usr/bin/env python3
"""mkeo-check — audit any URL against MKEO's machine-decidable rules; exits with a verdict.

Built for agents. No site profile needed, just a URL.

    python mkeo-check.py https://example.com
    python mkeo-check.py https://example.com --json     # machine-readable
    python mkeo-check.py https://example.com --quiet    # verdict line only

Exit codes (an agent should gate on these):
    0  every MACHINE-DECIDABLE check passed -- not "every MKEO node passed"
    1  something failed (details in the output)
    2  could not measure (timeout, unreachable) -- NOT the same as failing

Scope warning: this script judges a subset of the registry. It covers all of
S1 plus two prerequisites of S2 (a <main> container, one H1 per page). It does
NOT judge passage self-sufficiency, entity signals, corroboration or
correction -- those are printed as MANUAL and never scored. Reporting "exit 0"
as "all 23 nodes pass" is wrong.

Design rule: only checks that have a definite machine answer. Items that need
a human reader (is this paragraph self-sufficient? does this number have a source?)
are reported as MANUAL and never scored. Blank beats a confident guess.

---

mkeo-check — 对任意网址跑 MKEO 的机器可判定项，用退出码表态。
给智能体用，不需要预建档，只要一个网址。

退出码：0 机器可判定项全部通过（≠ 23 个节点全部达标）/ 1 有不通过项 / 2 没测成（超时、连不上，不等于失败）

作用域：本脚本只判注册表的一个子集——S1 全部，外加 S2 的两项前置（有无 <main>、是否恰好一个 H1）。
段落自足性、实体信号、互证、纠错一律不判，标 MANUAL 打分。把"退出码 0"报成"23 个节点全过"是错的。

设计原则：只查机器能给出确定答案的项。判不了的标 MANUAL 拒绝打分——
宁可留白，不要假完成。

零第三方依赖，Python 3.9+。
"""
import argparse
import json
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
    if low.endswith(NON_PAGE):
        return None
    if not path.endswith("/") and "." not in path.rsplit("/", 1)[-1]:
        path += "/"
    return path


# ---------------------------------------------------------------- 检查
def check_site(base):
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
    if st != 200:
        rec("MKEO-S1-N1", "抓取可达", "fail",
            f"首页返回 {st}", "curl -sI " + b)
        return log, {}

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
    if sm_st == 200:
        urls = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", sm)
        has_flag = re.findall(r"<lastmod>(\d{4}-\d{2}-\d{2})</lastmod>", sm)
        same = len(has_flag) > 3 and len(set(has_flag)) == 1
        rec("MKEO-S1-N3", "URL 与 sitemap 卫生", "fail" if same else "pass",
            f"sitemap {len(urls)} 条" + ("，但所有 lastmod 是同一天（爬虫会忽略 lastmod）" if same else ""),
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
    targets = urls[:MAX_PAGES] or [b]

    def one(u):
        # ★ 页面的键必须是"路径"（/xx/），不能是完整 URL：
        #   链接归一化出来的是路径，两边不一致会导致所有入链都算不进去。
        p = norm_path(u, b) or "/"
        st2, h2, _ = fetch(u)
        return p, st2, h2

    pages = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        for p, st2, h2 in ex.map(one, targets):
            pages[p] = {"status": st2, "html": h2}

    ok = {p: v for p, v in pages.items() if v["status"] == 200}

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
    rec("MKEO-S1-N1-L01", "两条入链（只算正文）",
        "fail" if thin else "pass",
        f"正文入链 <2 的页 {len(thin)} 个；其中为 0 的 {len(orphan)} 个"
        + (f"｜示例：{', '.join(orphan[:3])}" if orphan else ""),
        "抓页面，只数 <main> 内的 <a href>；整页计数会把导航算进去，永远通过")

    # ★ S1-N1-L02 零正文入链即孤岛（sitemap 不算豁免）
    rec("MKEO-S1-N1-L02", "零正文入链即孤岛",
        "fail" if orphan else "pass",
        f"{len(orphan)} 页正文入链为 0" + (f"：{', '.join(orphan[:5])}" if orphan else ""),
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

    # --- 需人工的项（不判，只列出）
    for nid, nm, why in [

        ("MKEO-S3-N4", "有出处的论断", "每个数字是否有来源——需读内容"),
        ("MKEO-S2-N2", "问题清单", "买家真实问题是否覆盖——需品类知识"),
    ]:
        rec(nid, nm, "manual", why, "见 /framework/ 对应节点")

    return log, {"total": len(ok), "orphan": orphan, "thin": thin,
                 "dead": [t for t, _ in real_dead],
                 "no_canonical": no_canon, "no_h1": no_h1}


# ---------------------------------------------------------------- 输出
ICON = {"pass": "PASS", "fail": "FAIL", "manual": "MANUAL", "error": "ERROR"}


def main():
    ap = argparse.ArgumentParser(
        description="Audit a URL against MKEO's machine-decidable rules (exit 0 pass / 1 fail / 2 could not measure)")
    ap.add_argument("url")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--quiet", action="store_true", help="verdict line only")
    a = ap.parse_args()

    base = a.url if a.url.startswith(("http://", "https://")) else "https://" + a.url
    log, meta = check_site(base)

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
    verdict = "PASS" if code == 0 else ("ERROR" if code == 2 else "FAIL")
    print(f"{verdict} · 通过 {npass} · 不通过 {nfail} · 需人工 {nman}")
    # ★ 退出码 0 的作用域必须说清，否则智能体会把"机器可判定项通过"报告成
    #   "23 个节点全部达标"。这两件事差得很远：本脚本只能判 S1 全部 + S2 的两项前置。
    if code == 0:
        print(f"范围：退出码 0 只代表「机器可判定项通过」（本脚本共判 {npass} 项）。"
              f"它不是「MKEO 全部节点达标」——S2 的段落自足性、S3 的实体与出处、"
              f"S4 的互证、S5 的纠错，本脚本一律不判（见上面 MANUAL 行）。")
    if nfail:
        print("不通过项：" + ", ".join(r["id"] for r in fails))
        print("修完重跑本命令，机器可判定项全 PASS 才算收工（需人工项另计）。")
    if nman:
        print("需人工项不要自动判定——留给能读内容的人。")
    # ★ 提醒：管道会吃掉退出码。
    #   `python mkeo-check.py x | tail` 的 $? 是 tail 的，永远是 0，
    #   智能体会误以为通过了。要拿真实退出码就别接管道，或用 ${PIPESTATUS[0]}。
    if not a.json:
        print(f"[exit {code}]  不要用 head/tail 接管道，管道会让 $? 变成 0；"
              f"需要截取请用 ${'{'}PIPESTATUS[0]{'}'}")
    return code


if __name__ == "__main__":
    sys.exit(main())
