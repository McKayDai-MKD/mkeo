"""Recompute MKEO's three outcome metrics from the published raw records.

Standalone — no repo, no dependencies, no API key:

    curl -O https://mkeo.io/data/recompute.py
    curl -O https://mkeo.io/data/probes-raw.jsonl
    curl -O https://mkeo.io/probes-v1.json
    python recompute.py

You should get the same numbers the metrics page reports. If you don't, the site is wrong, not you.

Rules this script follows, on purpose:
  - Below n=5 per probe it prints "insufficient" instead of a ratio.
  - Records flagged synthetic are excluded from every metric, always.
  - correct=null counts as "not judged", never as false.
  - share_of_answer needs a fixed competitor list; without one the denominator is fake, so it refuses.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MIN_N = 5

# 双重定位：既能在站点仓库里跑，也能单独下载三个文件在一个空目录里跑
if os.path.exists(os.path.join(HERE, "probes-raw.jsonl")):
    DATA = HERE
    # 三个文件放在同一目录时，probes-v1.json 也在旁边
    SITE = HERE if os.path.exists(os.path.join(HERE, "probes-v1.json")) else os.path.dirname(HERE)
else:
    DATA = os.path.join(HERE, "..", "sub-projects", "mkeo-site-src", "data")
    SITE = os.path.join(HERE, "..", "sub-projects", "mkeo-site")


def load_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def probe_types():
    p = os.path.join(SITE, "probes-v1.json")
    if os.path.exists(p):
        d = json.load(open(p, encoding="utf-8"))
        return {x["id"]: x["type"] for x in d.get("probes", [])}
    return {}


def main():
    include_sample = "--include-sample" in sys.argv
    real = [r for r in load_jsonl(os.path.join(DATA, "probes-raw.jsonl")) if not r.get("synthetic")]
    sample = load_jsonl(os.path.join(DATA, "sample.jsonl"))
    rows = real + (sample if include_sample else [])
    types = probe_types()

    def kind(r):
        pid = r.get("probe_id", "")
        return types.get(pid) or ("recommendation" if "RECO" in pid else "recognition" if "REC" in pid else "search")

    out = {
        "input": {
            "real_records": len(real),
            "synthetic_records": len(sample),
            "used": len(rows),
            "include_sample": include_sample,
            "min_n": MIN_N,
        },
        "engines": {},
        "warnings": [],
    }

    if not rows:
        out["warnings"].append("数据集为空：没有可复算的记录。")
        out["result"] = "insufficient"
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0

    by_engine = {}
    for r in rows:
        by_engine.setdefault(r.get("engine", "unknown"), []).append(r)

    for eng, rs in sorted(by_engine.items()):
        rec = [r for r in rs if kind(r) == "recognition"]
        reco = [r for r in rs if kind(r) == "recommendation"]
        e = {}

        if rec:
            n = len(rec)
            judged = [r for r in rec if r.get("correct") is not None and not r.get("unknown")]
            e["recognition"] = {
                "n": n,
                "mentioned": sum(1 for r in rec if r.get("mentioned")),
                "unknown": sum(1 for r in rec if r.get("unknown")),
                "judged": len(judged),
                "correct": sum(1 for r in judged if r.get("correct") is True),
                "recognition_correct_rate": (
                    round(sum(1 for r in judged if r.get("correct") is True) / len(judged), 3)
                    if n >= MIN_N and judged
                    else "insufficient"
                ),
            }

        if reco:
            n = len(reco)
            present = [r for r in reco if r.get("mentioned") is True]
            first = [r for r in present if r.get("rank") == 1]
            e["recommendation"] = {
                "n": n,
                "present": len(present),
                "first_position": len(first),
                "recommendation_presence_rate": round(len(present) / n, 3) if n >= MIN_N else "insufficient",
                "first_position_rate": round(len(first) / n, 3) if n >= MIN_N else "insufficient",
            }

        if e:
            out["engines"][eng] = e

    out["share_of_answer"] = "insufficient — needs a fixed competitor list; without one the denominator is fake"
    out["result"] = "ok" if not out["warnings"] else "partial"
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
