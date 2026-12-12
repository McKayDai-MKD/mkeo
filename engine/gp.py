#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gp.py — 多站点 SEO/GEO 运营平台（引擎层，零依赖）
==================================================
设计原则：站点档案 × 市场模板 × 渠道库 = 计划与检查，全部是数据，不是硬编码。
换目标国家/市场 = 改站点档案里的 markets 一行，重跑 plan。加新站 = 新增一个站点档案。
这是独立系统，和站点本身解耦：mk-service.cn 只是第一个进来的站点，
数据主副本跑在服务器上、以 growth.<主域> 的形式挂在主站一个按钮后面，站点列表里可以继续加别的域名。
本机（你的电脑）默认只当客户端：配好 config/remote.json 后，所有命令都读写服务器上那一份，
加 --local 才用本机数据（正常用不到）。

子命令：
  sites                         列出所有站点
  site-add --domain <域名>      把新站点加进平台（建档案 + 建数据目录；UI 里点「添加站点」等价）
  plan   --site <域名>          按目标市场合成执行计划（HTML + 终端摘要）
  audit  --site <域名>          站内可引用性 + 内链图谱 + 渠道建档 + 外链台账状态 → 快照
  step   --site <域名> --id <步骤> --done|--undo   标记人工步骤完成
  content add|publish|list      内容台账（选题 → 草稿 → 发布 URL 回填）
  watch  add|check|list         外链/提及/机会 台账（含存活与 nofollow 检查）
  jobs   --site <域名>          定时任务全景：全自动 / 半自动 / 纯人工 · 跑没跑 · 逾期没有
  job-run  --site <域名> --id <任务>   手动跑一次机器可判定的任务（与定时调度同一批动作）
  job-mark --site <域名> --id <任务>   登记纯人工任务已完成（写进运行流水）
  console                       生成多站点总览控制台（单文件 HTML）
  serve                         启动控制台（UI 入口；服务器上以 --host 0.0.0.0 供 growth 子域用）
  passwd                        设置访问口令（单人口令 + 会话 cookie，本地访问默认免登录）

用法示例：
  python growth-platform/engine/gp.py sites
  python growth-platform/engine/gp.py site-add --domain newsite.com --name "新站" --markets cn
  python growth-platform/engine/gp.py plan --site mk-service.cn
  python growth-platform/engine/gp.py audit --site mk-service.cn
  python growth-platform/engine/gp.py content add --site mk-service.cn --title "询盘表单为什么没人填" --channel wechat --market cn
  python growth-platform/engine/gp.py serve --host 0.0.0.0 --port 8787     # 给 growth 子域反向代理用
"""

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]          # growth-platform/
SITES_DIR = ROOT / "sites"
MARKETS_DIR = ROOT / "markets"
CHANNELS_FILE = ROOT / "channels" / "channels.json"
DATA_DIR = ROOT / "data"
CONFIG_DIR = ROOT / "config"                        # 访问口令等本机配置（不进版本库）
AUTH_FILE = CONFIG_DIR / "auth.json"
TODAY = datetime.now().strftime("%Y-%m-%d")

UA = "Mozilla/5.0 (compatible; gp-platform/1.0)"
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

AI_BOTS = ["GPTBot", "ChatGPT-User", "OAI-SearchBot", "ClaudeBot", "Claude-Web",
           "PerplexityBot", "Google-Extended", "CCBot", "Baiduspider", "Bytespider", "YisouSpider"]


# ---------------------------------------------------------------- 基础读取
def jload(p, default=None):
    p = Path(p)
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def jdump(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def sites():
    return [jload(f) for f in sorted(SITES_DIR.glob("*.json")) if not f.name.startswith("_")]


def site_by_domain(domain):
    f = SITES_DIR / f"{domain}.json"
    if not f.exists():
        sys.exit(f"✗ 找不到站点档案：{f}\n  可用站点：{', '.join(s['domain'] for s in sites())}")
    return jload(f)


def market(mid):
    return jload(MARKETS_DIR / f"{mid}.json")


def channels():
    return jload(CHANNELS_FILE, {}).get("channels", {})


def ddir(domain):
    d = DATA_DIR / domain
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------- 数据在哪：本机 or 服务器
# 平台的唯一一份数据放在服务器上（growth.mk-service.cn 那个容器里），本机只当客户端。
# 这样界面 / 命令行 / 对话 skill 三个入口读写的永远是同一份数据，
# 不会出现「本机改完忘了同步、服务器上还是旧的」这类问题。
#
# 开关在 config/remote.json（本机文件，不进版本库）：
#   {"base": "https://growth.mk-service.cn", "password": "你的访问口令"}
# 配好之后本机所有命令自动走服务器；要临时用本机那份数据，加 --local。
REMOTE_FILE = ROOT / "config" / "remote.json"
SESSION_FILE = Path.home() / ".growth-platform" / "session.json"


def remote_cfg():
    return jload(REMOTE_FILE, {}) or {}


def remote_base():
    return (remote_cfg().get("base") or "").rstrip("/")


def remote_enabled():
    c = remote_cfg()
    return bool(c.get("base")) and bool(c.get("enabled", True))


def _remote_password():
    return os.environ.get("GP_PASSWORD") or remote_cfg().get("password") or ""


def _cookie_token(headers):
    sc = headers.get("Set-Cookie") or headers.get("set-cookie") or ""
    m = re.search(r"gp_session=([^;]*)", sc)
    return (m.group(1) or "").strip() if m else ""


def _remote_err(body):
    try:
        return json.loads(body).get("error") or body[:200]
    except Exception:  # noqa: BLE001
        return body[:200]


def _remote_raw(method, path, payload=None, token=None, timeout=900):
    """最小 HTTP 客户端：零依赖，走 urllib。"""
    url = remote_base() + path
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", UA)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Cookie", f"gp_session={token}")
    try:
        with urllib.request.urlopen(req, context=CTX, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "ignore"), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "ignore"), dict(e.headers or {})
    except Exception as e:  # noqa: BLE001
        sys.exit(f"✗ 连不上服务器 {remote_base()}：{type(e).__name__}: {e}\n"
                 f"  要临时改用本机数据，加 --local")


def _remote_token(force=False):
    """服务器会话票据：缓存复用，失效自动重登一次。"""
    now = datetime.now()
    s = jload(SESSION_FILE, {}) or {}
    if (not force and s.get("token") and s.get("base") == remote_base()
            and str(s.get("exp", "")) > now.strftime("%Y-%m-%d %H:%M")):
        return s["token"]
    pw = _remote_password()
    if not pw:
        sys.exit("✗ 没配服务器口令：请在 growth-platform/config/remote.json 里填 "
                 '{"base": "https://…", "password": "…"}，或设环境变量 GP_PASSWORD')
    st, body, hd = _remote_raw("POST", "/api/auth/login", {"password": pw}, timeout=60)
    if st != 200:
        sys.exit(f"✗ 登录服务器失败（HTTP {st}）：{_remote_err(body)}")
    tok = _cookie_token(hd)
    if not tok:
        sys.exit("✗ 登录成功但没拿到会话票据，检查 nginx 是否透传 Cookie")
    jdump(SESSION_FILE, {"base": remote_base(), "token": tok,
                         "exp": (now + timedelta(days=25)).strftime("%Y-%m-%d %H:%M")})
    return tok


def remote_get(path, params=None, timeout=300):
    q = ("?" + urllib.parse.urlencode(params)) if params else ""
    tok = _remote_token()
    st, body, _ = _remote_raw("GET", path + q, None, tok, timeout)
    if st == 401:
        st, body, _ = _remote_raw("GET", path + q, None, _remote_token(force=True), timeout)
    if st != 200:
        sys.exit(f"✗ 服务器返回 {st}：{_remote_err(body)}")
    try:
        return json.loads(body)
    except Exception:  # noqa: BLE001
        sys.exit(f"✗ 服务器返回的不是 JSON：{body[:200]}")


def remote_act(action, payload=None, timeout=1800):
    """写操作：等价于在界面上点一下，落库在服务器，返回同样的结果结构。"""
    pl = dict(payload or {})
    pl["action"] = action
    tok = _remote_token()
    st, body, _ = _remote_raw("POST", "/api/action", pl, tok, timeout)
    if st == 401:
        st, body, _ = _remote_raw("POST", "/api/action", pl, _remote_token(force=True), timeout)
    try:
        res = json.loads(body)
    except Exception:  # noqa: BLE001
        sys.exit(f"✗ 服务器返回异常（HTTP {st}）：{body[:300]}")
    if not res.get("ok", True):
        sys.exit(f"✗ {res.get('error', '操作失败')}")
    return res


def remote_state(domain, markets=None):
    p = {"site": domain}
    if markets:
        p["markets"] = markets
    return remote_get("/api/state", p)


def fetch(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                              "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"})
    try:
        with urllib.request.urlopen(req, context=CTX, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:  # noqa: BLE001
        return 0, str(e)


def fetch_retry(url, timeout=12, tries=2):
    """带重试的抓取：本机网络抖动很常见，重试一次能把「偶发失败」和「真的挂了」区分开。
    status=0 表示连接层失败（超时/DNS/网络），不是站点返回的错误码。"""
    st, body = 0, ""
    for i in range(max(1, tries)):
        st, body = fetch(url, timeout=timeout)
        if st == 200:
            return st, body
    return st, body


MAX_WORKERS = 6


def pmap(fn, items):
    """并发执行（零依赖，标准库线程池）。审计要靠它把 20+ 次串行请求压到几秒。"""
    items = list(items)
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(items))) as ex:
        return list(ex.map(fn, items))


def strip_tags(h):
    return re.sub(r"<[^>]+>", "", h)


def h1_text(html):
    m = re.search(r"<h1[^>]*>([\s\S]*?)</h1>", html, re.I)
    if not m:
        return None
    raw = m.group(1)
    if "data-zh" in raw:
        cut = raw.find("data-en")
        if cut > 0:
            cut = raw.rfind("<", 0, cut)
            raw = raw[:cut] if cut > 0 else raw
    return re.sub(r"\s+", " ", strip_tags(raw)).strip()


def jsonld_types(html):
    types = []
    for block in re.findall(r'<script[^>]*application/ld\+json[^>]*>([\s\S]*?)</script>', html, re.I):
        try:
            data = json.loads(block.strip())
        except Exception:  # noqa: BLE001
            continue
        for it in (data if isinstance(data, list) else [data]):
            if isinstance(it, dict):
                t = it.get("@type")
                types.extend(t if isinstance(t, list) else ([t] if t else []))
    return sorted(set(types))


def sameas_list(html):
    urls = []
    for block in re.findall(r'<script[^>]*application/ld\+json[^>]*>([\s\S]*?)</script>', html, re.I):
        for m in re.findall(r'"sameAs"\s*:\s*(\[[^\]]*\]|"[^"]*")', block):
            for u in re.findall(r'"(https?://[^"]+)"', m):
                if u not in urls:
                    urls.append(u)
    return urls


def _main_html(html):
    """取出页面正文区（<main>...</main>）。

    ★ 为什么需要这个：侧栏/顶栏/页脚是"站点结构"，每页都挂同样一批链接，
      计入入链会把每页的入链数抬高到接近站点总页数，让「至少两条入链」
      这个二元闸无条件通过 —— 孤岛检测随之失效。
      正文链接才是作者有意写下的"推荐"，也只有它有意义。
      ★ 没有 <main> 时返回 None，由调用方决定怎么处理 —— 绝不能退回整页。
      退回整页会让首页/板块页把上百条导航链接当成正文出链，
      反向把全站每一页的入链数抬高，孤岛检测彻底失效。
      （实测：某站首页无 <main>，全页 229 条 href，一旦当正文就等于
        给 200+ 个页面各记一条入链。）
    """
    m = re.search(r'<main[^>]*>(.*?)</main>', html, re.S | re.I)
    return (m.group(1), True) if m else (None, False)


def out_links(html, host, page_paths, scope="body"):
    """返回该页指向站内的其他页面路径集合（供内链图谱用）

    scope="body"  只算正文区（默认，用于入链/孤岛判定）
    scope="page"  整页（含导航，仅用于诊断对比，不用于闸门）
    """
    if scope == "body":
        html, has_main = _main_html(html)
        if not has_main:
            # 无正文标记 → 无法判定，返回空集而不是整页。
            # 这类页会被记进 no_main_tag，由报告单列，而不是悄悄污染入链统计。
            return set()
    found = set()
    for h in re.findall(r'href="([^"]+)"', html):
        if h.startswith("#") or h.startswith("mailto:") or h.startswith("javascript:"):
            continue
        if h.startswith("/"):
            path = h.split("#")[0].split("?")[0]
        elif host in h:
            path = "/" + h.split(host, 1)[1].lstrip("/").split("#")[0].split("?")[0]
        else:
            continue
        path = path.rstrip("/") + "/" if path not in ("/", "") else "/"
        if path in page_paths:
            found.add(path)
    return found


# ---------------------------------------------------------------- audit
def check_robots(base):
    status, txt = fetch(base.rstrip("/") + "/robots.txt")
    r = {"status": status, "sitemap": None, "blocked": []}
    if status == 200:
        m = re.search(r"(?im)^sitemap:\s*(\S+)", txt)
        r["sitemap"] = m.group(1) if m else None
        for bot in AI_BOTS:
            blk = re.search(r"(?ims)user-agent:\s*%s\s*((?:.|\n)*?)(?=\nuser-agent:|\Z)" % re.escape(bot), txt)
            if blk and re.search(r"(?im)^disallow:\s*/\s*$", blk.group(1)):
                r["blocked"].append(bot)
    return r


def check_sitemap(base):
    status, txt = fetch(base.rstrip("/") + "/sitemap.xml")
    urls = re.findall(r"<loc>(.*?)</loc>", txt, re.S) if status == 200 else []
    return {"status": status, "count": len(urls), "urls": urls}


def check_llms(base):
    out = {}
    for name in ("llms.txt", "llm.txt"):
        status, txt = fetch(base.rstrip("/") + "/" + name)
        out[name] = {"status": status, "lines": len(txt.splitlines()) if status == 200 else 0}
    return out


def build_internal_graph(domain, base, pages, html_cache=None):
    """抓每个页面的站内出链，计算入链数、孤岛、深度。
    html_cache：{path: html} 复用审计阶段已抓到的页面，避免同一页请求两次。"""
    paths = {p["path"] for p in pages}
    html_cache = html_cache or {}

    def one(p):
        html = html_cache.get(p["path"])
        status = 200 if html else 0
        if not html:
            status, html = fetch_retry(base.rstrip("/") + p["path"])
        if status != 200:
            return p, status, set(), set(), False
        body = out_links(html, domain, paths, scope="body")
        whole = out_links(html, domain, paths, scope="page")
        body.discard(p["path"]); whole.discard(p["path"])
        _, has_main = _main_html(html)
        return p, status, body, whole, has_main

    edges = {}
    detail = []
    no_main = []
    for p, status, body, whole, has_main in pmap(one, pages):
        edges[p["path"]] = body
        if status == 200 and not has_main:
            no_main.append(p["path"])
        detail.append({"path": p["path"], "role": p.get("role"), "pillar": p.get("pillar"),
                       "status": status,
                       # out 沿用正文口径，保持既有报表兼容
                       "out": len(body), "out_targets": sorted(body),
                       # nav_out：整页出链数，只用于诊断"导航有多少"
                       "nav_out": len(whole)})
    inbound = {p: 0 for p in paths}
    for src, dsts in edges.items():
        for d in dsts:
            inbound[d] += 1
    # 深度：从首页 BFS
    depth = {"/": 0}
    frontier = ["/"]
    while frontier:
        nxt = []
        for cur in frontier:
            for d in edges.get(cur, ()):
                if d not in depth:
                    depth[d] = depth[cur] + 1
                    nxt.append(d)
        frontier = nxt
    orphans = sorted(p for p, n in inbound.items() if n == 0 and p != "/")
    unreachable = sorted(p for p in paths if p not in depth)
    for d in detail:
        d["in"] = inbound.get(d["path"], 0)
        d["depth"] = depth.get(d["path"])
        # thin：入链不足两条（MKEO-S1-N1-L01 的二元闸，按正文口径）
        d["thin"] = d["status"] == 200 and d["in"] < 2
        # nav_only：有入链但全部来自导航 —— 整页有、正文没有的典型特征
        d["nav_gap"] = max(0, d.get("nav_out", 0) - d.get("out", 0))
    thin = sorted(d["path"] for d in detail if d.get("thin"))
    return {
        "pages": detail,
        "orphans": orphans,
        "unreachable_from_home": unreachable,
        "max_depth": max(depth.values()) if depth else 0,
        "edges_total": sum(len(v) for v in edges.values()),
        # 以下三项是判定口径的显式声明，写进快照供后续对比
        "scope": "body",
        "thin_inbound": thin,
        "no_main_tag": no_main,
    }


def audit_site(domain, quiet=False):
    site = site_by_domain(domain)
    base = site["base"]
    host = domain
    t = site.get("targets", {})

    snap = {"date": TODAY, "domain": domain, "base": base, "stage": site.get("stage"),
            "markets": site.get("markets", [])}

    # 全站级检查并发跑（robots / sitemap / llms / 首页）
    with ThreadPoolExecutor(max_workers=4) as ex:
        f_robots = ex.submit(check_robots, base)
        f_sitemap = ex.submit(check_sitemap, base)
        f_llms = ex.submit(check_llms, base)
        f_home = ex.submit(fetch_retry, base.rstrip("/") + "/")
        snap["robots"] = f_robots.result()
        snap["sitemap"] = f_sitemap.result()
        snap["llms"] = f_llms.result()
        home_st, home_html = f_home.result()

    # 页面级检查（并发）；已抓到的 html 缓存给内链图谱复用，避免同一页请求两次
    pages = site.get("pages", [])
    cache = {"/": home_html} if home_st == 200 and home_html else {}

    def probe(p):
        status, html = fetch_retry(base.rstrip("/") + p["path"])
        row = {"path": p["path"], "role": p.get("role"), "pillar": p.get("pillar"), "status": status}
        if status == 200 and html:
            cache[p["path"]] = html
            types = jsonld_types(html)
            row.update({"h1": h1_text(html), "schema_types": types, "faq": "FAQPage" in types,
                        "title": (re.search(r"<title>(.*?)</title>", html, re.S).group(1).strip()
                                  if re.search(r"<title>(.*?)</title>", html, re.S) else None)})
        return row

    prows = pmap(probe, pages)
    snap["pages"] = prows

    snap["internal_graph"] = build_internal_graph(host, base, pages, cache)
    snap["sameas"] = sameas_list(home_html)

    # 渠道建档状态（站点档案里填了 URL 的才检测）
    prof = site.get("profiles", {})
    live = 0
    pstate = {}
    for cid, url in prof.items():
        if not url:
            pstate[cid] = {"url": None, "state": "未建档", "status": None}
        else:
            st, _ = fetch(url, timeout=15)
            ok = st == 200
            live += 1 if ok else 0
            pstate[cid] = {"url": url, "status": st, "state": "可访问" if ok else "异常/需登录"}
    snap["profiles"] = pstate

    # 内容台账 / 外链台账 汇总
    content = jload(ddir(domain) / "content.json", {"items": []})
    watch = jload(ddir(domain) / "watchlist.json", {"items": []})
    published = [c for c in content["items"] if c.get("status") == "published"]
    pub_cn = [c for c in published if c.get("market") == "cn"]
    pub_intl = [c for c in published if c.get("market") == "intl"]
    pub_ext = [c for c in published if c.get("channel") != "own-site-blog"]  # 站外渠道内容
    watch_live = [w for w in watch["items"] if w.get("state") == "live"]
    watch_manual = [w for w in watch["items"] if w.get("state") == "manual_check"]

    snap["summary"] = {
        "sitemap_urls": snap["sitemap"]["count"],
        "sitemap_ok": snap["sitemap"]["status"] == 200 and snap["sitemap"]["count"] >= t.get("sitemap_urls_min", 1),
        "faq_pages": sum(1 for p in prows if p.get("faq")),
        "faq_ok": sum(1 for p in prows if p.get("faq")) >= t.get("faq_pages_min", 1),
        "page_errors": sum(1 for p in prows if p["status"] != 200),
        "fetch_failed": sum(1 for p in prows if p["status"] == 0),
        "ai_bots_blocked": len(snap["robots"]["blocked"]),
        "sameas": len(snap["sameas"]),
        "sameas_ok": len(snap["sameas"]) >= t.get("sameas_min", 4),
        "profiles_live": live,
        "profiles_ok": live >= t.get("profiles_live_min", 4),
        "content_published": len(published),
        "content_published_cn": len(pub_cn),
        "content_published_intl": len(pub_intl),
        "content_published_external": len(pub_ext),
        "content_ok": len(published) >= t.get("content_published_min", 12),
        "watch_live": len(watch_live),
        "watch_manual": len(watch_manual),
        "orphans": len(snap["internal_graph"]["orphans"]),
        "orphans_ok": len(snap["internal_graph"]["orphans"]) <= t.get("internal_link_orphans_max", 0),
        # MKEO-S1-N1-L01：正文入链不足两条的页面（二元闸）
        "thin_inbound": len(snap["internal_graph"].get("thin_inbound") or []),
        "thin_inbound_ok": len(snap["internal_graph"].get("thin_inbound") or []) <= t.get("internal_link_thin_max", 0),
        # 入链判定口径，写进快照，避免与旧数据混比
        "internal_link_scope": snap["internal_graph"].get("scope", "body"),
        "max_depth": snap["internal_graph"]["max_depth"],
        "h1_home": next((p.get("h1") for p in prows if p["path"] == "/"), None),
    }

    # 与上次对比
    latest_f = ddir(domain) / "latest.json"
    prev = jload(latest_f)
    changes = []
    if prev:
        for label, key in [("sitemap URL", "sitemap_urls"), ("FAQ 页", "faq_pages"),
                           ("sameAs", "sameas"), ("平台建档", "profiles_live"),
                           ("已发布内容", "content_published"), ("外链/提及生效", "watch_live"),
                           ("孤岛页", "orphans"), ("异常页", "page_errors")]:
            a, b = snap["summary"].get(key), prev.get("summary", {}).get(key)
            if a is None or b is None:
                continue
            d = a - b
            changes.append({"metric": label, "from": b, "to": a, "delta": d,
                            "trend": "持平" if d == 0 else ("↑" if d > 0 else "↓")})
    snap["changes"] = changes

    jdump(ddir(domain) / "snapshots" / f"{TODAY}.json", snap)
    jdump(latest_f, snap)

    if not quiet:
        s = snap["summary"]
        print(f"\n=== 平台审计 · {domain} · {TODAY} ===")
        print(f"目标市场：{', '.join(snap['markets']) or '未设置'} · 当前阶段：{snap['stage']}")
        print(f"站内  sitemap {s['sitemap_urls']} · FAQ 页 {s['faq_pages']} · 异常页 {s['page_errors']} · AI 爬虫被挡 {s['ai_bots_blocked']}")
        print(f"内链  孤岛 {s['orphans']} · 入链<2 的页 {s['thin_inbound']} · 最大深度 {s['max_depth']} · 总边数 {snap['internal_graph']['edges_total']}")
        print(f"{DIM}      口径：只算正文区（侧栏/顶栏/页脚不计）—— MKEO-S1-N1-L01{OFF}")
        print(f"实体  sameAs {s['sameas']} · 平台建档 {s['profiles_live']}")
        print(f"内容  已发布 {s['content_published']} · 外链/提及生效 {s['watch_live']}")
        print(f"H1    {s['h1_home']}")
        if snap["internal_graph"]["orphans"]:
            print(f"⚠ 孤岛页（0 入链）：{'、'.join(snap['internal_graph']['orphans'])}")
        if s.get("fetch_failed"):
            print(f"⚠ {s['fetch_failed']} 个页面是「连接层失败」（status 0，不是站点返回的错误码）"
                  f"——多为本机网络抖动，建议重跑一次 audit；别把网络问题记成站点问题")
        if changes:
            print("--- 与上次对比 ---")
            for c in changes:
                mark = "" if c["delta"] == 0 else f"（{c['from']} → {c['to']}）"
                print(f"  {c['metric']}：{c['trend']} {mark}")
        print(f"\n快照：{ddir(domain) / 'snapshots' / (TODAY + '.json')}")
    return snap


# ---------------------------------------------------------------- 计划合成
def eval_expr(expr, snap):
    """求值自动检查表达式；表达式来自本地配置（非外部输入）"""
    if not expr or not snap:
        return None
    try:
        return bool(eval(expr, {"__builtins__": {}}, {**snap.get("summary", {})}))
    except Exception:  # noqa: BLE001
        return None


def step_status(step, snap, progress):
    """返回 (完成状态, 依据, 技术前提是否通过)
    区分两件事：
      auto_check    —— 能真实判定「这一步完成了」的表达式
      tech_precheck —— 只能核验技术前提（如 sitemap 可抓、页面无异常），不代表收录/效果达成
    """
    sid = step["id"]
    if progress.get(sid, {}).get("done"):
        return "done", "人工确认", eval_expr(step.get("tech_precheck"), snap)
    pre = eval_expr(step.get("tech_precheck"), snap)
    ok = eval_expr(step.get("auto_check"), snap)
    if ok:
        return "done", "自动检查", pre
    return "todo", "待完成", pre


def render_plan(domain, markets_override=None):
    site = site_by_domain(domain)
    chs = channels()
    snap = jload(ddir(domain) / "latest.json")
    progress = jload(ddir(domain) / "progress.json", {})
    mids = [m.strip() for m in markets_override.split(",")] if markets_override else site.get("markets", [])
    for m in mids:
        if not (MARKETS_DIR / f"{m}.json").exists():
            sys.exit(f"✗ 没有市场模板 {m}。可用：{', '.join(f.stem for f in MARKETS_DIR.glob('*.json'))}")
    if not mids:
        sys.exit("✗ 站点档案里 markets 为空——请先指定目标市场（cn / intl），这决定生成哪套计划")
    if markets_override:
        print(f"（临时按市场覆盖生成：{'、'.join(mids)}，未改动站点档案）")

    parts = [f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">
<title>{site['name']} · 执行计划 {TODAY}</title>
<style>
:root{{--bg:#F6F7F9;--card:#fff;--ink:#1D2129;--sub:#5A6270;--line:#E3E6EB;
--red:#A93226;--red-soft:#FBEDEB;--green:#1E7A4B;--green-soft:#EAF6EF;--amber:#946200;--amber-soft:#FDF4E3}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.75 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}}
.wrap{{max-width:1000px;margin:0 auto;padding:36px 22px 70px}}
h1{{font-size:28px;margin:0 0 6px}}.kicker{{color:var(--red);font-weight:700;font-size:12px;letter-spacing:.14em}}
h2{{font-size:20px;margin:38px 0 12px;padding-left:12px;border-left:5px solid var(--red)}}
h3{{font-size:16px;margin:0 0 8px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px;margin:14px 0}}
.step{{background:var(--card);border:1px solid var(--line);border-left:5px solid var(--amber);border-radius:10px;padding:16px 18px;margin:12px 0}}
.step.done{{border-left-color:var(--green);opacity:.92}}
table{{width:100%;border-collapse:collapse;margin:12px 0;font-size:14px;background:#fff}}
th,td{{border:1px solid var(--line);padding:8px 10px;text-align:left;vertical-align:top}}
th{{background:#F0F2F5;font-size:13px}}
.pill{{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:600}}
.pill.done{{background:var(--green-soft);color:var(--green)}}.pill.todo{{background:var(--amber-soft);color:var(--amber)}}
.pill.crit{{background:var(--red-soft);color:var(--red)}}
.why{{background:var(--red-soft);border-radius:0 8px 8px 0;border-left:4px solid var(--red);padding:10px 14px;margin:10px 0;font-size:14px}}
.why b{{color:var(--red)}}
.meta{{color:var(--sub);font-size:13px}}
code{{background:#EEF1F5;padding:1px 5px;border-radius:4px;font-size:13px}}
ul{{margin:8px 0;padding-left:20px}}li{{margin:4px 0}}
.claim{{background:#F0F2F5;border-radius:8px;padding:12px 16px;font-size:14px;color:var(--sub)}}
</style></head><body><div class="wrap">
<div class="kicker">GROWTH PLATFORM · 计划合成</div>
<h1>{site['name']} · 执行计划</h1>
<p class="meta">{site['base']} · 目标市场：{'、'.join(market(m)['name'] for m in mids)} · 当前阶段 {site.get('stage','—')} · 生成于 {TODAY}</p>"""]

    # 站点状态卡
    if snap:
        s = snap["summary"]
        parts.append(f"""<div class="card"><h3>当前状态（来自最近一次平台审计）</h3>
<table><tr><th>站内</th><th>内链</th><th>实体</th><th>内容</th><th>外链/提及</th></tr>
<tr><td>sitemap {s['sitemap_urls']} · FAQ {s['faq_pages']} · 异常 {s['page_errors']}</td>
<td>孤岛 {s['orphans']} · 深度 {s['max_depth']}</td>
<td>sameAs {s['sameas']} · 建档 {s['profiles_live']}</td>
<td>已发布 {s['content_published']}</td>
<td>生效 {s['watch_live']}</td></tr></table>
<p class="meta">基线（{site.get('baseline',{}).get('date','—')}）：第三方提及 {site.get('baseline',{}).get('third_party_mentions','—')} · 建档 {site.get('baseline',{}).get('profiles_live','—')} · sameAs {site.get('baseline',{}).get('sameas','—')}</p></div>""")
    else:
        parts.append('<div class="card"><p>尚无审计数据，先跑 <code>gp.py audit --site ' + domain + '</code></p></div>')

    # 内容框架 + 内链规则（站点级，不分市场）
    cf = site.get("content_framework")
    if cf:
        parts.append("<h2>内容框架（站点级）</h2><div class='card'>")
        parts.append(f"<p class='meta'>模型：{cf.get('model','')}</p><table><tr><th>层</th><th>作用</th></tr>")
        for k, v in cf.get("layers", {}).items():
            parts.append(f"<tr><td>{k}</td><td>{v}</td></tr>")
        parts.append("</table><h3>选题库</h3><table><tr><th>支柱</th><th>状态</th><th>待写选题</th></tr>")
        for c in cf.get("clusters", []):
            parts.append(f"<tr><td>{c['pillar']}</td><td>{c['state']}</td><td>{'<br>'.join(c['topics'])}</td></tr>")
        parts.append("</table><h3>内链规则</h3><ul>")
        for r in cf.get("internal_link_rules", []):
            parts.append(f"<li>{r}</li>")
        parts.append("</ul></div>")

    # 各市场阶段
    for mid in sorted(mids, key=lambda m: market(m).get("order", 9)):
        mk = market(mid)
        parts.append(f"<h2>{mk['name']} · 执行步骤</h2>")
        parts.append(f"<div class='why'><b>为什么这个顺序：</b>{mk['why_this_order']}</div>")
        parts.append("<table><tr><th>AI 引擎</th><th>主要素材来源</th><th>备注</th></tr>")
        for e in mk.get("ai_engines", []):
            parts.append(f"<tr><td>{e['name']}</td><td>{'、'.join(e.get('main_sources',[]))}</td><td>{e.get('note','')}</td></tr>")
        parts.append("</table>")
        # 渠道清单
        parts.append("<h3>本市场要占的渠道</h3><table><tr><th>渠道</th><th>可控性</th><th>有 API</th><th>风控</th><th>角色</th></tr>")
        for cid in mk.get("source_channels", []):
            c = chs.get(cid, {})
            parts.append(f"<tr><td>{c.get('name',cid)}</td><td>{c.get('controllability','')}</td>"
                         f"<td>{'是' if c.get('api') else '否（人工发布）'}</td>"
                         f"<td>{(c.get('risk','') or {}).get('level','') if isinstance(c.get('risk'),dict) else c.get('risk','')}</td>"
                         f"<td>{c.get('role','')}</td></tr>")
        parts.append("</table>")
        # 阶段与步骤
        for st in mk.get("stages", []):
            parts.append(f"<h3>{st['name']} <span class='meta'>（{st.get('window','')}）</span></h3>"
                         f"<p class='meta'>目标：{st.get('goal','')}</p>")
            for sp in st["steps"]:
                status, src, pre = step_status(sp, snap, progress)
                cls = "step done" if status == "done" else "step"
                w = sp.get("weight", "")
                wpill = "<span class='pill crit'>关键路径</span>" if w == "critical" else ""
                pre_note = ""
                if pre is not None:
                    pre_note = ("<p class='meta'>技术前提自动核验：✅ 通过（如 sitemap 可抓、页面无异常）"
                                "— 注意这只证明「条件具备」，不等于效果达成</p>" if pre else
                                "<p class='meta'>⚠ 技术前提未通过（站点抓取/sitemap 有异常），先修这个</p>")
                parts.append(f"""<div class="{cls}">
<h3>{'☑' if status=='done' else '☐'} {sp['title']} {wpill}
<span class="pill {'done' if status=='done' else 'todo'}">{src}</span></h3>
<div class="why"><b>为什么：</b>{sp.get('why','')}</div>
<p><b>动作：</b></p><ul>{''.join(f'<li>{a}</li>' for a in sp.get('actions',[]))}</ul>
<table><tr><th>完成标准</th><th>验证方式</th><th>渠道</th></tr>
<tr><td>{sp.get('criteria','')}</td><td>{sp.get('verify','')}</td><td>{chs.get(sp.get('channel',''),{}).get('name', sp.get('channel',''))}</td></tr></table>{pre_note}""")
                if sp.get("risk_note"):
                    parts.append(f"<p class='claim'>⚠ {sp['risk_note']}</p>")
                parts.append(f"<p class='meta'>标记完成：<code>gp.py step --site {domain} --id {sp['id']} --done</code></p></div>")
        # 验收 + 人工验证
        parts.append("<h3>验收线</h3><table><tr><th>时间</th><th>标准</th></tr>")
        for a in mk.get("acceptance", []):
            parts.append(f"<tr><td>{a['at']}</td><td>{a['criteria']}</td></tr>")
        parts.append("</table>")
        mv = mk.get("manual_verification", {})
        if mv:
            parts.append(f"<h3>人工验证（脚本测不到）</h3><p class='meta'>问：{'、'.join(mv.get('engines',[]))}；记录：{'、'.join(mv.get('record',[]))}</p><ul>")
            for q in mv.get("questions", []):
                parts.append(f"<li>{q}</li>")
            parts.append("</ul>")

    out = ddir(domain) / f"plan-{'-'.join(mids)}-{TODAY}.html"
    out.write_text("".join(parts) + "</div></body></html>", encoding="utf-8")

    # 终端摘要
    todo = []
    for mid in mids:
        for st in market(mid).get("stages", []):
            for sp in st["steps"]:
                status, _, _ = step_status(sp, snap, progress)
                if status != "done":
                    todo.append(sp)
    print(f"\n=== 计划合成 · {site['name']} · 市场 {'、'.join(mids)} ===")
    print(f"总步骤 {sum(len(st['steps']) for m in mids for st in market(m).get('stages',[]))} 个，待完成 {len(todo)} 个")
    for sp in todo[:6]:
        print(f"  ☐ [{sp['id']}] {sp['title']}")
    if len(todo) > 6:
        print(f"  … 其余 {len(todo)-6} 项见计划文件")
    print(f"\n计划：{out}")
    return out


