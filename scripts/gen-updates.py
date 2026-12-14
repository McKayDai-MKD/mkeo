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
    "add a real end-to-end audit page using stripe.com":
        "新增一次真实审计页 —— 拿 stripe.com 跑完整套：技术面挂一项，四个模型却全都认识它",
    "optional AI probe step - ask the client first, run on their machine with their key":
        "AI 探针改为可选步骤 —— 先问客户同不同意，在客户本机跑、用客户自己的 key",
    "match business terms by word, not exact phrase":
        "修正业务词判定 —— 模型换个措辞就判不认识，是判定过窄；改成按词匹配",
    "reframe for practitioners, not clients reviewing an agent":
        "使用方式页改为「同行工具箱」—— 读者是做站/SEO/GEO 的人，不是验收乙方的甲方",
    "separate collection from recompute - users were conflating them":
        "分清「采集」与「复核」—— 采集要调模型（花钱），复核纯算数（免费、人人可做）",
    "generate from git at build time - history had stopped at 12-09":
        "更新记录改为构建时从 git 生成 —— 原来靠人手动跑，停在 12-09 之后就再没动过",
    "llms.txt lists the checklist, and the tools section names the two new scripts":
        "llms.txt / llms-full.txt 补上清单入口与 profiles、linkgraph 两个工具（含「抓不到不等于不存在」的口径）",
    "the nav lives in one file now, and three pages caught up with the week":
        "导航抽成 nav.mjs 单一定义（18 份手写副本清空）；updates 滤掉机器提交 90→62；timeline 补 12-14 条目；usage 补清单的导出与人工核验说明",
    "every page's nav now carries the checklist, and a gate keeps it that way":
        "全站 67 页导航补上清单入口（原来只有 2 页有）；新增导航一致性闸，改坏就构建失败",
    "the checklist page now wears the site's own header and nav, and has an English twin":
        "清单页套用站内顶栏/导航/页脚（原来是个外挂单页），并补了英文版 /checklist/en/",
    "an interactive version of the checklist: tick as you go, filter by industry":
        "新增网页版清单 /checklist/：可点勾、进度自己存、按行业只显示相关的那几类",
    "name the platforms, and map each industry to the ones that matter":
        "六类阵地换成具体平台名（含 Wikidata 门槛、百度百科企业通道、G2 合并后一次覆盖四站），并按六个行业给出该去哪",
    "rules for third-party surfaces, plus a checklist anyone can actually fill in":
        "补三条通用工作规则（六类阵地/买来的痕迹不算/资产要指回来）+ 可下载清单",
    "profile checker now separates walls you can read from walls you cannot":
        "档案核对工具把「软墙」（页面在，内容被挡）与「硬墙」（连页面都拿不到）分开，并输出人工待办",
    "sameAs now points at the definition site, from the page that actually sells MKEO":
        "MKEO 在销售站的 Service 补上 @id 与 sameAs 指回 mkeo.io；加叶子 S3-N1-L02 记录这个失败模式",
    "add mkeo-profiles.py, and record that profile checking cannot be automated":
        "新增 sameAs 档案核对工具；实测五个档案四个挡爬虫，所以这是人工规则不是自动规则",
    "two leaves on profile consistency, after checking our own four profiles":
        "查了自己的四个 sameAs 档案，四个里只有一个与 C1 一致；据此加了 S4-N2 下两条叶子",
    "linkgraph refuses to print numbers when the crawl came back empty":
        "链接图加空壳检测：抓到页但边为 0 时报「无法测量」而不是「零入链很多」",
    "three sites measured both ways: the sampled orphan count is unrelated to the truth":
        "三站双口径实测：抽样孤岛数与真值无关（vercel 报 236，真的只有 39，漏 1172）",
    "linkgraph gets a local mode, and the build gate stops counting footer links":
        "链接图加本地模式（断网也能审自己的站）；构建闸改为只数正文链接，与 S1-N1-L01 同口径",
    "add mkeo-linkgraph: full-site link graph, and prove the sampled number wrong":
        "新增全站链接图工具：nextjs.org 实测，抽样报 94 个孤岛，全站图上只有 14 个（误报 91%）",
    "cut the main prompt back to ten lines":
        "主提示词从 24 行压回 10 行：细节挪到下面一张「省了什么、去哪找」的表",
    "correct the six-site page: say what the data can and cannot prove":
        "六站页自我更正：『生成页没人需要』说过头了，并补上「能证明/不能证明」对照",
    "five sites, three bugs: a new audit page, and the checker fixes it forced":
        "审了五个知名站，新增长期页面「六个站五个没过」；跑出检查器三个真错（零抓取报 PASS 等）",
    "re-audit stripe.com: the old verdict was a green tick over an untested site":
        "按提示词实跑一遍 stripe.com 审计：发现旧判决是「没测过却说通过」，已改",
    "the report called every statistic an unmeasurable check":
        "报告把「仅统计」误渲染成「未测成」——客户会读成工具坏了；顺带修脚本里写死的节点数",
    "tell readers how to get the support-gap count":
        "使用方式页补一句：加 --questions 才会得到支持缝隙条数，不给就报「没测成」",
    "add the reader question inventory and the support-gap check":
        "补上读者问题清单（15 条，带版本号）与「支持缝隙」判定——这道门第一次真的判出东西",
    "fix /zh/data/ dead link and the cluster granularity in the checker":
        "修掉两条真死链来源：中文页链到只有英文版的 /data/，以及检查器把整个 /framework/ 当同一簇",
    "give every node a reader-path out-links set (S2-N5 paths)":
        "给 24 个节点补上「读者接下来需要什么」——每条链接都写明读者卡在哪一步，占掉原来同面兄弟的位置",
    "check effective inbound links, cluster skew and external links":
        "检查器加上有效入链与同簇占比统计、外链死链检查；顺带修掉两个真缺陷",
    "record S2-N5, and stop the prompts from lying about scope":
        "记下 S2-N5 这次改动，并修掉提示词里对自身作用域的错误陈述",
    "add S2-N5 answer-path coverage - internal links by reader path, not by count":
        "新增 S2-N5 答案路径覆盖 —— 内链改成按读者路径判，不再按链接条数判；顺带收紧两条入链口径",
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

        # 纯机器提交不进更新记录。读者看的是「这个东西变成了什么样」，
        # 不是「构建脚本又跑了一遍」。2026-12-14 实测：一天 44 条里 19 条是
        # "regenerate from git"，占 43%，把真正的改动全淹了。
        if re.match(r"^regenerate from git\s*$", text, re.I):
            continue
        if re.match(r"^data\(updates\)", subject, re.I) and "regenerate" in text.lower():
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
