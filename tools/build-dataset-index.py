#!/usr/bin/env python3
"""从 probes-raw.jsonl 重新生成 site/data/index.json。

★ 为什么必须有这一步：index.json 原来是一个**手工写死的文件**，构建只是把它原样拷进
  产物。于是 2026-12-12 采了 25 条真实记录之后，站上的 index.json 仍然写着 real_runs: 0、
  status: awaiting-first-collection，而 README 也跟着说「数据集里是 0 条真实记录」。

  这类「数据变了但索引没变」的错误，比数字难看严重得多——它让「可被独立复算」变成假话，
  而这句话正是整站立足点。所以索引必须从数据算出来，不能手填。

    python tools/build-dataset-index.py
"""
import hashlib
import io
import json
import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "site", "data")
OUT = os.path.join(DATA, "index.json")

TRACKED = ["probes-raw.jsonl", "sample.jsonl", "recompute.py", "README.md"]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_jsonl(path):
    if not os.path.exists(path):
        return []
    with io.open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main():
    raw = load_jsonl(os.path.join(DATA, "probes-raw.jsonl"))
    sample = load_jsonl(os.path.join(DATA, "sample.jsonl"))

    real = [r for r in raw if not r.get("synthetic")]
    synthetic = [r for r in raw if r.get("synthetic")] + sample

    by_engine, by_probe = {}, {}
    for r in real:
        by_engine[r.get("engine", "?")] = by_engine.get(r.get("engine", "?"), 0) + 1
        by_probe[r.get("probe_id", "?")] = by_probe.get(r.get("probe_id", "?"), 0) + 1

    if real:
        status = "collecting"
    else:
        status = "awaiting-first-collection"

    files = {}
    for name in TRACKED:
        p = os.path.join(DATA, name)
        if os.path.exists(p):
            files[name] = {"bytes": os.path.getsize(p), "sha256": sha256(p)}

    # 日期取数据的最后一条，而不是构建时刻——否则每次构建都会「看起来今天更新过」
    last = max((r.get("at", "") for r in real), default="")
    doc = {
        "dataset": "mkeo-probes",
        "version": "v1",
        "license": "CC BY 4.0",
        "generated": (last or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
        "real_runs": len(real),
        "synthetic_runs": len(synthetic),
        "status": status,
        "engines": sorted(by_engine),
        "by_engine": dict(sorted(by_engine.items())),
        "by_probe": dict(sorted(by_probe.items())),
        "files": files,
        "recompute": "python recompute.py",
        "cite": "MKD Studio (2026). MKEO probe dataset v1. https://mkeo.io/data/",
    }

    with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print(f"index.json ← 真实 {len(real)} 条 · 合成 {len(synthetic)} 条 · 引擎 {sorted(by_engine)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
