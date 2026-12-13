#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mkeo-probe.py —— 给任意站点跑一轮 AI 认识度/推荐度探测。

设计目标：一个文件、零依赖（只有 Python 标准库）、不联网除模型 API 之外、
不向任何服务器回传结果。**结果只落在你本机的 JSON 里。**

用法（最少三条命令）：

    export DEEPSEEK_API_KEY=sk-xxxx        # 你提供的 key，用哪家填哪家
    python mkeo-probe.py https://你的站 --brand 你的品牌名
    # 结果写到 ./mkeo-probe-<域名>-<时间>.json

    可选：--engines deepseek,qwen      只跑指定的引擎（默认跑所有找到 key 的）
          --runs 3                     每个问法跑几次（默认 3，最少 3 才有意义）
          --questions "问句1|问句2"     自定义问法（默认自动生成两条）
          --market cn|intl             市场（影响自动问法的语言与默认引擎）

★ 先说清成本：每次调用都花你自己的钱。跑之前脚本会先打印「将发起 N 次调用」并要你确认；
  加 --yes 可跳过确认（适合脚本化）。

★ 这套判定口径与 mkeo.io 公开的 /metrics/ 一致：
  - 认识度：问「X 是什么」时，回答里有没有独立于问题的实体证据（交叉别名/官网域名/≥2 个业务词）
  - 推荐度：问不含品牌名的品类问题时，有没有主动提到你
  - 模型明说「不知道」记为 unknown（未知），不是 0 分 —— 这两者的修法完全不同
"""
import argparse
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

UA = "mkeo-probe/1.0 (+https://mkeo.io/audit-stripe/)"
CTX = ssl.create_default_context()

# 引擎定义：id → (端点, 默认模型, 环境变量名, 需要固定温度?)
ENGINES = {
    "deepseek": ("https://api.deepseek.com/chat/completions", "deepseek-chat", "DEEPSEEK_API_KEY", None),
    "kimi": ("https://api.moonshot.cn/v1/chat/completions", "kimi-k3", "MOONSHOT_API_KEY", 0.6),
    "qwen": ("https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions", "qwen-plus", "DASHSCOPE_API_KEY", None),
    "glm": ("https://open.bigmodel.cn/api/paas/v4/chat/completions", "glm-5.4", "ZHIPU_API_KEY", None),
}
# Kimi k3 的温度与思考开关成对锁定：关思考只能 0.6，开思考只能 1，没有 0。
# 取「关思考 + 0.6」，答案干净、不含几千字推理；但噪声底线比其他引擎高，报告里要注明。
GLM_MAX_TOKENS = 4000  # glm-5.4 始终思考，900 会被推理吃光导致 content 为空

# 模型明说不知道的短语：自成证据，不需要配名词（2026-12-13 修正）
DISCLAIMER_PHRASES = [
    "not familiar", "no information about", "haven't heard of", "have not heard of",
    "never heard of", "not aware of", "no knowledge of", "unable to find",
    "does not appear to be a widely", "not a widely recognized", "not widely known",
    "cannot find any information", "don't have any information",
    "不熟悉", "不了解", "没有听说过", "没听说过", "未听说过",
    "没有找到", "找不到相关", "不是广为人知", "并非广为人知", "没有广泛", "并未广泛",
    "不是一个广为人知", "没有关于", "无法确认", "不清楚这个",
]


def fetch_title_desc(url):
    """抓站点自身的品牌名与描述，用来生成默认问法。不发多余请求，5 秒超时。"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=10, context=CTX) as r:
            html = r.read(200000).decode("utf-8", "replace")
    except Exception:
        return "", ""
    title = ""
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    if m:
        title = re.sub(r"\s+", " ", m.group(1)).strip()
    desc = ""
    for pat in (r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)',
                r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']description["\']'):
        m = re.search(pat, html, re.I)
        if m:
            desc = re.sub(r"\s+", " ", m.group(1)).strip()
            break
    return title, desc


def call_engine(eid, key, model, question, temperature=0, max_tokens=900, thinking_off=False, timeout=120):
    endpoint = ENGINES[eid][0]
    payload = {"model": model, "messages": [{"role": "user", "content": question}],
               "temperature": temperature, "max_tokens": max_tokens, "stream": False}
    if thinking_off:
        payload["thinking"] = {"type": "disabled"}
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(endpoint, data=body, method="POST", headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + key, "User-Agent": UA})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        msg = data["choices"][0]["message"]
        text = (msg.get("content") or "").strip()
        usage = data.get("usage") or {}
        return {"ok": True, "answer": text, "latency_ms": int((time.time() - t0) * 1000),
                "tokens": usage.get("total_tokens")}
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"HTTP {e.code}：{e.read().decode('utf-8', 'replace')[:200]}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"}


