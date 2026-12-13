#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mkeo-report.py —— 把审计结果（+可选的 AI 探针结果）变成一份单文件 HTML 报告。

为什么要有这个东西：交接报告是 Markdown 表格，适合自己看，不适合转给客户。
同行真正需要的是「跑完之后能直接发出去」的一份东西。所以：

  一个文件、零依赖（只有标准库）、内嵌 CSS、图表用手写 SVG。
  不引 CDN、不需要联网、双击就能开、也能直接发给别人。

用法：

  # 只做技术面
  python mkeo-check.py https://example.com --json > check.json
  python mkeo-report.py check.json -o report.html

  # 技术面 + AI 认识度（探针结果是 mkeo-probe.py 生成的 JSON）
  python mkeo-report.py check.json --probe probe.json -o report.html

★ 只用真实数据。没有的就不画——报告里绝不出现示意值、行业均值或预测曲线。
   一个空白比一根编造的柱子诚实得多。
"""
import argparse
import datetime
import html
import json
import re
import sys

# ---------- 极简 SVG 图 ----------


def donut(pass_n, fail_n, manual_n):
    """通过/不通过/需人工 的环图。返回内联 SVG。"""
    total = pass_n + fail_n + manual_n
    if total == 0:
        return ""
    R, r, CX, CY = 54, 36, 70, 70
    segs = [(pass_n, "#1F7A3D"), (fail_n, "#B42318"), (manual_n, "#C08A2E")]
    parts, acc = [], 0.0
    for n, color in segs:
        if n == 0:
            continue
        frac = n / total
        a0 = acc * 360 - 90
        a1 = (acc + frac) * 360 - 90
        acc += frac
        large = 1 if frac > 0.5 else 0
        x0, y0 = CX + R * _cos(a0), CY + R * _sin(a0)
        x1, y1 = CX + R * _cos(a1), CY + R * _sin(a1)
        x2, y2 = CX + r * _cos(a1), CY + r * _sin(a1)
        x3, y3 = CX + r * _cos(a0), CY + r * _sin(a0)
        if abs(frac - 1.0) < 1e-9:
            d = (f"M {CX} {CY - R} A {R} {R} 0 1 1 {CX - 0.01} {CY - R} Z "
                 f"M {CX} {CY - r} A {r} {r} 0 1 0 {CX + 0.01} {CY - r} Z")
        else:
            d = (f"M {x0:.2f} {y0:.2f} A {R} {R} 0 {large} 1 {x1:.2f} {y1:.2f} "
                 f"L {x2:.2f} {y2:.2f} A {r} {r} 0 {large} 0 {x3:.2f} {y3:.2f} Z")
        parts.append(f'<path d="{d}" fill="{color}" fill-rule="evenodd"/>')
    pct = round(pass_n / total * 100)
    # 数字放环心，字号压到环内径以内，避免压到色块上
    return (f'<svg viewBox="0 0 140 140" width="150" height="150" role="img" '
            f'aria-label="{pass_n} 项通过、{fail_n} 项不通过、{manual_n} 项需人工">'
            + "".join(parts)
            + f'<text x="70" y="68" text-anchor="middle" font-size="24" font-weight="700" fill="#1F1D2B">{pct}%</text>'
            + f'<text x="70" y="85" text-anchor="middle" font-size="9.5" fill="#6B6879">机器可判定项</text>'
            + f'<text x="70" y="97" text-anchor="middle" font-size="9.5" fill="#6B6879">通过</text>'
            + "</svg>")


def _cos(deg):
    import math
    return math.cos(deg * math.pi / 180)


def _sin(deg):
    import math
    return math.sin(deg * math.pi / 180)


def bar_rows(items, value_key="value", label_key="label", color="#4A43B8", maxv=None):
    """横向条形。items: [{'label':..,'value':..,'display':..,'note':..}]。
    值可为 None（画成空条 + 「样本不足」）。
    """
    if not items:
        return ""
    vals = [i[value_key] for i in items if isinstance(i.get(value_key), (int, float))]
    top = maxv or (max(vals) if vals else 1)
    top = top if top else 1
    LABEL_W, BAR_X, BAR_W, ROW_H = 78, 90, 250, 30
    rows, y = [], 0
    for it in items:
        v = it.get(value_key)
        known = isinstance(v, (int, float))
        v = v if known else 0
        lab = html.escape(str(it.get(label_key, "")))
        disp = html.escape(str(it.get("display", "")))
        w = 0 if v == 0 else max(4, round(v / top * BAR_W))
        rows.append(
            f'<g transform="translate(0,{y})">'
            f'<text x="0" y="17" font-size="12.5" fill="#3A3748">{lab}</text>'
            f'<rect x="{BAR_X}" y="5" width="{BAR_W}" height="16" fill="#EEEDE6" rx="4"/>'
            + (f'<rect x="{BAR_X}" y="5" width="{w}" height="16" fill="{color}" rx="4"/>' if w else "")
            + f'<text x="{BAR_X + BAR_W + 10}" y="18" font-size="12" fill="#56536B">{disp}</text>'
            + "</g>"
        )
        y += ROW_H
    return (f'<svg viewBox="0 0 {BAR_X + BAR_W + 130} {y}" width="100%" '
            f'style="max-width:470px;height:auto;display:block;margin:12px 0" role="img">'
            + "".join(rows) + "</svg>")


# ---------- 页面 ----------

CSS = """
:root{--ink:#1F1D2B;--mut:#6B6879;--paper:#FAFAF8;--card:#fff;--line:#E6E4DC;
      --brand:#4A43B8;--brand2:#6A63D9;--ok:#1F7A3D;--bad:#B42318;--warn:#C08A2E}
*{box-sizing:border-box}
body{font-family:-apple-system,"Segoe UI",Roboto,"Helvetica Neue","PingFang SC","Microsoft YaHei",sans-serif;
     max-width:860px;margin:0 auto;padding:0 22px 56px;color:var(--ink);line-height:1.8;background:var(--paper)}
h1,h2,h3{font-family:Georgia,"Times New Roman","Songti SC","SimSun",serif;line-height:1.32;margin:0 0 10px}
h1{font-size:30px;margin-top:34px}
h2{font-size:21px;margin-top:38px;padding-top:22px;border-top:1px solid var(--line)}
h3{font-size:16px;margin-top:22px}
.lead{color:var(--mut);font-size:15.5px;margin:0 0 26px}
.meta{font-size:12.5px;color:var(--mut);margin:0 0 30px;padding:10px 0;border-top:1px solid var(--line);border-bottom:1px solid var(--line)}
.hero{display:flex;gap:26px;align-items:center;flex-wrap:wrap;background:var(--card);border:1px solid var(--line);
      border-radius:14px;padding:20px 24px;margin:0 0 8px}
.hero .fig{flex:none}
.hero .txt{flex:1;min-width:230px}
.hero .txt p{margin:0 0 6px;font-size:14.5px}
.kpi{display:flex;gap:26px;flex-wrap:wrap;margin:14px 0 0}
.kpi div{display:flex;flex-direction:column;line-height:1.25}
.kpi b{font-size:23px;color:var(--ink);font-family:Georgia,serif}
.kpi span{font-size:12px;color:var(--mut);letter-spacing:.3px}
table{width:100%;border-collapse:collapse;margin:14px 0;font-size:14px}
th,td{text-align:left;padding:10px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12.5px;color:var(--mut);font-weight:600;letter-spacing:.3px}
td.id{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px;white-space:nowrap;color:#56536B}
.tag{display:inline-block;font-size:11.5px;padding:1px 8px;border-radius:99px;font-weight:600}
.t-pass{background:#E8F3EB;color:var(--ok)}
.t-fail{background:#FDECEA;color:var(--bad)}
.t-manual{background:#FFF6E5;color:#8A6116}
.note{background:#F4F3EE;border-left:3px solid var(--brand);border-radius:0 10px 10px 0;padding:14px 16px;margin:18px 0;font-size:14.5px}
.warn{background:#FFF8EC;border-left:3px solid var(--warn);border-radius:0 10px 10px 0;padding:14px 16px;margin:18px 0;font-size:14.5px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px;margin:0 0 14px}
.card .n{font-size:11.5px;letter-spacing:1.4px;color:var(--brand2);margin-bottom:3px}
.card h3{margin:0 0 8px;font-size:17px}
.card p{margin:0 0 8px;font-size:14.5px}
.card .kv{font-size:13px;color:var(--mut);margin:0}
.scroll{overflow-x:auto;-webkit-overflow-scrolling:touch;max-width:100%}
code{background:#F1F0EA;padding:1px 5px;border-radius:4px;font-size:12.5px;font-family:ui-monospace,Menlo,monospace}
footer{border-top:1px solid var(--line);margin-top:46px;padding-top:16px;font-size:12px;color:var(--mut)}
@media(max-width:640px){h1{font-size:24px}.hero{gap:16px}td.id{white-space:normal}}
"""

# ★ "stat" 必须与 "error" 分开。stat = 测了，但不判 pass/fail（例如有效入链、
#   同簇占比、支持缝隙）；error = 没测成（超时、抓取不全）。把 stat 归进 error，
#   客户会读成"工具坏了"，而实际是"这项本来就不给通过/不通过"。
#   2026-12-14 实测踩到：5 个 stat 项全被渲染成「未测成」。
STATUS_ZH = {"pass": ("通过", "t-pass"), "fail": ("不通过", "t-fail"),
             "manual": ("需人工", "t-manual"), "error": ("未测成", "t-manual"),
             "stat": ("仅统计", "t-manual")}


def render(check, probe, title, client):
    results = check.get("results", [])
    n_pass = sum(1 for r in results if r["status"] == "pass")
    n_fail = sum(1 for r in results if r["status"] == "fail")
    n_manual = sum(1 for r in results if r["status"] == "manual")
    n_stat = sum(1 for r in results if r["status"] == "stat")
    # 兜底只收真正"没测成"的：error，或任何未登记的状态。stat 单独计。
    n_err = sum(1 for r in results
                if r["status"] not in ("pass", "fail", "manual", "stat"))
    url = check.get("url", "")
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    out = []
    A = out.append
    A(f'<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">')
    A('<meta name="viewport" content="width=device-width,initial-scale=1">')
    A(f'<title>{html.escape(title)} — 审计报告</title>')
    A(f'<style>{CSS}</style></head><body>')

    A(f'<h1>{html.escape(title)}</h1>')
    A('<p class="lead">这份报告只包含两样东西：<b>机器测出来的结果</b>，和<b>你该怎么自己复核</b>。'
      '没有评分、没有行业排名、没有预测曲线——那些东西填不出来就别写。</p>')
    A(f'<p class="meta">站点 <b>{html.escape(url)}</b> · 生成于 {now} · '
      f'客户 {html.escape(client) if client else "—"} · '
      f'口径 <a href="https://mkeo.io/zh/framework/">MKEO 框架</a></p>')

    # hero
    A('<div class="hero">')
    A(f'<div class="fig">{donut(n_pass, n_fail, n_manual + n_stat + n_err)}</div>')
    A('<div class="txt">')
    if n_fail == 0:
        A('<p><b>机器可判定项全部通过。</b>这代表机器读得到这个站——不代表模型认识它。</p>')
    else:
        A(f'<p><b>有 {n_fail} 项不通过。</b>每一项在下面都给了「怎么修」和「怎么自己验」。</p>')
    A('<div class="kpi">')
    A(f'<div><b>{n_pass}</b><span>通过</span></div><div><b>{n_fail}</b><span>不通过</span></div>'
      f'<div><b>{n_manual}</b><span>需人工</span></div>')
    if n_stat:
        A(f'<div><b>{n_stat}</b><span>仅统计</span></div>')
    if n_err:
        A(f'<div><b>{n_err}</b><span>未测成</span></div>')
    A('</div></div></div>')

    A('<div class="warn"><b>先看这句话再往下读。</b>本报告的判定范围只有 '
      f'<b>{n_pass + n_fail}</b> 项机器可判定检查。框架其余节点靠人读内容判断，'
      f'本报告一律标「需人工」<b>不给分</b>。<b>如果谁把「全部通过」说成「全部节点达标」，那是虚报。</b>'
      + (f'<br><b>「仅统计」那 {n_stat} 项</b>是测过的，只是不判通过/不通过（例如有效入链条数、'
         f'支持缝隙条数）——把它们读成「没测成」是误读，读成「通过」也是误读。</b>' if n_stat else '')
      + '</div>')

    # 逐项
    A('<h2>一、逐项结果</h2>')
    A('<div class="scroll"><table><tr><th>节点</th><th>检查</th><th>结果</th><th>观察到的</th></tr>')
    order = {"fail": 0, "manual": 1, "pass": 2}
    for r in sorted(results, key=lambda x: order.get(x["status"], 3)):
        zh, cls = STATUS_ZH.get(r["status"], (r["status"], "t-manual"))
        A(f'<tr><td class="id">{html.escape(r["id"])}</td>'
          f'<td>{html.escape(r.get("name", ""))}</td>'
          f'<td><span class="tag {cls}">{zh}</span></td>'
          f'<td>{html.escape(r.get("detail", ""))}</td></tr>')
    A('</table></div>')

    # 不通过项怎么修
    fails = [r for r in results if r["status"] == "fail"]
    if fails:
        A('<h2>二、不通过的项，具体怎么修</h2>')
        A('<p>「不通过」本身没有价值，有价值的是下一步做什么，以及你怎么自己确认改对了。</p>')
        for r in fails:
            A('<div class="card">')
            A(f'<div class="n">{html.escape(r["id"])}</div>')
            A(f'<h3>{html.escape(r.get("name", ""))}</h3>')
            A(f'<p><b>现象：</b>{html.escape(r.get("detail", ""))}</p>')
            verify = r.get("verify", "")
            if verify:
                A(f'<p><b>怎么自己验：</b>{html.escape(verify)}</p>')
            A('</div>')

    # AI 面
    if probe:
        A('<h2>三、模型认不认识你</h2>')
        A('<p>技术面只证明<b>机器读得到</b>你。它证明不了<b>机器认识</b>你——那只能真去问。'
          '下面是四家引擎的实际回答统计。</p>')
        sm = probe.get("summary", {})

        def fmt(v):
            return f"{round(v*100)}%" if isinstance(v, (int, float)) else "样本不足"

        def all_zero(key):
            vs = [s.get(key) for s in sm.values() if isinstance(s.get(key), (int, float))]
            return bool(vs) and all(v == 0 for v in vs)

        # 全是 0 时不画四条空条 —— 图的价值在于对比，四条都是零没有对比可言，
        # 直接把结论写成一句话更有用。
        if all_zero("recognition_rate"):
            unk = sum(s.get("recognition_unknown", 0) for s in sm.values())
            n = sum(s.get("recognition_n", 0) for s in sm.values())
            A(f'<div class="warn"><b>认识度：{len(sm)} 家引擎全部为 0。</b>'
              f'共 {n} 次「它是谁」的提问，没有一次答对。其中 <b>{unk} 次模型明确说「不认识」</b>'
              f'——这比答错更有信息量：它说明这个品牌还没进语料，不是被说错了。</div>')
        else:
            A('<h3>认识度 —— 问「X 是什么」时答对的比例</h3>')
            A(bar_rows([{"label": eid,
                         "value": s.get("recognition_rate") if isinstance(s.get("recognition_rate"), (int, float)) else None,
                         "display": fmt(s.get("recognition_rate"))}
                        for eid, s in sm.items()], maxv=1, color="#4A43B8"))

        if all_zero("recommendation_rate"):
            A(f'<div class="warn"><b>推荐度：{len(sm)} 家全部为 0。</b>'
              '问品类问题（不含品牌名）时，没有一家主动提到你。<b>这一项比认识度更难拿</b>，'
              '因为它要求模型在「推荐谁」的决策里想起你。</div>')
        else:
            A('<h3>推荐度 —— 问品类问题时主动提到你的比例</h3>')
            A(bar_rows([{"label": eid,
                         "value": s.get("recommendation_rate") if isinstance(s.get("recommendation_rate"), (int, float)) else None,
                         "display": fmt(s.get("recommendation_rate"))}
                        for eid, s in sm.items()], maxv=1, color="#2E7D5B"))

        A('<div class="scroll"><table><tr><th>引擎</th><th>调用</th><th>认识度</th><th>推荐度</th><th>其中「承认不知道」</th></tr>')
        for eid, s in sm.items():
            A(f'<tr><td>{html.escape(eid)}</td>'
              f'<td>{s.get("ok")}/{s.get("calls")}</td>'
              f'<td>{fmt(s.get("recognition_rate"))}</td>'
              f'<td>{fmt(s.get("recommendation_rate"))}</td>'
              f'<td>{s.get("recognition_unknown", 0)}</td></tr>')
        A('</table></div>')
        A('<div class="note"><b>「承认不知道」和「答错」是两件事，修法完全相反。</b>'
          '模型明说「不认识这个缩写」是有价值的信号：它说明你的实体还没进语料，要补的是第三方证据。'
          '而模型编一个定义出来，要补的是纠错与实体消歧。所以本报告把两者分开记，不合成一个分数。</div>')

    # 复现
    A('<h2>四、怎么复核这份报告</h2>')
    A('<p>技术面这一半，任何人一条命令就能跑出同样的结果：</p>')
    A(f'<div class="note"><code>curl -O https://mkeo.io/mkeo-check.py</code><br>'
      f'<code>python mkeo-check.py {html.escape(url)}</code></div>')
    if probe:
        A('<p>AI 面这一半需要各家的 API key——<b>采集花钱，复核不花钱</b>。'
          '探针脚本在你自己的机器上跑，结果只写本地文件：</p>')
        A('<div class="note"><code>curl -O https://mkeo.io/mkeo-probe.py</code></div>')

    A('<div class="note"><b>这份报告刻意没有的东西。</b>没有总分、没有百分位排名、没有「你的得分超过 87% 同行」。'
      '原因很简单：这些数字没有可复算的来源，写上去好看，但客户拿着它做不了任何决定。'
      '<b>能被独立复核的，才叫测量。</b></div>')

    A('<footer>由 <a href="https://mkeo.io/zh/">MKEO</a> 口径生成 · '
      '<a href="https://www.mkd-ai.com/">MKD Studio</a> · '
      '本文件为单文件 HTML，不依赖任何外部资源，可直接转发</footer>')
    A('</body></html>')
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description="把审计结果变成单文件 HTML 报告")
    ap.add_argument("check_json", help="mkeo-check.py --json 的输出文件")
    ap.add_argument("--probe", default="", help="mkeo-probe.py 生成的 JSON（可选）")
    ap.add_argument("--title", default="", help="报告标题（默认用域名）")
    ap.add_argument("--client", default="", help="客户名（可选）")
    ap.add_argument("-o", "--out", default="", help="输出 HTML（默认 report.html）")
    a = ap.parse_args()

    with open(a.check_json, encoding="utf-8") as f:
        check = json.load(f)
    probe = None
    if a.probe:
        with open(a.probe, encoding="utf-8") as f:
            probe = json.load(f)

    url = check.get("url", "")
    domain = re.sub(r"^https?://", "", url).rstrip("/")
    title = a.title or f"{domain} 审计报告"
    out = a.out or "report.html"
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(render(check, probe, title, a.client))
    n = len(check.get("results", []))
    print(f"报告已生成：{out}  （{n} 项检查{'，含 AI 认识度' if probe else ''}）")
    print("单文件，无外部依赖，双击可开，可直接转发。")


if __name__ == "__main__":
    sys.exit(main())
