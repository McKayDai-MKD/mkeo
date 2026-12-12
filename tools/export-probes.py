#!/usr/bin/env python3
"""把 gp.py 的探针台账（data/mkeo.io/ai-probes.json）转成站点公开的 probes-raw.jsonl。

台账是运行时格式；公开数据集是「一行一次调用」。两者字段不同，这个脚本是唯一桥。
不跑这一步，站点上的数字与台账就会分叉。

    python tools/export-probes.py
"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LEDGER = os.path.join(ROOT, "data", "mkeo.io", "ai-probes.json")
OUT = os.path.join(ROOT, "site", "data", "probes-raw.jsonl")

# 问法 → probes-v1.json 的探针 ID。改问法必须同步改这里，否则复算会把类型判错。
PROBE_ID = {
    "What is MKEO?": "PROBE-REC-01",
    "MKEO 是什么？": "PROBE-REC-02",
    "What is the difference between SEO, GEO and AEO?": "PROBE-RECO-01",
    "How do you measure whether AI answer engines mention a brand?": "PROBE-RECO-02",
    "怎么做 AI 搜索引擎优化（GEO）？有哪些方法论？": "PROBE-RECO-03",
}


def main():
    if not os.path.exists(LEDGER):
        sys.exit(f"台账不存在：{LEDGER}")

    ledger = json.load(io.open(LEDGER, encoding="utf-8"))
    rows, unknown = [], set()

    for run in ledger.get("runs", []):
        # 人工登记的 run 不算机器探测结果，绝不混进数据集
        if run.get("by") == "人工":
            continue
        for x in run.get("results", []):
            q = x.get("question", "")
            pid = PROBE_ID.get(q)
            if not pid:
                unknown.add(q)
                continue
            if not x.get("ok"):
                continue
            rows.append({
                "probe_id": pid,
                "engine": run.get("engine", ""),
                "model": run.get("model", ""),
                "at": run.get("ts", "").replace(" ", "T") + ":00Z",
                "run": run.get("run_id", ""),
                "question": q,
                "answer": x.get("answer", ""),
                "citations": x.get("citations", []),
                "mentioned": x.get("mentioned"),
                "correct": x.get("accurate") if x.get("mentioned") else None,
                "unknown": bool(x.get("disclaimer")) or not x.get("mentioned"),
                "fields": {"name": None, "category": None, "region": None, "capability": None},
                "region": "CN" if run.get("market") == "cn" else "US",
                "session": "api-logged-out",
                "collector": "gp-ai-probe",
                "cost_usd": None,
                "synthetic": False,
            })

    if unknown:
        print("⚠ 台账里有问法不在 probes-v1 定义里，已跳过：", file=sys.stderr)
        for q in sorted(unknown):
            print("   -", q, file=sys.stderr)

    with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    print(f"写出 {len(rows)} 条真实记录 → {os.path.relpath(OUT, ROOT)}")
    return 0 if rows else 1


if __name__ == "__main__":
    sys.exit(main())
