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
    ("data", "data", "Data"),
    ("docs", "doc", "Docs"),
    ("ui", "ui", "UI"),
    ("build", "build", "Build"),
    ("chore", "chore", "Maintenance"),
    ("repo", "repo", "Repository"),
]

# 这些类型的提交对读者没意义，直接丢掉
DROP = {"chore"}

# 英文提交 → 中文说明。中文页显示这一列，英文页仍用原文。
# 为什么要这张表：commit message 是给维护者看的（常是英文），
# 而 /zh/updates/ 的读者是中文使用者。既不改写 git 历史，也不让中文页夹英文。
TEXT_ZH = {
    "publish C5 boundary of applicability - the missing section":
        "发布 C5 适用边界 —— 补上唯一缺失的主干：什么时候不该用这套方法",
    "agent-facing docs contradicted the checker's real scope":
        "修正给智能体读的说明 —— llms.txt 把「退出码 0」说成全部达标，与脚本真实作用域矛盾",
    "report DataForSEO credit state instead of pretending it works":
        "如实显示 DataForSEO 欠费状态 —— 凭据在但余额为负时不再谎报「可自动探测」",
    "cross-engine probes - four engines, 99 records, none knows MKEO":
        "跨引擎探针 —— 四家引擎 99 条记录，没有一个认识 MKEO",
    "first real probe round - 25 records, recognition unknown, recommendation 0%":
        "首轮真实探针 —— 25 条记录，认识度记为未知、推荐度 0%",
    "probe judgement, dataset index, and gate count":
        "修正探针判定与数据集索引 —— 「不认识」不再被误判成「说不准」；索引改为构建时现算",
}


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
            "text_zh": TEXT_ZH.get(text, ""),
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