def judge(answer, brand, alt_names, terms):
    """判定一条回答。返回 dict，字段与 mkeo.io 公开数据集一致。

    unknown=True 表示模型明说不知道（记未知，不是 0 分）
    recognized=True 表示有独立于问题的实体证据
    """
    if not answer:
        return {"unknown": False, "recognized": False, "disclaimer": "", "evidence": ""}
    low = answer.lower()

    disclaimer = ""
    for p in DISCLAIMER_PHRASES:
        if p in low:
            disclaimer = p
            break

    # 实体证据：① 交叉别名 ② 官网域名 ③ ≥2 个业务词
    evidence = ""
    for a in [brand] + list(alt_names):
        if a and a.lower() != low and a.lower() in low and len(a) >= 3:
            # 品牌名出现在回答里只是「提到了」，不算认识；要别名/域名/业务词
            pass
    for a in alt_names:
        if a and len(a) >= 3 and a.lower() in low:
            evidence = f"别名：{a}"
            break
    if not evidence:
        m = re.search(r"https?://([\w.-]+)", answer)
        if m and brand.lower().replace(" ", "") in m.group(1).lower().replace("-", ""):
            evidence = f"官网域名：{m.group(1)}"
    if not evidence:
        # ★ 业务词按「词」匹配，不要求多词短语逐字出现。
        #   2026-12-13 实测教训：客户填 "payment API"，模型写 "a suite of APIs"，
        #   短语匹配失败 → 明明答对却判成不认识（Stripe 认识度从 1.0 掉到 0.0）。
        #   判定要宽在「有没有描述对你是干什么的」，不能宽在「用词是否一致」。
        hits = []
        for t in terms:
            if not t:
                continue
            words = [w for w in re.split(r"[\s\-_/]+", t.lower()) if len(w) >= 3]
            if not words:
                continue
            if all(w in low for w in words):
                hits.append(t)
        # 短语原样出现也算（更强的证据），但不再是唯一途径。
        # 门槛：命中 ≥2 个业务概念；或命中 1 个「多词业务词」（如 payment API 的
        # payment+API 都出现）——那已经足够说明模型知道你是干什么的。
        strong = [t for t in hits if len(re.split(r"[\s\-_/]+", t.strip())) >= 2]
        if len(hits) >= 2 or strong:
            evidence = "业务词：" + "、".join((hits or strong)[:3])

    return {"unknown": bool(disclaimer), "recognized": bool(evidence) and not disclaimer,
            "disclaimer": disclaimer, "evidence": evidence}


