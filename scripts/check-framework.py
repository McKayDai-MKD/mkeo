"""MKEO framework registry gate + report.

    python scripts/check-framework.py            # 校验 + 出报告
    python scripts/check-framework.py --freeze   # 首次/主干升版后，重新锁定主干文本

九道硬闸（不过 exit 1）：
  1. 叶子 / 节点的 parent 必须存在
  2. 节点数不得超过 node_cap
  3. 节点必须同时有 gate / metric / verify
  4. 主干文本改动但 version 未升 —— 锁文件 core-lock.json 说话
  6. slug 必须唯一且合法（旧的 slug 变更会让线上留下错 URL）
  7. 有 slug 的节点必须有 body
  8. 节点必须有 updated
  9. gate / verify 必须是 {en, zh} 双语对象
  10. paths 目标必须是真实页面，role 合法且带 en/zh（2026-12-13 新增）
  另：page_map 引用的节点 ID 必须存在（未编号，随闸 1 一起挡）

一道告警（不改 exit code）：
  5. answer_unit 长度超出 lint 区间
"""
import hashlib
import io
import json
import os
import sys

try:
    import yaml
except ImportError:
    sys.exit("需要 pyyaml:  pip install pyyaml")

HERE = os.path.dirname(os.path.abspath(__file__))
# 注册表在本脚本同级的上一层（仓库根）的 site/ 下；也接受显式 --root 指定
# 兼容旧的 monorepo 布局（sub-projects/mkeo-site-src/），两种都能跑。
ROOT = os.path.dirname(HERE)
for _p in sys.argv[1:]:
    if _p.startswith("--root="):
        ROOT = os.path.abspath(_p.split("=", 1)[1])

_candidates = [
    os.path.join(ROOT, "site"),
    os.path.join(ROOT, "sub-projects", "mkeo-site-src"),
    ROOT,
]
SRC = next(
    (c for c in _candidates if os.path.exists(os.path.join(c, "framework.yaml"))),
    _candidates[0],
)
REG = os.path.join(SRC, "framework.yaml")
LOCK = os.path.join(SRC, "core-lock.json")

RED, YEL, GRN, DIM, OFF = "\033[31m", "\033[33m", "\033[32m", "\033[2m", "\033[0m"


def load():
    with io.open(REG, encoding="utf-8") as f:
        return yaml.safe_load(f)