# ---------------------------------------------------------------- 内容台账
def print_content_table(domain, items):
    """内容台账的终端视图。远端模式下数据来自服务器，渲染逻辑与本地共用同一份。"""
    print(f"\n=== 内容台账 · {domain} ===")
    print(f"{'ID':<4}{'状态':<11}{'渠道':<14}{'市场':<6}标题")
    for c in items:
        print(f"{c['id']:<4}{c['status']:<11}{(c.get('channel') or '—'):<14}{(c.get('market') or '—'):<6}{c['title']}")
    pub = sum(1 for c in items if c["status"] == "published")
    print(f"\n合计 {len(items)} 条，已发布 {pub} 条，待写 {len(items)-pub} 条")
    if any(c["status"] == "published" and not c["url"] for c in items):
        print("⚠ 有已发布记录缺 URL，AI 无法据此引用，请回填")


def content_cmd(args):
    try:
        if args.action == "add":
            print("✓ " + act_content_add(args.site, args.title, args.channel, args.market,
                                         args.pillar or "", args.note or "")["message"] + " → 状态 draft")
        elif args.action == "publish":
            print("✓ " + act_content_publish(args.site, args.id, args.url or "")["message"])
    except ValueError as e:
        sys.exit(f"✗ {e}")
    print_content_table(args.site, jload(ddir(args.site) / "content.json", {"items": []})["items"])


# ---------------------------------------------------------------- 外链/提及台账
def print_watch_table(domain, items):
    print(f"\n=== 外链 / 提及台账 · {domain} ===")
    if not items:
        print("（空）用 watch add 加入要跟踪的第三方页面/机会")
    for w in items:
        print(f"[{w.get('state','?'):<18}] {w.get('kind',''):<10} {w['url']}"
              + (f"  ↳ {w['note']}" if w.get("note") else ""))
    live = sum(1 for w in items if w.get("state") == "live")
    print(f"\n合计 {len(items)} 条，已生效 {live} 条")


def watch_cmd(args):
    try:
        if args.action == "add":
            print("✓ " + act_watch_add(args.site, args.url, args.kind or "mention",
                                       args.market or "intl", args.channel or "",
                                       args.note or "")["message"])
        elif args.action == "check":
            act_watch_check(args.site, quiet=False)
    except ValueError as e:
        sys.exit(f"✗ {e}")
    print_watch_table(args.site, jload(ddir(args.site) / "watchlist.json", {"items": []})["items"])


# ---------------------------------------------------------------- 站点总览（登录后的第一屏）
# 平台是独立的、多站点的：登录后先看到「我一共有哪些域名」，再点进某一个看细节。
# 总览卡片与单站看板口径一致，都从 sites/<域名>.json 与 data/<域名>/ 现算，不做第二份摘要。
def _site_or_none(domain):
    f = SITES_DIR / f"{domain}.json"
    return jload(f) if f.exists() else None


def site_card(domain):
    """单站一行摘要：只回答三件事——现在什么水平、离达标差什么、下一步做什么"""
    s = _site_or_none(domain) or {"domain": domain}
    chs = channels()
    snap = jload(ddir(domain) / "latest.json")
    m = (snap or {}).get("summary", {}) or {}
    progress = jload(ddir(domain) / "progress.json", {}) or {}
    mids = [x for x in (s.get("markets") or []) if (MARKETS_DIR / f"{x}.json").exists()]
    mids.sort(key=lambda x: (jload(MARKETS_DIR / f"{x}.json") or {}).get("order", 9))
    total, done, next_step = 0, 0, None
    for mid in mids:
        mk = jload(MARKETS_DIR / f"{mid}.json") or {}
        for st in mk.get("stages", []):
            for sp in st.get("steps", []):
                total += 1
                if step_status(sp, snap, progress)[0] == "done":
                    done += 1
                elif next_step is None:
                    next_step = {"id": sp["id"], "title": sp["title"], "market": mid,
                                 "market_name": mk.get("name", mid), "weight": sp.get("weight", ""),
                                 "channel_name": chs.get(sp.get("channel", ""), {}).get("name", sp.get("channel", ""))}
    js = jobs_state(domain)
    tgt = s.get("targets") or {}
    warn = []
    if not snap:
        warn.append("还没做过审计")
    else:
        if not m.get("sitemap_ok"):
            warn.append("sitemap 异常")
        if m.get("page_errors"):
            warn.append(f"页面抓取异常 {m['page_errors']} 个")
        if not m.get("orphans_ok"):
            warn.append(f"内链孤岛 {m.get('orphans')} 个")
        if not m.get("sameas_ok"):
            warn.append(f"sameAs {m.get('sameas', 0)} 条（目标 ≥{tgt.get('sameas_min', 4)}）")
        if not m.get("profiles_ok"):
            warn.append(f"平台建档 {m.get('profiles_live', 0)} 个（目标 ≥{tgt.get('profiles_live_min', 4)}）")
        if not m.get("content_ok"):
            warn.append(f"已发表内容 {m.get('content_published', 0)} 篇（目标 ≥{tgt.get('content_published_min', 12)}）")
    if (js.get("summary") or {}).get("overdue"):
        warn.append(f"逾期任务 {js['summary']['overdue']} 个")
    # 三条产线的一眼进度（内容框架 / 内链 / 外链），供总览卡片画迷你条
    cp = content_plan(domain, s, snap, jload(ddir(domain) / "content.json", {"items": []}).get("items", []))
    lp = link_plan(domain, s, snap)
    wp = watch_plan(s, jload(ddir(domain) / "watchlist.json", {"items": []}).get("items", []))
    hz = cp.get("horizons") or []
    fw = {
        "content": {"pct": hz[0]["pct"] if hz else 0,
                    "label": (hz[0]["name"] + " " + str(hz[0]["pct"]) + "%") if hz else "内容框架待建",
                    "next": hz[1]["name"] if len(hz) > 1 else ""},
        "link": {"pct": _pct(lp.get("passed", 0), lp.get("check_total", 0)),
                 "label": f"{lp.get('passed', 0)}/{lp.get('check_total', 0)} 条内链规则达标"},
        "watch": {"pct": _pct(wp.get("live", 0), max(1, wp.get("total", 0))),
                  "label": f"生效 {wp.get('live', 0)} / 共 {wp.get('total', 0)}"},
    }
    av = ai_visibility(domain, s)
    ai_card = {
        "score": av["score"],
        "recognize_rate": av["recognize_rate"], "recommend_rate": av["recommend_rate"],
        "label": (f"综合 {av['score']} 分 · 认识度 {_rate(av['recognize_rate'])} · "
                  f"推荐度 {_rate(av['recommend_rate'])}") if av["score"] is not None else "还没探测过 AI",
        "last": av["last_run"], "runs": av["runs_count"],
        "denied": av["denied"], "ready": av["ready_count"], "manual": av["manual_count"],
        "pct": av["score"] if av["score"] is not None else 0,
    }
    if av["score"] is None and av["ready_count"]:
        warn.append("AI 可见性还没探测过（已有可用引擎，点一下就能跑）")
    elif av["denied"]:
        warn.append(f"AI 探测里 {av['denied']} 条回答明说不知道你是谁")
    pr = perf_report(domain, s)
    perf_card = {
        "ready": pr["ready"], "avg": pr.get("avg_performance"), "worst": pr.get("worst"),
        "best": pr.get("best"), "last": pr.get("last_run"), "runs": pr["runs_count"],
        "pct": pr.get("avg_performance") or 0,
        "budget_good": (pr.get("budget") or {}).get("score_good", 90),
        "pages": len(pr.get("watch") or []),
        "label": (f"性能分均值 {pr['avg_performance']} · 最差 {pr['worst']}（移动端）"
                  if pr.get("avg_performance") is not None
                  else ("还没测过页面性能" if pr["ready"] else "未配性能数据源密钥")),
    }
    if pr["ready"] and not pr.get("last_run"):
        warn.append("页面性能还没测过（数据源已配好，点一下就能跑）")
    elif pr.get("worst") is not None and pr["worst"] < (pr.get("budget") or {}).get("score_warn", 50):
        warn.append(f"页面性能最低 {pr['worst']} 分（移动端），已落到差的档位，优先看服务端响应")
    sr = serp_report(domain, s)
    _s = sr.get("summary") or {}
    serp_card = {
        "ready": sr["ready"], "last": sr.get("last_run"), "runs": sr["runs_count"],
        "kws": len(sr.get("keywords") or []),
        "top10": {e: ((_s.get("top10") or {}).get(e, 0)) for e in ("google", "bing", "baidu")},
        "top100": {e: sum(((_s.get(k) or {}).get(e, 0)) for k in ("top10", "top30", "top100"))
                   for e in ("google", "bing", "baidu")},
        "abnormal": sum((_s.get("abnormal") or {}).values()),
        "label": (f"进前100 {_s.get('top100', {}).get('google', 0) + _s.get('top30', {}).get('google', 0) + _s.get('top10', {}).get('google', 0)}(G)"
                  f"/{_s.get('top100', {}).get('bing', 0) + _s.get('top30', {}).get('bing', 0) + _s.get('top10', {}).get('bing', 0)}(Bing)"
                  f"/{_s.get('top100', {}).get('baidu', 0) + _s.get('top30', {}).get('baidu', 0) + _s.get('top10', {}).get('baidu', 0)}(B)"
                  if sr.get("last_run") else ("还没查过排名" if sr["keywords"] else "还没配监控关键词")),
    }
    if sr["ready"] and sr.get("keywords") and not sr.get("last_run"):
        warn.append("关键词排名还没查过（词已配好，点一下就能跑）")
    return {
        "domain": s.get("domain", domain), "name": s.get("name", domain), "base": s.get("base", ""),
        "stage": s.get("stage", ""), "notes": s.get("notes", ""),
        "markets": mids,
        "markets_name": "、".join((jload(MARKETS_DIR / f"{x}.json") or {}).get("name", x) for x in mids) or "未指定",
        "baseline_mentions": (s.get("baseline") or {}).get("third_party_mentions"),
        "audit_date": (snap or {}).get("date"), "today": TODAY,
        "metrics": {"sitemap_urls": m.get("sitemap_urls"), "faq_pages": m.get("faq_pages"),
                    "orphans": m.get("orphans"), "sameas": m.get("sameas"),
                    "profiles_live": m.get("profiles_live"), "content_published": m.get("content_published"),
                    "watch_live": m.get("watch_live"), "max_depth": m.get("max_depth")},
        "plan": {"done": done, "total": total, "pct": round(done / total * 100) if total else 0},
        "jobs": {"total": js.get("total", 0), "overdue": (js.get("summary") or {}).get("overdue", 0),
                 "auto": (js.get("summary") or {}).get("auto", 0),
                 "semi": (js.get("summary") or {}).get("semi", 0),
                 "manual": (js.get("summary") or {}).get("manual", 0)},
        "next_step": next_step, "warn": warn, "framework": fw, "ai": ai_card, "perf": perf_card,
        "serp": serp_card,
    }


def overview_state():
    """总览页的唯一数据出口：有哪些站点、各自什么状况、平台上有什么能力"""
    cards = [site_card(s["domain"]) for s in sites()]
    jg = {"overdue": 0, "total": 0, "auto": 0, "semi": 0, "manual": 0}
    for c in cards:
        for k in list(jg):
            jg[k] += (c["jobs"].get(k) or 0)
    return {
        "today": TODAY,
        "sites": cards,
        "markets_all": sorted(f.stem for f in MARKETS_DIR.glob("*.json")),
        "channels_count": len(channels()),
        "jobs_summary": jg,
        "skills": skills_list(),
        "platform": {"root": str(ROOT), "data_dir": str(DATA_DIR), "skill": "growth-platform-ops"},
    }


# ---------------------------------------------------------------- 添加站点
DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")


def norm_domain(x):
    """平台里站点用裸域名做标识（www 只是访问方式的一种，不该变成两个站）"""
    x = (x or "").strip().lower()
    x = re.sub(r"^[a-z]+://", "", x)
    x = x.split("/")[0].split("?")[0].split("#")[0].strip(".")
    if x.startswith("www.") and x.count(".") >= 2:
        x = x[4:]
    return x


def act_site_add(domain, name="", base="", markets="cn", brand_cn="", brand_en="", operator="", notes=""):
    """把新站点加进平台：写档案 + 建数据目录 + 给出下一步。
    不在这一步自动审计——抓站要联网跑十几秒，留给用户在总览页点「首次审计」，
    加站这个动作本身就是秒回的。"""
    dom = norm_domain(domain)
    if not DOMAIN_RE.match(dom or ""):
        raise ValueError(f"域名格式不对：{domain}（只填域名本身，例如 newsite.com）")
    if (SITES_DIR / f"{dom}.json").exists():
        raise ValueError(f"站点已在平台里：{dom}（要改配置直接编辑 sites/{dom}.json）")
    tpl_path = SITES_DIR / "_新站模板.json"
    if not tpl_path.exists():
        raise ValueError("缺少站点模板 sites/_新站模板.json")
    mids = [m for m in re.split(r"[,\s、/]+", (markets or "cn")) if m]
    if not mids:
        raise ValueError("至少要选一个目标市场（cn 国内 / intl 国外）")
    for m in mids:
        if not (MARKETS_DIR / f"{m}.json").exists():
            raise ValueError(f"没有市场模板 {m}；可用：{', '.join(sorted(f.stem for f in MARKETS_DIR.glob('*.json')))}")
    site = {k: v for k, v in jload(tpl_path).items() if not k.startswith("_")}
    b = (base or "").strip()
    if b and not re.match(r"^https?://", b):
        b = "https://" + b
    site.update({
        "domain": dom, "base": (b or f"https://{dom}").rstrip("/"),
        "name": (name or dom).strip(),
        "brand": {"cn": (brand_cn or name or dom).strip(), "en": (brand_en or "").strip(),
                  "operator": (operator or "").strip()},
        "markets": mids, "stage": f"{mids[0]}-1",
        "notes": (notes or "").strip() or "（这个站是做什么的、目标客户是谁、有没有不能碰的红线）",
    })
    site["questions"] = {m: [] for m in mids}
    jdump(SITES_DIR / f"{dom}.json", site)
    d = ddir(dom)
    for f, init in (("content.json", {"items": []}), ("watchlist.json", {"items": []}), ("progress.json", {})):
        if not (d / f).exists():
            jdump(d / f, init)
    return {"ok": True, "domain": dom,
            "message": f"已加入站点 {dom}（目标市场：{'、'.join(mids)}）。"
                       f"下一步：点「首次审计」抓一次站，再生成执行计划。"}


# ---------------------------------------------------------------- 单人访问口令
# 当下只有一个人用，所以不引入用户体系：一个口令 + 一个会话 cookie（30 天）。
# 安全边界：服务绑 127.0.0.1（本机）时默认免登录；一旦绑 0.0.0.0（对外 / 反向代理）
# 就必须先设口令，且所有数据接口与报告文件都要求登录——因为面板上有站点策略与台账。
SESSION_DAYS = 30


def auth_cfg():
    return jload(AUTH_FILE, {}) or {}


def auth_has_password():
    return bool(auth_cfg().get("password_sha"))


def _hash_pw(pw, salt):
    return hashlib.sha256((str(salt) + str(pw)).encode("utf-8")).hexdigest()


def auth_set_password(pw, local_bypass=None, logout_all=True):
    pw = (pw or "").strip()
    if len(pw) < 6:
        raise ValueError("口令至少 6 位")
    cfg = auth_cfg()
    salt = cfg.get("salt") or secrets.token_hex(8)
    cfg.update({"salt": salt, "password_sha": _hash_pw(pw, salt),
                "updated": datetime.now().strftime("%Y-%m-%d %H:%M")})
    cfg.setdefault("created", datetime.now().strftime("%Y-%m-%d %H:%M"))
    if local_bypass is not None:
        cfg["local_bypass"] = bool(local_bypass)
    cfg.setdefault("local_bypass", True)
    if logout_all:
        cfg["sessions"] = {}
    jdump(AUTH_FILE, cfg)
    return True


def auth_login(pw):
    cfg = auth_cfg()
    if not cfg.get("password_sha"):
        raise ValueError("还没有设置口令")
    if _hash_pw((pw or "").strip(), cfg.get("salt", "")) != cfg["password_sha"]:
        return None
    tok = secrets.token_urlsafe(24)
    now = datetime.now()
    sess = {k: v for k, v in (cfg.get("sessions") or {}).items()
            if str(v.get("exp", "")) > now.strftime("%Y-%m-%d %H:%M")}
    sess[tok] = {"exp": (now + timedelta(days=SESSION_DAYS)).strftime("%Y-%m-%d %H:%M"),
                 "created": now.strftime("%Y-%m-%d %H:%M")}
    cfg["sessions"] = sess
    jdump(AUTH_FILE, cfg)
    return tok


def auth_session_ok(tok):
    if not tok:
        return False
    v = (auth_cfg().get("sessions") or {}).get(tok)
    return bool(v) and str(v.get("exp", "")) > datetime.now().strftime("%Y-%m-%d %H:%M")


def auth_logout(tok):
    cfg = auth_cfg()
    sess = cfg.get("sessions") or {}
    if tok and tok in sess:
        sess.pop(tok)
        cfg["sessions"] = sess
        jdump(AUTH_FILE, cfg)
    return True


# ---------------------------------------------------------------- 控制台
def console():
    """多站点总览的静态版（可离线分享）。与 UI 总览页共用 site_card()，口径不会分裂。"""
    cards_data = [site_card(s["domain"]) for s in sites()]
    blocks = []
    for c in cards_data:
        mm = c["metrics"]

        def cell(ok, text):
            color = "#1E7A4B" if ok else "#946200"
            return f"<td style='color:{color};font-weight:600'>{text}</td>"
        blocks.append(f"""<div class="card"><h3>{c['name']} <span class="meta">{c['domain']}</span></h3>
<p class="meta">目标市场：{c['markets_name']} · 阶段 {c['stage'] or '—'} · 最近审计 {c['audit_date'] or '未审计'} · 进度 {c['plan']['done']}/{c['plan']['total']} 步</p>
<table><tr><th>站内</th><th>内链</th><th>实体</th><th>内容</th><th>外链/提及</th></tr><tr>
{cell(mm['sitemap_urls'] is not None, 'sitemap ' + str(mm['sitemap_urls'] if mm['sitemap_urls'] is not None else '—'))}
{cell(mm['orphans'] == 0, '孤岛 ' + str(mm['orphans'] if mm['orphans'] is not None else '—'))}
{cell(bool(mm['profiles_live']) and bool(mm['sameas']), '建档 ' + str(mm['profiles_live'] or 0) + ' / sameAs ' + str(mm['sameas'] or 0))}
{cell(bool(mm['content_published']), '已发布 ' + str(mm['content_published'] or 0))}
{cell((mm['watch_live'] or 0) > 0, '生效 ' + str(mm['watch_live'] or 0))}
</tr></table>
{'<p class="meta">离达标还差：' + '；'.join(c['warn']) + '</p>' if c['warn'] else '<p class="meta">当前没有告警项。</p>'}
{'<p class="meta">下一步：' + c['next_step']['title'] + '（' + (c['next_step']['channel_name'] or '—') + '）</p>' if c['next_step'] else ''}</div>""")
    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"><title>多站点增长控制台</title>