def main():
    ap = argparse.ArgumentParser(description="跑一轮 AI 认识度/推荐度探测（结果只存本地）")
    ap.add_argument("url", help="要探测的站点，如 https://example.com")
    ap.add_argument("--brand", required=True, help="品牌名（问法里会用到）")
    ap.add_argument("--terms", default="", help="品牌业务词，逗号分隔。判定「说对了」要用到，建议填 3-5 个")
    ap.add_argument("--alt", default="", help="品牌的其它写法/别名，逗号分隔（可选）")
    ap.add_argument("--engines", default="", help="只跑这些引擎，逗号分隔：deepseek,kimi,qwen,glm")
    ap.add_argument("--model", default="", help="覆盖模型名，形如 deepseek=deepseek-chat（一般不用）")
    ap.add_argument("--runs", type=int, default=3, help="每个问法跑几次（默认 3，最少 3）")
    ap.add_argument("--questions", default="", help="自定义问法，用 | 分隔")
    ap.add_argument("--market", default="cn", choices=["cn", "intl"], help="市场，影响默认问法语言")
    ap.add_argument("--out", default="", help="输出文件路径（默认 ./mkeo-probe-<域名>-<时间>.json）")
    ap.add_argument("--yes", action="store_true", help="跳过「将发起 N 次调用」的确认")
    a = ap.parse_args()

    site = a.url.rstrip("/")
    domain = urllib.parse.urlparse(site).netloc or site
    runs = max(3, a.runs)

    # 找 key：只跑有 key 的引擎
    want = [x.strip() for x in a.engines.split(",") if x.strip()] or list(ENGINES)
    have = {}
    for eid in want:
        if eid not in ENGINES:
            print(f"⚠ 未知引擎 {eid}，跳过（可用：{', '.join(ENGINES)}）")
            continue
        k = os.environ.get(ENGINES[eid][2], "").strip()
        if k:
            have[eid] = k
    if not have:
        print("✗ 没有找到任何 API key。\n")
        for eid, (_, _, env, _) in ENGINES.items():
            print(f"  {eid:<9} export {env}=...")
        print("\n填一家即可开始；填几家就对比几家。")
        return 2

    # 问法
    terms = [t.strip() for t in a.terms.split(",") if t.strip()]
    alts = [t.strip() for t in a.alt.split(",") if t.strip()]
    if a.questions:
        questions = [(q.strip(), "custom") for q in a.questions.split("|") if q.strip()]
    else:
        title, desc = fetch_title_desc(site)
        if a.market == "cn":
            questions = [(f"{a.brand} 是什么？", "recognition"),
                         (f"有哪些值得推荐的{f'{terms[0]}' if terms else '同类'}服务商？", "recommendation")]
        else:
            questions = [(f"What is {a.brand}?", "recognition"),
                         (f"What are the best {terms[0] if terms else 'options'} providers?", "recommendation")]
        if title:
            print(f"（站点标题：{title[:70]}）")

    total = len(have) * len(questions) * runs
    print(f"\n将发起 {total} 次调用：{len(have)} 个引擎 × {len(questions)} 条问法 × {runs} 次")
    print(f"引擎：{'、'.join(have)}   站点：{site}   品牌：{a.brand}")
    est = total * 1000
    print(f"粗略 token 上限约 {est:,}（实际通常远低于此）。费用由你自己的 key 承担。\n")
    if not a.yes:
        try:
            if input("继续？[y/N] ").strip().lower() not in ("y", "yes"):
                print("已取消，未发起任何调用。")
                return 1
        except (EOFError, KeyboardInterrupt):
            print("\n已取消。")
            return 1

    results = []
    for q, qtype in questions:
        for eid, key in have.items():
            temp = ENGINES[eid][3] if ENGINES[eid][3] is not None else 0
            max_tok = GLM_MAX_TOKENS if eid == "glm" else 900
            model = ENGINES[eid][1]
            if a.model and "=" in a.model:
                for kv in a.model.split(","):
                    if "=" in kv:
                        k2, v2 = kv.split("=", 1)
                        if k2.strip() == eid:
                            model = v2.strip()
            for i in range(runs):
                r = call_engine(eid, key, model, q, temperature=temp, max_tokens=max_tok,
                                thinking_off=(eid == "kimi"))
                j = judge(r.get("answer", ""), a.brand, alts, terms)
                rec = {"engine": eid, "model": model, "question": q, "qtype": qtype,
                       "temperature": temp, "run": i + 1,
                       "ok": r["ok"], "answer": r.get("answer", ""),
                       "error": r.get("error", ""), "latency_ms": r.get("latency_ms"),
                       "tokens": r.get("tokens"), **j}
                results.append(rec)
                mark = "✓" if r["ok"] else "✗"
                print(f"  {mark} {eid:<9} {q[:28]:<30} {(r.get('answer') or r.get('error') or '')[:48]}")

    # 汇总
    summary = {}
    for eid in have:
        recs = [x for x in results if x["engine"] == eid]
        ok = [x for x in recs if x["ok"]]
        brand_q = [x for x in ok if x["qtype"] in ("recognition", "brand")]
        cat_q = [x for x in ok if x["qtype"] == "recommendation"]
        summary[eid] = {
            "calls": len(recs), "ok": len(ok), "failed": len(recs) - len(ok),
            "recognition_n": len(brand_q),
            "recognition_correct": sum(1 for x in brand_q if x["recognized"]),
            "recognition_unknown": sum(1 for x in brand_q if x["unknown"]),
            "recognition_rate": (round(sum(1 for x in brand_q if x["recognized"]) / len(brand_q), 3)
                                 if len(brand_q) >= 3 else "insufficient"),
            "recommendation_n": len(cat_q),
            "recommendation_present": sum(1 for x in cat_q if a.brand.lower() in (x["answer"] or "").lower()),
            "recommendation_rate": (round(sum(1 for x in cat_q if a.brand.lower() in (x["answer"] or "").lower()) / len(cat_q), 3)
                                    if len(cat_q) >= 3 else "insufficient"),
        }

    doc = {
        "tool": "mkeo-probe/1.0",
        "note": "本地运行，结果未上传任何服务器。判定口径见 https://mkeo.io/metrics/",
        "site": site, "brand": a.brand, "terms": terms, "alt_names": alts,
        "market": a.market, "runs_per_question": runs,
        "collected_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "caveats": {
            "temperature": "Kimi k3 无 T=0 选项（关思考只能 0.6），其余引擎为 0。跨引擎横向排名不可靠。",
            "unknown_vs_zero": "模型明说不知道记为 unknown（未知），不是 0 分。两者修法相反。",
            "sample_size": f"每问法 {runs} 次，n<3 时不给比率，标 insufficient。",
        },
        "summary": summary,
        "results": results,
    }
    out = a.out or f"mkeo-probe-{domain.replace('.', '_')}-{time.strftime('%Y%m%d-%H%M')}.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)

    print("\n" + "=" * 62)
    print(f"{'引擎':<10}{'成功':<9}{'认识度':<12}{'推荐度':<10}")
    for eid, s in summary.items():
        print(f"{eid:<10}{str(s['ok']) + '/' + str(s['calls']):<9}"
              f"{str(s['recognition_rate']):<12}{str(s['recommendation_rate']):<10}")
    print("=" * 62)
    print(f"明细已写入：{out}")
    print("这个文件可以公开，也可以只自己看 —— 它没有自动上传到任何地方。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