def digest(node):
    raw = (node["text"]["en"] + "\n" + node["text"]["zh"]).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def main():
    d = load()
    core, nodes, leaves = d["core"], d["nodes"], d.get("leaves") or []
    cap = d["meta"]["node_cap"]
    fails, warns = [], []

    ids = [x["id"] for x in core + nodes + leaves]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        fails.append(f"ID 重复: {dup}")

    node_ids = {n["id"] for n in nodes}
    all_ids = set(ids)

    # --- gate 1
    for x in nodes + leaves:
        p = x.get("parent")
        if not p:
            fails.append(f"[闸1] {x['id']} 缺 parent")
        elif x in leaves and p not in node_ids:
            fails.append(f"[闸1] 叶子 {x['id']} 的 parent {p} 不是节点")
        elif x in nodes and p not in all_ids and not p.startswith("MKEO-S") and p != "MKEO-O":
            fails.append(f"[闸1] 节点 {x['id']} 的 parent {p} 不存在")

    # --- gate 2
    if len(nodes) > cap:
        fails.append(f"[闸2] 节点数 {len(nodes)} 超过上限 {cap} —— 该拆面，别加节点")

    # --- gate 3
    for n in nodes:
        miss = [k for k in ("gate", "metric", "verify") if not n.get(k)]
        if miss:
            fails.append(f"[闸3] {n['id']} 缺 {miss}（填不出来的是建议，不是方法）")

    # --- gate 4
    if "--freeze" in sys.argv:
        lock = {c["id"]: {"hash": digest(c), "version": c["version"]} for c in core}
        with io.open(LOCK, "w", encoding="utf-8", newline="\n") as f:
            json.dump(lock, f, ensure_ascii=False, indent=1)
        print(f"{GRN}已锁定主干文本 →{OFF} {LOCK}")
        return 0
    if os.path.exists(LOCK):
        with io.open(LOCK, encoding="utf-8") as f:
            lock = json.load(f)
        for c in core:
            old = lock.get(c["id"])
            if not old:
                fails.append(f"[闸4] 主干 {c['id']} 未在 core-lock.json 中，先 --freeze")
            elif old["hash"] != digest(c) and old["version"] == c["version"]:
                fails.append(
                    f"[闸4] 主干 {c['id']} 文本已改但 version 仍是 {c['version']} —— 升版本并在 changelog 写清哪句引用失效"
                )
    else:
        warns.append("core-lock.json 不存在，主干文本校验已跳过（先跑一次 --freeze）")

    # --- gate 5 (lint)
    lint = d["meta"].get("unit_words_lint") or {}
    for n in nodes:
        au = n.get("answer_unit") or {}
        for lang in ("en", "zh"):
            t = au.get(lang)
            if not t:
                warns.append(f"{n['id']} 缺 answer_unit.{lang}")
                continue
            wc = len(t.split()) if lang == "en" else len(t)
            lo, hi = lint.get(lang, (0, 10**9))
            if not (lo <= wc <= hi):
                warns.append(f"{n['id']}.{lang} 答案单元 {wc} 字/词，lint 区间 {lo}–{hi}")

    # --- gate 6: slug 唯一且合法（2026-11-29 曾把 S1-N1 的 slug 写成 definition-sentence，已上线）
    import re as _re
    slugged = [n for n in nodes if n.get("slug")]
    slugs = [n["slug"] for n in slugged]
    dup_slug = sorted({x for x in slugs if slugs.count(x) > 1})
    if dup_slug:
        fails.append(f"[闸6] slug 重复: {dup_slug}")
    for n in slugged:
        if not _re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", n["slug"]):
            fails.append(f"[闸6] {n['id']} 的 slug 不合法: {n['slug']}（只允许小写字母数字与单个连字符）")

    # --- gate 7: 有 slug 的节点必须有正文，否则节点页只有答案单元，厚度不够
    for n in slugged:
        if not n.get("body"):
            fails.append(f"[闸7] {n['id']} 有 slug 但没有 body —— 节点页会是一页空壳")

    # --- gate 8: 节点必须有 updated，否则页面回落冻结日，看起来几个月没更新
    for n in nodes:
        if not n.get("updated"):
            fails.append(f"[闸8] {n['id']} 缺 updated")

    # --- gate 9: gate / verify 必须是双语对象，否则英文页会冒出中文
    for n in nodes:
        for k in ("gate", "verify"):
            v = n.get(k)
            if isinstance(v, str):
                fails.append(f"[闸9] {n['id']}.{k} 是单语言字符串 —— 英文页会显示中文")
            elif isinstance(v, dict) and not (v.get("en") and v.get("zh")):
                fails.append(f"[闸9] {n['id']}.{k} 缺 en 或 zh")

    # --- 闸 10：paths 的目标必须是真实存在的页面（2026-12-13 新增）
    # ★ 为什么必须有：paths 是"读者接下来需要什么"，写错一个 slug 就是一条死链，
    #   而且它在构建期完全看不出来（节点页是自动生成的，死链不会报错）。
    #   已知站点页面 = 节点页 + 固定页，固定页在这里列全。
    FIXED = {"/", "/zh/", "/framework/", "/zh/framework/", "/metrics/", "/zh/metrics/",
             "/timeline/", "/zh/timeline/", "/updates/", "/zh/updates/",
             "/usage/", "/zh/usage/", "/audit-stripe/", "/zh/audit-stripe/", "/data/"}
    known = set(FIXED) | {f"/framework/{n['slug']}/" for n in nodes if n.get("slug")} \
                       | {f"/zh/framework/{n['slug']}/" for n in nodes if n.get("slug")}
    # ★ 只有英文版的页面（与 build.mjs 的 PAGES 里标 only:'en' 的那条保持一致）。
    #   这里的校验是：中文页渲染时不能给它加 /zh 前缀，否则线上就是一条死链
    #   （2026-12-13 实际发生过：/zh/data/ 404）。
    EN_ONLY = {"/data/"}
    for t in EN_ONLY:
        if t not in known:
            fails.append(f"[闸10] 英文独有页 {t} 不在已知页面表里 —— 两张表已经不同步")
    for n in nodes:
        for pth in (n.get("paths") or []):
            t = pth.get("to")
            if t not in known:
                fails.append(f"[闸10] {n['id']} 的 paths 指向不存在的页面: {t}")
            if pth.get("role") not in ("needs", "evidence", "support"):
                fails.append(f"[闸10] {n['id']} 的 paths role 非法: {pth.get('role')}（needs/evidence/support）")
            if not (pth.get("en") and pth.get("zh")):
                fails.append(f"[闸10] {n['id']} 的 paths 到 {t} 缺 en 或 zh —— 英文页会冒中文")

    # --- page_map 引用校验
    for pg in d.get("page_map") or []:
        for nid in pg["carries"]:
            if nid not in all_ids:
                fails.append(f"page_map {pg['path']} 引用了不存在的 ID: {nid}")

    # ---------- 报告 ----------
    surfaces = {}
    for n in nodes:
        s = n["id"].rsplit("-N", 1)[0]
        surfaces.setdefault(s, []).append(n)
    print(f"\n{'MKEO 注册表校验':<24} v{d['meta']['registry_version']}")
    print(f"{DIM}{'─' * 58}{OFF}")
    withbody = sum(1 for n in nodes if n.get("body"))
    print(f"主干 {len(core)}（冻结） · 节点 {len(nodes)}/{cap} · 叶子 {len(leaves)}")
    print(f"{DIM}有 slug（会生成独立页）{len(slugged)} · 有正文 {withbody} · 有 updated {sum(1 for n in nodes if n.get('updated'))}{OFF}")
    for s, ns in surfaces.items():
        live = sum(1 for n in ns if n.get("state") == "live")
        print(f"  {s:<12} {len(ns):>2} 个   已上线 {live}   待补 {len(ns) - live}")

    gaps = [n for n in nodes if n.get("state") == "target"]
    if gaps:
        print(f"\n{YEL}缺口清单（架构里有、页面上没有）{OFF}")
        for n in gaps:
            print(f"  · {n['id']:<14} {n['title']['zh']}")

    if warns:
        print(f"\n{YEL}告警 {len(warns)}{OFF}")
        for w in warns[:12]:
            print(f"  ! {w}")
        if len(warns) > 12:
            print(f"  … 另有 {len(warns) - 12} 条")

    if fails:
        print(f"\n{RED}阻断 {len(fails)}{OFF}")
        for f in fails:
            print(f"  × {f}")
        return 1

    print(f"\n{GRN}九道硬闸全部通过{OFF}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
