"""从 git 历史生成 /updates/ 的变更记录数据。

为什么不用手写 changelog：
`framework.yaml` 里那份只有 2 条、停在 2026-11-29，
之后的改动（入链口径、叶子渲染等）一条没写进去。
手写的东西一定会漏 —— 改成从 git 拿，漏不掉。

产出：site/data/updates.json（构建时读入渲染）

只保留对"读者有意义"的提交，按下面 DROP 规则过滤掉纯内部维护。
"""
import io
import json
import os
import re
import subprocess

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(REPO, "site", "data", "updates.json")

# 前缀 → 读者看得懂的分类。顺序即匹配优先级。
KIND = [
    ("feat", "new", "New"),
    ("fix", "fix", "Fix"),
    ("seo", "seo", "SEO/GEO"),
    ("geo", "seo", "SEO/GEO"),
    ("docs", "doc", "Docs"),
    ("ui", "ui", "UI"),
    ("build", "build", "Build"),
    ("chore", "chore", "Maintenance"),
    ("repo", "repo", "Repository"),
]

# 这些类型的提交对读者没意义，直接丢掉
DROP = {"chore"}


def git(*args):
    p = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, timeout=30)
    return (p.stdout or "").strip()


def main():
    # 分隔符用 \x1f，避免和标题里的 | 冲突
    raw = git("log", "--date=short", "--pretty=format:%ad\x1f%h\x1f%s", "--",
              "site/", "scripts/", "engine/")
    if not raw:
        raw = git("log", "--date=short", "--pretty=format:%ad\x1f%h\x1f%s")

    items = []
    for line in raw.split("\n"):
        parts = line.split("\x1f")
        if len(parts) != 3:
            continue
        date, sha, subject = parts
        # 前缀可能带斜杠，如 seo/geo: xxx —— 取第一个作为类型
        m = re.match(r"^([\w/]+?)(?:\(([^)]+)\))?:\s*(.*)$", subject)
        if m:
            prefix = m.group(1).lower().split("/")[0]
            scope, text = m.group(2) or "", m.group(3)
        else:
            prefix, scope, text = "", "", subject

        kind = next((k for p, k, _ in KIND if p == prefix), "other")
        if kind in DROP:
            continue
        label = next((lab for p, k, lab in KIND if p == prefix), "Other")

        items.append({
            "date": date,
            "sha": sha,
            "kind": kind,
            "label": label,
            "scope": scope,
            "text": text,
        })

    # 按日期分组（新→旧）
    by_date = {}
    for it in items:
        by_date.setdefault(it["date"], []).append(it)
    groups = [{"date": d, "items": by_date[d]} for d in sorted(by_date, reverse=True)]

    data = {
        "generated_from": "git log",
        "total": len(items),
        "groups": groups,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"updates.json: {len(items)} 条 / {len(groups)} 天 → {OUT}")


if __name__ == "__main__":
    main()
