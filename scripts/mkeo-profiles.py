#!/usr/bin/env python3
"""mkeo-profiles.py — 核对 sameAs 档案里的表述是否与 C1 定义一致。

    python mkeo-profiles.py                    # 读 /index.html 的 sameAs 逐个核
    python mkeo-profiles.py --expect "可读、可信、可见、可测"
    python mkeo-profiles.py --json

对应框架叶子 MKEO-S4-N2-L01（档案在说别的话，比没有档案更糟）
与 MKEO-S4-N2-L02（抓不到不等于不存在）。

为什么需要这个工具
------------------
S3-N2 的验收是「逐条 HTTP 200 探测」——它只证明档案点得开，
不证明档案里说的是什么。2026-12-14 实测自己的四个档案，
四个里只有一个的表述和 C1 对得上：有一个把 MKEO 描述成了
一堆脚本（还把 Lighthouse 性能算进去），有一个只有导航标签。
这种事 sitemap 审计永远看不见，因为它发生在别人家的域名上。

判定口径
--------
不做好坏评分，只做三件事：
1. 状态码分类：200 / 爬虫墙(403,999) / 其他 —— 爬虫墙不等于没了
2. 抽正文：取页面里最长的一段文本，判断是否含定义关键词
3. 把原文抄出来给人看 —— 最终是人判断，工具只负责把它摆到眼前
"""
import argparse
import io
import json
import re
import sys
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (compatible; mkeo-profiles/1.0; +https://mkeo.io/usage/)"
TIMEOUT = 25
# 视为"拒绝爬虫"的状态码：是墙，不是不存在
# 视为"不是内容本身"的状态码：墙，不是不存在。
# 451 = 因法律原因不可用（领英对部分地区就是 451），性质是"被挡住"而非"没了"。
BOT_WALL = {403, 429, 451, 999}

# 抓到这些字样说明拿到的是登录墙/申诉页/首页推荐，不是档案正文。
# 2026-12-14 实测踩到：Gitee 返回 200 但正文是"申诉"提示页，
# GitHub 返回 200 但抓到了全站导航，工具却把两者都当成档案内容去比对，
# 于是判成"表述与定义不同"——那是把抓取失败误判成内容错误。
WALL_MARKERS = (
    "Sign in Products Platform", "可点击提交进行申诉", "请登录", "立即登录",
    "Log in to", "Sign in to continue", "Access Denied", "Enable JavaScript",
)


def fetch(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            raw = r.read()
            return r.status, raw.decode(r.headers.get_content_charset() or "utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception:
        return 0, ""


def text_of(html):
    t = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", html, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"&nbsp;?", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def longest_paragraph(html, keyword):
    """找一个包含关键词的最长段落；找不到就返回最长的几段之一。"""
    paras = [text_of(p) for p in re.findall(r"<p[\s\S]*?</p>", html, flags=re.I)]
    paras = [p for p in paras if len(p) > 40]
    with_kw = [p for p in paras if keyword.lower() in p.lower()]
    pool = with_kw or paras
    if not pool:
        t = text_of(html)
        i = t.lower().find(keyword.lower())
        return t[max(0, i - 120):i + 260] if i >= 0 else t[:300]
    return max(pool, key=len)[:400]


def sameas_of(base):
    st, html = fetch(base.rstrip("/") + "/")
    if st != 200:
        return []
    out = []
    for m in re.finditer(r'"sameAs"\s*:\s*\[([^\]]*)\]', html):
        out += re.findall(r'"(https?://[^"]+)"', m.group(1))
    return sorted(set(out))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="https://mkeo.io")
    ap.add_argument("--expect", default="可读、可信、可见、可测",
                    help="定义句的关键词，用来判断档案里有没有在讲同一件事")
    ap.add_argument("--json", action="store_true")
    # ★ 断网也能用：从本地已构建的 index.html 里读 sameAs。
    #   线上抓取会因网络/缓存/CF 改写而不稳，本地文件是确定的。
    ap.add_argument("--from-file", default=None, metavar="HTML",
                    help="从本地 HTML 读 sameAs，不抓首页")
    a = ap.parse_args()

    if a.from_file:
        html = io.open(a.from_file, encoding="utf-8").read()
        links = []
        for m in re.finditer(r'"sameAs"\s*:\s*\[([^\]]*)\]', html):
            links += re.findall(r'"(https?://[^"]+)"', m.group(1))
        links = sorted(set(links))
    else:
        links = sameas_of(a.site)
    if not links:
        print(f"没在 {a.site} 的首页找到 sameAs", file=sys.stderr)
        return 2

    rows = []
    for u in links:
        st, html = fetch(u)
        if st == 200:
            html_text = text_of(html)
            walled = any(mk in html_text for mk in WALL_MARKERS)
            if walled:
                kind, note = "wall", "200 但内容是登录墙/提示页"
                para, judge = "", "抓到的是墙不是档案 —— 需要人手动看一眼"
                rows.append({"url": u, "status": st, "kind": kind,
                             "note": note, "judge": judge, "quote": para})
                continue
            kind, note = "live", "可达"
            para = longest_paragraph(html, "MKEO")
            # 只做提示，不做判决：关键词齐不齐
            kw = [k for k in a.expect.split("、") if k]
            hit = sum(1 for k in kw if k in para)
            if "MKEO" not in para:
                judge = "没读到 MKEO —— 需要人看"
            elif hit >= max(2, len(kw) - 1):
                judge = "表述接近定义"
            else:
                judge = "表述与定义明显不同 —— 需要人看"
        elif st in BOT_WALL:
            kind, note = "wall", "爬虫墙（不是不存在）"
            para, judge = "", "抓不到：403/429/999 是墙。要人手动看一眼"
        elif st == 0:
            kind, note = "error", "连不上"
            para, judge = "", "抓不到：网络问题，不等于档案没了"
        else:
            kind, note = "missing", f"HTTP {st}"
            para, judge = "", "档案疑似不存在 —— 这是真的需要处理"
        rows.append({"url": u, "status": st, "kind": kind,
                     "note": note, "judge": judge, "quote": para})

    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0

    print(f"\nsameAs 核对 · {a.site}")
    print("=" * 66)
    for r in rows:
        mark = {"live": "OK ", "wall": "墙 ", "error": "网 ", "missing": "缺 "}[r["kind"]]
        print(f"\n[{mark}] {r['status']}  {r['url']}")
        print(f"       判定：{r['judge']}")
        if r["quote"]:
            q = r["quote"][:220] + ("…" if len(r["quote"]) > 220 else "")
            print(f"       原文：{q}")

    bad = [r for r in rows if r["kind"] == "missing"]
    wall = [r for r in rows if r["kind"] == "wall"]
    print("\n" + "-" * 66)
    print(f"  档案 {len(rows)} 个：可达 {sum(1 for r in rows if r['kind']=='live')}"
          f"，爬虫墙 {len(wall)}，缺 {len(bad)}")
    if wall:
        print(f"  爬虫墙 {len(wall)} 个 —— 不等于档案没了，但等于这条互证无法被机器核到")
        print()
        # 墙分两种，处理方式不同：
        #   a) 返回 200 但正文是导航/申诉页 —— 页面在，内容被挡；
        #      人打开浏览器能看到全部（GitHub、Gitee 属于这类）
        #   b) 非 200 的墙（451/403/999）—— 连页面都拿不到；
        #      人要自己想想能不能访问（领英 451 属于这类）
        soft = [r for r in wall if r["status"] == 200]
        hard = [r for r in wall if r["status"] != 200]
        if soft:
            print("  页面在、内容被挡（浏览器里能看到全部）：")
            for r in soft:
                print(f"    · {r['url']}")
        if hard:
            print("  连页面都拿不到（可能要登录/地区限制）：")
            for r in hard:
                print(f"    · {r['url']}  ({r['status']})")
        print()
        print("  要做的事：手动打开，抄下第一段，与 C1 定义句对照，记一条「已核验 + 日期」。")
        print("  不要为这件事去做反反爬 —— 记录「读不到」比伪造一个读数诚实。")
    live_n = sum(1 for r in rows if r["kind"] == "live")
    if live_n == 0:
        print("\n  ★★ 一个也没读到正文。这不是工具坏了，是这些平台都在挡爬虫。")
        print("     结论：这条规则只能靠人手动核，不能靠自动抓。")
        print("     对策：把每个档案的第一段抄进 questions 那类清单里，")
        print("     定期人工复核；不要为这件事去搞反反爬。")
    elif live_n < len(rows) / 2:
        print(f"\n  ★ 只读到 {live_n}/{len(rows)} 个正文，其余是墙。")
        print("     爬虫能核的只是一小部分，剩下的需要人手动看。")
    print("  ★ 工具只把原文摆出来，最终判断要人读那一段。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