<style>body{{margin:0;background:#F6F7F9;color:#1D2129;font:15px/1.7 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}}
.wrap{{max-width:900px;margin:0 auto;padding:34px 22px 70px}}.kicker{{color:#A93226;font-weight:700;font-size:12px;letter-spacing:.14em}}
h1{{font-size:27px;margin:6px 0 4px}}.card{{background:#fff;border:1px solid #E3E6EB;border-radius:12px;padding:18px 20px;margin:14px 0}}
table{{width:100%;border-collapse:collapse;margin:10px 0;font-size:14px}}th,td{{border:1px solid #E3E6EB;padding:8px 10px;text-align:left}}
th{{background:#F0F2F5;font-size:13px}}.meta{{color:#5A6270;font-size:13px}}h3{{margin:0 0 6px;font-size:17px}}</style>
</head><body><div class="wrap"><div class="kicker">GROWTH PLATFORM</div><h1>多站点增长控制台</h1>
<p class="meta">生成于 {TODAY} · 共 {len(cards_data)} 个站点 · 数据来自各站点最近一次平台审计</p>
{''.join(blocks)}
<div class="card"><h3>怎么加新站点</h3>
<p>① 在控制台总览页点「添加站点」，填域名 / 名称 / 目标市场即可；<br>
② 或跑 <code>gp.py site-add --domain 新域名 --name "站名" --markets cn</code>；<br>
③ 或直接复制 <code>sites/_新站模板.json</code> 为 <code>sites/新域名.json</code> 手工改。</p>
<p>加完点「首次审计」→「生成计划」。目标市场改成国外只需 <code>markets</code> 写 <code>["intl"]</code>，国内外都要写 <code>["cn","intl"]</code>。</p></div>
</div></body></html>"""
    out = DATA_DIR / "console.html"
    out.write_text(html, encoding="utf-8")
    print(f"✓ 控制台已生成：{out}")
    for c in cards_data:
        mm = c["metrics"]
        print(f"  {c['domain']:<20} 市场 {c['markets_name']:<10} 已发布 {mm['content_published'] or 0} · "
              f"建档 {mm['profiles_live'] or 0} · 外链生效 {mm['watch_live'] or 0} · "
              f"进度 {c['plan']['done']}/{c['plan']['total']}")
    return out


# ---------------------------------------------------------------- 动作层（CLI 与 UI 共用）
# 设计要点：所有写操作只改 data/<域名>/*.json 或 sites/<域名>.json。
# 界面点按钮和终端敲命令走的是同一个函数——这就是「一个数据源、两个入口」。

def act_step(domain, sid, done=None, note=""):
    """切换/设置某一步的完成状态；done=None 表示取反。"""
    f = ddir(domain) / "progress.json"
    pr = jload(f, {})
    cur = bool((pr.get(sid) or {}).get("done"))
    val = (not cur) if done is None else bool(done)
    pr[sid] = {"done": val, "date": TODAY, "note": note or (pr.get(sid) or {}).get("note", "")}
    jdump(f, pr)
    return {"ok": True, "message": f"步骤 {sid} → {'已完成' if val else '未完成'}"}


def act_content_add(domain, title, channel=None, market=None, pillar="", note=""):
    if not title:
        raise ValueError("缺少标题")
    store = ddir(domain) / "content.json"
    db = jload(store, {"items": []})
    nid = max([c["id"] for c in db["items"]] or [0]) + 1
    ch = channel or "own-site-blog"
    item = {"id": nid, "title": title, "channel": ch,
            "market": market or (site_by_domain(domain).get("markets") or ["cn"])[0],
            "status": "draft", "url": "", "created": TODAY, "published_at": None,
            "pillar": pillar or "", "note": note or ""}
    db["items"].append(item)
    jdump(store, db)
    return {"ok": True, "message": f"已登记选题 #{nid}「{title}」（{ch}）"}


def act_content_publish(domain, cid, url=""):
    store = ddir(domain) / "content.json"
    db = jload(store, {"items": []})
    hit = next((c for c in db["items"] if c["id"] == int(cid)), None)
    if not hit:
        raise ValueError(f"没有 #{cid} 这条内容")
    hit.update({"status": "published", "url": url or hit.get("url", ""), "published_at": TODAY})
    jdump(store, db)
    tail = "" if hit["url"] else "（未填 URL——AI 拿不到落点，建议补上）"
    return {"ok": True, "message": f"#{cid}「{hit['title']}」已发布 {hit['url']}{tail}"}


def act_watch_add(domain, url, kind="mention", market="intl", channel="", note=""):
    if not url:
        raise ValueError("缺少 URL")
    store = ddir(domain) / "watchlist.json"
    db = jload(store, {"items": []})
    if any(w.get("url") == url for w in db["items"]):
        return {"ok": True, "message": f"已在跟踪列表：{url}"}
    db["items"].append({"url": url, "kind": kind, "market": market, "channel": channel,
                        "state": "planned", "mentions_domain": None, "nofollow": None,
                        "first_seen": TODAY, "last_checked": None, "note": note or "",
                        "check_mode": None})
    jdump(store, db)
    return {"ok": True, "message": f"已加入跟踪：{url}（{kind}）"}


def act_watch_check(domain, quiet=False):
    """检查跟踪项：存活 / 是否真提到本站 / 是否 nofollow。
    反爬或需登录的平台一律标 manual_check，不把「取不到」伪装成「没提到」。"""
    store = ddir(domain) / "watchlist.json"
    db = jload(store, {"items": []})
    for w in db["items"]:
        st, html = fetch(w["url"], timeout=20)
        w["last_checked"] = TODAY
        w["last_status"] = st
        if st != 200:
            w.update({"state": "manual_check", "check_mode": "manual", "mentions_domain": None,
                      "note_check": f"HTTP {st or '连接失败'}——平台反爬或需登录，脚本结论不可信，需人工打开确认"})
            msg = f"{w['url']} → {st or '失败'} · 需人工检查（反爬/需登录）"
        else:
            nofollow = None
            for m in re.findall(r'<a[^>]+href="[^"]*%s"[^>]*>' % re.escape(domain), html, re.I):
                nofollow = ("nofollow" in m.lower()) or ("sponsored" in m.lower())
                break
            w.update({"mentions_domain": domain in html, "check_mode": "auto", "nofollow": nofollow,
                      "state": "live" if domain in html else "exists_no_mention"})
            msg = (f"{w['url']} → {st} · 提到本站：{'是' if w['mentions_domain'] else '否'}"
                   + (f" · nofollow：{'是' if nofollow else '否'}" if nofollow is not None else ""))
        w["message"] = msg
        if not quiet:
            print("  " + msg)
    jdump(store, db)
    return {"ok": True, "message": f"检查完成 {len(db['items'])} 条",
            "rows": [{"url": w["url"], "state": w["state"], "mentions": w.get("mentions_domain"),
                      "mode": w.get("check_mode"), "message": w.get("message", "")} for w in db["items"]]}


def act_profile_set(domain, cid, url):
    """把平台档案 URL 写进站点档案，之后审计会自动检测建档状态"""
    f = SITES_DIR / f"{domain}.json"
    site = jload(f)
    prof = site.get("profiles") or {}
    if cid not in prof:
        raise ValueError(f"站点档案没有渠道 {cid}；可填：{', '.join(prof.keys())}")
    prof[cid] = (url or "").strip()
    site["profiles"] = prof
    jdump(f, site)
    return {"ok": True, "message": f"{cid} 档案 URL 已写入站点档案" + ("（已清空）" if not (url or "").strip() else "")}


def act_job_run(domain, job_id):
    """手动触发一个任务：与定时调度跑的是同一批动作，结果同样写进流水"""
    cfg = jload(JOBS_FILE, {"jobs": []})
    job = next((j for j in cfg.get("jobs", []) if j["id"] == job_id), None)
    if not job:
        raise ValueError(f"没有这个任务：{job_id}")
    scope = job.get("sites") or ["*"]
    if domain not in scope and "*" not in scope:
        raise ValueError(f"「{job['name']}」只对 {'、'.join(scope)} 生效，本站不在它的范围内")
    acts = job.get("actions") or []
    if not acts:
        raise ValueError(f"「{job['name']}」是{TIER_LABEL.get(job.get('tier'), '人工')}任务，机器跑不了"
                         f"——请人工做完后用「登记完成」记一笔")
    parts, results = [], []
    for a in acts:
        if a == "audit":
            snap = audit_site(domain, quiet=True)
            s = snap["summary"]
            parts.append(f"审计 sitemap {s['sitemap_urls']} · FAQ {s['faq_pages']} · 异常页 {s['page_errors']}"
                         f" · 孤岛 {s['orphans']} · 建档 {s['profiles_live']} · sameAs {s['sameas']}")
            results.append("ok" if s["page_errors"] == 0 else "warn")
        elif a == "watch.check":
            r = act_watch_check(domain, quiet=True)
            manual = sum(1 for x in r.get("rows", []) if x.get("mode") == "manual")
            parts.append(f"外链台账 {r['message']}" + (f"（{manual} 条转人工检查）" if manual else ""))
            results.append("warn" if manual else "ok")
        elif a == "geo.monitor":
            if domain != "mk-service.cn":
                parts.append(f"GEO 复测脚本当前只覆盖 mk-service.cn，{domain} 需先为它配一份探测配置")
                results.append("warn")
                continue
            script = ROOT.parent / "geo" / "scripts" / "geo-monitor.py"
            if not script.exists():
                parts.append("未找到 geo-monitor.py")
                results.append("fail")
                continue
            import subprocess
            try:
                p = subprocess.run([sys.executable, str(script)], capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=900, cwd=str(ROOT.parent))
            except subprocess.TimeoutExpired:
                parts.append("GEO 复测超时（15 分钟）")
                results.append("fail")
                continue
            tail = [x.strip() for x in (p.stdout or "").splitlines() if x.strip()][-3:]
            parts.append("GEO 复测" + ("：" + " / ".join(tail) if p.returncode == 0 else f"失败（退出码 {p.returncode}）"))
            results.append("ok" if p.returncode == 0 else "fail")
        elif a == "ai.probe":
            rows = {e["id"]: e for e in ai_engine_rows(site_by_domain(domain))}
            ready = [k for k, v in rows.items() if v["status"] == "ready"]
            if not ready:
                parts.append("AI 探测跳过：没有配置密钥的引擎（去 config/ai-keys.json 加一个）")
                results.append("warn")
                continue
            try:
                r = act_ai_probe(domain, by="调度")
            except ValueError as e:
                parts.append(f"AI 探测跳过：{e}")
                results.append("warn")
                continue
            bits = []
            for run in r["runs"]:
                st = run["stats"]
                m = f"{run['engine_name']} 认识度 {_rate(st.get('recognize_rate'))}/推荐度 {_rate(st.get('recommend_rate'))}"
                if st.get("disclaimer"):
                    m += f"（{st['disclaimer']} 条明说不知道）"
                bits.append(m)
            parts.append(f"AI 可见性探测 {r['calls']} 次问法 —— " + "；".join(bits))
            results.append("warn" if r["failed"] else "ok")
        elif a == "perf.probe":
            if not perf_ready():
                parts.append("性能探测跳过：还没配数据源密钥（config/perf-keys.json 缺 dataforseo 凭据）")
                results.append("warn")
                continue
            try:
                r = act_perf_probe(domain, by="调度")
            except ValueError as e:
                parts.append(f"性能探测跳过：{e}")
                results.append("warn")
                continue
            st = r["run"]["stats"]
            m = f"页面性能 {st['ok']}/{st['asked']} 页跑成功"
            if st.get("avg_performance") is not None:
                m += f" —— 性能分均值 {st['avg_performance']}（最差 {st['worst_performance']}）"
            if st.get("failed"):
                m += f"，{st['failed']} 个取数失败（不等于分数差）"
            parts.append(m)
            results.append("warn" if st.get("failed") else "ok")
        elif a == "serp.probe":
            if not perf_ready():
                parts.append("排名探测跳过：还没配数据源密钥（config/perf-keys.json 缺 dataforseo 凭据）")
                results.append("warn")
                continue
            try:
                r = act_serp_probe(domain, by="调度")
            except ValueError as e:
                parts.append(f"排名探测跳过：{e}")
                results.append("warn")
                continue
            st = r["run"]["stats"]
            parts.append(r["message"])
            results.append("warn" if sum(st["abnormal"].values()) else "ok")
        else:
            parts.append(f"未支持的动作 {a}")
            results.append("fail")
    result = "fail" if "fail" in results else ("warn" if "warn" in results else "ok")
    summary = "；".join(parts)
    journal_append(job_id, result, summary, by="UI", site=domain)
    return {"ok": result != "fail", "message": f"「{job['name']}」已执行 —— {summary}"}


def act_job_mark(domain, job_id, note="", result="ok"):
    """人工登记：这件机器测不到的事我做完了（写进流水，看板据此显示完成时间）"""
    cfg = jload(JOBS_FILE, {"jobs": []})
    job = next((j for j in cfg.get("jobs", []) if j["id"] == job_id), None)
    if not job:
        raise ValueError(f"没有这个任务：{job_id}")
    scope = job.get("sites") or ["*"]
    if domain not in scope and "*" not in scope:
        raise ValueError(f"「{job['name']}」只对 {'、'.join(scope)} 生效，本站不在它的范围内")
    journal_append(job_id, result,
                   note.strip() or f"人工登记完成（{TIER_LABEL.get(job.get('tier'), '')}任务）",
                   by="UI", site=domain)
    return {"ok": True, "message": f"已记录「{job['name']}」的人工完成时间"}


# ---------------------------------------------------------------- 能力清单（UI 与文档同一份来源）
def action_catalog(domain):
    d = domain or "<域名>"
    py = "python growth-platform/engine/gp.py"
    return [
        {"id": "site.add", "name": "添加站点", "entry": "UI 表单 / CLI / 对话",
         "what": "把新域名加进平台：写站点档案 + 建数据目录；之后审计、计划、台账、定时任务自动对它生效",
         "cli": 'gp.py site-add --domain newsite.com --name "站名" --markets cn',
         "writes": "sites/<域名>.json + data/<域名>/"},
        {"id": "audit", "name": "站点审计", "entry": "UI 按钮 / CLI",
         "what": "抓全站页面：可引用性（H1 / FAQ / 结构化数据）、内链图谱（孤岛 / 深度 / 入链）、平台建档状态、台账汇总，并与上次快照对比涨跌",
         "cli": f"{py} audit --site {d}", "writes": "snapshots/ + latest.json"},
        {"id": "plan", "name": "合成执行计划", "entry": "UI 按钮 / CLI",
         "what": "按站点目标市场合成计划：阶段 / 步骤 / 为什么 / 完成标准 / 验证方式；可临时指定市场试算",
         "cli": f"{py} plan --site {d} [--markets cn|intl]", "writes": "plan-<市场>-<日期>.html"},
        {"id": "step", "name": "推进步骤", "entry": "UI 勾选 / CLI",
         "what": "把计划里某一步标记完成 / 撤销（无法自动判定的步骤由人工确认）",
         "cli": f"{py} step --site {d} --id cn-1.1 --done", "writes": "progress.json"},
        {"id": "content.add", "name": "登记选题", "entry": "UI 表单 / CLI",
         "what": "把选题写进内容台账（状态 draft）",
         "cli": f'{py} content add --site {d} --title "标题" --channel zhihu --market cn --pillar GEO',
         "writes": "content.json"},
        {"id": "content.publish", "name": "回填发布", "entry": "UI 表单 / CLI",
         "what": "标记已发布并回填 URL——AI 要靠这个 URL 才能引用你，缺 URL 的发布记录等于没发",
         "cli": f"{py} content publish --site {d} --id 7 --url https://...", "writes": "content.json"},
        {"id": "watch.add", "name": "加入外链/提及跟踪", "entry": "UI 表单 / CLI",
         "what": "把第三方页面、行业目录、机会帖加入跟踪台账",
         "cli": f"{py} watch add --site {d} --url https://... --kind opportunity --channel reddit",
         "writes": "watchlist.json"},
        {"id": "watch.check", "name": "检查外链/提及", "entry": "UI 按钮 / CLI",
         "what": "检测存活、是否真提到本站、是否 nofollow；反爬平台自动标为「需人工检查」",
         "cli": f"{py} watch check --site {d}", "writes": "watchlist.json"},
        {"id": "profile.set", "name": "登记平台档案", "entry": "UI 表单",
         "what": "把知乎 / 公众号 / 百家号等已建档案的 URL 写进站点档案，之后审计自动纳入检测",
         "cli": "（UI 填写即可，等价于手改 sites/<域名>.json 的 profiles）", "writes": "sites/<域名>.json"},
        {"id": "job.run", "name": "手动跑一次定时任务", "entry": "UI 按钮 / CLI",
         "what": "立即执行一个机器可判定的定时任务（站内审计 / 外链检查 / GEO 复测），与定时调度跑的是同一批动作，结果写进运行流水",
         "cli": f"{py} job-run --site {d} --id weekly-maintenance", "writes": "快照 + jobs/journal.json"},
        {"id": "job.mark", "name": "登记人工任务完成", "entry": "UI 按钮 / CLI",
         "what": "把机器测不到的环节（平台发布、百度收录、AI 问法实测）记为已完成并写进流水——看板据此显示上次完成时间，避免遗漏",
         "cli": f'{py} job-mark --site {d} --id monthly-ai-probe --note "已实测并截图"', "writes": "jobs/journal.json"},
        {"id": "ai.probe", "name": "跑一轮 AI 可见性探测", "entry": "UI 按钮 / CLI / 定时调度",
         "what": "拿站点档案里的固定问法去问已接入的 AI 引擎，判定「提没提到你 / 说得准不准 / 引用了谁」，结果写进 AI 台账并算认识度与推荐度",
         "cli": f"{py} ai probe --site {d} --market cn", "writes": "data/<域名>/ai-probes.json"},
        {"id": "ai.manual", "name": "登记人工 AI 探测结果", "entry": "UI 表单 / CLI",
         "what": "豆包 / 元宝 / ChatGPT 网页版这类必须登录的，人工问完把「提到且准确 / 提到但说不清 / 没提到」登记进来，与机器探测进同一套统计",
         "cli": f'{py} ai log --site {d} --engine doubao-app --market cn --marks "0:ma,1:n"',
         "writes": "data/<域名>/ai-probes.json"},
        {"id": "perf.probe", "name": "跑一轮页面性能探测", "entry": "UI 按钮 / CLI / 定时调度",
         "what": "对监控页跑 Google Lighthouse（经 DataForSEO）：四项分数、Core Web Vitals 指标、可省多少毫秒的优化机会，"
                 "并与上一轮对比出涨跌。移动端优先——Google 排名与客户体验都先看那一面",
         "cli": f"{py} perf probe --site {d}", "writes": "data/<域名>/perf.json"},
        {"id": "serp.probe", "name": "查一轮关键词排名", "entry": "UI 按钮 / CLI / 定时调度",
         "what": "对监控词各查一次 Google（美国区）与百度（中国区）的自然排名，输出第几页第几位，"
                 "与上一轮对比涨跌。Google 与百度分开看——客户从哪搜到你，两边答案不同",
         "cli": f"{py} serp probe --site {d}", "writes": "data/<域名>/serp.json"},
        {"id": "serp.suggest", "name": "自动配词（出建议，不直接写）", "entry": "UI 按钮",
         "what": "拿审计快照的页面清单（首页+支柱+集群页，多页分组），每页按市场语言让 LLM 提服务词/"
                 "长尾问句/比较词，跨页去重、剔除已有词；UI 勾选确认后才写进站点档案",
         "cli": "—", "writes": "（确认后）sites/<域名>.json 的 serp.keywords"},
        {"id": "console", "name": "多站点总览", "entry": "CLI",
         "what": "生成多站点静态总览页（站点变多以后用）",
         "cli": f"{py} console", "writes": "data/console.html"},
    ]


# ---------------------------------------------------------------- UI 状态聚合（dashboard 的唯一数据出口）
def skills_list():
    """扫描工作区与用户级 skill，让控制台上自动列出「现在有哪些能力可用」"""
    out = []
    for src, d in (("项目", ROOT.parent / ".workbuddy" / "skills"),
                   ("用户", Path.home() / ".workbuddy" / "skills")):
        if not d.exists():
            continue
        for f in sorted(d.glob("*/SKILL.md")):
            txt = f.read_text(encoding="utf-8", errors="ignore")[:1200]
            desc = ""
            m = re.search(r"(?m)^description:\s*(.*)$", txt)
            if m:
                v = m.group(1).strip()
                if v in (">", ">-", ">+", "|", "|-", "|+"):   # YAML 块标量：取后续缩进行
                    buf = []
                    for ln in txt[m.end():].splitlines():
                        if not ln.strip():
                            if buf:
                                break
                            continue
                        if ln[:1] in (" ", "\t"):
                            buf.append(ln.strip())
                        else:
                            break
                    desc = " ".join(buf)
                else:
                    desc = v.strip('"').strip("'")
            name = f.parent.name
            out.append({"name": name, "display": name.split("__")[0],
                        "source": src, "desc": desc[:220]})
    return out


# ---------------------------------------------------------------- 定时任务（调度层状态）
JOBS_FILE = ROOT / "jobs" / "jobs.json"
JOURNAL_FILE = ROOT / "jobs" / "journal.json"

TIER_LABEL = {"auto": "全自动", "semi": "半自动", "manual": "纯人工"}
STATUS_LABEL = {"ok": "按期", "overdue": "逾期", "waiting": "待首跑",
                "none": "尚无记录", "todo": "未完成", "done": "已完成"}


def journal_append(job_id, result, summary, by="UI", site=""):
    """运行流水：调度、UI、CLI、对话四类入口共用一份，append-only。
    每条都记站点——多站点之后，A 站的运行记录不能算成 B 站的证据。"""
    db = jload(JOURNAL_FILE, {"note": "", "items": []})
    db.setdefault("items", []).append({
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "job": job_id, "site": site, "result": result, "summary": summary, "by": by})
    jdump(JOURNAL_FILE, db)


def _job_evidence(job, domain, journal):
    """上次「真正跑过」的时间——只认真实痕迹（站点快照 / 报告目录 / 运行流水），
    不采信「配置里写了会跑」。这是看板可信的前提。"""
    ev = job.get("evidence") or {}
    t = ev.get("type")
    best = (None, "", "", {})
    if t == "snapshot":
        p = ROOT.parent / str(ev.get("path", "")).replace("{site}", domain)
        snap = jload(p) or {}
        if snap.get("date"):
            extra = {}
            cf = ev.get("count_field")
            if cf:
                extra["count"] = (snap.get("summary") or {}).get(cf)
            best = (str(snap["date"])[:10], "站点快照", "", extra)
    elif t == "report_dir":
        d = ROOT.parent / str(ev.get("path", ""))
        if d.exists():
            fs = sorted(f.name for f in d.glob("*.md") if re.match(r"\d{4}-\d{2}-\d{2}", f.name))
            if fs:
                best = (fs[-1][:10], f"报告 {d.name}/", "", {"file": fs[-1]})
    elif t == "probe":
        runs = (probes_load(domain).get("runs") or [])
        if runs:
            last = runs[-1]
            st = last.get("stats") or {}
            extra = {"count": st.get("asked"),
                     "summary_line": f"{last.get('engine_name')} 认识度 {_rate(st.get('recognize_rate'))} / 推荐度 {_rate(st.get('recommend_rate'))}"}
            best = (str(last.get("ts") or "")[:10], "AI 探测台账", extra.get("summary_line"), extra)
    elif t == "perf":
        runs = (perf_load(domain).get("runs") or [])
        if runs:
            last = runs[-1]
            st = last.get("stats") or {}
            extra = {"count": st.get("ok"),
                     "summary_line": f"性能分均值 {st.get('avg_performance')} · 最差 {st.get('worst_performance')}"}
            best = (str(last.get("ts") or "")[:10], "性能台账", extra["summary_line"], extra)
    elif t == "serp":
        runs = (serp_load(domain).get("runs") or [])
        if runs:
            last = runs[-1]
            st = last.get("stats") or {}
            top100 = sum(st.get(k, {}).get("google", 0) + st.get(k, {}).get("bing", 0)
                         + st.get(k, {}).get("baidu", 0)
                         for k in ("top10", "top30", "top100"))
            extra = {"count": st.get("asked"),
                     "summary_line": f"进前100 词×引擎 {top100} 处 · 异常 {sum(st.get('abnormal', {}).values())} 次"}
            best = (str(last.get("ts") or "")[:10], "排名台账", extra["summary_line"], extra)
    for it in journal:
        if it.get("job") != job["id"] or not it.get("ts"):
            continue
        if it.get("site") and it["site"] != domain:   # 别的站的运行记录不能算本站的证据
            continue
        day = str(it["ts"])[:10]
        if best[0] is None or day >= best[0]:
            best = (day, "运行流水", it.get("summary", ""), dict(best[3], result=it.get("result")))
    return best


def jobs_state(domain, state=None):
    """定时任务全景：哪些机器全自动、哪些必须人工、各自跑没跑、逾期没有"""
    if state is not None:                     # 远端模式：用服务器算好的那份，口径完全一致
        return state["jobs"]
    cfg = jload(JOBS_FILE, {"jobs": [], "tiers": {}})
    journal = (jload(JOURNAL_FILE, {"items": []}) or {}).get("items", [])
    today = date.today()
    rows = []
    cnt = {"ok": 0, "overdue": 0, "auto": 0, "semi": 0, "manual": 0, "automated": 0}
    for j in cfg.get("jobs", []):
        scope = j.get("sites") or ["*"]           # "*" = 通用任务，对平台里每个站点都适用
        if domain not in scope and "*" not in scope:
            continue
        # 调度绑定按站点取：一个任务可以只给某个站接了自动化，别的站就只能手动跑
        auto_ids = j.get("automation_ids") or {}
        auto_id = auto_ids.get(domain, "")
        if not auto_id and j.get("automation_id") and "*" not in scope:
            auto_id = j["automation_id"]                  # 兼容单站时期写的旧字段
        ev_date, ev_src, ev_sum, extra = _job_evidence(j, domain, journal)
        raw_p, raw_g = j.get("period_days"), j.get("grace_days")
        period = 30 if raw_p is None else int(raw_p)      # 注意 0 是合法值（一次性任务），不能用 or 兜底
        grace = 3 if raw_g is None else int(raw_g)
        days_ago, due = None, ""
        if ev_date:
            try:
                d0 = date.fromisoformat(ev_date)
                days_ago = (today - d0).days
                due = (d0 + timedelta(days=period)).isoformat() if period else ""
            except ValueError:
                pass
        start_from = j.get("start_from") or ""
        if period == 0:
            c = extra.get("count")
            status = "done" if (bool(c) if c is not None else bool(ev_date)) else "todo"
        elif days_ago is None:
            status = "none" if (start_from and today >= date.fromisoformat(start_from)) else "waiting"
        else:
            status = "overdue" if days_ago > period + grace else "ok"
        tier = j.get("tier", "manual")
        cnt[tier] = cnt.get(tier, 0) + 1
        cnt["overdue"] += 1 if status == "overdue" else 0
        cnt["ok"] += 1 if status == "ok" else 0
        cnt["automated"] += 1 if auto_id else 0
        rows.append({
            "id": j["id"], "name": j["name"], "tier": tier,
            "tier_label": TIER_LABEL.get(tier, tier),
            "cadence": j.get("cadence", ""), "period_days": period,
            "scope": "通用" if "*" in scope else "本站专属",
            "automation": j.get("automation", ""), "automation_id": auto_id,
            "automation_synced": j.get("automation_synced", ""),
            "actions": j.get("actions", []), "triggerable": bool(j.get("actions")),
            "what": j.get("what", ""), "why_auto": j.get("why_auto", ""),
            "human_part": j.get("human_part", ""), "verify": j.get("verify", ""),
            "status": status, "status_label": STATUS_LABEL.get(status, status),
            "last_run": ev_date, "days_ago": days_ago, "due": due,
            "source": ev_src, "last_summary": ev_sum,
            "extra": extra, "start_from": start_from,
        })
    order = {"overdue": 0, "none": 1, "todo": 2, "ok": 3, "waiting": 4, "done": 5}
    rows.sort(key=lambda r: (order.get(r["status"], 9), r["tier"]))
    jr = sorted(journal, key=lambda x: str(x.get("ts", "")), reverse=True)[:12]
    return {"rows": rows, "summary": cnt, "total": len(rows), "journal": jr,
            "synced": cfg.get("updated", ""), "note": cfg.get("note", "")}


# ---------------------------------------------------- 监控可视化：内容框架 / 内链 / 外链
KIND_LABEL = {"mention": "提及", "backlink": "外链", "opportunity": "机会", "profile": "档案页"}


def _rate(v):
    """比例 → 百分数文本。None 一律显示「—」，绝不把「没测过」写成 0%。"""
    return "—" if v is None else f"{round(v * 100)}%"


WSTATE_LABEL = {"live": "已生效", "exists_no_mention": "页面在但没提到你", "manual_check": "需人工确认",
                "planned": "待处理", "dead": "页面打不开", "unreachable": "连不上"}
# 市场模板没写 content_horizons 时的兜底节奏；任何站都能跑，不写死到某个站
DEFAULT_HORIZONS = [
    {"id": "now", "name": "当前底座", "window": "已上线", "per_cluster": 1, "external_min": 0,
     "goal": "转化层与支柱层页面齐备，每个支柱至少 1 篇定调文 —— 先让 AI「有东西可引用」",
     "note": "这一段的判断标准是「有没有」，不是「够不够」。"},
    {"id": "near", "name": "短期 · 30 天内", "window": "约 30 天", "per_cluster": 4, "external_min": 3,
     "goal": "每个支柱补到 4 篇问题导向集群文，全部向上链支柱页；站外出现第一批真实提及",
     "note": "把「薄」补厚。"},
    {"id": "long", "name": "长期 · 90 天内", "window": "约 90 天", "per_cluster": 7, "external_min": 10,
     "goal": "每个支柱 7 篇站内资产 + 站外多来源印证，AI 能准确说出你是谁",
     "note": "从「有内容」走到「被引用」。"},
]


def _pct(have, total):
    return round(have / total * 100) if total else 0


def _dist_to(edges, target):
    """每个页面沿出链到达 target 的最少跳数（反向 BFS）。到不了的不在结果里。"""
    rev = {}
    for src, dsts in edges.items():
        for d in dsts:
            rev.setdefault(d, set()).add(src)
    if target not in edges:
        return {}
    dist, frontier = {target: 0}, [target]
    while frontier:
        nxt = []
        for cur in frontier:
            for pre in rev.get(cur, ()):
                if pre not in dist:
                    dist[pre] = dist[cur] + 1
                    nxt.append(pre)
        frontier = nxt
    return dist


def content_plan(domain, site, snap, content):
    """内容框架：分层骨架 + 支柱簇进度 + 当前/短期/长期三段目标 + 内链规则"""
    cf = site.get("content_framework") or {}
    hz, hz_src = cf.get("horizons"), "站点档案"
    if not hz:
        hz_src = "市场模板"
        for mid in site.get("markets") or []:
            mk = jload(MARKETS_DIR / f"{mid}.json", {}) or {}
            if mk.get("content_horizons"):
                hz = mk["content_horizons"]
                hz_src = f"市场模板 {mk.get('name', mid)}"
                break
    if not hz:
        hz, hz_src = DEFAULT_HORIZONS, "默认值（可在市场模板里改成自己的节奏）"
    hz = hz or []

    cfg_pages = site.get("pages") or []
    gmap = {p["path"]: p for p in (((snap or {}).get("internal_graph") or {}).get("pages") or [])}
    # 没跑过站内审计 → 线上状态一律不可判。这一条很重要：否则新加的站会满屏「抓不到」，
    # 把「还没测」误报成「出故障」。
    audited = bool(gmap)
    live = lambda path: ((gmap.get(path) or {}).get("status") == 200)
    built = lambda p: (p.get("state") or "").lower() != "planned"   # 档案里标为已建的页

    # ① 分层骨架：转化层 / 支柱层 / 集群层
    layers = []
    for name, desc in (cf.get("layers") or {}).items():
        members = [p for p in cfg_pages if p.get("role") == name]
        ok = [p for p in members if live(p["path"])]
        layers.append({
            "name": name, "desc": desc, "have": len(ok), "total": len(members),
            "built": len([p for p in members if built(p)]),
            "pct": _pct(len(ok), len(members)),
            "pages": [{"path": p["path"], "pillar": p.get("pillar"),
                       "state": (p.get("state") or "").lower(),
                       "live": live(p["path"])} for p in members],
        })

    # ② 支柱簇：每簇 = 支柱页 + 集群文。**按语言分别计**：中英双版是同一篇的两种语言，
    #    对国外市场来说英文版才是资产，混在一起算会把进度算虚。
    published = [c for c in (content or []) if c.get("status") == "published"]
    by_pillar = {}
    for c in published:
        by_pillar.setdefault((c.get("pillar") or "未归类").strip(), []).append(c)
    mkts = []
    for m in (site.get("markets") or []):
        if m not in mkts:
            mkts.append(m)
    for c in published:
        m = c.get("market") or "未标"
        if m not in mkts:
            mkts.append(m)
    mname = lambda m: (jload(MARKETS_DIR / f"{m}.json", {}) or {}).get("name", m)

    # 支柱页可能有多张（中文栏目页 + 子页 + 英文版），不能简单按字典取最后一个。
    # 判定顺序：线上可访问 > 标了已建却抓不到（有审计才是真异常）> 还没审计（未知）> 计划中。
    pillar_pages = {}
    for p in cfg_pages:
        if p.get("role") == "支柱层":
            pillar_pages.setdefault(p.get("pillar"), []).append(p)

    def pillar_pick(pil):
        ps = pillar_pages.get(pil) or []
        if not ps:
            return "", "", "missing"
        # 老档案不写 state，但「列进档案的页面」本来就是已存在的，按已建对待
        made = [p for p in ps if built(p)]
        for p in (made or ps):
            if live(p["path"]):
                return p["path"], (p.get("state") or "").lower(), "live"
        if made:
            st = "unreachable" if audited else "unaudited"
            return made[0]["path"], (made[0].get("state") or "").lower() or "published", st
        return ps[0]["path"], "planned", "planned"

    cluster_def = cf.get("clusters") or []
    clusters, missing_pillars = [], []
    for cl in cluster_def:
        pil = cl.get("pillar")
        items = by_pillar.get(pil, [])
        topics = list(cl.get("topics") or [])
        target = cl.get("target_pages") or (1 + len(topics))
        pp, pp_state, pp_status = pillar_pick(pil)
        if pp_status == "missing":
            missing_pillars.append(pil)
        mrows = []
        for m in mkts:
            its = [i for i in items if (i.get("market") or "未标") == m]
            titles = {i.get("title") for i in its}
            mrows.append({
                "market": m, "market_name": mname(m), "published": len(its),
                "target": target, "pct": _pct(len(its), target),
                "topics_left": [t for t in topics if t not in titles],
                "titles": [{"title": i.get("title"), "url": i.get("url")} for i in its],
            })
        clusters.append({
            "pillar": pil, "state_text": cl.get("state", ""),
            "pillar_page": pp, "pillar_live": pp_status == "live",
            "pillar_state": pp_state, "pillar_status": pp_status,
            "published": len(items), "target": target, "markets": mrows,
            "pct": mrows[0]["pct"] if mrows else 0, "topics_total": len(topics),
        })
    known = {c.get("pillar") for c in cluster_def}
    loose = [c for c in published if (c.get("pillar") or "未归类").strip() not in known]

    # ③ 三段目标：当前 / 短期 / 长期
    site_pub = [c for c in published if (c.get("channel") or "own-site-blog") == "own-site-blog"]
    ext_pub = [c for c in published if (c.get("channel") or "") != "own-site-blog"]
    ext_signal = len(ext_pub)
    rows = []
    for h in hz:
        parts = []
        per_cluster = h.get("per_cluster")
        if per_cluster is not None:
            pairs = [(c["pillar"], r["market"]) for c in clusters for r in c["markets"]]
            met = [r for c in clusters for r in c["markets"] if r["published"] >= per_cluster]
            parts.append({"label": f"每个支柱·每个语言 ≥{per_cluster} 篇", "have": len(met), "target": len(pairs),
                          "pct": _pct(len(met), len(pairs))})
        if clusters:
            if audited:
                ok_p = sum(1 for c in clusters if c["pillar_live"])
                parts.append({"label": "支柱页已上线", "have": ok_p, "target": len(clusters),
                              "pct": _pct(ok_p, len(clusters))})
            else:
                made_p = sum(1 for c in clusters
                             if c.get("pillar_status") in ("live", "unreachable", "unaudited"))
                parts.append({"label": "支柱页已建（未审计，按档案计）", "have": made_p,
                              "target": len(clusters), "pct": _pct(made_p, len(clusters))})
        if h.get("site_min"):
            parts.append({"label": f"站内已发布 {h['site_min']} 篇", "have": len(site_pub),
                          "target": h["site_min"], "pct": _pct(len(site_pub), h["site_min"])})
        if h.get("external_min"):
            parts.append({"label": f"站外提及/分发 {h['external_min']} 条", "have": ext_signal,
                          "target": h["external_min"], "pct": _pct(ext_signal, h["external_min"])})
        overall = round(sum(p["pct"] for p in parts) / len(parts)) if parts else 0
        rows.append({
            "id": h.get("id", ""), "name": h.get("name", ""), "window": h.get("window", ""),
            "goal": h.get("goal", ""), "note": h.get("note", ""), "parts": parts, "pct": overall,
            "state": "done" if overall >= 100 else ("doing" if overall > 0 else "todo"),
        })

    return {
        "model": cf.get("model", ""), "layers": layers, "clusters": clusters,
        "audited": audited,
        "market_cols": [{"market": m, "name": mname(m)} for m in mkts],
        "missing_pillars": missing_pillars,
        "loose": [{"title": c.get("title"), "pillar": c.get("pillar"), "url": c.get("url")} for c in loose],
        "horizons": rows, "rules": cf.get("internal_link_rules") or [], "horizon_source": hz_src,
        "published_site": len(site_pub), "published_ext": len(ext_pub),
        "total_published": len(published),
    }


def link_plan(domain, site, snap):
    """内链：入链分布 + 深度分布 + 链路方向达标度 + 规则逐条核查（能自动判定的）"""
    g = (snap or {}).get("internal_graph") or {}
    pages = g.get("pages") or []
    if not pages:
        return {}
    edges = {p["path"]: set(p.get("out_targets") or []) for p in pages}
    cfg = {p["path"]: p for p in (site.get("pages") or [])}
    n = len(pages)
    total_edges = sum(len(v) for v in edges.values())

    buckets = []
    for label, lo, hi, health in [("孤岛 · 入链 0", 0, 1, "bad"), ("偏薄 · 入链 1", 1, 2, "warn"),
                                 ("合格 · 入链 2–3", 2, 4, "good"), ("枢纽 · 入链 ≥4", 4, 10 ** 9, "good")]:
        members = [p["path"] for p in pages if lo <= (p.get("in") or 0) < hi]
        # 健康的标准是「该区间该有多少」：坏区间应该是 0 个，好区间有就算好
        ok = (len(members) == 0) if health != "good" else True
        buckets.append({"label": label, "have": len(members), "health": health, "ok": ok, "pages": members})

    dep = {}
    for p in pages:
        k = "不可达" if p.get("depth") is None else str(p.get("depth"))
        dep.setdefault(k, 0)
        dep[k] += 1
    depth_rows = [{"depth": k, "count": dep[k], "ok": k != "不可达" and int(k) <= 2}
                  for k in sorted(dep, key=lambda x: (x == "不可达", int(x) if x.isdigit() else 99))]

    # 链路方向：集群文 → 支柱页 → 诊断页
    pillar_of = {}
    for cl in (site.get("content_framework") or {}).get("clusters") or []:
        pp = next((p["path"] for p in (site.get("pages") or [])
                   if p.get("role") == "支柱层" and p.get("pillar") == cl.get("pillar")), None)
        if pp:
            pillar_of[cl.get("pillar")] = pp
    up_bad, up_total = [], 0
    for p in pages:
        c = cfg.get(p["path"]) or {}
        if c.get("role") != "集群层":
            continue
        up_total += 1
        pp = pillar_of.get(c.get("pillar"))
        if pp and pp not in edges.get(p["path"], set()):
            up_bad.append(p["path"])
    audit_path = next((p["path"] for p in (site.get("pages") or []) if "free-audit" in p["path"]), None)
    dist = _dist_to(edges, audit_path) if audit_path else {}
    far = sorted([p for p in edges if p != audit_path and dist.get(p, 99) > 2])
    down_bad = [p["path"] for p in pages if (cfg.get(p["path"]) or {}).get("role") == "支柱层"
                and len([x for x in edges.get(p["path"], set()) if "/blog/" in x]) < 2]
    orph = g.get("orphans") or []
    weak = [p["path"] for p in pages if (p.get("in") or 0) < 2 and p["path"] != "/"]

    checks = [
        {"rule": "孤岛禁令：除首页外每页至少 1 条入链",
         "ok": not orph, "auto": True,
         "detail": "全部达标" if not orph else f"{len(orph)} 个孤岛：" + "、".join(orph)},
        {"rule": "新页至少 2 条入链（不是 1 条就算完）",
         "ok": not weak, "auto": True,
         "detail": "全部达标" if not weak else f"{len(weak)} 个页面入链不足：" + "、".join(weak)},
        {"rule": "每篇集群文向上链所属支柱页",
         "ok": not up_bad, "auto": True,
         "detail": "全部达标" if not up_bad else f"{len(up_bad)} 篇缺上链：" + "、".join(up_bad)},
        {"rule": "支柱页向下链 2–3 篇集群文（让 AI 从服务页爬到证据）",
         "ok": not down_bad, "auto": True,
         "detail": "全部达标" if not down_bad else f"{len(down_bad)} 个支柱页下链不足：" + "、".join(down_bad)},
        {"rule": f"任何页面到{audit_path or '诊断页'}≤ 2 次点击",
         "ok": not far, "auto": True,
         "detail": "全部达标" if not far else f"{len(far)} 个页面太远：" + "、".join(far[:8])},
    ]
    flow = [
        {"label": "集群文 → 支柱页", "have": up_total - len(up_bad), "total": up_total},
        {"label": "支柱页 → 诊断页", "have": len([p for p in pages if (cfg.get(p["path"]) or {}).get("role") == "支柱层"
                                              and audit_path in edges.get(p["path"], set())]),
         "total": len([p for p in pages if (cfg.get(p["path"]) or {}).get("role") == "支柱层"])},
        {"label": "全站 → 诊断页 ≤2 跳", "have": n - len(far), "total": n},
    ]
    for f in flow:
        f["pct"] = _pct(f["have"], f["total"])
        f["ok"] = f["total"] > 0 and f["have"] == f["total"]

    return {
        "totals": {"pages": n, "edges": total_edges,
                   "avg_in": round(total_edges / n, 1) if n else 0,
                   "orphans": len(orph), "unreachable": len(g.get("unreachable_from_home") or []),
                   "max_depth": g.get("max_depth", 0)},
        "buckets": buckets, "depth": depth_rows, "checks": checks, "flow": flow,
        "need_link": weak, "hubs": sorted([p["path"] for p in pages if (p.get("in") or 0) >= 4],
                                          key=lambda x: -next((p["in"] for p in pages if p["path"] == x), 0))[:6],
        "passed": sum(1 for c in checks if c["ok"]), "check_total": len(checks),
    }


def watch_plan(site, watch):
    """外链/提及：类型分布 + 状态分布 + 渠道分布 + 时间线 + 三条合法路径 + 必须人工的部分"""
    items = watch or []
    kinds = [("mention", "提及你：第三方页面已经写到你"),
             ("backlink", "外链：页面上有可点的链接指向你"),
             ("opportunity", "机会：可参与的话题/问题（还没提到你）"),
             ("profile", "档案页：平台主页，用来做实体信号")]
    groups = []
    for k, desc in kinds:
        ms = [w for w in items if (w.get("kind") or "mention") == k]
        st = {}
        for w in ms:
            s = w.get("state") or "planned"
            st[s] = st.get(s, 0) + 1
        groups.append({
            "kind": k, "label": KIND_LABEL.get(k, k), "desc": desc, "total": len(ms),
            "live": st.get("live", 0), "manual": st.get("manual_check", 0),
            "dead": st.get("dead", 0) + st.get("unreachable", 0),
            "planned": st.get("planned", 0),
            "segments": [{"state": s, "count": st[s], "label": WSTATE_LABEL.get(s, s)} for s in st],
        })

    by_state = {}
    for w in items:
        s = w.get("state") or "planned"
        by_state[s] = by_state.get(s, 0) + 1
    states = [{"state": s, "count": by_state[s], "label": WSTATE_LABEL.get(s, s),
               "ok": s == "live", "warn": s in ("manual_check", "planned"),
               "bad": s in ("dead", "unreachable", "exists_no_mention")}
              for s in sorted(by_state, key=lambda x: -by_state[x])]

    by_ch = {}
    for w in items:
        c = w.get("channel") or "未标渠道"
        by_ch.setdefault(c, {"total": 0, "live": 0})
        by_ch[c]["total"] += 1
        by_ch[c]["live"] += 1 if w.get("state") == "live" else 0
    rows = [{"channel": c, "name": (channels().get(c) or {}).get("name", c), **v}
            for c, v in by_ch.items()]
    rows.sort(key=lambda r: -r["total"])

    tl = {}
    for w in items:
        d = w.get("first_seen") or "—"
        tl[d] = tl.get(d, 0) + 1
    timeline = [{"date": d, "count": tl[d]} for d in sorted(tl, reverse=True)][:10]

    manual = [{"url": w.get("url"), "channel": w.get("channel"), "kind": KIND_LABEL.get(w.get("kind"), w.get("kind")),
               "note": w.get("note_check") or w.get("note") or ""}
              for w in items if w.get("state") == "manual_check" or w.get("check_mode") == "manual"]
    live = [w for w in items if w.get("state") == "live"]
    nofollow = [w for w in live if w.get("nofollow") is True]
    nofollow_free = [w for w in live if w.get("nofollow") is False]
    profiles_filled = sum(1 for v in (site.get("profiles") or {}).values() if v)

    posture = [
        {"name": "反链风险体检", "kind": "backlink",
         "what": "看谁链了你、是否 nofollow、有没有被垃圾站拖累 —— 只体检，不购买。",
         "metric": f"已跟踪 {len([w for w in items if w.get('kind') == 'backlink'])} 个"},
        {"name": "链接机会清单", "kind": "opportunity",
         "what": "记下「哪个页面该提到你」——卖的是机会，不是承诺的结果。",
         "metric": f"机会 {len([w for w in items if w.get('kind') == 'opportunity'])} 个"},
        {"name": "外部提及与实体信号", "kind": "mention",
         "what": "多来源印证「你是谁」，AI 才敢在回答里点名你。",
         "metric": f"生效提及 {len(live)} 条 · 档案位 {profiles_filled} 个已填"},
    ]

    return {
        "total": len(items), "groups": groups, "states": states, "channels": rows,
        "timeline": timeline, "manual": manual, "posture": posture,
        "live": len(live), "nofollow_true": len(nofollow), "nofollow_false": len(nofollow_free),
        "baseline": ((site.get("baseline") or {}).get("third_party_mentions")),
    }


# ---------------------------------------------------- AI 可见性监控（引擎可扩展）
AI_ENGINES_FILE = ROOT / "ai" / "engines.json"
AI_KEYS_FILE = CONFIG_DIR / "ai-keys.json"

# 页面性能监控：数据源登记表（进版本库）+ 密钥（不进版本库，与 AI 密钥同等对待）
PERF_SOURCE_FILE = ROOT / "perf" / "pagespeed.json"
PERF_KEYS_FILE = CONFIG_DIR / "perf-keys.json"

# Lighthouse 指标 → 看板用的键。前四项就是 Google 的 Core Web Vitals 家族（INP 实验室测不到，用 TBT 近似）
PERF_METRICS = [("lcp", "largest-contentful-paint"),
                ("cls", "cumulative-layout-shift"),
                ("tbt", "total-blocking-time"),
                ("fcp", "first-contentful-paint"),
                ("si", "speed-index"),
                ("ttfb", "server-response-time")]

_STRIP = set(" \t\n\r-_·、,，.。:：/\\()（）[]【】\"'`|｜")


def ai_engines():
    """引擎登记表（单一真源）。加引擎＝改这个文件，不改代码。"""
    return jload(AI_ENGINES_FILE, {}) or {}


def ai_keys():
    """密钥表，只在本机——config/ 已 gitignore，不进版本库也不随部署件走。"""
    return ((jload(AI_KEYS_FILE, {}) or {}).get("keys") or {})


def _key_hint(k):
    k = (k or "").strip()
    if not k:
        return ""
    return (k[:6] + "…" + k[-4:]) if len(k) > 12 else "已配置"


def _market_lang(mid):
    """市场 id → 语言向。站点可以自定义市场名（如 intel-intl），引擎按语言挂。"""
    m = (mid or "").lower()
    if "intl" in m or m.startswith("en"):
        return "intl"
    if m == "cn" or m.endswith("-cn") or m.endswith("_cn"):
        return "cn"
    return m


def ai_engine_rows(site=None):
    """引擎清单 + 接入状态。
    ready=有密钥可自动探 / no_key=缺密钥（登记了但没给 key）/ manual=只能人工问 / off=已停用。
    站点给定时按市场过滤：这个站要打的市场里用不上的引擎不占用面板。"""
    keys = ai_keys()
    langs = {_market_lang(m) for m in ((site or {}).get("markets") or [])}
    dfs_login, dfs_pw = perf_cred()
    # ★凭据在 ≠ 能用。只有真要出现 dataforseo_llm 引擎时才查余额（该端点免费），
    #   免得每次列引擎都发一次外部请求。
    dfs_state = None
    rows = []
    for e in ai_engines().get("engines", []):
        eid = e.get("id", "")
        manual = e.get("kind") == "manual"
        is_dfs = e.get("kind") == "dataforseo_llm"
        # dataforseo_llm 引擎不走 ai-keys.json，复用性能数据源那对 dataforseo 凭据
        has = bool(dfs_login and dfs_pw) if is_dfs else bool((keys.get(eid) or "").strip())
        if manual:
            status = "manual" if e.get("enabled", True) else "off"
        elif has:
            status = "ready" if e.get("enabled", True) else "off"
            if is_dfs and status == "ready":
                if dfs_state is None:
                    dfs_state = perf_balance()
                # 余额 ≤ 0 → 凭据在也跑不了，不能报「可自动探测」
                if dfs_state["state"] == "negative":
                    status = "no_credit"
        else:
            status = "no_key"
        if langs and not (set(e.get("markets") or []) & langs) and status != "off":
            continue
        rows.append({**e, "status": status, "has_key": has, "key_hint": _key_hint(keys.get(eid)),
                     "credit_msg": (dfs_state or {}).get("msg", "") if is_dfs else ""})
    return rows


def ai_questions(site, market_id):
    """问法来源：站点档案 questions（按市场分组）→ 市场模板 manual_verification.questions。
    站点自己的问法优先——它比通用模板更懂这个站在做什么。"""
    q = (site.get("questions") or {}).get(market_id)
    if q:
        return list(q)
    return list((market(market_id).get("manual_verification") or {}).get("questions") or [])


def ai_brand_aliases(site):
    b = site.get("brand") or {}
    dom = (site.get("domain") or "").strip()
    al = [b.get("cn"), b.get("en"), b.get("alternateName"), b.get("operator"), dom]
    return [a for a in dict.fromkeys([x.strip() for x in al if x and x.strip()]) if a]


def _norm_map(s):
    """归一化并保住原始下标——判定「说的是不是你」不能靠感觉，命中位置也要能算准。"""
    out, idx = [], []
    for i, ch in enumerate(s or ""):
        c = ch.lower()
        if c in _STRIP:
            continue
        out.append(c)
        idx.append(i)
    return "".join(out), idx


def _norm(s):
    return _norm_map(s)[0]


def _qtype_of(site, question):
    """问法分两类：brand=问题里已含品牌名（测它认不认识你）；category=不含（测它会不会推荐你）。
    两类混在一起统计会把「复述你的问题」当成「它认识你」，这个坑必须分开。"""
    nq = _norm(question or "")
    return "brand" if any(_norm(a) in nq for a in ai_brand_aliases(site)) else "category"


URL_RE = re.compile(r"https?://[^\s<>()\"'`，。、；;）】]+")


def ai_urls(*texts):
    out = []
    for t in texts:
        if isinstance(t, (list, tuple)):
            for x in t:
                out += ai_urls(x)
            continue
        for m in URL_RE.finditer(t or ""):
            u = m.group(0).rstrip(".,;:!?)]}）】、。")
            if u not in out:
                out.append(u)
    return out


def _dom_of(u):
    return (u or "").split("//", 1)[-1].split("/")[0].split("?")[0].lower().strip(".")


RECOGNIZE_TERMS_MIN = 2      # 「它认识你」的业务词底线：命中 ≥2 个才算真知道，单词巧合不算

DISCLAIMER_WORDS = re.compile(
    r"没有|无法|不能|未能|未找到|找不到|缺乏|暂无|并不|不了解|不清楚|不确定|不熟悉|不掌握"
    r"|don'?t have|do not have|cannot|can'?t|unable|no (?:reliable|enough|specific)?\s*information"
    r"|not (?:aware|familiar)|lack|unclear|no record", re.I)
DISCLAIMER_NOUNS = re.compile(
    r"信息|资料|数据|记录|介绍|了解|掌握|确认|核实|判断|评价|收录|来源|information|record|knowledge|details",
    re.I)

# ★ 自成证据的「我不认识它」短语——不需要再配一个名词才算数。
#   2026-12-13 实测漏判：模型原话 "I'm not familiar with \"MKEO\" as a widely recognized
#   acronym or term."，DISCLAIMER_WORDS 命中了 not familiar，但那个窗口里没有「信息/资料」
#   这类名词 → disclaimer 判空 → 被记成「提到了但不准确」，而它其实是「不认识」。
#   两者要改的方向完全相反（不认识=去建实体；不准确=去改描述），判错等于数字含义是假的。
DISCLAIMER_PHRASES = re.compile(
    r"not (?:familiar|aware)\s+(?:with|of)"                       # not familiar with X
    r"|(?:i'?m|i am)\s+not\s+(?:familiar|sure|certain)"
    r"|(?:no|don'?t have any|have no)\s+(?:reliable\s+|specific\s+|definite\s+)?(?:information|knowledge|record)"
    r"|never heard of"
    r"|not (?:a\s+)?(?:widely|commonly)\s+(?:recognized|known)"   # not a widely recognized acronym
    r"|(?:could|might)\s+(?:refer to|be)\s+several"
    r"|unable to (?:identify|find|locate|verify)"
    r"|not sure what"
    r"|不(?:太)?熟悉|没有(?:关于|听说过)|不太了解|并未(?:收录|听说过)"
    r"|未(?:能)?(?:找到|查到|收录)该?(?:品牌|实体|词条|信息)"
    r"|不是(?:一个)?(?:广为人知|通用|公认)"
    r"|可能(?:是|指)(?:某个|某个领域的)?(?:缩写|代号)", re.I)


def ai_judge(site, question, answer, extra_citations=None):
    """判定一条回答。三个问题：提没提到你 / 说得对不对 / 引用了谁。

    这里有个必须避开的自证陷阱：问「XX 怎么样」时，模型往往先把你问题里的品牌名
    念一遍再往下说——那不是「它认识你」，只是复述。所以判定要区分两类问法：

      brand 类（问题里已含品牌名）→ 测「能不能准确说出你是谁」，看的是 recognized
      category 类（问题里不含品牌名）→ 测「会不会主动推荐你」，看的是 mentioned
    以及三类证据：
      cross_alias  = 回答里命中「问题里没出现过」的别名（中英名/域名交叉）→ 铁证
      terms_hit    = 回答里命中、且问题里没有的业务词（≥2 个算知道你是干什么的）
      own_in_answer= 回答里直接出现官网域名
    命中位置也照旧算，但只在真命中时有意义。"""
    txt = answer or ""
    nt, idx = _norm_map(txt)
    nq = _norm(question or "")
    hits, first, cross = [], None, []
    for a in ai_brand_aliases(site):
        na = _norm(a)
        if not na:
            continue
        p = nt.find(na)
        if p < 0:
            continue
        hits.append(a)
        orig = idx[p] if p < len(idx) else 0
        if first is None or orig < first:
            first = orig
        if na not in nq:
            cross.append(a)
    mentioned = bool(hits)
    echoed = mentioned and not cross
    ratio, band = None, ""
    if mentioned and txt:
        ratio = round(first / max(len(txt), 1), 3)
        band = "开头" if ratio <= 0.34 else ("中段" if ratio <= 0.67 else "末尾")
    b = site.get("brand") or {}
    terms = list(b.get("terms") or []) + list(b.get("terms_en") or [])
    terms_hit = [t for t in dict.fromkeys(terms)
                 if _norm(t) and _norm(t) in nt and _norm(t) not in nq]
    own = (site.get("domain") or "").lower()
    own_in_answer = bool(own) and own in txt.lower() and own not in nq
    urls = ai_urls(txt, extra_citations or [])
    cites = [u for u in urls if _dom_of(u) != own]
    rivals = sorted({d for d in (_dom_of(u) for u in urls) if d and d != own})
    # 是否明说「不知道」。窗口偏重品牌名之前（中文里否定常写在名字前面：「我没有关于 X 的信息」），
    # 后面只留 40 字——避免把「它认识你、但提醒你别全信」误读成不认识。
    strong = bool(cross or own_in_answer or len(terms_hit) >= RECOGNIZE_TERMS_MIN)
    disclaimer = ""
    # ① 先查「自成证据」的不认识短语：整段回答里出现就算，不要求挨着品牌名。
    #    这类短语本身就否定了认识（"not familiar with"、"没有关于…的信息"），
    #    但前提是它没有别的硬证据（否则是「知道但提醒谨慎」，不是不认识）。
    if mentioned and not strong:
        pm = DISCLAIMER_PHRASES.search(txt)
        if pm:
            disclaimer = pm.group(0)
    # ② 再查「否定词 + 被否定对象」的组合式，兜住 ① 覆盖不到的写法。
    if mentioned and not disclaimer:
        for a in hits:
            p = nt.find(_norm(a))
            if p < 0:
                continue
            o = idx[p] if p < len(idx) else 0
            win = txt[max(0, o - 80): o + 40]
            w = DISCLAIMER_WORDS.search(win)
            n2 = DISCLAIMER_NOUNS.search(win)
            if not (w and n2):
                continue
            at = txt.find(w.group(0), max(0, o - 80))
            # 否定出现在品牌名之后、且已有硬证据（交叉别名/官网域名/≥2 业务词）→ 那是「认识但提醒谨慎」，不算否认
            if at > o and strong:
                continue
            disclaimer = w.group(0) + "…" + n2.group(0)
            break
    qtype = _qtype_of(site, question)
    if qtype == "brand":
        # 问的是「你是谁」：只有出现独立于问题的证据（交叉别名 / 官网域名 / ≥2 个业务词）
        # 才算它真认识你；仅有问题里那几个词的复述一律不算。
        recognized = strong
        recommended = False
    else:
        # 问的是品类需求（问题里没有你的名字）：这时提到你本身就是「它认识且愿意推荐」。
        # 业务词命中在这里没有意义——那只能说明它在聊这个行业，不代表它认得你，所以不计。
        terms_hit = []
        recognized = mentioned
        recommended = mentioned
    if disclaimer:
        recognized, recommended = False, False
    return {"qtype": qtype, "mentioned": mentioned, "echoed": echoed,
            "hits": hits, "cross_alias": cross, "recognized": recognized,
            "recommended": recommended, "accurate": recognized,
            "disclaimer": disclaimer,
            "first_hit_ratio": ratio, "position": band, "terms_hit": terms_hit,
            "own_in_answer": own_in_answer,
            "citations": cites[:20], "domains": rivals[:20]}


def ai_ask(engine, key, question, style):
    """问一个引擎一句话。零依赖：只有 urllib。失败如实返回，不编答案。"""
    kind = engine.get("kind")
    timeout = int(engine.get("timeout") or 120)
    url = engine.get("endpoint", "")
    headers = {"Content-Type": "application/json", "User-Agent": UA}
    if kind == "openai_compatible":
        headers["Authorization"] = "Bearer " + key
        payload = {"model": engine.get("model"), "temperature": style.get("temperature", 0),
                   "max_tokens": engine.get("max_tokens") or style.get("max_tokens", 900),
                   "stream": False,
                   "messages": [{"role": "user", "content": question}]}
        # ★ 引擎级覆盖（2026-12-13 为接 Kimi 新模型而加）：
        #   Kimi k3/k2.6 只接受 temperature=1，且强制思考。这与 MKEO 的
        #   「temperature=0、裸问、可复现」采样规范直接冲突，不能装作没这回事：
        #     - fix_temperature：登记里写了就强制用它（并在页面上注明该引擎不满足 T=0）
        #     - thinking=false：关掉思考过程，避免 max_tokens 被推理吃掉、answer 变空
        #   两条都不写 = 完全按统一口径，不动。
        if engine.get("fix_temperature") is not None:
            payload["temperature"] = engine["fix_temperature"]
        if engine.get("thinking") is False:
            payload["thinking"] = {"type": "disabled"}
    elif kind == "anthropic":
        headers["x-api-key"] = key
        headers["anthropic-version"] = "2023-06-01"
        payload = {"model": engine.get("model"), "max_tokens": style.get("max_tokens", 900),
                   "messages": [{"role": "user", "content": question}]}
    elif kind == "gemini":
        url = url.replace("{model}", engine.get("model", "")) + "?key=" + key
        payload = {"contents": [{"parts": [{"text": question}]}],
                   "generationConfig": {"temperature": style.get("temperature", 0),
                                        "maxOutputTokens": style.get("max_tokens", 900)}}
    elif kind == "dataforseo_llm":
        # 借道 DataForSEO 的 LLM Responses API 问 ChatGPT/Claude/Gemini/Perplexity——
        # 不用各家直连密钥，复用 perf-keys.json 里那对 dataforseo 凭据（2026-09-27 四平台实测通过）。
        # 引擎登记里带 "web_search": true 会开联网检索（2026-09-28 实测：回答带引用 annotations，
        # 单次约 $0.03，比裸问贵约 40 倍）——模型侧与检索侧是两种口径，分引擎登记，别混在一条里。
        payload = [{"user_prompt": question[:500], "model_name": engine.get("model"),
                    "temperature": style.get("temperature", 0)}]
        if engine.get("web_search"):
            payload[0]["web_search"] = True
            if engine.get("force_web_search"):
                payload[0]["force_web_search"] = True
        login, pw = perf_cred()
        headers["Authorization"] = "Basic " + base64.b64encode(f"{login}:{pw}".encode("utf-8")).decode("ascii")
    else:
        return {"ok": False, "text": "", "error": "不支持的引擎类型：" + str(kind), "latency_ms": 0}
    t0 = time.time()
    try:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        return {"ok": False, "text": "", "latency_ms": int((time.time() - t0) * 1000),
                "error": f"HTTP {e.code}：{detail}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "text": "", "latency_ms": int((time.time() - t0) * 1000),
                "error": f"{type(e).__name__}: {e}"}
    ms = int((time.time() - t0) * 1000)
    text, cites = "", []
    try:
        if kind == "openai_compatible":
            text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            cites = data.get("citations") or []
        elif kind == "anthropic":
            text = "".join(b.get("text", "") for b in (data.get("content") or []) if isinstance(b, dict))
        elif kind == "gemini":
            cands = data.get("candidates") or []
            if cands:
                text = "".join(p.get("text", "") for p in ((cands[0].get("content") or {}).get("parts") or []))
        elif kind == "dataforseo_llm":
            # 结果长在 tasks[0].result[0].items[]：type=message → sections[] type=text → text；引用在 annotations
            dfs_task = (data.get("tasks") or [{}])[0]
            if dfs_task.get("status_code") != 20000:
                return {"ok": False, "text": "", "latency_ms": ms,
                        "error": f"DataForSEO {dfs_task.get('status_code')}：{dfs_task.get('status_message')}"}
            dfs_res = (dfs_task.get("result") or [{}])[0]
            usage = {"total_tokens": (dfs_res.get("input_tokens") or 0) + (dfs_res.get("output_tokens") or 0)}
            for it in (dfs_res.get("items") or []):
                if it.get("type") != "message":
                    continue
                for sec in (it.get("sections") or []):
                    if sec.get("type") == "text":
                        text = (text or "") + (sec.get("text") or "")
                        cites += [a.get("url") for a in (sec.get("annotations") or []) if a.get("url")]
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "text": "", "latency_ms": ms, "error": f"响应解析失败：{e}"}
    usage = (data.get("usage") or {}) if isinstance(data, dict) else {}
    return {"ok": bool((text or "").strip()), "text": (text or "").strip(), "citations": cites,
            "latency_ms": ms, "tokens": usage.get("total_tokens"),
            "error": "" if (text or "").strip() else "引擎返回空内容"}


def probes_load(domain):
    return jload(ddir(domain) / "ai-probes.json", {"note": "", "runs": []}) or {"note": "", "runs": []}


def journal_ai(domain, run, by):
    """AI 探测也进运行流水——这样看板上的「上次运行」与定时任务共用同一份证据。"""
    try:
        db = probes_load(domain)
        db["note"] = ("AI 可见性探测台账（append-only）。每条 run = 一个市场 × 一个引擎 × 一次全部问法。"
                      "记录原始回答与判定依据，「提到了什么 / 说得对不对 / 引用了谁」都能拿原文复核；"
                      "人工登记的 run 标 by=人工，不会被当成机器探测结果。")
        db["runs"] = (db.get("runs") or []) + [run]
        if len(db["runs"]) > 300:
            db["runs"] = db["runs"][-300:]
        jdump(ddir(domain) / "ai-probes.json", db)
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠ 探测结果写入台账失败：{e}")


def act_ai_probe(domain, market_id=None, engine_id=None, limit=None, by="UI"):
    """跑一轮 AI 可见性探测：固定问法 × 目标引擎 → 判定 → 入台账。
    只跑有密钥的引擎；manual 引擎不碰（它归人工登记）。"""
    site = site_by_domain(domain)
    rows = {e["id"]: e for e in ai_engine_rows(site)}
    keys = ai_keys()
    style = ai_engines().get("ask_style") or {}
    mids = [market_id] if market_id else list(site.get("markets") or [])
    mids = [m for m in mids if ai_questions(site, m)]
    if not mids:
        raise ValueError("这个站点还没配问法：在站点档案 questions 里按市场写几条，或用市场模板的 manual_verification")

    todo = []
    skipped = []
    for mid in mids:
        qs = ai_questions(site, mid)
        if limit:
            qs = qs[:int(limit)]
        for eid, e in rows.items():
            if engine_id and eid != engine_id:
                continue
            if e["status"] == "ready":
                for i, q in enumerate(qs):
                    todo.append((mid, i, q, e))
            elif engine_id:
                skipped.append(f"{e.get('name', eid)}（{e['status']}）")
    if not todo:
        detail = "、".join(skipped) if skipped else "先在有密钥的引擎上跑，或给引擎配 key"
        if any(e["status"] == "no_credit" for e in rows.values()):
            detail += "｜注：DataForSEO 凭据有效但余额为负，欠费期间 dfs-* 四个引擎一律不能跑"
        raise ValueError("没有可跑的引擎：" + detail)

    def one(item):
        mid, i, q, e = item
        r = ai_ask(e, keys.get(e["id"], ""), q, style)
        j = ai_judge(site, q, r.get("text", ""), r.get("citations")) if r.get("ok") else {}
        return mid, i, q, e, r, j

    n = len(todo)
    with ThreadPoolExecutor(max_workers=min(4, n)) as ex:
        out = list(ex.map(one, todo))

    grouped = {}
    for mid, i, q, e, r, j in out:
        grouped.setdefault((mid, e["id"]), []).append(
            {"index": i, "question": q, "qtype": j.get("qtype", ""), "ok": bool(r.get("ok")),
             "mentioned": bool(j.get("mentioned")), "accurate": bool(j.get("accurate")),
             "recognized": bool(j.get("recognized")), "recommended": bool(j.get("recommended")),
             "echoed": bool(j.get("echoed")), "hits": j.get("hits") or [],
             "cross_alias": j.get("cross_alias") or [], "terms_hit": j.get("terms_hit") or [],
             "own_in_answer": bool(j.get("own_in_answer")), "disclaimer": j.get("disclaimer", ""),
             "first_hit_ratio": j.get("first_hit_ratio"), "position": j.get("position", ""),
             "citations": j.get("citations") or [], "domains": j.get("domains") or [],
             "latency_ms": r.get("latency_ms"), "tokens": r.get("tokens"),
             "answer": r.get("text", ""), "error": r.get("error", "")})

    ts = datetime.now()
    made = []
    for (mid, eid), results in grouped.items():
        e = rows[eid]
        results.sort(key=lambda x: x["index"])
        ok = [x for x in results if x["ok"]]
        men = [x for x in ok if x["mentioned"]]
        acc = [x for x in ok if x["accurate"]]
        brand_qs = [x for x in ok if x["qtype"] == "brand"]
        cat_qs = [x for x in ok if x["qtype"] == "category"]
        rec_qs = [x for x in brand_qs if x["recognized"]]
        run = {"run_id": ts.strftime("%Y-%m-%dT%H:%M"), "ts": ts.strftime("%Y-%m-%d %H:%M"),
               "by": by, "source": "api", "market": mid, "engine": eid,
               "engine_name": e.get("name", eid), "model": e.get("model", ""),
               "results": results,
               "stats": {"asked": len(results), "ok": len(ok), "failed": len(results) - len(ok),
                         "mentioned": len(men), "accurate": len(acc),
                         "mention_rate": round(len(men) / len(ok), 3) if ok else None,
                         "accurate_rate": round(len(acc) / len(ok), 3) if ok else None,
                         "recognize_rate": round(len(rec_qs) / len(brand_qs), 3) if brand_qs else None,
                         "recommend_rate": round(len([x for x in cat_qs if x["mentioned"]]) / len(cat_qs), 3) if cat_qs else None,
                         "brand_asked": len(brand_qs), "category_asked": len(cat_qs),
                         "echoed": len([x for x in ok if x["echoed"]]),
                         "disclaimer": len([x for x in ok if x["disclaimer"]]),
                         "answer_rate": round(len(ok) / len(results), 3) if results else None,
                         "avg_latency_ms": int(sum(x["latency_ms"] or 0 for x in results) / len(results)) if results else None}}
        journal_ai(domain, run, by)
        made.append(run)
    return {"runs": made, "count": len(made), "skipped": skipped,
            "calls": sum(r["stats"]["asked"] for r in made),
            "failed": sum(r["stats"]["failed"] for r in made)}


MANUAL_MARKS = {"ma": (True, True), "m": (True, False), "n": (False, False)}


def act_ai_manual(domain, engine_id, market_id, marks, note="", by="人工"):
    """登记人工探测结果（豆包/元宝这类只能开网页问的引擎）。
    marks: [{"index":0,"mark":"ma"|"m"|"n","note":"截图位置"}]"""
    site = site_by_domain(domain)
    qs = ai_questions(site, market_id)
    rows = {e["id"]: e for e in ai_engine_rows(site)}
    e = rows.get(engine_id) or next((x for x in ai_engines().get("engines", []) if x["id"] == engine_id), None)
    if not e:
        raise ValueError(f"没有这个引擎：{engine_id}")
    if not qs:
        raise ValueError("这个市场还没配问法")
    by_index = {}
    for m in marks or []:
        by_index[int(m.get("index", -1))] = m
    results = []
    for i, q in enumerate(qs):
        m = by_index.get(i) or {}
        mark = str(m.get("mark") or "n").lower()
        men, acc = MANUAL_MARKS.get(mark, (False, False))
        qt = _qtype_of(site, q)
        results.append({"index": i, "question": q, "qtype": qt, "ok": True, "source": "manual",
                        "mentioned": men, "accurate": acc,
                        "recognized": acc if qt == "brand" else False,
                        "recommended": men if qt == "category" else False,
                        "echoed": False, "hits": [], "cross_alias": [], "terms_hit": [],
                        "own_in_answer": False, "disclaimer": "",
                        "first_hit_ratio": None, "position": "",
                        "citations": [], "domains": [], "latency_ms": None, "tokens": None,
                        "answer": "", "error": "", "note": str(m.get("note") or "")})
    ok = results
    men = [x for x in ok if x["mentioned"]]
    acc = [x for x in ok if x["accurate"]]
    brand_qs = [x for x in ok if x["qtype"] == "brand"]
    cat_qs = [x for x in ok if x["qtype"] == "category"]
    ts = datetime.now()
    run = {"run_id": ts.strftime("%Y-%m-%dT%H:%M"), "ts": ts.strftime("%Y-%m-%d %H:%M"),
           "by": by, "source": "manual", "market": market_id, "engine": engine_id,
           "engine_name": e.get("name", engine_id), "model": "人工网页版",
           "note": note, "results": results,
           "stats": {"asked": len(results), "ok": len(results), "failed": 0,
                     "mentioned": len(men), "accurate": len(acc),
                     "mention_rate": round(len(men) / len(ok), 3) if ok else None,
                     "accurate_rate": round(len(acc) / len(ok), 3) if ok else None,
                     "recognize_rate": round(len([x for x in brand_qs if x["recognized"]]) / len(brand_qs), 3) if brand_qs else None,
                     "recommend_rate": round(len([x for x in cat_qs if x["mentioned"]]) / len(cat_qs), 3) if cat_qs else None,
                     "brand_asked": len(brand_qs), "category_asked": len(cat_qs), "echoed": 0,
                     "answer_rate": 1.0, "avg_latency_ms": None}}
    journal_ai(domain, run, by)
    return run


def ai_visibility(domain, site):
    """AI 可见性全景：算给 UI 看的那一份。口径全部落在「提到率 / 准确率 / 引用来源」。"""
    db = probes_load(domain)
    runs = db.get("runs") or []
    rows = ai_engine_rows(site)
    langs = {_market_lang(m) for m in (site.get("markets") or [])}

    def relevant(r):
        return not langs or _market_lang(r.get("market", "")) in langs

    runs = [r for r in runs if relevant(r)]
    by_engine = {}
    for r in runs:
        by_engine.setdefault(r.get("engine"), []).append(r)
    for k in by_engine:
        by_engine[k].sort(key=lambda x: x.get("run_id") or "")

    engines = []
    for e in rows:
        hist = by_engine.get(e["id"], [])
        last = hist[-1] if hist else None
        st = (last or {}).get("stats") or {}
        site_markets = [mid for mid in (site.get("markets") or [])
                        if _market_lang(mid) in (e.get("markets") or [])]
        engines.append({**e, "site_markets": site_markets, "runs": len(hist),
                        "last_ts": (last or {}).get("ts", ""),
                        "last_by": (last or {}).get("by", ""),
                        "last_source": (last or {}).get("source", ""),
                        "market": (last or {}).get("market", ""),
                        "asked": st.get("asked"), "ok": st.get("ok"), "mentioned": st.get("mentioned"),
                        "accurate": st.get("accurate"), "mention_rate": st.get("mention_rate"),
                        "accurate_rate": st.get("accurate_rate"), "answer_rate": st.get("answer_rate"),
                        "recognize_rate": st.get("recognize_rate"), "recommend_rate": st.get("recommend_rate"),
                        "brand_asked": st.get("brand_asked"), "category_asked": st.get("category_asked"),
                        "echoed": st.get("echoed"), "disclaimer": st.get("disclaimer"),
                        "history": [{"ts": r.get("ts"), "mention_rate": (r.get("stats") or {}).get("mention_rate"),
                                     "accurate_rate": (r.get("stats") or {}).get("accurate_rate"),
                                     "recognize_rate": (r.get("stats") or {}).get("recognize_rate"),
                                     "recommend_rate": (r.get("stats") or {}).get("recommend_rate"),
                                     "market": r.get("market")} for r in hist[-12:]]})

    # 问法 × 引擎矩阵：每格取该引擎最近一次该问法的判定
    last_by_engine = {k: v[-1] for k, v in by_engine.items() if v}
    matrix, questions = [], []
    for mid in (site.get("markets") or []):
        qs = ai_questions(site, mid)
        for i, q in enumerate(qs):
            cells = {}
            for e in engines:
                r0 = last_by_engine.get(e["id"])
                cell = None
                if r0 and _market_lang(r0.get("market", "")) == _market_lang(mid):
                    hit = next((x for x in (r0.get("results") or []) if x.get("index") == i), None)
                    if hit is not None:
                        src = "人工" if r0.get("source") == "manual" else (r0.get("engine_name") or "")
                        qt = hit.get("qtype") or _qtype_of(site, q)
                        if not hit.get("ok"):
                            cell = {"state": "error", "label": "调用失败", "src": src,
                                    "note": (hit.get("error") or "")[:80]}
                        elif qt == "brand":
                            if hit.get("recognized"):
                                ev = (hit.get("cross_alias") or []) + (hit.get("terms_hit") or [])
                                cell = {"state": "accurate", "label": "认得，说得准", "src": src,
                                        "pos": hit.get("position"), "evidence": ev[:4]}
                            elif hit.get("disclaimer"):
                                cell = {"state": "denied", "label": "明说不知道", "src": src,
                                        "note": hit.get("disclaimer", "")}
                            elif hit.get("mentioned"):
                                cell = {"state": "vague", "label": "只是念了名字", "src": src,
                                        "note": "命中来自复述你的问题，不是它真知道"}
                            else:
                                cell = {"state": "absent", "label": "不认识", "src": src}
                        else:
                            if hit.get("mentioned"):
                                cell = {"state": "accurate", "label": "主动提到了你", "src": src,
                                        "pos": hit.get("position")}
                            else:
                                cell = {"state": "absent", "label": "没推荐你", "src": src}
                cells[e["id"]] = cell
            idx = next((j for j, x in enumerate(questions) if x["market"] == mid and x["index"] == i), None)
            if idx is None:
                questions.append({"market": mid, "market_name": market(mid).get("name", mid),
                                  "index": i, "question": q, "qtype": _qtype_of(site, q),
                                  "cells": cells})
            else:
                questions[idx]["cells"].update({k: v for k, v in cells.items() if v})

    # 综合分：只在有数据的引擎上算。
    # 「认识度」＝ 问「你是谁」时说得准不准（地基）；「推荐度」＝ 问品类需求时会不会主动提到你（真正的获客入口）。
    # 推荐度权重更高，因为它才带询盘；认识度是它的前置条件。
    rec_eng = [e for e in engines if e.get("recognize_rate") is not None]
    rmd_eng = [e for e in engines if e.get("recommend_rate") is not None]
    avg_rec = round(sum(e["recognize_rate"] for e in rec_eng) / len(rec_eng), 3) if rec_eng else None
    avg_rmd = round(sum(e["recommend_rate"] for e in rmd_eng) / len(rmd_eng), 3) if rmd_eng else None
    if avg_rec is None and avg_rmd is None:
        score = None
    elif avg_rec is None:
        score = round(avg_rmd * 100)
    elif avg_rmd is None:
        score = round(avg_rec * 100)
    else:
        score = round((avg_rec * 0.4 + avg_rmd * 0.6) * 100)
    asked = sum(e.get("asked") or 0 for e in engines)
    mentioned = sum(e.get("mentioned") or 0 for e in engines)
    accurate = sum(e.get("accurate") or 0 for e in engines)
    brand_asked = sum(e.get("brand_asked") or 0 for e in engines)
    category_asked = sum(e.get("category_asked") or 0 for e in engines)
    failed = sum(max((e.get("asked") or 0) - (e.get("ok") or 0), 0) for e in engines)
    denied = sum(e.get("disclaimer") or 0 for e in engines)

    # 引用来源与被点名者（最近 10 次 run 汇总）
    cite_cnt, rival_cnt = {}, {}
    for r in runs[-10:]:
        for x in (r.get("results") or []):
            for u in x.get("citations") or []:
                d = _dom_of(u)
                if d:
                    cite_cnt.setdefault(d, {"domain": d, "count": 0, "urls": []})
                    cite_cnt[d]["count"] += 1
                    if u not in cite_cnt[d]["urls"]:
                        cite_cnt[d]["urls"].append(u)
            for d in x.get("domains") or []:
                rival_cnt[d] = rival_cnt.get(d, 0) + 1
    citations = sorted(cite_cnt.values(), key=lambda x: -x["count"])[:12]
    rivals = [{"domain": k, "count": v} for k, v in sorted(rival_cnt.items(), key=lambda x: -x[1])[:12]]

    trend = []
    for e in engines:
        for h in e.get("history") or []:
            trend.append({"ts": h["ts"], "engine": e["id"], "engine_name": e.get("name", e["id"]),
                          "rate": h["mention_rate"], "market": h.get("market")})
    trend.sort(key=lambda x: x.get("ts") or "")

    last_run = max((r.get("ts") or "" for r in runs), default="")
    # 最近一轮的完整回答与判定依据——界面要能摊开原文，让人自己核对系统判得对不对
    last_runs = []
    for e in engines:
        r0 = last_by_engine.get(e["id"])
        if not r0:
            continue
        last_runs.append({
            "engine": e["id"], "engine_name": e.get("name", e["id"]), "model": r0.get("model", ""),
            "ts": r0.get("ts"), "by": r0.get("by"), "source": r0.get("source"),
            "market": r0.get("market"), "note": r0.get("note", ""),
            "stats": r0.get("stats") or {},
            "results": [{"question": x.get("question"), "qtype": x.get("qtype"),
                         "ok": x.get("ok"), "mentioned": x.get("mentioned"),
                         "recognized": x.get("recognized"), "recommended": x.get("recommended"),
                         "echoed": x.get("echoed"), "disclaimer": x.get("disclaimer", ""),
                         "hits": x.get("hits") or [], "cross_alias": x.get("cross_alias") or [],
                         "terms_hit": x.get("terms_hit") or [], "position": x.get("position", ""),
                         "citations": x.get("citations") or [], "domains": x.get("domains") or [],
                         "answer": x.get("answer", ""), "error": x.get("error", ""),
                         "latency_ms": x.get("latency_ms"), "tokens": x.get("tokens"),
                         "note": x.get("note", "")}
                        for x in (r0.get("results") or [])]})
    ready = [e for e in engines if e["status"] == "ready"]
    manual_rows = [e for e in engines if e["status"] == "manual"]
    nokey = [e for e in engines if e["status"] == "no_key"]
    return {
        "score": score, "asked": asked, "mentioned": mentioned, "accurate": accurate,
        "brand_asked": brand_asked, "category_asked": category_asked, "failed": failed,
        "denied": denied,
        "recognize_rate": avg_rec, "recommend_rate": avg_rmd,
        "mention_rate": round(mentioned / asked, 3) if asked else None,
        "engines": engines, "ready_count": len(ready), "manual_count": len(manual_rows),
        "nokey_count": len(nokey), "questions": questions,
        "runs_count": len(runs), "last_run": last_run, "last_runs": last_runs,
        "citations": citations, "rivals": rivals, "trend": trend,
        "caveats": [{"engine": e.get("name", e["id"]), "text": e.get("caveat")}
                    for e in engines if e.get("caveat")],
        "judgement": (ai_engines().get("judgement") or {}).get("note", ""),
        "style_note": (ai_engines().get("ask_style") or {}).get("note", ""),
        "probe_running": False,
    }


def citations_report(domain, site, cap_rows=15):
    """AI 引用源榜单：把台账里所有 API 探测「AI 回答引用了哪些域名」拉出来按出现次数
    排序，回答「这个话题 AI 到底信谁 / 该去哪发内容 / 我们的站进没进引用名单」。
    计数单位 = 一次成功回答（同一回答里同一域名只计一次，防止单回答刷榜）。
    自家域名在判定阶段被从 citations/domains 里剔除了，但回答原文（answer）一直存着——
    这里从原文重新提取，把自家域名的被引用次数补回来，它是 MKEO 生效的硬证据。
    人工登记的 run 没有回答原文，自然跳过，不掺假数据。"""
    own = (site.get("domain") or "").lower().strip(".")
    runs = [r for r in (probes_load(domain).get("runs") or []) if r.get("source") == "api"]
    eng_names = {e["id"]: e.get("name", e["id"]) for e in ai_engine_rows(site)}
    agg = {}
    answers = cited = own_hits = 0
    for r in runs:
        eid = r.get("engine") or ""
        ts = r.get("ts") or ""
        for x in (r.get("results") or []):
            if not x.get("ok"):
                continue
            answers += 1
            urls = ai_urls(x.get("answer", ""), x.get("citations") or [])
            doms = sorted({d for d in (_dom_of(u) for u in urls) if d and "." in d})
            if not doms:
                continue
            cited += 1
            if own and own in doms:
                own_hits += 1
            for d in doms:
                a = agg.setdefault(d, {"domain": d, "count": 0, "engines": {},
                                       "last_seen": "", "urls": []})
                a["count"] += 1
                a["engines"][eid] = a["engines"].get(eid, 0) + 1
                if ts > a["last_seen"]:
                    a["last_seen"] = ts
                for u in urls:
                    if _dom_of(u) == d and u not in a["urls"]:
                        a["urls"].append(u)
                        break
    base = cited or 1          # 份额按「有引用的回答」算——没引用的回答说明不了 AI 信谁
    rows = sorted(agg.values(), key=lambda a: -a["count"])[:int(cap_rows)]
    for a in rows:
        a["share"] = round(a["count"] / base, 3)
        a["engines"] = [{"id": k, "name": eng_names.get(k, k), "count": v}
                        for k, v in sorted(a["engines"].items(), key=lambda kv: -kv[1])]
        a["urls"] = a["urls"][:2]
        a["own"] = bool(own) and a["domain"] == own
    return {"answers": answers, "cited": cited, "own_hits": own_hits, "own_domain": own,
            "domains_total": len(agg), "runs_counted": len(runs), "rows": rows}


# ---------------------------------------------------------------- 页面性能（PageSpeed / Lighthouse）
def perf_source():
    """性能监控的数据源登记表（单一真源）。端点、口径、预算阈值都读 perf/pagespeed.json，
    想换数据源或改达标线只改那份 JSON，不动代码。"""
    return jload(PERF_SOURCE_FILE, {}) or {}


def perf_keys():
    """性能数据源的密钥。只在本机——config/ 已 gitignore，与 AI 密钥同等对待。"""
    return jload(PERF_KEYS_FILE, {}) or {}


def perf_cred():
    k = perf_keys().get("dataforseo") or {}
    return (k.get("login") or "").strip(), (k.get("password") or "").strip()


def perf_ready():
    login, pw = perf_cred()
    return bool(login and pw)


def perf_balance(force=False):
    """查 DataForSEO 余额（appendix/user_data，该端点不计费）。

    ★为什么需要这个：凭据存在 ≠ 能用。2026-12-13 实测账号欠费（余额 -0.08），
      凭据完全有效、登录返回 200，但任何实际任务都会被拒。
      如果只判断「有没有填 key」，面板就会显示「可自动探测」，
      然后每次探测都失败——那比如实显示「欠费」糟得多。

    返回 {'state': ok|negative|error|nokey, 'balance': float|None, 'msg': str}
    结果按 10 分钟缓存，避免面板刷新就发一次请求。
    """
    global _BAL_CACHE
    now = time.time()
    if not force and _BAL_CACHE and now - _BAL_CACHE[0] < 600:
        return _BAL_CACHE[1]

    login, pw = perf_cred()
    if not (login and pw):
        r = {"state": "nokey", "balance": None, "msg": "缺 DataForSEO 凭据"}
        _BAL_CACHE = (now, r)
        return r
    tok = base64.b64encode(f"{login}:{pw}".encode()).decode()
    try:
        req = urllib.request.Request(
            "https://api.dataforseo.com/v3/appendix/user_data",
            headers={"Authorization": "Basic " + tok}, method="GET")
        with urllib.request.urlopen(req, timeout=20, context=CTX) as resp:
            j = json.loads(resp.read().decode("utf-8", "replace"))
        if j.get("status_code") != 20000:
            r = {"state": "error", "balance": None,
                 "msg": f"{j.get('status_code')} {j.get('status_message')}"}
        else:
            money = (j.get("tasks") or [{}])[0].get("result", [{}])[0].get("money") or {}
            bal = money.get("balance")
            if bal is None:
                r = {"state": "error", "balance": None, "msg": "返回里没有 balance"}
            elif float(bal) <= 0:
                r = {"state": "negative", "balance": float(bal),
                     "msg": f"余额 {float(bal):.2f} 美元，已欠费——实际任务会被拒，充值后即可跑"}
            else:
                r = {"state": "ok", "balance": float(bal),
                     "msg": f"余额 {float(bal):.2f} 美元"}
    except Exception as e:  # noqa: BLE001
        r = {"state": "error", "balance": None, "msg": f"{type(e).__name__}: {str(e)[:80]}"}
    _BAL_CACHE = (now, r)
    return r


_BAL_CACHE = None


def perf_watch_pages(site, limit=5):
    """要监控哪些页。站点档案 perf.watch 优先（人工指定，按给定顺序）；
    没配就自动挑：首页排最前，然后服务页（支柱层）、内容页（集群层）——路径全部来自档案，不猜。"""
    pf = site.get("perf") or {}
    w = pf.get("watch")
    if w:
        return [str(x) for x in w][: (int(limit) if limit else len(w))]
    picked, seen = [], set()
    for role in ("转化层", "支柱层", "集群层"):
        for p in (site.get("pages") or []):
            if p.get("role") == role and p.get("path") not in seen:
                seen.add(p["path"])
                picked.append(p["path"])
    picked.sort(key=lambda x: 0 if x == "/" else 1)          # 首页永远第一
    return picked[: (int(limit) if limit else 5)]


def perf_strategies(site):
    """设备策略。档案写的名字必须在数据源登记表里定义过，写错就回落手机版——不静默换口径。"""
    known = (perf_source().get("profiles") or {})
    want = ((site.get("perf") or {}).get("strategies")) or ["mobile"]
    return [x for x in want if x in known] or ["mobile"]


def _perf_auth_header():
    login, pw = perf_cred()
    tok = base64.b64encode(f"{login}:{pw}".encode("utf-8")).decode("ascii")
    return {"Authorization": "Basic " + tok, "Content-Type": "application/json", "User-Agent": UA}


def perf_digest(res):
    """把 Lighthouse 那份大 JSON 压成看板用的这一小份。
    原始结果单页 600KB 以上（含整页截图 base64），不落盘：只留分数 / 核心指标 / 能动手的机会 / 失败项 / 口径。"""
    cats = res.get("categories") or {}
    audits = res.get("audits") or {}
    scores = {}
    for cid, cv in cats.items():
        s = cv.get("score")
        scores[cid] = round(s * 100) if isinstance(s, (int, float)) else None
    metrics = {}
    for key, aid in PERF_METRICS:
        x = audits.get(aid) or {}
        metrics[key] = {"display": x.get("displayValue"), "value": x.get("numericValue"),
                        "score": x.get("score")}
    opps, fails = [], []
    for aid, x in audits.items():
        det = x.get("details") or {}
        save = det.get("overallSavingsMs")
        if det.get("type") == "opportunity" and save and save > 0:
            opps.append({"id": aid, "title": x.get("title"), "save_ms": int(round(save)),
                         "display": x.get("displayValue") or ""})
    opps.sort(key=lambda o: -o["save_ms"])
    for cid, cv in cats.items():
        for ref in (cv.get("auditRefs") or []):
            if not ref.get("weight"):
                continue
            x = audits.get(ref["id"]) or {}
            if x.get("score") == 0:
                fails.append({"cat": cid, "id": ref["id"], "title": x.get("title"),
                              "display": x.get("displayValue") or ""})
    cs = res.get("configSettings") or {}
    ff = cs.get("formFactor") or ""
    th = cs.get("throttlingMethod") or ""
    return {"scores": scores, "metrics": metrics, "opportunities": opps[:8], "failed": fails[:20],
            "lighthouse": res.get("lighthouseVersion"), "fetch_time": res.get("fetchTime"),
            "form_factor": ff, "throttling": th,
            "emulation": (("移动端" if ff == "mobile" else "桌面端") if ff else "")
                         + ("（模拟节流）" if th == "simulate" else (f"（{th}）" if th else ""))}


def perf_call(url, strategy="mobile", timeout=300):
    """调一次 Lighthouse。零依赖（urllib），失败如实返回错误，绝不编数据、绝不拿旧结果顶替。"""
    src = perf_source().get("source") or {}
    ep = src.get("endpoint") or ""
    if not ep:
        return {"ok": False, "ms": 0, "error": "数据源未登记：perf/pagespeed.json 里缺 source.endpoint"}
    if not perf_ready():
        return {"ok": False, "ms": 0,
                "error": "未配置密钥：在 config/perf-keys.json 里补 dataforseo 的 login/password"}
    prof = (perf_source().get("profiles") or {}).get(strategy) or {}
    # 这里有个坑（2026-09-23 实测踩到）：DataForSEO 收的字段值是 best_practices（下划线），
    # 但它在结果里回的是 best-practices（连字符，Lighthouse 原生的写法）。
    # 配置与看板统一用连字符（跟返回值一致，标签才对得上），只有发送这一个边界做转换。
    cats = [str(c).replace("-", "_") for c in
            (perf_source().get("categories") or ["performance"])]
    body = [{"url": url,
             "for_mobile": bool(prof.get("for_mobile", strategy == "mobile")),
             "categories": cats}]
    t0 = time.time()
    try:
        req = urllib.request.Request(ep, data=json.dumps(body).encode("utf-8"),
                                     headers=_perf_auth_header(), method="POST")
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        return {"ok": False, "ms": int((time.time() - t0) * 1000),
                "error": f"HTTP {e.code}：{detail}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "ms": int((time.time() - t0) * 1000),
                "error": f"{type(e).__name__}: {e}"}
    ms = int((time.time() - t0) * 1000)
    task = (data.get("tasks") or [{}])[0]
    if task.get("status_code") != 20000:
        return {"ok": False, "ms": ms,
                "error": f"数据源返回 {task.get('status_code')}：{task.get('status_message') or '未知原因'}"}
    res = task.get("result") or []
    if not res:
        return {"ok": False, "ms": ms, "error": "数据源返回空结果"}
    return {"ok": True, "ms": ms, "cost": data.get("cost"), "digest": perf_digest(res[0])}


def perf_load(domain):
    return jload(ddir(domain) / "perf.json", {"note": "", "runs": []}) or {"note": "", "runs": []}


def _perf_note():
    return ("页面性能台账（append-only）。每轮 = 每个监控页 × 每个设备策略各跑一次 Lighthouse。"
            "只存压缩后的摘要（分数 / 核心指标 / 优化机会 / 失败项）——原始结果单页 600KB 以上（含截图），不落盘。"
            "取数失败单独记，绝不当成 0 分，也绝不用上一轮数据顶替。")


def act_perf_probe(domain, pages=None, strategies=None, by="UI"):
    """跑一轮性能探测：监控页 × 设备策略 → 数据源（Lighthouse） → 写台账。"""
    site = site_by_domain(domain)
    if not perf_ready():
        raise ValueError("还没配性能数据源的密钥：在 config/perf-keys.json 里补 dataforseo 的 login/password")
    base = (site.get("base") or ("https://" + domain)).rstrip("/")
    paths = pages or perf_watch_pages(site)
    if not paths:
        raise ValueError("没有可监控的页面：在站点档案 pages 里登记页面，或写一条 perf.watch")
    strats = strategies or perf_strategies(site)
    todo = [(st, p, base + ("" if p == "/" else p)) for st in strats for p in paths]

    def one(item):
        st, pth, url = item
        return st, pth, url, perf_call(url, st)

    with ThreadPoolExecutor(max_workers=min(3, len(todo))) as ex:   # 重活，并发压在 3 以内
        out = list(ex.map(one, todo))

    rows = [{"path": pth, "url": url, "strategy": st, "ok": bool(r.get("ok")),
             "ms": r.get("ms"), "cost": r.get("cost"), "digest": r.get("digest"),
             "error": r.get("error", "")} for st, pth, url, r in out]
    ts = datetime.now()
    ok = [x for x in rows if x["ok"]]
    perfs = [((x["digest"] or {}).get("scores") or {}).get("performance") for x in ok]
    perfs = [p for p in perfs if p is not None]
    run = {"run_id": ts.strftime("%Y-%m-%dT%H:%M"), "ts": ts.strftime("%Y-%m-%d %H:%M"), "by": by,
           "source": "lighthouse",
           "source_label": (perf_source().get("source") or {}).get("name", "Lighthouse"),
           "pages": rows,
           "stats": {"asked": len(rows), "ok": len(ok), "failed": len(rows) - len(ok),
                     "avg_performance": round(sum(perfs) / len(perfs)) if perfs else None,
                     "best_performance": max(perfs) if perfs else None,
                     "worst_performance": min(perfs) if perfs else None,
                     "cost_usd": round(sum(x["cost"] or 0 for x in rows), 4),
                     "avg_ms": int(sum(x["ms"] or 0 for x in rows) / len(rows)) if rows else None}}
    db = perf_load(domain)
    db["note"] = _perf_note()
    db["runs"] = (db.get("runs") or []) + [run]
    if len(db["runs"]) > 120:
        db["runs"] = db["runs"][-120:]
    jdump(ddir(domain) / "perf.json", db)
    st = run["stats"]
    msg = f"性能探测完成：{st['ok']}/{st['asked']} 个页面跑成功"
    if st["failed"]:
        msg += f"，{st['failed']} 个失败（失败不等于分数差，需重跑）"
    if st["avg_performance"] is not None:
        msg += f" · 性能分 {st['avg_performance']}（最差 {st['worst_performance']}）"
    return {"run": run, "count": len(rows), "failed": st["failed"], "message": msg}


def _perf_level(key, value, budget):
    """按数据源登记表里的阈值给一档：good / warn / poor / none（测不到）。"""
    m = ((budget or {}).get("metrics") or {}).get(key) or {}
    g, p = m.get("good"), m.get("poor")
    if value is None or g is None:
        return "none"
    if value <= g:
        return "good"
    if p is not None and value > p:
        return "poor"
    return "warn"


def _perf_fmt(key, value):
    """指标显示口径：时间类按秒/毫秒自适应，CLS 三位小数。缺值返回空串——不编数字。"""
    if value is None:
        return ""
    if key == "cls":
        return (f"{value:.3f}".rstrip("0").rstrip(".") or "0")
    if value >= 1000:
        return f"{value / 1000:.1f}s"
    return f"{int(round(value))}ms"


def perf_report(domain, site):
    """性能全景：UI 与终端读同一份。分数走 Lighthouse 口径，达标线读数据源登记表。"""
    src = perf_source()
    budget = src.get("budget") or {}
    db = perf_load(domain)
    runs = db.get("runs") or []
    strats = perf_strategies(site)
    out = {"ready": perf_ready(), "source": src.get("source") or {}, "budget": budget,
           "category_labels": src.get("category_labels") or {}, "caveats": src.get("caveats") or {},
           "watch": perf_watch_pages(site), "strategies": strats,
           "runs_count": len(runs), "pages": [], "trend": [], "attention": [],
           "last_run": None, "by": "", "cost_total": 0.0, "failed": 0,
           "avg_performance": None, "worst": None, "best": None,
           "key_hint": _perf_key_hint()}
    if not runs:
        return out
    last = runs[-1]
    stats = last.get("stats") or {}
    out["last_run"] = last.get("ts")
    out["by"] = last.get("by", "")
    out["cost_total"] = round(sum(((r.get("stats") or {}).get("cost_usd") or 0) for r in runs), 4)
    out["avg_performance"] = stats.get("avg_performance")
    out["worst"] = stats.get("worst_performance")
    out["best"] = stats.get("best_performance")
    out["failed"] = stats.get("failed") or 0

    prev = {}
    if len(runs) >= 2:
        for x in (runs[-2].get("pages") or []):
            prev[(x.get("path"), x.get("strategy"))] = x
    for x in (last.get("pages") or []):
        d = x.get("digest") or {}
        row = {"path": x["path"], "url": x["url"], "strategy": x["strategy"], "ok": x["ok"],
               "ms": x.get("ms"), "error": x.get("error", ""), "emulation": d.get("emulation", ""),
               "scores": d.get("scores") or {}, "metrics": d.get("metrics") or {},
               "opportunities": d.get("opportunities") or [], "failed": d.get("failed") or [],
               "delta": {}, "prev_scores": {}}
        p = prev.get((x.get("path"), x.get("strategy")))
        if p and p.get("ok") and x["ok"]:
            pd = p.get("digest") or {}
            row["prev_scores"] = pd.get("scores") or {}
            for k, v in row["scores"].items():
                pv = (pd.get("scores") or {}).get(k)
                if isinstance(v, int) and isinstance(pv, int):
                    row["delta"][k] = v - pv
        out["pages"].append(row)

    main = strats[0] if strats else "mobile"
    for r in runs:
        for x in (r.get("pages") or []):
            if x.get("path") == "/" and x.get("strategy") == main and x.get("ok"):
                s = ((x.get("digest") or {}).get("scores") or {}).get("performance")
                if s is not None:
                    out["trend"].append({"ts": r.get("ts"), "score": s, "by": r.get("by", "")})

    agg = {}
    for row in out["pages"]:
        if not row["ok"]:
            continue
        for o in row["opportunities"]:
            a = agg.setdefault(o["id"], {"id": o["id"], "title": o["title"], "pages": [],
                                         "saves": [], "display": o.get("display") or ""})
            if row["path"] not in a["pages"]:
                a["pages"].append(row["path"])
            a["saves"].append(o["save_ms"])
    for a in agg.values():
        saves = a.pop("saves") or [0]
        # 报「页均」而不是「最大」：一个页面的极端值（比如某次冷启动响应 10 秒）
        # 不该被读成「每页都能省这么多」。最大值单列，想追极端值的人看得到。
        a["save_ms"] = int(round(sum(saves) / len(saves)))
        a["save_max_ms"] = max(saves)
        a["save_min_ms"] = min(saves)
    out["attention"] = sorted(agg.values(), key=lambda a: -a["save_ms"])[:6]
    return out


def _perf_key_hint():
    login, pw = perf_cred()
    if not (login and pw):
        return ""
    return login[:3] + "…" + login[-3:] if len(login) > 8 else "已配置"


def print_perf_report(site, pr, domain="", today=None):
    d = domain or site.get("domain", "")
    src = pr.get("source") or {}
    print(f"\n■ {site.get('name')}（{d}）· 页面性能 · {today or TODAY}")
    print(f"  数据来源：{src.get('name', '—')}"
          + (f"（{src.get('engine', '')} {src.get('engine_version_seen', '')}）" if src.get("engine") else ""))
    if not pr.get("ready"):
        print("  ⚠ 还没有数据源密钥 —— 在 config/perf-keys.json 里补 dataforseo 的 login/password")
    if not pr.get("last_run"):
        print(f"  还没有性能数据。跑一次：gp.py perf probe --site {d}")
        return
    labels = pr.get("category_labels") or {}
    print(f"\n  最新一轮 {pr['last_run']}（{pr.get('by', '')}）· 台账 {pr['runs_count']} 轮"
          f" · 性能分均值 {pr.get('avg_performance')}（最差 {pr.get('worst')} / 最好 {pr.get('best')}）")
    print(f"  监控页 {len(pr.get('watch') or [])} 个 · 策略 {'、'.join(pr.get('strategies') or [])}")
    for row in pr.get("pages") or []:
        if not row["ok"]:
            print(f"    ✗ {row['path']:<34} {row['strategy']:<7} 取数失败：{row['error']}")
            continue
        sc = "  ".join(f"{labels.get(k, k)} {v}" for k, v in row["scores"].items() if v is not None)
        dp = (row.get("delta") or {}).get("performance")
        mark = "" if dp is None else (f"（{'%+d' % dp}）" if dp else "（±0）")
        print(f"    {row['path']:<34} {row['strategy']:<7} {sc} {mark}")
        ms = row.get("metrics") or {}
        bits = []
        for key in ("lcp", "cls", "tbt", "ttfb"):
            m = ms.get(key) or {}
            txt = _perf_fmt(key, m.get("value"))
            if not txt:
                continue
            lv = _perf_level(key, m.get("value"), pr.get("budget"))
            mark = "" if lv == "good" else (" ✗" if lv == "poor" else " ⚠")
            bits.append(f"{key.upper()} {txt}{mark}")
        if bits:
            print("        " + " · ".join(bits))
    if pr.get("attention"):
        print("\n  最该动手的（按页均可省时间排）：")
        for a in pr["attention"]:
            mx = a.get("save_max_ms") or 0
            extra = f"，最多 {mx}ms" if mx > a["save_ms"] * 1.5 else ""
            print(f"    页均可省 {a['save_ms']}ms{extra}　{a['title']}（影响 {len(a['pages'])} 个页）")
    if pr.get("failed"):
        print(f"  ⚠ 本轮 {pr['failed']} 个页面取数失败：那是没拿到数据，不等于分数为 0，需重跑")


def print_perf_scope(domain, site, pr):
    """监控范围与达标线——终端版，与看板上读的是同一份配置"""
    print(f"\n■ {site.get('name')}（{domain}）· 性能监控范围 · {TODAY}")
    auto = not ((site.get("perf") or {}).get("watch"))
    print(f"  监控页（{'站点档案 perf.watch 指定' if not auto else '自动挑：首页 + 服务页 + 内容页'}）：")
    for p in pr["watch"]:
        print(f"    {p}")
    print(f"  设备策略：{'、'.join(pr['strategies'])}")
    b = pr.get("budget") or {}
    print(f"\n  分数档位：≥ {b.get('score_good', 90)} 好 · < {b.get('score_warn', 50)} 差（中间为待改进）")
    for k, m in (b.get("metrics") or {}).items():
        print(f"    {m.get('label', k):<18} 好 ≤ {m.get('good')}{m.get('unit', '')}"
              f" · 差 > {m.get('poor')}{m.get('unit', '')}")
    print("\n  改监控范围：站点档案的 perf.watch　|　改达标线：perf/pagespeed.json 的 budget")


def perf_cmd(a):
    if a.action == "probe":
        pages = [x.strip() for x in (a.pages or "").split(",") if x.strip()] or None
        strats = [x.strip() for x in (a.strategies or "").split(",") if x.strip()] or None
        r = act_perf_probe(a.site, pages, strats, by="CLI")
        print("✓ " + r["message"])
        site = site_by_domain(a.site)
        print_perf_report(site, perf_report(a.site, site), a.site)
        return
    site = site_by_domain(a.site)
    pr = perf_report(a.site, site)
    if a.action == "pages":
        print_perf_scope(a.site, site, pr)
        return
    print_perf_report(site, pr, a.site)


# ---------------------------------------------------------------- 关键词排名（Google + Bing + 百度 SERP）
# 口径（写在代码里是因为它们是引擎的事实，不是偏好）：
#   Google / Bing 都走 live 端点同步返回；百度没有 live 端点——打了会报 "Invalid Field: 'location_name'"
#   这种跟请求体无关的假错误（2026-09-26 实测），必须走 task_post → task_get 轮询。
#   语言代码：Google 用连字符 zh-cn，百度用下划线 zh_CN，Bing 用连字符 zh-cn（2026-09-27 实测）。
#   地区：Google/Bing 都填美国 2840（客户在海外）；百度固定中国 2156。
#     Bing 的地区库其实是全量的（2026-09-27 实测：英 2826 / 德 2276 / 中 2156 都正常返回）——
#     之前记录的「Bing 不收中国 2156 报 40102」是把 40102（No Search Results，该词在该区没结果）
#     误读成了地区拒绝。口径仍定美国区，理由是买方在海外，不是接口限制。
#   深度：Google/百度可查前 100 名；Bing 的 live 端点实测硬性只回 20 条 organic
#     （depth 给 200 也只回 20）——Bing 侧的「未见」= 前 20 没见，与另两家不同口径，UI 与报告都要写明。
SERP_LOC = {"google": 2840, "bing": 2840, "baidu": 2156}
SERP_ENGINES = ("google", "bing", "baidu")   # 全部统计口径都用这个顺序，别再散写元组
SERP_PENDING = (20100, 40601, 40602)         # 进行中 / 尚未就绪 / 排队中——轮询时都要放行


def serp_keywords(site):
    """要监控的词。站点档案 serp.keywords：字符串或 {kw, note} 都收，统一成 dict。"""
    out = []
    for x in ((site.get("serp") or {}).get("keywords") or []):
        if isinstance(x, str):
            out.append({"kw": x.strip(), "note": ""})
        elif isinstance(x, dict) and x.get("kw"):
            out.append({"kw": str(x["kw"]).strip(), "note": str(x.get("note", ""))})
    seen, dedup = set(), []
    for x in out:
        if x["kw"] and x["kw"] not in seen:
            seen.add(x["kw"])
            dedup.append(x)
    return dedup


def serp_load(domain):
    return jload(ddir(domain) / "serp.json", {"note": "", "runs": []}) or {"note": "", "runs": []}


def _serp_note():
    return ("关键词排名台账（append-only）。每轮 = 每个关键词 × Google/Bing/百度 各查一次自然排名。"
            "Google=美国区（客户在海外）、关键词含中文自动切中文，查前 100 名；"
            "Bing=美国区（地区库全量支持，口径定为买方所在的美国），只查前 20 名（live 接口硬限制）；"
            "百度=中国区简中，查前 100 名。"
            "「未见」是正常取到了但没命中；「取数异常」是接口侧没返回结果——两者必须分开，异常不算没排名。"
            "排名是采样点不是连续值，与人工翻页可能有 ±几名差异；看趋势不看单次。")


def _serp_organic(payload):
    result = ((payload.get("tasks") or [{}])[0].get("result") or [{}])
    items = (result[0].get("items") if result else []) or []
    return [i for i in items if i.get("type") == "organic"]


def _serp_find(items, domain):
    d = domain.lower()
    for it in items:
        dom = (it.get("domain") or "").lower()
        if dom == d or dom.endswith("." + d):
            rank = it.get("rank_absolute") or 0
            return {"rank": rank, "page": (rank + 9) // 10,
                    "title": (it.get("title") or "")[:80]}
    return None


def _serp_google(kw, domain, timeout=120):
    """Google live 端点。关键词含中文自动切中文结果——中文词按英语区查出来的排名不可信。"""
    lang = "zh-cn" if re.search(r"[\u4e00-\u9fff]", kw) else "en"
    body = [{"keyword": kw, "location_code": SERP_LOC["google"],
             "language_code": lang, "depth": 100}]
    req = urllib.request.Request(
        "https://api.dataforseo.com/v3/serp/google/organic/live/regular",
        data=json.dumps(body).encode("utf-8"), headers=_perf_auth_header(), method="POST")
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        p = json.loads(r.read().decode("utf-8", "replace"))
    return {"items": _serp_organic(p), "cost": (p.get("tasks") or [{}])[0].get("cost") or 0.0}


def _serp_bing(kw, domain, timeout=120):
    """Bing live 端点（与 Google 同款，2026-09-27 实测通过）。三个引擎里最省事的：
    收连字符 zh-cn、收 location_code（地区库全量支持——英 2826/德 2276/中 2156 实测都通；
    40102 只是「该词在该区无结果」的偶发状态，不是地区拒绝），
    且无论 depth 给多少，organic 最多回 20 条。所以 Bing 的「未见」= 前 20 没见。"""
    lang = "zh-cn" if re.search(r"[\u4e00-\u9fff]", kw) else "en"
    body = [{"keyword": kw, "location_code": SERP_LOC["bing"],
             "language_code": lang, "depth": 100}]
    req = urllib.request.Request(
        "https://api.dataforseo.com/v3/serp/bing/organic/live/regular",
        data=json.dumps(body).encode("utf-8"), headers=_perf_auth_header(), method="POST")
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        p = json.loads(r.read().decode("utf-8", "replace"))
    return {"items": _serp_organic(p), "cost": (p.get("tasks") or [{}])[0].get("cost") or 0.0}


def _serp_baidu_submit(kw):
    """百度 Standard：提交任务拿 id。真正的取数在 _serp_baidu_poll——
    批量提交、统一轮询，总时长=最慢的词，而不是逐词串行求和（第一版逐词轮询，8 个词最坏 16 分钟，已改）。"""
    body = [{"keyword": kw, "location_code": SERP_LOC["baidu"],
             "language_code": "zh_CN", "depth": 100}]
    req = urllib.request.Request(
        "https://api.dataforseo.com/v3/serp/baidu/organic/task_post",
        data=json.dumps(body).encode("utf-8"), headers=_perf_auth_header(), method="POST")
    with urllib.request.urlopen(req, timeout=60, context=CTX) as r:
        resp = json.loads(r.read().decode("utf-8", "replace"))
    task_id = ((resp.get("tasks") or [{}])[0].get("id"))
    if not task_id:
        raise RuntimeError(f"task_post 未返回任务 id：{resp.get('status_message')}")
    return task_id


def _serp_baidu_poll(task_id, tries=60, gap=5):
    """轮询一个百度任务到完成。返回 {"items": [...], "cost": float}。"""
    H = {k: v for k, v in _perf_auth_header().items() if k == "Authorization"}
    for _ in range(tries):
        time.sleep(gap)
        req = urllib.request.Request(
            f"https://api.dataforseo.com/v3/serp/baidu/organic/task_get/regular/{task_id}",
            headers=H)
        with urllib.request.urlopen(req, timeout=60, context=CTX) as r:
            t = json.loads(r.read().decode("utf-8", "replace"))
        task = (t.get("tasks") or [{}])[0]
        code = task.get("status_code")
        if code == 20000:
            return {"items": _serp_organic(task), "cost": task.get("cost") or 0.0}
        if code not in SERP_PENDING:
            raise RuntimeError(f"百度任务失败：{code} {task.get('status_message')}")
    raise RuntimeError(f"百度任务 {tries * gap} 秒内未完成（队列积压，稍后重跑这一轮即可）")


def act_serp_probe(domain, kws=None, by="UI"):
    """跑一轮排名探测：每个关键词 × Google/百度。Google 并发 3；百度先批量提交再统一轮询。"""
    site = site_by_domain(domain)
    if not perf_ready():
        raise ValueError("还没配数据源密钥：config/perf-keys.json 缺 dataforseo 的 login/password")
    words = serp_keywords(site)
    if kws:
        want = {w.strip() for w in kws if w.strip()}
        words = [w for w in words if w["kw"] in want] or [{"kw": k, "note": ""} for k in sorted(want)]
    if not words:
        raise ValueError("没有要监控的词：在站点档案加 serp.keywords（一行一个词或 {kw, note}）")

    # Google / Bing：两个 live 端点同批并发 3（一个词一次调用，各十来秒）。
    # 异常按词捕获记 error，不让单个词的失败炸掉整轮探测。
    def _live(fn, tag):
        out = {}

        def go(kw):
            try:
                return ("ok", fn(kw, domain))
            except Exception as e:  # noqa: BLE001
                return ("err", f"{tag}取数失败：{e}")

        with ThreadPoolExecutor(max_workers=min(3, len(words))) as ex:
            kws = [w["kw"] for w in words]
            for kw, r in zip(kws, ex.map(go, kws)):
                out[kw] = r
        return out

    glive = _live(_serp_google, "Google")
    blive = _live(_serp_bing, "Bing")
    # 百度：批量提交 → 统一轮询（总时长 = 最慢的词，不是逐词求和）
    bres, berr = {}, {}
    try:
        ids = {w["kw"]: _serp_baidu_submit(w["kw"]) for w in words}
    except Exception as e:  # noqa: BLE001    提交失败按词没执行处理
        for w in words:
            berr[w["kw"]] = f"提交失败：{e}"
        ids = {}
    pending = dict(ids)
    deadline = time.time() + 420          # 全局上限 7 分钟：到点没出的一律记「超时未完成」，不无限等
    while pending and time.time() < deadline:
        done_ids = []
        for kw, tid in pending.items():
            try:
                bres[kw] = _serp_baidu_poll(tid, tries=1, gap=0)
                done_ids.append(kw)
            except RuntimeError as e:
                if "未完成" in str(e):        # 单次未就绪：留在 pending 下轮再查
                    continue
                berr[kw] = str(e)             # 真失败：记录，不再轮询
                done_ids.append(kw)
        for kw in done_ids:
            pending.pop(kw, None)
        if pending:
            time.sleep(5)
    for kw in pending:
        berr[kw] = "百度任务超时未完成"

    rows = []
    for w in words:
        kw = w["kw"]
        eng = {}
        for eid in SERP_ENGINES:
            if eid in ("google", "bing"):          # live 端点：结果/异常都在 _live 的返回里
                kind, val = (glive if eid == "google" else blive).get(kw) or ("err", "未执行")
                if kind == "ok":
                    hit = _serp_find(val["items"], domain)
                    eng[eid] = {"ok": True, "n_items": len(val["items"]),
                                "cost": val.get("cost") or 0.0, **(hit or {})}
                else:
                    eng[eid] = {"ok": False, "error": val, "cost": 0.0}
            else:                                   # baidu：队列轮询的结果
                res = bres.get(kw)
                if res is None:
                    eng[eid] = {"ok": False, "error": berr.get(kw, "未执行"), "cost": 0.0}
                else:
                    hit = _serp_find(res["items"], domain)
                    eng[eid] = {"ok": True, "n_items": len(res["items"]),
                                "cost": res.get("cost") or 0.0, **(hit or {})}
        rows.append({"kw": kw, "note": w["note"], "engines": eng})

    def cnt(eid, lo, hi=None):
        n = 0
        for r in rows:
            e = r["engines"][eid]
            if e.get("ok") and e.get("rank") and lo <= e["rank"] <= (hi or 100):
                n += 1
        return n

    ts = datetime.now()
    # 异常 = 没取到数据 或 取到了 0 条结果（后者同样不可信）；只有正常取到结果才算「未见」
    _ab = lambda e: sum(1 for r in rows if not r["engines"][e].get("ok") or not r["engines"][e].get("n_items"))
    _un = lambda e: sum(1 for r in rows if r["engines"][e].get("ok") and r["engines"][e].get("n_items")
                        and not r["engines"][e].get("rank"))
    stats = {"asked": len(rows), "engines": list(SERP_ENGINES),
             "abnormal": {e: _ab(e) for e in SERP_ENGINES},
             "top10": {e: cnt(e, 1, 10) for e in SERP_ENGINES},
             "top30": {e: cnt(e, 11, 30) for e in SERP_ENGINES},
             "top100": {e: cnt(e, 31, 100) for e in SERP_ENGINES},
             "unseen": {e: _un(e) for e in SERP_ENGINES},
             "cost_usd": round(sum(r["engines"][e].get("cost") or 0
                                   for r in rows for e in SERP_ENGINES), 4)}
    run = {"run_id": ts.strftime("%Y-%m-%dT%H:%M"), "ts": ts.strftime("%Y-%m-%d %H:%M"), "by": by,
           "source": "dataforseo-serp", "keywords": rows, "stats": stats}
    db = serp_load(domain)
    db["note"] = _serp_note()
    db["runs"] = (db.get("runs") or []) + [run]
    if len(db["runs"]) > 120:
        db["runs"] = db["runs"][-120:]
    jdump(ddir(domain) / "serp.json", db)
    ok_n = stats["asked"] * len(SERP_ENGINES) - sum(stats["abnormal"].values())
    msg = f"排名探测完成：{ok_n}/{stats['asked'] * len(SERP_ENGINES)} 次（关键词×引擎）查成功"
    hit = sum(stats["top10"].values()) + sum(stats["top30"].values()) + sum(stats["top100"].values())
    if hit:
        msg += f" · 进前 100 的词×引擎 {hit} 处（前10 {sum(stats['top10'].values())}）"
    if sum(stats["abnormal"].values()):
        msg += f" · {sum(stats['abnormal'].values())} 次取数异常（不等于没排名，需重跑）"
    return {"run": run, "message": msg}


def _latest_snapshot(domain):
    return jload(ddir(domain) / "latest.json", {}) or {}


def act_serp_suggest(domain, market=None, max_pages=8, per_page=3, cap_market=12, by="UI"):
    """自动配词（多页逻辑）：拿审计快照里的页面清单（首页 + 支柱/集群页，最多 max_pages 页），
    每页让 LLM 按该页 title/h1 的业务主题提 per_page 个词，按市场出语言（cn=简中、intl=英文），
    跨页去重、剔除已在监控表里的词，每个市场封顶 cap_market 个。
    只出建议不写档案——UI 勾选确认后走 act_serp_suggest_apply 落库。"""
    site = site_by_domain(domain)
    snap = _latest_snapshot(domain)
    pages = [p for p in (snap.get("pages") or []) if p.get("status") == 200 and (p.get("title") or p.get("h1"))]
    if not pages:
        raise ValueError("还没有审计快照（或快照里没有可用页面）：先跑一次「站点审计」再来配词")
    # 排序：转化层优先，其次支柱层，再集群层——重要的页面先分到配额
    role_rank = {"转化层": 0, "支柱层": 1, "集群层": 2}
    pages.sort(key=lambda p: (role_rank.get(p.get("role", "集群层"), 3), p.get("path", "")))
    pages = pages[:int(max_pages)]

    rows = {e["id"]: e for e in ai_engine_rows(site)}
    eng = rows.get("deepseek")
    if not eng or eng.get("status") != "ready":
        raise ValueError("自动配词用 DeepSeek 出主意，但 DeepSeek 还没配密钥（config/ai-keys.json）")
    style = ai_engines().get("ask_style") or {}
    keys = ai_keys()
    existing = [w["kw"] for w in serp_keywords(site)]
    mids = [market] if market else list(site.get("markets") or [])
    lang_map = {"cn": "简体中文", "intl": "英文"}

    groups = []
    for mid in mids:
        lang = lang_map.get(_market_lang(mid), _market_lang(mid))
        page_desc = "\n".join(
            f"- {p.get('path','/')}｜role={p.get('role','')}｜title={(p.get('title') or '')[:80]}｜h1={(p.get('h1') or '')[:60]}"
            for p in pages)
        prompt = (
            f"你是 SEO 关键词策划。下面是一个网站（{site.get('base')}，品牌 {site.get('brand',{}).get('en') or site.get('name')}）"
            f"的 {len(pages)} 个页面。为「{mid}」市场挑选值得长期监控排名的搜索关键词，输出{lang}词。\n"
            f"规则：\n"
            f"1. 每个页面提最多 {per_page} 个词，词必须来自该页 title/h1 表达的业务主题，不要发明页面里没有的业务；\n"
            f"2. 词型混合：服务/产品词 + 长尾问句（如 how to / 什么是）+ 比较判断词（如 xx vs yy / 哪个好），别全是同一种；\n"
            f"3. 不要纯品牌词（品牌词自己搜就是第一），不要带「最佳/最好/Best」这类堆砌词；\n"
            f"4. 这些词已在监控表里，不要重复提：{'、'.join(existing) if existing else '（空）'}；\n"
            f"5. 只输出 JSON 数组，别输出任何其他文字：[{{\"page\":\"页面路径\",\"kw\":\"关键词\",\"note\":\"≤12字的挑选理由\"}}]，最多 {cap_market} 条。")
        r = ai_ask(eng, keys.get("deepseek", ""), prompt, style)
        if not r.get("ok"):
            raise ValueError(f"LLM 调用失败：{r.get('error', '空回答')}")
        raw = r.get("text", "")
        mobj = re.search(r"\[[\s\S]*\]", raw)
        if not mobj:
            raise ValueError("LLM 没按格式输出 JSON，重试一次通常就好")
        try:
            items = json.loads(mobj.group(0))
        except json.JSONDecodeError:
            raise ValueError("LLM 输出的 JSON 解析失败，重试一次通常就好")
        kept, seen = [], set()
        for it in items if isinstance(items, list) else []:
            kw = str((it or {}).get("kw", "")).strip()
            note = str((it or {}).get("note", "")).strip()
            page = str((it or {}).get("page", "")).strip()
            if not kw or kw in seen or kw in existing:
                continue
            seen.add(kw)
            kept.append({"page": page, "kw": kw, "note": note})
            if len(kept) >= int(cap_market):
                break
        groups.append({"market": mid, "items": kept})
    return {"groups": groups, "pages_used": len(pages), "existing_count": len(existing)}


def act_serp_suggest_apply(domain, kws, by="UI"):
    """把确认过的建议词写进站点档案 serp.keywords（note 前缀记来源页面），与已有词去重。"""
    site = site_by_domain(domain)
    f = SITES_DIR / f"{domain}.json"
    cur = site.get("serp") or {}
    have = {w["kw"] for w in serp_keywords(site)}
    added = []
    for it in (kws or []):
        kw = str((it or {}).get("kw", "")).strip()
        if not kw or kw in have:
            continue
        page = str((it or {}).get("page", "")).strip()
        note = str((it or {}).get("note", "")).strip()
        have.add(kw)
        added.append({"kw": kw, "note": ("自动配词·" + page + ("｜" + note if note else "")) if page else (note or "自动配词")})
    if not added:
        return {"ok": True, "added": 0, "message": "没有新增词（全部与现有监控词重复）"}
    cur["keywords"] = (cur.get("keywords") or []) + added
    site["serp"] = cur
    jdump(f, site)
    return {"ok": True, "added": len(added), "kws": [a["kw"] for a in added],
            "message": f"已加入 {len(added)} 个监控词：{'、'.join(a['kw'] for a in added)}"}


# ---------------------------------------------------------------- Fan-out 扩词（种子词 → 意图模板变体）
# 借鉴 AI 可见性追踪工具（LLMrefs 等）的通用机制：一个种子词在真实用户嘴里不会只以原样出现——
# 搜索框和 AI 对话都会按固定意图散开：怎么选 / 哪家好 / 替代品 / 对比 / 价位。
# 这里刻意用纯模板、不调 LLM：结果可预期、零成本、每次扩出来的词一样（可复现、可成批回滚）。
# 两个消费方共用一套核心：
#   serp 路 → 变体写进站点档案 serp.keywords（每轮排名探测开始查它们）；
#   ai 路   → 变体写进 questions[market]（每轮 AI 探测开始问它们）。
# 注意：ai 路的模板刻意不含品牌名——品牌问法测「认不认识你」，品类问法测「推不推荐你」，
# 模板出来的全是品类型（_qtype_of 会自动判为 category），混不进品牌统计。
FANOUT_TPL = {
    "serp": {
        "en": ["best {k}", "{k} alternatives", "how to {k}", "{k} comparison", "{k} pricing"],
        "zh": ["{k}哪家好", "{k}怎么选", "{k}怎么样", "{k}对比", "{k}一般什么价位"],
    },
    "ai": {
        "en": ["What are the best {k}?",
               "Who are the top {k} providers or companies?",
               "Any recommendations for {k}?",
               "Are there good alternatives to the well-known {k} options?",
               "How much does {k} usually cost?"],
        "zh": ["有哪些好的{k}？",
               "值得推荐的{k}有哪些？",
               "有什么{k}可以推荐吗？",
               "常见的{k}之外还有哪些替代选择？",
               "{k}一般什么价位？"],
    },
}


def _fanout_lang(seed):
    return "zh" if re.search(r"[\u4e00-\u9fff]", seed) else "en"


def fanout_variants(seed, kind="serp"):
    """一个种子词 → 模板变体。返回 [{variant, tpl}]，保序去重；中英按种子词自动分路。"""
    k = (seed or "").strip()
    if not k:
        return []
    out, seen = [], set()
    for tpl in FANOUT_TPL.get(kind, {}).get(_fanout_lang(k), []):
        v = tpl.replace("{k}", k).strip()
        if v and v not in seen:
            seen.add(v)
            out.append({"variant": v, "tpl": tpl})
    return out


def act_serp_fanout(domain, seeds=None, by="UI"):
    """排名监控的 fan-out：默认拿现有监控词当种子，每词按意图模板扩 5 个变体，
    剔除已在监控表里的，按种子分组返回。只出建议不写档案——确认后走
    act_serp_suggest_apply 落库（note 记模板与种子，日后可按「fanout·」前缀成批认出与回滚）。"""
    site = site_by_domain(domain)
    have = {w["kw"] for w in serp_keywords(site)}
    seed_list = [s.strip() for s in (seeds or []) if s.strip()] or [w["kw"] for w in serp_keywords(site)]
    if not seed_list:
        raise ValueError("没有种子词：先在站点档案配 serp.keywords，或显式传 seeds")
    groups, total = [], 0
    for seed in seed_list:
        items = []
        for v in fanout_variants(seed, "serp"):
            if v["variant"] in have:
                continue
            have.add(v["variant"])
            items.append({"kw": v["variant"], "note": f"fanout·{v['tpl']}·种子「{seed}」"})
            total += 1
        if items:
            groups.append({"market": f"种子「{seed}」", "items": items})
    return {"groups": groups, "seeds": seed_list, "new_count": total}


def act_ai_fanout(domain, market=None, seeds=None, by="UI"):
    """AI 问法的 fan-out：给业务主题种子词（如「AI SEO 工具」），按问法模板扩成品类问法，
    按市场分语言、与该市场现有问法去重。只出建议不写档案——确认后走 act_ai_fanout_apply。"""
    site = site_by_domain(domain)
    mids = [market] if market else list(site.get("markets") or [])
    if not mids:
        raise ValueError("站点还没配市场：先在站点档案 markets 里写")
    seed_list = [s.strip() for s in (seeds or []) if s.strip()]
    if not seed_list:
        raise ValueError("fan-out 要给种子词（业务主题，如 'AI SEO 工具' / 'AMR robots'）：传 seeds")
    cur = site.get("questions") or {}
    groups, total = [], 0
    for mid in mids:
        have = {q.strip() for q in (cur.get(mid) or [])}
        items = []
        for seed in seed_list:
            for v in fanout_variants(seed, "ai"):
                if v["variant"] in have:
                    continue
                have.add(v["variant"])
                items.append({"kw": v["variant"], "note": f"fanout·{v['tpl']}·种子「{seed}」"})
                total += 1
        if items:
            groups.append({"market": mid, "items": items})
    return {"groups": groups, "seeds": seed_list, "markets": mids, "new_count": total}


def act_ai_fanout_apply(domain, market, questions, by="UI"):
    """把确认过的 fan-out 问法写进站点档案 questions[market]，与现有问法去重。"""
    site = site_by_domain(domain)
    if not market:
        raise ValueError("要指定写入哪个市场（market）")
    f = SITES_DIR / f"{domain}.json"
    cur = site.get("questions") or {}
    have = {q.strip() for q in (cur.get(market) or [])}
    added = []
    for q in (questions or []):
        s = str(q or "").strip()
        if s and s not in have:
            have.add(s)
            added.append(s)
    if not added:
        return {"ok": True, "added": 0, "message": "没有新增问法（全部与现有问法重复）"}
    cur[market] = (cur.get(market) or []) + added
    site["questions"] = cur
    jdump(f, site)
    return {"ok": True, "added": len(added),
            "message": f"已给 {market} 市场加 {len(added)} 条问法，下一轮 AI 探测开始生效"}


def _serp_tier(hit):
    """徽章档位：top10 / top30 / top100 / unseen / error。异常与未见是两回事——
    没取到数据（接口失败）和取到 0 条结果（同样不可信，可能是校验码）都算 error，
    只有「正常取到了一批结果且没有你」才是 unseen。"""
    if not hit.get("ok"):
        return "error"
    if not hit.get("n_items"):
        return "error"
    r = hit.get("rank")
    if not r:
        return "unseen"
    if r <= 10:
        return "top10"
    if r <= 30:
        return "top30"
    return "top100" if r <= 100 else "unseen"


def serp_report(domain, site):
    """排名全景：UI 与终端读同一份。含与上一轮的 delta、每词×引擎的最近趋势。"""
    db = serp_load(domain)
    runs = db.get("runs") or []
    kws = serp_keywords(site)
    out = {"ready": perf_ready(), "keywords": kws, "runs_count": len(runs),
           "last_run": None, "by": "", "cost_total": 0.0,
           "summary": {}, "rows": [], "trend_ready": False,
           "note": db.get("note", ""), "caveats": {
               "sample": "排名是**采样点**：同一关键词不同地区、不同时间的结果本来就会差几位，看趋势不看单次。",
               "diff": "DataForSEO 与自己手工翻页可能差 ±几名（数据中心位置不同），以它的口径为准才能比出趋势。",
               "not_field": "这里查的是自然排名（organic），不含广告位；广告位在自然结果前面不代表你被压下去了。",
               "bing_depth": "Bing 只查**前 20 名**（live 接口硬限制，实测 depth 给 200 也只回 20 条）。"
                             "所以 Bing 侧的「未见」= 前 20 没见，跟 Google/百度的前 100 不是同一口径，别直接横比。",
               "no_fake": "「取数异常」是没拿到数据，**不等于没排名**；连续异常才需要查密钥与余额。"},
           }
    if not runs:
        return out
    last, prev = runs[-1], (runs[-2] if len(runs) >= 2 else None)
    out["last_run"] = last.get("ts")
    out["by"] = last.get("by", "")
    out["cost_total"] = round(sum(((r.get("stats") or {}).get("cost_usd") or 0) for r in runs), 4)
    out["summary"] = last.get("stats") or {}
    prev_map = {}
    if prev:
        for x in (prev.get("keywords") or []):
            prev_map[x.get("kw")] = x.get("engines") or {}
    trend_map = {}
    for r in runs[-12:]:
        for x in (r.get("keywords") or []):
            for e, v in (x.get("engines") or {}).items():
                trend_map.setdefault(x.get("kw"), {}).setdefault(e, []).append(
                    v.get("rank") if (v.get("ok") and v.get("rank")) else None)
    for x in (last.get("keywords") or []):
        eng_rows, prev_eng = {}, prev_map.get(x.get("kw")) or {}
        for e, v in (x.get("engines") or {}).items():
            pv = prev_eng.get(e) or {}
            delta = None
            if v.get("ok") and v.get("rank") and pv.get("ok") and pv.get("rank"):
                delta = pv["rank"] - v["rank"]            # 正数 = 名次前进
            elif v.get("ok") and v.get("rank") and pv.get("ok") and not pv.get("rank"):
                delta = "new"                              # 上轮未见、这轮进榜
            elif v.get("ok") and not v.get("rank") and pv.get("ok") and pv.get("rank"):
                delta = "lost"                             # 上轮还在、这轮跌出
            eng_rows[e] = {"ok": v.get("ok"), "rank": v.get("rank"), "page": v.get("page"),
                           "title": v.get("title", ""), "error": v.get("error", ""), "delta": delta,
                           "tier": _serp_tier(v), "n_items": v.get("n_items")}
        out["rows"].append({"kw": x.get("kw"), "note": x.get("note", ""), "engines": eng_rows,
                            "trend": trend_map.get(x.get("kw"), {})})
    out["trend_ready"] = len(runs) >= 2
    return out


def print_serp_report(site, sr, domain="", today=None):
    print(f"\n■ {site.get('name')}（{domain}）· 关键词排名 · {today or TODAY}")
    if not sr.get("last_run"):
        print("  还没有探测记录。" + ("" if sr.get("keywords") else "（站点档案里也没配 serp.keywords）"))
        return
    s = sr.get("summary") or {}
    print(f"  最近一轮 {sr.get('last_run')}（{sr.get('by', '')}）· 台账 {sr['runs_count']} 轮 · 累计 ${sr.get('cost_total', 0)}")
    print(f"  {'':<10}{'Google':<12}{'Bing(前20)':<14}{'百度'}")
    for name, e in (("前 10", "top10"), ("11-30", "top30"), ("31-100", "top100"), ("未见", "unseen"), ("取数异常", "abnormal")):
        print(f"  {name:<10}{(s.get(e) or {}).get('google', 0):<12}"
              f"{(s.get(e) or {}).get('bing', 0):<14}{(s.get(e) or {}).get('baidu', 0)}")
    print()
    for r in sr.get("rows") or []:
        cells = []
        for e in SERP_ENGINES:
            v = (r["engines"] or {}).get(e) or {}
            if not v.get("ok") or not v.get("n_items"):
                cells.append(f"{e} 异常")
            elif v.get("rank"):
                d = v.get("delta")
                dd = "" if d is None else (" ↑" + str(d) if isinstance(d, int) and d > 0 else
                                           " ↓" + str(abs(d)) if isinstance(d, int) else
                                           " 新进榜" if d == "new" else " 跌出")
                cells.append(f"{e} 第{v['page']}页·第{v['rank']}位{dd}")
            else:
                cells.append(f"{e} {'前20未见' if e == 'bing' else '未见'}")
        print(f"  「{r['kw']}」  " + " · ".join(cells))


def print_serp_scope(domain, site, sr):
    print(f"\n■ {site.get('name')}（{domain}）· 排名监控范围 · {TODAY}")
    print("  监控词（站点档案 serp.keywords）：")
    for w in sr.get("keywords") or []:
        print(f"    {w['kw']}" + (f"　# {w['note']}" if w["note"] else ""))
    print("\n  引擎口径：Google 美国区 2840（客户在海外；词含中文自动切中文，前 100 名）· "
          "Bing 美国区 2840（地区库全量支持各国，口径定为买方所在美国；只查前 20 名）· 百度中国区 2156 简中（前 100 名）")
    print("  改词：站点档案的 serp.keywords　|　密钥：config/perf-keys.json（与性能监控共用）")


def serp_cmd(a):
    if a.action == "probe":
        kws = [x.strip() for x in (a.kws or "").split(",") if x.strip()] or None
        r = act_serp_probe(a.site, kws, by="CLI")
        print("✓ " + r["message"])
        site = site_by_domain(a.site)
        print_serp_report(site, serp_report(a.site, site), a.site)
        return
    if a.action == "fanout":
        seeds = [x.strip() for x in (a.seeds or "").split(",") if x.strip()] or None
        r = act_serp_fanout(a.site, seeds, by="CLI")
        flat = [it for g in r["groups"] for it in g["items"]]
        if not flat:
            print("✓ 没有新词可扩（变体都已在监控表里）")
            return
        for g in r["groups"]:
            print(f"  {g['market']}")
            for it in g["items"]:
                print(f"    {it['kw']}　# {it['note']}")
        if a.apply:
            res = act_serp_suggest_apply(a.site, flat, by="CLI")
            print("✓ " + res["message"])
        else:
            print(f"（共 {r['new_count']} 个新词，仅建议未写入；确认后加 --apply 落库。"
                  f"注意：每加一个词，每轮排名探测多约 $0.035）")
        return
    site = site_by_domain(a.site)
    sr = serp_report(a.site, site)
    if a.action == "keywords":
        print_serp_scope(a.site, site, sr)
        return
    print_serp_report(site, sr, a.site)


# ---------------------------------------------------------------- 问题脑图：把六个台账里的问题自动捞出来
# site dashboard 的「问题清单」section 用。原则：零手工维护——
# 哪个台账里把问题修好了，这里自动少一条，所以刻意不提供「标记完成」按钮。
ISSUE_GROUPS = [
    ("search", "搜索可见性", "#185FA5", "serp"),
    ("ai", "AI 可见性", "#534AB7", "ai"),
    ("onsite", "站内健康", "#0F6E56", "graph"),
    ("entity", "实体信号", "#854F0B", "profiles"),
    ("offsite", "站外足迹", "#993C1D", "watchPlan"),
    ("ops", "平台运营", "#5F5E5A", "jobs"),
]


def issues_report(domain, site, snap=None, serp=None, av=None, jobs=None):
    """问题清单聚合。三色口径：红=违反达标线（马上处理）、黄=未达标/进行中、灰=还没查过。
    数据全部来自现有台账（serp / ai-probes / 审计快照 / 档案 / watch / content / jobs），不新增任何登记项。"""
    items = {}

    def add(gid, t, s, ev, jump=None):
        items.setdefault(gid, []).append({"t": t, "s": s, "ev": ev, "jump": jump})

    tg = site.get("targets") or {}

    # ① 搜索可见性 —— serp 台账
    kws = serp_keywords(site)
    sr = serp if serp is not None else serp_report(domain, site)
    if not kws:
        add("search", "还没配监控关键词", "y",
            "sites/%s.json 的 serp.keywords 为空；可在关键词排名面板点「自动配词」生成建议" % domain)
    elif not (sr.get("last_run") or "").strip():
        add("search", "排名监控还没跑过", "g", "serp 台账 0 轮；配好词后跑一轮建立基线")
    else:
        day = str(sr.get("last_run"))[:10]
        unseen, errs, more = [], [], []
        for x in sr.get("rows") or []:
            eng = x.get("engines") or {}
            bad = [e for e, v in eng.items() if v.get("tier") == "unseen"]
            err = [e for e, v in eng.items() if v.get("tier") == "error"]
            if bad:
                (unseen if len(unseen) < 4 else more).append((x.get("kw") or "", bad))
            if err:
                errs.append((x.get("kw") or "", err))
        for kw, bad in unseen:
            add("search", "「%s」搜索未见" % kw, "y",
                "serp 台账 %s：%s 没查到你（Bing 只看前 20，其余前 100）" % (day, "、".join(bad)))
        if more:
            add("search", "另有 %d 个词搜索未见" % len(more), "y",
                "serp 台账 %s：%s 等，详见关键词排名面板" % (day, "、".join(k for k, _ in more[:3])))
        for kw, err in errs[:2]:
            add("search", "「%s」取数异常待重跑" % kw, "g",
                "serp 台账：%s 没返回结果——异常≠没排名，重跑一轮确认" % "、".join(err))

    # ② AI 可见性 —— ai-probes 台账
    av = av if av is not None else ai_visibility(domain, site)
    eng_rows = av.get("engines") or []
    untested = [e.get("name") or e.get("id") for e in eng_rows
                if not e.get("runs") and e.get("status") in ("ready", "manual")]
    nokey = [e.get("name") or e.get("id") for e in eng_rows if e.get("status") == "no_key"]
    nocredit = [e.get("name") or e.get("id") for e in eng_rows if e.get("status") == "no_credit"]
    if untested:
        add("ai", "%d 个引擎还没测过" % len(untested), "g",
            "AI 可见性：%s——发起探测或人工登记网页版结论都行" % "、".join(untested[:3]))
    if nokey:
        add("ai", "%d 个引擎缺密钥" % len(nokey), "y",
            "AI 可见性：%s——补 config/ai-keys.json，或用 DataForSEO LLM 通道（免各家密钥）" % "、".join(nokey[:3]))
    if nocredit:
        add("ai", "DataForSEO 欠费，%d 个引擎测不了" % len(nocredit), "y",
            "AI 可见性：%s——凭据有效但余额为负，充值后即可跑（含 ChatGPT/Claude/Gemini 与带检索版）"
            % "、".join(nocredit[:3]))
    if av.get("recognize_rate") == 0:
        add("ai", "认识度 0：说不出你是谁", "y",
            "ai-probes 最近一轮（%s）：问「你是谁」类问题，AI 没有说准你的品牌" % str(av.get("last_run"))[:10])
    if av.get("recommend_rate") == 0:
        add("ai", "推荐度 0：不会主动提你", "y",
            "ai-probes 最近一轮（%s）：问品类需求类问题，AI 没有提到你" % str(av.get("last_run"))[:10])

    # ③ 站内健康 —— 审计快照
    if snap:
        s = snap.get("summary") or {}
        day = snap.get("date", "")
        orphans = ((snap.get("internal_graph") or {}).get("orphans") or [])
        omax = tg.get("internal_link_orphans_max", 0)
        if len(orphans) > omax:
            add("onsite", "孤岛页面 %d 页" % len(orphans), "y",
                "审计 %s：%s 0 入链（达标线 ≤%d）" % (
                    day, "、".join(orphans[:3]) + ("…" if len(orphans) > 3 else ""), omax))
        bad_pages = [p.get("path") for p in (snap.get("pages") or [])
                     if p.get("status") is not None and p.get("status") != 200]
        if bad_pages:
            add("onsite", "异常响应页 %d 个" % len(bad_pages), "r",
                "审计 %s：%s 返回非 200（达标线 0）" % (
                    day, "、".join(bad_pages[:3]) + ("…" if len(bad_pages) > 3 else "")))
        fmin = tg.get("faq_pages_min", 1)
        faq = s.get("faq_pages") or 0
        if faq < fmin:
            add("onsite", "FAQ 页 %d（目标 ≥%d）" % (faq, fmin), "y",
                "审计 %s：FAQPage 结构化数据是 AI 引用的高发入口，还差 %d 页" % (day, fmin - faq))
        if s.get("fetch_failed"):
            add("onsite", "%d 页连接层失败待复测" % s.get("fetch_failed"), "g",
                "审计 %s：status 0 多为网络抖动，重跑一次审计确认，别记成站点问题" % day)

    # ④ 实体信号 —— 审计 + 档案
    if snap:
        s = snap.get("summary") or {}
        day = snap.get("date", "")
        smin = tg.get("sameas_min", 4)
        if (s.get("sameas") or 0) < smin:
            cur = "、".join((snap.get("sameas") or [])[:2]) or "空"
            add("entity", "sameAs %d（目标 ≥%d）" % (s.get("sameas") or 0, smin), "r",
                "审计 %s：结构化数据 sameAs 现在 %s——AI 靠它把品牌名、官网和建档页对上号" % (day, cur))
        prof = site.get("profiles") or {}
        pstate = snap.get("profiles") or {}
        miss = [c for c, u in prof.items() if not u]
        bad = [c for c, u in prof.items()
               if u and (pstate.get(c) or {}).get("state") not in ("可访问",)]
        if miss or bad:
            chs = channels()
            names = "、".join((chs.get(c) or {}).get("name", c) for c in (miss + bad)[:3])
            add("entity", "平台建档缺 %d 个" % (len(miss) + len(bad)), "y",
                "实体信号面板：%s 还没建或打不开——sameAs 与 profile 都指向它们才有效" % names)

    # ⑤ 站外足迹 —— watch / 内容台账
    content = (jload(ddir(domain) / "content.json", {"items": []}) or {}).get("items") or []
    watch = (jload(ddir(domain) / "watchlist.json", {"items": []}) or {}).get("items") or []
    drafts = [c for c in content if c.get("status") == "draft"]
    if drafts:
        add("offsite", "%d 篇内容待发布" % len(drafts), "y",
            "内容台账：#%s「%s」等 %d 篇——发布后记得回台账填 URL" %
            (drafts[0].get("id"), (drafts[0].get("title") or "")[:20], len(drafts)), "content")
    opps = [w for w in watch
            if (w.get("kind") == "opportunity") and (w.get("state") or "planned") == "planned"]
    if opps:
        add("offsite", "%d 条机会还没跟进" % len(opps), "y",
            "外链台账：%s——登记了机会但还没参与，机会窗口会过期" % (opps[0].get("url") or "")[:60], "watch")
    manual = [w for w in watch if (w.get("state") or "") == "manual_check"]
    if manual:
        add("offsite", "%d 条提及需人工确认" % len(manual), "y",
            "外链台账：反爬/需登录平台脚本测不到，人工打开看一眼（%s 等）" % (manual[0].get("url") or "")[:60], "watch")

    # ⑥ 平台运营 —— jobs 流水
    jb = jobs if jobs is not None else jobs_state(domain)
    od = [r for r in (jb.get("rows") or []) if r.get("status") == "overdue"]
    for r in od[:3]:
        add("ops", "%s 逾期 %d 天" % (r.get("name") or r.get("id"), r.get("days_ago") or 0), "r",
            "定时任务：上次 %s，周期 %d 天——去「执行路径」补跑一轮" %
            (r.get("last_run") or "—", r.get("period_days") or 0), "jobs")
    if len(od) > 3:
        add("ops", "另有 %d 个任务逾期" % (len(od) - 3), "r", "定时任务面板看全量", "jobs")
    for r in [r for r in (jb.get("rows") or []) if r.get("status") == "none"][:2]:
        add("ops", "%s 还没首跑" % (r.get("name") or r.get("id"),), "g",
            "定时任务：已到计划起点但流水里没有记录——首跑后进入正常周期", "jobs")

    groups = [{"id": gid, "name": name, "color": color, "jump": jump,
               "issues": items.get(gid, [])} for gid, name, color, jump in ISSUE_GROUPS]
    return {"total": sum(len(g["issues"]) for g in groups), "groups": groups}


def build_state(domain, markets_override=None):
    site = site_by_domain(domain)
    chs = channels()
    snap = jload(ddir(domain) / "latest.json")
    progress = jload(ddir(domain) / "progress.json", {})
    mids = [m.strip() for m in markets_override.split(",")] if markets_override else site.get("markets", [])
    mids = [m for m in mids if (MARKETS_DIR / f"{m}.json").exists()]
    if not mids:
        raise ValueError("没有可用的市场（站点档案 markets 为空或模板不存在）")

    stage_rows, step_total, step_done = [], 0, 0
    for mid in sorted(mids, key=lambda m: market(m).get("order", 9)):
        mk = market(mid)
        for st in mk.get("stages", []):
            steps = []
            for sp in st["steps"]:
                status, basis, pre = step_status(sp, snap, progress)
                step_total += 1
                step_done += 1 if status == "done" else 0
                steps.append({
                    "id": sp["id"], "title": sp["title"],
                    "channel": sp.get("channel", ""),
                    "channel_name": (chs.get(sp.get("channel", "")) or {}).get("name", sp.get("channel", "")),
                    "weight": sp.get("weight", ""), "why": sp.get("why", ""),
                    "actions": sp.get("actions", []), "criteria": sp.get("criteria", ""),
                    "verify": sp.get("verify", ""), "risk_note": sp.get("risk_note"),
                    "status": status, "basis": basis, "precheck": pre,
                    "auto_checked": bool(sp.get("auto_check")),
                    "command": f"gp.py step --site {domain} --id {sp['id']} --done",
                })
            stage_rows.append({
                "market": mid, "market_name": mk["name"], "id": st["id"], "name": st["name"],
                "window": st.get("window", ""), "goal": st.get("goal", ""),
                "done": sum(1 for s in steps if s["status"] == "done"), "total": len(steps),
                "steps": steps,
            })

    seen, ch_rows = set(), []
    for mid in mids:
        for cid in market(mid).get("source_channels", []):
            if cid in seen:
                continue
            seen.add(cid)
            c = chs.get(cid, {})
            ch_rows.append({
                "id": cid, "name": c.get("name", cid), "type": c.get("type", ""),
                "controllability": c.get("controllability", ""), "api": bool(c.get("api")),
                "ai_weight": c.get("ai_weight", {}), "role": c.get("role", ""),
                "formats": c.get("formats", []), "how": c.get("how", ""),
                "verify": c.get("verify", ""), "risk": c.get("risk", ""),
            })

    content = jload(ddir(domain) / "content.json", {"items": []})["items"]
    watch = jload(ddir(domain) / "watchlist.json", {"items": []})["items"]
    prof = site.get("profiles") or {}
    psnap = (snap or {}).get("profiles", {})
    profile_rows = []
    for cid, url in prof.items():
        row = psnap.get(cid) or {}
        profile_rows.append({"channel": cid, "name": (chs.get(cid) or {}).get("name", cid),
                             "url": url or "", "state": row.get("state", "未审计"),
                             "status": row.get("status")})

    serp = serp_report(domain, site)
    av = ai_visibility(domain, site)
    cites = citations_report(domain, site)
    jobs = jobs_state(domain)
    issues = issues_report(domain, site, snap, serp, av, jobs)

    return {
        "today": TODAY, "domain": domain, "site": site,
        "markets_all": sorted(f.stem for f in MARKETS_DIR.glob("*.json")),
        "markets_active": mids, "markets_override": markets_override,
        "snapshot": snap, "summary": (snap or {}).get("summary", {}),
        "changes": (snap or {}).get("changes", []),
        "graph": (snap or {}).get("internal_graph", {}),
        "profiles_state": (snap or {}).get("profiles", {}),
        "plan": {
            "stages": stage_rows, "total": step_total, "done": step_done,
            "acceptance": [{"market": mid, "market_name": market(mid)["name"],
                            "rows": market(mid).get("acceptance", [])} for mid in mids],
            "ai_engines": [{"market": mid, "market_name": market(mid)["name"],
                            "why": market(mid).get("why_this_order", ""),
                            "engines": market(mid).get("ai_engines", [])} for mid in mids],
            "manual": [dict(market(mid).get("manual_verification", {}), market=mid,
                            market_name=market(mid)["name"]) for mid in mids],
        },
        "channels": ch_rows,
        "channel_options": [{"id": k, "name": v.get("name", k), "market": v.get("market", ""),
                             "controllability": v.get("controllability", "")} for k, v in chs.items()],
        "profile_rows": profile_rows,
        "content": content, "watch": watch,
        "content_plan": content_plan(domain, site, snap, content),
        "link_plan": link_plan(domain, site, snap),
        "watch_plan": watch_plan(site, watch),
        "ai_visibility": av,
        "citations": cites,
        "perf": perf_report(domain, site),
        "serp": serp,
        "plans": sorted(p.name for p in ddir(domain).glob("plan-*.html")),
        "snapshots": sorted(p.name for p in (ddir(domain) / "snapshots").glob("*.json")),
        "sameas": {"current": (snap or {}).get("sameas", []),
                   "sources": [{"channel": k, "name": (chs.get(k) or {}).get("name", k), "url": v}
                               for k, v in prof.items()]},
        "actions": action_catalog(domain),
        "skills": skills_list(),
        "jobs": jobs,
        "issues": issues,
    }


# ---------------------------------------------------------------- 控制台服务（UI 入口）
def serve(port=8787, open_browser=True, site=None, host="127.0.0.1", require_auth=False):
    """启动控制台。界面 / CLI / 对话 skill 三条入口读写同一份数据。
    host=127.0.0.1 → 本机自用，默认免登录（config/auth.json 的 local_bypass 可关）；
    host=0.0.0.0   → 对外提供服务（给 growth.<主域> 反向代理用），必须先设口令，否则拒绝启动——
                     面板上有站点策略、台账、报告，不能裸奔在公网上。"""
    import http.server
    import time as _time
    from urllib.parse import urlparse, parse_qs

    local_mode = host in ("127.0.0.1", "localhost", "::1", "")
    if not local_mode:
        require_auth = True                       # 对外一律要求登录，不看本机旁路开关
        if not auth_has_password():
            sys.exit("✗ 对外提供服务（--host " + host + "）前必须先设访问口令：\n"
                     "  python growth-platform/engine/gp.py passwd")

    ui_file = ROOT / "ui" / "dashboard.html"
    all_sites = sites()
    default_site = site or (all_sites[0]["domain"] if all_sites else None)
    fails = {"n": 0, "until": 0.0}                # 口令爆破的简单刹车（单人用足够）

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "growth-platform/1.2"
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # 静音默认访问日志
            pass

        # ---------- 访问口令：一个口令 + 一个 cookie ----------
        def _token(self):
            m = re.search(r"(?:^|;\s*)gp_session=([^;]+)", self.headers.get("Cookie") or "")
            return m.group(1) if m else ""

        def _bypass(self):
            return local_mode and not require_auth and bool(auth_cfg().get("local_bypass", True))

        def _authed(self):
            return auth_session_ok(self._token()) or self._bypass()

        def _need_login(self):
            return not self._authed()

        def _session_info(self):
            cfg = auth_cfg()
            sess = auth_session_ok(self._token())
            return {"authed": sess or self._bypass(), "has_session": sess, "local": local_mode,
                    "local_bypass": bool(cfg.get("local_bypass", True)), "enforce": require_auth,
                    "need_setup": not auth_has_password(), "sessions": len(cfg.get("sessions") or {}),
                    "password_updated": cfg.get("updated", ""), "host": host, "port": port}

        def _cookie(self, tok, clear=False):
            v = "gp_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax" if clear else \
                f"gp_session={tok}; Path=/; Max-Age={SESSION_DAYS * 86400}; HttpOnly; SameSite=Lax"
            return {"Set-Cookie": v}

        def _payload(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:  # noqa: BLE001
                raise ValueError(f"请求体解析失败：{e}")

        def _out(self, code, body, ctype, extra=None):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(body)
            except Exception:  # noqa: BLE001
                pass

        def _json(self, obj, code=200, extra=None):
            self._out(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", extra)

        def do_HEAD(self):
            # 只回头部：给 curl -I 和健康检查用。不返回 body，也就不用走登录校验。
            self._out(200, "", "text/html; charset=utf-8")

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            # 页面与会话状态免登录（页面本身不含数据，数据全在下面的接口里）
            if u.path in ("/", "/index.html", "/dashboard"):
                if not ui_file.exists():
                    return self._out(500, "缺少 ui/dashboard.html", "text/plain; charset=utf-8")
                return self._out(200, ui_file.read_text(encoding="utf-8"), "text/html; charset=utf-8")
            if u.path == "/favicon.ico":
                return self._out(204, "", "image/x-icon")
            if u.path == "/api/session":
                return self._json(self._session_info())
            if self._need_login():
                return self._json({"error": "未登录", "auth_required": True}, 401)
            if u.path == "/api/overview":
                return self._json(overview_state())
            if u.path == "/api/sites":            # 兼容旧入口
                return self._json([{"domain": s["domain"], "name": s["name"],
                                    "markets": s.get("markets", []), "stage": s.get("stage")}
                                   for s in sites()])
            if u.path == "/api/state":
                dom = (q.get("site") or [default_site])[0]
                mk = (q.get("markets") or [None])[0]
                try:
                    return self._json(build_state(dom, mk))
                except SystemExit as e:
                    return self._json({"error": str(e)}, 400)
                except Exception as e:  # noqa: BLE001
                    return self._json({"error": f"{type(e).__name__}: {e}"}, 500)
            m = re.match(r"^/files/([A-Za-z0-9._-]+)/([A-Za-z0-9._\-]+)$", u.path)
            if m:
                p = (DATA_DIR / m.group(1) / m.group(2)).resolve()
                if str(p).startswith(str(DATA_DIR.resolve())) and p.exists():
                    ct = "text/html; charset=utf-8" if p.suffix == ".html" else "application/json; charset=utf-8"
                    return self._out(200, p.read_text(encoding="utf-8"), ct)
            return self._out(404, "not found", "text/plain; charset=utf-8")

        def do_POST(self):
            u = urlparse(self.path)
            # ---------- 口令：设置 / 登录 / 退出 ----------
            if u.path == "/api/auth/setup":
                try:
                    pl = self._payload()
                except ValueError as e:
                    return self._json({"ok": False, "error": str(e)}, 400)
                if auth_has_password():
                    return self._json({"ok": False, "error": "口令已设置过；要改口令用 gp.py passwd"}, 400)
                try:
                    auth_set_password(pl.get("password"), logout_all=False)
                    tok = auth_login(pl.get("password"))
                except ValueError as e:
                    return self._json({"ok": False, "error": str(e)}, 400)
                return self._json({"ok": True, "message": "口令已设置，本次已登录"}, extra=self._cookie(tok))
            if u.path == "/api/auth/login":
                if _time.time() < fails["until"]:
                    return self._json({"ok": False, "error": "失败次数过多，请一分钟后再试"}, 429)
                try:
                    pl = self._payload()
                except ValueError as e:
                    return self._json({"ok": False, "error": str(e)}, 400)
                try:
                    tok = auth_login(pl.get("password"))
                except ValueError as e:
                    return self._json({"ok": False, "error": str(e)}, 400)
                if not tok:
                    fails["n"] += 1
                    if fails["n"] >= 5:
                        fails["n"], fails["until"] = 0, _time.time() + 60
                    return self._json({"ok": False, "error": "口令不对"}, 401)
                fails["n"] = 0
                return self._json({"ok": True, "message": "已登录"}, extra=self._cookie(tok))
            if u.path == "/api/auth/logout":
                auth_logout(self._token())
                return self._json({"ok": True, "message": "已退出"}, extra=self._cookie("", clear=True))
            if u.path != "/api/action":
                return self._json({"error": "未知接口"}, 404)
            if self._need_login():
                return self._json({"error": "未登录", "auth_required": True}, 401)
            try:
                payload = self._payload()
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            act = payload.get("action")
            dom = payload.get("site") or default_site or ""
            try:
                if act == "site.add":
                    # 加站不依赖已有站点的 dom，是平台级动作
                    res = act_site_add(payload.get("domain"), payload.get("name") or "",
                                       payload.get("base") or "", payload.get("markets") or "cn",
                                       payload.get("brand_cn") or "", payload.get("brand_en") or "",
                                       payload.get("operator") or "", payload.get("notes") or "")
                elif act == "audit":
                    if not dom:
                        raise ValueError("没有可用站点：先在总览页添加一个站点")
                    snap = audit_site(dom, quiet=True)
                    s = snap["summary"]
                    res = {"ok": True, "message": f"审计完成：sitemap {s['sitemap_urls']} · FAQ {s['faq_pages']} · 孤岛 {s['orphans']} · 建档 {s['profiles_live']} · sameAs {s['sameas']}"}
                elif act == "plan":
                    out = render_plan(dom, payload.get("markets"))
                    res = {"ok": True, "message": f"计划已生成：{out.name}", "file": f"/files/{dom}/{out.name}"}
                elif act == "step.toggle":
                    res = act_step(dom, payload["id"], payload.get("done"), payload.get("note") or "")
                elif act == "content.add":
                    res = act_content_add(dom, payload.get("title"), payload.get("channel"),
                                          payload.get("market"), payload.get("pillar"), payload.get("note"))
                elif act == "content.publish":
                    res = act_content_publish(dom, payload.get("id"), payload.get("url") or "")
                elif act == "watch.add":
                    res = act_watch_add(dom, payload.get("url"), payload.get("kind") or "mention",
                                        payload.get("market") or "intl", payload.get("channel") or "",
                                        payload.get("note") or "")
                elif act == "watch.check":
                    res = act_watch_check(dom, quiet=True)
                elif act == "ai.probe":
                    r = act_ai_probe(dom, payload.get("market"), payload.get("engine"),
                                     payload.get("limit"), by="UI")
                    msg = f"AI 探测完成：{r['count']} 组、{r['calls']} 次问法"
                    if r["failed"]:
                        msg += f"，其中 {r['failed']} 次调用失败"
                    if r["skipped"]:
                        msg += "；跳过 " + "、".join(r["skipped"])
                    res = {"ok": True, "message": msg}
                elif act == "ai.manual":
                    run = act_ai_manual(dom, payload.get("engine"), payload.get("market"),
                                        payload.get("marks"), payload.get("note") or "")
                    st = run["stats"]
                    res = {"ok": True, "message": f"已登记 {run['engine_name']} 人工结果：提到 {st['mentioned']}/{st['asked']}"}
                elif act == "perf.probe":
                    r = act_perf_probe(dom, payload.get("pages"), payload.get("strategies"), by="UI")
                    res = {"ok": True, "message": r["message"]}
                elif act == "serp.probe":
                    r = act_serp_probe(dom, payload.get("kws"), by="UI")
                    res = {"ok": True, "message": r["message"]}
                elif act == "serp.suggest":
                    res = act_serp_suggest(dom, payload.get("market"), by="UI")
                elif act == "serp.suggest.apply":
                    res = act_serp_suggest_apply(dom, payload.get("kws"), by="UI")
                elif act == "serp.fanout":
                    res = act_serp_fanout(dom, payload.get("seeds"), by="UI")
                elif act == "ai.fanout":
                    res = act_ai_fanout(dom, payload.get("market"), payload.get("seeds"), by="UI")
                elif act == "ai.fanout.apply":
                    res = act_ai_fanout_apply(dom, payload.get("market"),
                                              payload.get("questions"), by="UI")
                elif act == "profile.set":
                    res = act_profile_set(dom, payload.get("channel"), payload.get("url") or "")
                elif act == "job.run":
                    res = act_job_run(dom, payload.get("id"))
                elif act == "job.mark":
                    res = act_job_mark(dom, payload.get("id"), payload.get("note") or "")
                elif act == "console":
                    p = console()
                    res = {"ok": True, "message": f"多站点总览已生成：{p.name}", "file": "/files/console.html"}
                else:
                    return self._json({"error": f"未知动作：{act}"}, 400)
                return self._json(res)
            except SystemExit as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except ValueError as e:      # 参数不合法：是客户端问题，返回 400 而不是 500
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)

    httpd = http.server.ThreadingHTTPServer((host, port), Handler)
    shown = "127.0.0.1" if local_mode else host
    url = f"http://{shown}:{port}/"
    print(f"✓ 控制台已启动：{url}")
    print(f"  站点 {len(all_sites)} 个：{'、'.join(s['domain'] for s in all_sites) or '（还没有站点，可在页面里添加）'}")
    print(f"  数据源：{DATA_DIR}")
    if local_mode:
        print(f"  本机模式 · 访问口令 {'已设置' if auth_has_password() else '未设置'} · "
              f"本机访问{'免登录' if auth_cfg().get('local_bypass', True) else '也要登录'}")
    else:
        print(f"  对外提供服务：绑定 {host} · 访问口令已启用（所有接口与报告都要求登录）")
    print("  界面 / 命令行 / 对话 skill 读写同一份数据；Ctrl+C 停止")
    if open_browser:
        try:
            import webbrowser
            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


# ---------------------------------------------------------------- 终端版进度（与 UI 同一份数据）
def _tbar(pct, width=22):
    filled = int(round(pct / 100 * width))
    return "█" * filled + "·" * (width - filled)


def ai_cmd(a):
    """AI 可见性的终端入口。与 UI 共用同一套判定与同一份台账，数字必然一致。"""
    domain = a.site
    site = site_by_domain(domain)

    if a.action == "engines":
        print(f"\n■ {site.get('name')}（{domain}）· AI 引擎接入状态")
        label = {"ready": "可自动探测", "no_key": "缺密钥", "no_credit": "欠费停用",
                 "manual": "只能人工", "off": "已停用"}
        for e in ai_engine_rows(site):
            mk = "、".join(e.get("markets") or [])
            if e["status"] == "ready":
                extra = f" · key {e['key_hint']} · 模型 {e.get('model', '')}"
            elif e["status"] == "no_key":
                extra = f" · 在 config/ai-keys.json 补 \"{e['id']}\" 即可启用"
            elif e["status"] == "no_credit":
                extra = f" · {e.get('credit_msg') or 'DataForSEO 余额不足，凭据在但跑不了'}"
            elif e["status"] == "manual":
                extra = f" · 人工问：{e.get('manual_url', '')}"
            else:
                extra = ""
            print(f"  [{label.get(e['status'], e['status'])}] {e.get('name', ''):<22}"
                  f"{str(e.get('kind')):<20}{mk}{extra}")
        print(f"\n  已配密钥：{'、'.join(ai_keys()) or '无'}")
        print("  引擎定义 growth-platform/ai/engines.json（可进版本库）· 密钥 config/ai-keys.json（已 gitignore）")
        return

    if a.action == "probe":
        print(f"开始探测 {domain} —— 每条问法都是一次真实调用，请稍等")
        r = act_ai_probe(domain, a.market, a.engine, a.limit, by="CLI")
        print(f"✓ 完成 {r['count']} 组 · {r['calls']} 次问法" + (f" · 失败 {r['failed']}" if r["failed"] else ""))
        for run in r["runs"]:
            st = run["stats"]
            line = (f"  {run['engine_name']}（{run['market']}）：认识度 {_rate(st.get('recognize_rate'))}"
                    f" · 推荐度 {_rate(st.get('recommend_rate'))} · 回答成功 {st['ok']}/{st['asked']}")
            if st.get("disclaimer"):
                line += f" · {st['disclaimer']} 条明说不知道"
            print(line)
        if r["skipped"]:
            print("  跳过：" + "、".join(r["skipped"]))
        print(f"  台账：growth-platform/data/{domain}/ai-probes.json")
        a.action = "show"
        a.market = a.engine = a.limit = a.marks = a.note = None

    if a.action == "log":
        marks = []
        for seg in (a.marks or "").split(","):
            seg = seg.strip()
            if not seg:
                continue
            i, _, m = seg.partition(":")
            marks.append({"index": int(i), "mark": (m.strip() or "n")})
        if not marks:
            sys.exit('✗ --marks 不能为空，形如 "0:ma,1:n"（ma=提到且准确 / m=提到了但说不清 / n=没提到）')
        if not a.engine or not a.market:
            sys.exit("✗ 人工登记要指定 --engine 与 --market")
        run = act_ai_manual(domain, a.engine, a.market, marks, a.note)
        st = run["stats"]
        print(f"✓ 已登记 {run['engine_name']}（{run['market']}）：提到 {st['mentioned']}/{st['asked']}"
              f" · 说得准 {st['accurate']}")
        return

    if a.action == "fanout":
        seeds = [x.strip() for x in (a.seeds or "").split(",") if x.strip()]
        if not seeds:
            sys.exit('✗ fan-out 要给种子词：--seeds "AI SEO 工具,AMR robots"（业务主题，中英都可以）')
        r = act_ai_fanout(domain, a.market, seeds, by="CLI")
        if not r["groups"] or not any(g["items"] for g in r["groups"]):
            print("✓ 没有新问法可扩（变体都已在各市场的问法表里）")
            return
        for g in r["groups"]:
            print(f"  [{g['market']}]")
            for it in g["items"]:
                print(f"    {it['kw']}")
        if a.apply:
            for g in r["groups"]:
                if g["items"]:
                    res = act_ai_fanout_apply(domain, g["market"],
                                              [it["kw"] for it in g["items"]], by="CLI")
                    print("✓ " + res["message"])
        else:
            print(f"（共 {r['new_count']} 条新问法，仅建议未写入；确认后加 --apply 落库。"
                  f"扩出来的全是品类问法——测「推不推荐你」，不影响品牌认识度统计口径）")
        return

    print_ai_report(site, ai_visibility(domain, site), domain)


def print_ai_report(site, av, domain="", today=None):
    print(f"\n■ {site.get('name')}（{domain or site.get('domain', '')}）· AI 可见性 · {today or TODAY}")
    if av["score"] is None:
        print(f"  还没探测过。先跑：gp.py ai probe --site {domain}")
    else:
        print(f"  综合分 {av['score']}/100    认识度 {_rate(av['recognize_rate'])}    "
              f"推荐度 {_rate(av['recommend_rate'])}")
        print(f"  口径：认识度＝问「你是谁」时说得准；推荐度＝问品类需求时主动提到你（权重更高）")
        print(f"  最近一轮 {av['last_run']} · 最近合计 {av['asked']} 次问法 · 台账共 {av['runs_count']} 组")
        if av["denied"]:
            print(f"  ⚠ {av['denied']} 条回答里 AI 明确说不知道你是谁 —— 这是最直接的短板证据")
        if av["failed"]:
            print(f"  ⚠ {av['failed']} 次调用失败：那是没拿到回答，不等于「没提到」，需重跑")
    print("\n【引擎】")
    st_label = {"ready": "可自动探测", "no_key": "缺密钥", "no_credit": "欠费停用",
                "manual": "只能人工", "off": "已停用"}
    for e in av["engines"]:
        if e["last_ts"]:
            body = (f"认识度 {_rate(e.get('recognize_rate'))} · 推荐度 {_rate(e.get('recommend_rate'))}"
                    f" · {e['last_ts']} 由{e.get('last_by') or '—'}跑")
        elif e["status"] == "manual":
            body = "还没登记过人工结果"
        elif e["status"] == "no_key":
            body = "缺密钥 · 在 config/ai-keys.json 里补"
        elif e["status"] == "no_credit":
            body = "DataForSEO 欠费 · 凭据有效，充值即可跑（不充值则这四家永远测不了）"
        else:
            body = "未探测"
        print(f"  [{st_label.get(e['status'], e['status'])}] {e.get('name', ''):<22}{body}")
    if av["questions"]:
        print("\n【问法 × 引擎】")
        engs = [e for e in av["engines"] if e.get("asked") or e["status"] in ("ready", "manual")]
        for q in av["questions"]:
            tag = "品牌" if q["qtype"] == "brand" else "品类"
            print(f"  [{tag}] {q['question']}")
            for e in engs:
                c = q["cells"].get(e["id"])
                txt = f"{c['label']}（{c.get('src', '')}）" if c else "未探测"
                print(f"        {e.get('name', ''):<22}{txt}")
    if av["citations"]:
        print("\n【AI 引用了谁】（最近 10 组 run）")
        for c in av["citations"][:8]:
            print(f"  {c['count']:>3} 次  {c['domain']}")
    cr = citations_report(domain or site.get("domain", ""), site)
    if cr["rows"]:
        print("\n【AI 引用源榜单】（全部台账累计，按回答去重）")
        line = f"  带引用的回答 {cr['cited']}/{cr['answers']} 次"
        line += (f" · 你的站已被引用 {cr['own_hits']} 次" if cr["own_hits"]
                 else " · 你的站还没进过引用名单")
        print(line)
        for c in cr["rows"][:10]:
            print(f"  {c['count']:>3} 次  {'★ ' if c['own'] else ''}{c['domain']}")
    if av["rivals"]:
        print("\n【AI 在谈这行时点名的第三方（对照物）】")
        for r in av["rivals"][:8]:
            print(f"  {r['count']:>3} 次  {r['domain']}")
    for cv in av["caveats"]:
        print(f"\n  ⓘ {cv['engine']}：{cv['text']}")
    if av["judgement"]:
        print(f"\n  判定口径：{av['judgement']}")


def print_jobs(st, domain=""):
    """定时任务全景的终端视图（本地与远端共用，输出完全一致）"""
    s = st["summary"]
    print(f"定时任务 {st['total']} 个：全自动 {s.get('auto', 0)} · 半自动 {s.get('semi', 0)} · 纯人工 {s.get('manual', 0)}"
          f" | 已接调度 {s.get('automated', 0)} | 逾期 {s.get('overdue', 0)} | 调度核对日 {st.get('synced', '—')}")
    for r in st["rows"]:
        last = r["last_run"] or "—"
        ago = f"（{r['days_ago']} 天前）" if r["days_ago"] is not None else ""
        sched = "已接调度" if r["automation_id"] else ("可手动触发" if r["triggerable"] else "无调度")
        print(f"  [{r['status_label']:<4}] {r['name']:<20} {r['tier_label']:<4} {r['cadence']:<24} "
              f"上次 {last}{ago} · {sched}")
        if r["human_part"]:
            print(f"           人工那步：{r['human_part']}")


def framework_report(domain, state=None):
    """把 UI 上那三条产线（内容框架 / 内链 / 外链）用文字画出来，数字与 UI 完全同源"""
    if state is not None:                   # 远端模式：数据来自服务器，渲染逻辑不重写第二份
        return print_framework_rows(state["site"], state["content_plan"], state["link_plan"],
                                    state["watch_plan"], domain, state.get("today"))
    site = site_by_domain(domain)
    snap = jload(ddir(domain) / "latest.json")
    content = jload(ddir(domain) / "content.json", {"items": []}).get("items", [])
    watch = jload(ddir(domain) / "watchlist.json", {"items": []}).get("items", [])
    print_framework_rows(site, content_plan(domain, site, snap, content),
                         link_plan(domain, site, snap), watch_plan(site, watch), domain)


def print_framework_rows(site, cp, lp, wp, domain="", today=None):
    audited = cp.get("audited", True)
    print(f"\n■ {site.get('name')}（{domain or site.get('domain', '')}）· {today or TODAY}")
    print(f"\n【内容框架】{cp.get('model') or ''}")
    if not audited:
        print("  ⚠ 这个站还没跑过站内审计：下面页面的「可访问 / 抓不到」无从判断，先跑一次 audit 再看")
    for l in cp["layers"]:
        extra = "" if audited else f"（档案已建 {l.get('built', 0)}）"
        print(f"  {l['name']:<6} {_tbar(l['pct'])} {l['have']}/{l['total']} 页{extra}  {l['desc']}")
    print("  支柱簇（按语言分别计）：")
    for c in cp["clusters"]:
        st = c.get("pillar_status") or ("live" if c["pillar_live"] else "missing")
        head = {
            "live": "  ✔ 支柱页 " + c["pillar_page"],
            "unreachable": "  ⚠ 支柱页 " + c["pillar_page"] + " 档案标已建却抓不到，要查",
            "unaudited": "  ○ 支柱页 " + c["pillar_page"] + " 还没有审计数据，线上未知",
            "planned": "  ○ 支柱页 " + c["pillar_page"] + " 计划中（还没上线）",
            "missing": "  ✘ 无对应支柱页",
        }.get(st, "  ✘ 无对应支柱页")
        print(f"    {c['pillar']}{head}")
        for r in c["markets"]:
            print(f"      {r['market_name']:<6} {_tbar(r['pct'], 16)} {r['published']}/{r['target']} 篇"
                  f"  待写 {len(r['topics_left'])} 个选题")
    if cp.get("missing_pillars"):
        print(f"  注意：{'、'.join(cp['missing_pillars'])} 还没有对应支柱页，这些文章暂时没有归处")
    print("  三段目标：")
    for h in cp["horizons"]:
        mark = {"done": "✅", "doing": "◐", "todo": "○"}.get(h["state"], "○")
        print(f"    {mark} {h['name']:<14} {_tbar(h['pct'])} {h['pct']}%  {h['goal']}")
        for p in h["parts"]:
            print(f"        · {p['label']}：{p['have']}/{p['target']}")

    if lp:
        t = lp["totals"]
        print(f"\n【内链】{t['pages']} 页 · {t['edges']} 条边 · 平均入链 {t['avg_in']} · "
              f"孤岛 {t['orphans']} · 最大深度 {t['max_depth']}")
        for b in lp["buckets"]:
            print(f"  {b['label']:<16} {'✔' if b['ok'] else '✘'} {b['have']} 页")
        print(f"  规则达标 {lp['passed']}/{lp['check_total']}：")
        for c in lp["checks"]:
            print(f"    {'✔' if c['ok'] else '✘'} {c['rule']} —— {c['detail']}")
        if lp["need_link"]:
            print(f"  待补链：{'、'.join(lp['need_link'])}")

    print(f"\n【外链 / 提及】共 {wp['total']} 条 · 生效 {wp['live']} · 需人工 {len(wp['manual'])}"
          f" · 基线第三方提及 {wp.get('baseline')}")
    for g in wp["groups"]:
        print(f"  {g['label']:<8} {g['total']:>2} 条（生效 {g['live']} · 需人工 {g['manual']}）  {g['desc']}")
    if wp["channels"]:
        print("  渠道分布：" + "、".join(f"{r['name']} {r['total']}" for r in wp["channels"]))
    for m in wp["manual"]:
        print(f"    ! 需人工确认：{m['url']}")
    print()


# ---------------------------------------------------------------- 远端模式（本机当客户端）
def run_remote(a):
    """数据主副本在服务器上时，本机所有命令都走这条路：
    读 = 取服务器算好的状态，再用与本地模式同一套渲染函数打印（输出一致）；
    写 = 调服务器上的动作接口，与你在网页上点一下完全等价。
    所以不存在「本机改了要记得同步」这回事——本机从不产生第二份数据。"""
    site = getattr(a, "site", "") or ""
    base = remote_base()

    if a.cmd == "sites":
        ov = remote_get("/api/overview")
        for c in ov["sites"]:
            print(f"{c['domain']:<22} {c['name']:<16} 市场 {c['markets_name'] or '—'}  阶段 {c['stage'] or '—'}")
        js = ov["jobs_summary"]
        print(f"\n共 {len(ov['sites'])} 个站点 · 定时任务 {js.get('total', 0)} 个（逾期 {js.get('overdue', 0)}）"
              f" · 数据源 {base}")
        return

    if a.cmd == "plan":
        r = remote_act("plan", {"site": site, "markets": getattr(a, "markets", None)})
        print("✓ " + r["message"])
        print(f"  报告地址（手机上也能开）：{base}{r.get('file', '')}")
        st = remote_state(site, getattr(a, "markets", None))
        pl = st["plan"]
        print(f"\n■ {st['site'].get('name')}（{site}）· 执行计划 · 完成 {pl['done']}/{pl['total']}")
        for stg in pl["stages"]:
            print(f"  【{stg['market_name']} / {stg['name']}】{stg['done']}/{stg['total']}  {stg.get('window', '')}")
            for sp in stg["steps"]:
                print(f"    {'✔' if sp['status'] == 'done' else '○'} [{sp['weight']}] {sp['title']}")
        return

    if a.cmd == "audit":
        print("✓ " + remote_act("audit", {"site": site}, timeout=1800)["message"])
        return

    if a.cmd == "step":
        done = None if not (a.done or a.undo) else (bool(a.done) and not a.undo)
        print("✓ " + remote_act("step.toggle", {"site": site, "id": a.id, "done": done,
                                                "note": a.note})["message"])
        return

    if a.cmd == "content":
        if a.action == "add":
            r = remote_act("content.add", {"site": site, "title": a.title, "channel": a.channel,
                                           "market": a.market, "pillar": a.pillar or "",
                                           "note": a.note or ""})
            print("✓ " + r["message"] + " → 状态 draft")
        elif a.action == "publish":
            print("✓ " + remote_act("content.publish", {"site": site, "id": a.id,
                                                        "url": a.url or ""})["message"])
        print_content_table(site, remote_state(site)["content"])
        return

    if a.cmd == "watch":
        if a.action == "add":
            r = remote_act("watch.add", {"site": site, "url": a.url, "kind": a.kind or "mention",
                                         "market": a.market or "intl", "channel": a.channel or "",
                                         "note": a.note or ""})
            print("✓ " + r["message"])
        elif a.action == "check":
            print("✓ " + remote_act("watch.check", {"site": site}, timeout=1800)["message"])
        print_watch_table(site, remote_state(site)["watch"])
        return

    if a.cmd == "jobs":
        print_jobs(remote_state(site)["jobs"])
        return

    if a.cmd == "job-run":
        print("✓ " + remote_act("job.run", {"site": site, "id": a.id}, timeout=1800)["message"])
        return

    if a.cmd == "job-mark":
        print("✓ " + remote_act("job.mark", {"site": site, "id": a.id, "note": a.note})["message"])
        return

    if a.cmd == "site-add":
        r = remote_act("site.add", {"domain": a.domain, "name": a.name, "base": a.base,
                                    "markets": a.markets, "brand_cn": a.brand_cn,
                                    "brand_en": a.brand_en, "operator": a.operator, "notes": a.notes})
        print("✓ " + r["message"])
        print(f"  接着跑：gp.py audit --site {r['domain']}　然后　gp.py plan --site {r['domain']}")
        return

    if a.cmd == "console":
        r = remote_act("console", {})
        print("✓ " + r["message"])
        print(f"  打开：{base}{r.get('file', '')}")
        return

    if a.cmd == "framework":
        st = remote_state(site)
        print_framework_rows(st["site"], st["content_plan"], st["link_plan"], st["watch_plan"],
                             site, st["today"])
        return

    if a.cmd == "ai":
        if a.action == "probe":
            print(f"在服务器上探测 {site} —— 每条问法都是一次真实调用，请稍等")
            print("✓ " + remote_act("ai.probe", {"site": site, "market": a.market,
                                                 "engine": a.engine, "limit": a.limit},
                                    timeout=1800)["message"])
            st = remote_state(site)
            print_ai_report(st["site"], st["ai_visibility"], site, st["today"])
            return
        if a.action == "log":
            marks = []
            for seg in (a.marks or "").split(","):
                seg = seg.strip()
                if not seg:
                    continue
                i, _, m = seg.partition(":")
                marks.append({"index": int(i), "mark": (m.strip() or "n")})
            if not marks:
                sys.exit('✗ --marks 不能为空，形如 "0:ma,1:n"（ma=提到且准确 / m=提到了但说不清 / n=没提到）')
            if not a.engine or not a.market:
                sys.exit("✗ 人工登记要指定 --engine 与 --market")
            print("✓ " + remote_act("ai.manual", {"site": site, "engine": a.engine,
                                                  "market": a.market, "marks": marks,
                                                  "note": a.note})["message"])
            return
        st = remote_state(site)
        av = st["ai_visibility"]
        if a.action == "engines":
            label = {"ready": "可自动探测", "no_key": "缺密钥", "no_credit": "欠费停用",
                 "manual": "只能人工", "off": "已停用"}
            print(f"\n■ {st['site'].get('name')}（{site}）· AI 引擎接入状态 · 数据源 {base}")
            for e in av["engines"]:
                extra = ""
                if e["status"] == "manual" and e.get("manual_url"):
                    extra = f" · 人工问：{e['manual_url']}"
                print(f"  [{label.get(e['status'], e['status'])}] {e.get('name', ''):<22}{extra}")
            print(f"\n  可自动探测 {av['ready_count']} 个 · 只能人工 {av['manual_count']} 个"
                  f" · 缺密钥 {av['nokey_count']} 个")
            print("  接新引擎：在服务器上改 ai/engines.json（加一条即可），密钥放 config/ai-keys.json")
            return
        print_ai_report(st["site"], av, site, st["today"])
        return

    if a.cmd == "perf":
        if a.action == "probe":
            print(f"在服务器上探测 {site} 的页面性能 —— 每页真实跑一次 Lighthouse（约 30 秒/页），请稍等")
            pages = [x.strip() for x in (getattr(a, "pages", "") or "").split(",") if x.strip()] or None
            strats = [x.strip() for x in (getattr(a, "strategies", "") or "").split(",") if x.strip()] or None
            print("✓ " + remote_act("perf.probe", {"site": site, "pages": pages,
                                                   "strategies": strats}, timeout=1800)["message"])
            st = remote_state(site)
            print_perf_report(st["site"], st["perf"], site, st["today"])
            return
        st = remote_state(site)
        if a.action == "pages":
            print_perf_scope(site, st["site"], st["perf"])
            return
        print_perf_report(st["site"], st["perf"], site, st["today"])
        return

    if a.cmd == "serp":
        if a.action == "probe":
            print(f"在服务器上查 {site} 的关键词排名 —— 每词 × Google/百度 各查一次前 100 名；"
                  "Google 并发约 1 分钟，百度走队列统一轮询，全程约 2-6 分钟（队列慢时更久）")
            kws = [x.strip() for x in (getattr(a, "kws", "") or "").split(",") if x.strip()] or None
            print("✓ " + remote_act("serp.probe", {"site": site, "kws": kws}, timeout=1800)["message"])
            st = remote_state(site)
            print_serp_report(st["site"], st["serp"], site, st["today"])
            return
        st = remote_state(site)
        if a.action == "keywords":
            print_serp_scope(site, st["site"], st["serp"])
            return
        print_serp_report(st["site"], st["serp"], site, st["today"])
        return

    sys.exit(f"✗ 远端模式下还不支持这条命令：{a.cmd}")


# ---------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser(description="多站点 SEO/GEO 运营平台")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("sites")
    p_plan = sub.add_parser("plan"); p_plan.add_argument("--site", required=True)
    p_plan.add_argument("--markets", help="临时覆盖目标市场，如 cn 或 intl 或 cn,intl（不改站点档案）")
    p_audit = sub.add_parser("audit"); p_audit.add_argument("--site", required=True)
    p_step = sub.add_parser("step"); p_step.add_argument("--site", required=True)
    p_step.add_argument("--id", required=True)
    p_step.add_argument("--done", action="store_true"); p_step.add_argument("--undo", action="store_true")
    p_step.add_argument("--note", default="")

    p_c = sub.add_parser("content")
    p_c.add_argument("action", choices=["add", "publish", "list"])
    p_c.add_argument("--site", required=True); p_c.add_argument("--title"); p_c.add_argument("--channel")
    p_c.add_argument("--market"); p_c.add_argument("--pillar"); p_c.add_argument("--note")
    p_c.add_argument("--id", type=int); p_c.add_argument("--url")

    p_w = sub.add_parser("watch")
    p_w.add_argument("action", choices=["add", "check", "list"])
    p_w.add_argument("--site", required=True); p_w.add_argument("--url")
    p_w.add_argument("--kind", choices=["mention", "opportunity", "profile", "backlink"])
    p_w.add_argument("--market"); p_w.add_argument("--channel"); p_w.add_argument("--note")

    p_jobs = sub.add_parser("jobs", help="列出定时任务与运行状态")
    p_jobs.add_argument("--site", required=True)
    p_ai = sub.add_parser("ai", help="AI 可见性：引擎接入状态 / 探测 / 人工登记 / 报告")
    p_ai.add_argument("action", choices=["engines", "probe", "log", "show", "fanout"])
    p_ai.add_argument("--site", required=True)
    p_ai.add_argument("--market"); p_ai.add_argument("--engine")
    p_ai.add_argument("--limit", type=int)
    p_ai.add_argument("--seeds", help="fanout 用：业务主题种子词（逗号分隔，中英都可以）")
    p_ai.add_argument("--apply", action="store_true", help="fanout 出的建议直接写入档案（默认只看不写）")
    p_ai.add_argument("--marks", help="人工登记用，形如 \"0:ma,1:n\"（ma=提到且准确 / m=提到了但说不清 / n=没提到）")
    p_ai.add_argument("--note", default="")
    p_pf = sub.add_parser("perf", help="页面性能：监控范围 / 探测 / 报告（Google Lighthouse，移动端优先）")
    p_pf.add_argument("action", choices=["probe", "show", "pages"])
    p_pf.add_argument("--site", required=True)
    p_pf.add_argument("--pages", help="只测这些路径（逗号分隔）；不填就按站点档案的 perf.watch")
    p_pf.add_argument("--strategies", help="mobile,desktop；不填就按站点档案（默认只测手机版）")
    p_sp = sub.add_parser("serp", help="关键词排名：监控词 / 探测 / 报告（Google 美国区 + 百度中国区，前 100 名）")
    p_sp.add_argument("action", choices=["probe", "show", "keywords", "fanout"])
    p_sp.add_argument("--site", required=True)
    p_sp.add_argument("--kws", help="只查这些词（逗号分隔）；不填就按站点档案的 serp.keywords")
    p_sp.add_argument("--seeds", help="fanout 用：种子词（逗号分隔）；不填就拿现有监控词当种子")
    p_sp.add_argument("--apply", action="store_true", help="fanout 出的建议直接写入档案（默认只看不写）")
    p_jr = sub.add_parser("job-run", help="手动跑一次机器可判定的定时任务")
    p_jr.add_argument("--site", required=True); p_jr.add_argument("--id", required=True)
    p_jm = sub.add_parser("job-mark", help="登记一个纯人工任务已完成")
    p_jm.add_argument("--site", required=True); p_jm.add_argument("--id", required=True)
    p_jm.add_argument("--note", default="")

    p_add = sub.add_parser("site-add", help="把新站点加进平台（等价于 UI 里点「添加站点」）")
    p_add.add_argument("--domain", required=True)
    p_add.add_argument("--name", default="")
    p_add.add_argument("--base", default="", help="站点正式地址；不填按 https://<域名>")
    p_add.add_argument("--markets", default="cn",
                       help="cn 国内 / intl 国外 / cn,intl 两个都要（顺序即优先级）")
    p_add.add_argument("--brand-cn", dest="brand_cn", default="")
    p_add.add_argument("--brand-en", dest="brand_en", default="")
    p_add.add_argument("--operator", default="")
    p_add.add_argument("--notes", default="")

    p_pw = sub.add_parser("passwd", help="设置访问口令（对外供 growth 子域访问前必须做）")
    p_pw.add_argument("--password", help="不传则在终端交互输入（推荐，口令不进命令历史）")
    p_pw.add_argument("--local-bypass", choices=["on", "off"],
                      help="本机访问是否免登录，默认 on；远程访问一律要登录")
    p_pw.add_argument("--logout-all", action="store_true", help="顺带让所有已登录会话失效")
    p_pw.add_argument("--status", action="store_true", help="只看当前口令状态，不做修改")

    sub.add_parser("console")
    p_fw = sub.add_parser("framework", help="内容框架 / 内链 / 外链三条产线的进度（终端版，同 UI）")
    p_fw.add_argument("--site", required=True)
    p_sv = sub.add_parser("serve", help="启动控制台（UI 入口，读写同一份数据）")
    p_sv.add_argument("--port", type=int, default=8787)
    p_sv.add_argument("--host", default="127.0.0.1",
                      help="默认只绑本机；对外/反向代理用 0.0.0.0（必须先设口令）")
    p_sv.add_argument("--site")
    p_sv.add_argument("--require-auth", action="store_true",
                      help="本机访问也要求登录（用来预演线上行为）")
    p_sv.add_argument("--no-open", action="store_true")

    # 每条子命令都能临时改回本机数据；不写 --local 时，只要配了 config/remote.json 就自动走服务器
    for _p in sub.choices.values():
        _p.add_argument("--local", action="store_true",
                        help="强制用本机那份数据（默认走服务器上那一份）")

    a = ap.parse_args()

    if remote_enabled() and not getattr(a, "local", False):
        if a.cmd in ("serve", "passwd"):
            sys.exit("✗ serve / passwd 只在服务器上跑：面板由服务器上的 gp-growth 容器常驻，口令也在那台机器上设。\n"
                     "  确要在本机跑，加 --local")
        return run_remote(a)

    if remote_enabled() and getattr(a, "local", False):
        print("⚠ 当前用的是本机那份数据（--local）：它只是旧副本，权威数据在服务器上。\n"
              "  写操作会落到本机、和服务器分叉。只在排障时用；平时去掉 --local。\n", file=sys.stderr)

    if a.cmd == "sites":
        for s in sites():
            print(f"{s['domain']:<22} {s['name']:<16} 市场 {','.join(s.get('markets',[])) or '—'}  阶段 {s.get('stage','—')}")
    elif a.cmd == "plan":
        render_plan(a.site, getattr(a, "markets", None))
    elif a.cmd == "audit":
        audit_site(a.site)
    elif a.cmd == "step":
        done = None if not (a.done or a.undo) else (bool(a.done) and not a.undo)
        try:
            print("✓ " + act_step(a.site, a.id, done, a.note)["message"])
        except ValueError as e:
            sys.exit(f"✗ {e}")
    elif a.cmd == "content":
        content_cmd(a)
    elif a.cmd == "watch":
        watch_cmd(a)
    elif a.cmd == "jobs":
        print_jobs(jobs_state(a.site))
    elif a.cmd == "job-run":
        try:
            print("✓ " + act_job_run(a.site, a.id)["message"])
        except ValueError as e:
            sys.exit(f"✗ {e}")
    elif a.cmd == "job-mark":
        try:
            print("✓ " + act_job_mark(a.site, a.id, a.note)["message"])
        except ValueError as e:
            sys.exit(f"✗ {e}")
    elif a.cmd == "site-add":
        try:
            r = act_site_add(a.domain, a.name, a.base, a.markets, a.brand_cn, a.brand_en,
                             a.operator, a.notes)
        except ValueError as e:
            sys.exit(f"✗ {e}")
        print("✓ " + r["message"])
        print(f"  档案已建：sites/{r['domain']}.json")
        print(f"  接着跑：gp.py audit --site {r['domain']}　然后　gp.py plan --site {r['domain']}")
    elif a.cmd == "passwd":
        cfg = auth_cfg()
        if a.status:
            print(f"口令：{'已设置' if auth_has_password() else '未设置'}"
                  f"　更新于 {cfg.get('updated') or '—'}　有效会话 {len(cfg.get('sessions') or {})} 个"
                  f"　本机免登录：{'开' if cfg.get('local_bypass', True) else '关'}")
        else:
            pw = a.password
            if not pw:
                import getpass
                pw = (getpass.getpass("设置访问口令（至少 6 位）：") or "").strip()
                if pw != (getpass.getpass("再输一次：") or "").strip():
                    sys.exit("✗ 两次输入不一致")
            lb = None if a.local_bypass is None else (a.local_bypass == "on")
            try:
                auth_set_password(pw, local_bypass=lb, logout_all=True)
            except ValueError as e:
                sys.exit(f"✗ {e}")
            print("✓ 口令已更新，所有旧会话已失效")
            print(f"  本机访问：{'免登录' if auth_cfg().get('local_bypass', True) else '也要登录'}"
                  "　|　对外访问（--host 0.0.0.0 / growth 子域）：一律要求登录")
    elif a.cmd == "console":
        console()
    elif a.cmd == "framework":
        framework_report(a.site)
    elif a.cmd == "ai":
        ai_cmd(a)
    elif a.cmd == "perf":
        perf_cmd(a)
    elif a.cmd == "serp":
        serp_cmd(a)
    elif a.cmd == "serve":
        serve(a.port, not a.no_open, a.site, a.host, a.require_auth)


if __name__ == "__main__":
    main()
