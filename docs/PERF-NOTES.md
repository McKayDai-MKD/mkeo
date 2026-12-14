# 性能观察与结论（2026-12-07）

本文件记录一次真实测量的结论，避免以后重复排查同一个问题。

## 现象

- `cf-cache-status` 对 HTML 恒为 `DYNAMIC`，`_headers` 里写的 `s-maxage=3600` 不生效
- 首字节 0.37–4.2 秒，波动极大

## 排查过程

1. **`_headers` 配置无误** —— 规则按路径精确匹配，静态资源实测 `max-age=31536000, immutable` 且二次请求 `HIT`。配置本身没问题。
2. **Zone 设置无误** —— `cache_level=aggressive`、`edge_cache_ttl=7200`、`browser_cache_ttl=14400`，与同账号下表现正常的站点**完全一致**。
3. **不是路径形式问题** —— 直接请求 `/framework/index.html` 同样是 `DYNAMIC`。
4. **不是资源数量问题** —— 整站只传约 1 KB、5–6 个请求，CSS 全内联。

## 两个根因

### 根因一：Pages 对 HTML 一律不缓存（免费版）

Cloudflare Pages 对 HTML 的默认行为是 `DYNAMIC`，不受 Zone 的 `edge_cache_ttl` 影响。
要覆盖这一行为需要 Cache Rule，而 **Cache Rules 是 Pro 及以上功能**：本 Zone 是 Free 套餐
（API 返回 `request is not authorized`，且 Zone 下不存在 `http_request_cache_settings` 的自定义 ruleset）。

### 根因二（更主要）：边缘节点被调度到伦敦

实测 `CF-RAY` 后缀：

| 站点 | 边缘节点 |
|---|---|
| mkeo.io | **LHR（伦敦）** ×4 / SEA ×1 |
| aiapphandbook.com | HKG（香港）/ SJC / LAX |

两个 Zone 的缓存配置完全相同，DNS 都是 `CNAME + proxied`。
**节点分配由 Cloudflare 内部 Anycast 决定，不在用户可配置范围内。**

香港到国内约 50 ms，伦敦约 250 ms —— 这才是首字节差异的主因。

## 真实 Core Web Vitals（移动端 390×844，本地无代理）

| 页面 | LCP | CLS | 传输 |
|---|---|---|---|
| 首页 | 1076 ms | 0 | 1 KB |
| /framework/ | 2104 ms | 0 | 1 KB |

- **CLS = 0**，布局稳定性满分
- 首页 LCP 优秀；`/framework/` 的 2.1 秒主要来自 TTFB，而非资源加载

## 结论：不修，理由是修的收益不成立

1. 缓存不生效的根因在套餐等级与 Anycast 调度，**不是代码问题**
2. 内容总量仅 1 KB，**即使命中缓存也只能省下一次回源**，对 LCP 的改善有限
3. 真正的杠杆是节点位置，而它不可配置

## 如果以后要改善

- 升 Pro 后用 Cache Rule 强制缓存 HTML（届时可接受内容更新延迟再调 `s-maxage`）
- 或者接受现状：静态站 + 1 KB + CLS 0，已经优于多数同类站
- **不要**为此改成 Worker 反向代理 —— 多一层故障点，收益不抵

## 复盘：这次差点报错的两次假警报

审计脚本自身写错导致两次误判，记下来避免重犯：

1. 手工拼 `out/` 路径，导致 55 个 canonical 全部被判"不一致" → 应用 `os.path.relpath`
2. 正则只写 `MKEO-S\d-N\d+`，漏了 `MKEO-O` 系列，误报"llms.txt 缺 7 个编号"
   → 应 `yaml.safe_load` 正规解析（真实键名是 `nodes`/`leaves`，不是 `node`/`leaf`）

**验证脚本自己也要先验证。**

---

# 是否把 PageSpeed 集成进框架与 usage（2026-12-14 决策：暂不）

## 问题

用户提出：把 Google PageSpeed 集成进 MKEO 框架与 usage 页。

## 结论：不做节点，也不动主干；只留作待办

四条理由，按重要性排：

**一、它不改变「机器能不能引用你」。**
判断标准只有一个：LCP 从 4 秒降到 2 秒，会不会让某个模型多引用你一次？不会。
模型的引用来自语料、实体、互证，不来自首屏渲染速度。PageSpeed 影响的是
**人类访客的转化率**——那是个真问题，但不是这套方法要解决的问题。

**二、它是「对所有站都成立的合成分数」，正是本站自己批评过的东西。**
usage 页写着「综合评分恰好把你要动手的那部分藏起来了」。
引入 PSI 0–100 分，等于在自己站上装一个自己刚批评过的东西。
这和 2026-12-13 那次「两条入链是地板不是及格线」是同一类错误：
**一个对所有站都成立的数字，测的是模板，不是页面。**

**三、按 S3-N4「有出处的论断」的标准，PSI 分数站不住。**
同一站点同一天跑两次可能差 20 分（受网络、服务器响应、CI 影响），
Google 自己声明它不预测真实用户体感。引入不可复算的数字违反 C4。

**四、对本站既有的实测结果，它与结论相反。**
见上文实测：CLS=0、LCP 1076ms、传输 1 KB。本文件上一节已经给出
「不修」的结论。引入一个会给本站打低分的合成分数，与已有数据矛盾，
也不解决任何已识别的问题（真问题是 TTFB 来自边缘节点在伦敦，且不可配置）。

## 名额与结构的硬约束

- 节点 24/25，**只剩 1 个位置**。加一个 PageSpeed 节点就用掉，之后无处可放。
- C2 明确「只有第一个（到达）是硬阻断」，而到达面已有 3 个节点。
- C1 定义句是「可读、可信、可见、可测」四个词，**没有性能**。
  要加就得动冻结主干，触发全站引用失效。

## 如果将来确实需要，走哪条路

**情形 A（可接受）**：作为「到达」面的**诊断线索**，不设分数线、不占节点名额。
在检查器里查一次 PSI，把 LCP/TBT 作线索显示在报告里，
明确标注「这三项是线索，不参与通过/不通过判定」。框架零改动。

**情形 B（不推荐）**：新增节点 MKEO-S1-N4。
占掉最后一个名额，要写答案单元+闸门+叶子，注册表升 v1.3，llms.txt 同步。
**只有当你确定这个位置比别的候选更值钱时**才做。

**情形 C（禁止）**：动 C1/C2 主干。全站引用失效，要重锁 core-lock。

## 现状

不做。等六站全站链接图收口之后再谈——现在这套方法缺的不是更多指标，
而是把已有数据做扎实。加新数据源之前先修完上一个，这是上一轮的教训。

---

# 外部档案一致性：检查结果与待办（2026-12-14）

对应框架叶子 `MKEO-S4-N2-L01` / `MKEO-S4-N2-L02`。

## 四个 sameAs 的核对结果

| 档案 | 状态 | 说了什么 | 结论 |
|---|---|---|---|
| github.com/McKayDai-MKD/mkeo | 200 | "reference implementation of the measurement framework published at mkeo.io" | ✅ 可以说得更好，但没错 |
| gitee.com/daibinhua/mkeo | 200 | "AI 可见性探测、三引擎排名监控、Lighthouse 性能、站点审计与问题脑图" | ❌ 仓库**描述字段**是工具清单 |
| mkd-ai.com | 200 | 导航一行「MKEO · 整体打法」 | ❌ 无定义 |
| linkedin.com/in/shifeng-lu | 999 | — | ⚠️ 爬虫墙 |

## 重要区分：README 是对的，错的是"仓库描述"字段

Gitee 仓的 `README.zh-CN.md` 写得完全正确（定义、五面表格、与 GEO 的边界都在）。
错的是 Gitee 的仓库**摘要字段**——那个 100 字以内的 description，模型抓取时
很可能先读到它。

**所以要改的不是代码，是 Gitee 网页上的一个输入框。**

## 怎么改（二选一）

**方法 A：网页手改（最快，30 秒）**
登录 gitee.com → 进入 daibinhua/mkeo → 管理 → 基本信息 → 仓库介绍
填入：
```
MKEO（Machine-ready Knowledge Engine Optimization）的参考实现：让企业知识对搜索引擎与
AI 答案引擎可读、可信、可见、可测的实践——本仓库是它的测量工具与数据集。
```

**方法 B：OpenAPI（需要 token）**
```bash
curl -X PATCH "https://gitee.com/api/v5/repos/daibinhua/mkeo" \
  -d "access_token=$GITEE_TOKEN" \
  -d "description=MKEO（Machine-ready Knowledge Engine Optimization）的参考实现：让企业知识对搜索引擎与 AI 答案引擎可读、可信、可见、可测的实践——本仓库是它的测量工具与数据集。"
```
Gitee 开放 API 改仓库信息**必须带 access_token**，本机没有存。
若以后常改，在 gitee.com/profile/personal_access_tokens 生成一个，写进
`.env.gitee-token`（记得加进 .gitignore）。

## Gitee 描述：已改（2026-12-14）

已通过 OpenAPI 更新（token 存在 `.env.gitee-token`，被 `.gitignore` 的 `.env.*` 覆盖）：

- description → 「MKEO（Machine-ready Knowledge Engine Optimization）的参考实现：
  让企业知识对搜索引擎与 AI 答案引擎可读、可信、可见、可测的实践——
  本仓库是它的测量工具与数据集。零依赖 Python，口径见 mkeo.io。」
- homepage → `https://mkeo.io/`（原来为空，顺手补上）
- 公开接口复核已生效

★ Gitee PATCH 的坑：只传 description 会报 `400 name is missing` ——
它的 PATCH 把 name 当必填。必须把 name 一起传，且参数放 query string，
不能放 body（放 body 直接 400）。

原文备份：`C:/Users/daibi/AppData/Local/Temp/gitee-desc-backup.txt`

## MKD 官网：已改（2026-12-14）

**托管位置**（原先判断错误，记在这里免得再查一遍）：
mkd-ai.com 走 **Cloudflare Pages 项目 `mkservice`**
（CNAME → `mkservice-70r.pages.dev`，橙云），与 mk-service.cn 同一个项目。
源码在 `sub-projects/mk-service/codes/mk-site/`（markdown + `scripts/build.mjs` 生成器）。

**内容本来是对的**：`/services/mkeo/` 页面有全称、五个工作面、指向
mkeo.io/framework。问题不在文字，在结构化数据——那里的 Service JSON-LD
既没有 `@id` 也没有 `sameAs`，于是 MKEO 在定义站（DefinedTerm）和销售站
（无名 Service）之间没有任何机器可读的关联，引擎会把它们当成两家不相干的
供应商提供的不相干服务。

**改法**（`scripts/build.mjs`，只对 `service_type` 含 MKEO 的页生效）：
```
'@id':    `${SITE.base}/services/mkeo/#service`
'sameAs': ['https://mkeo.io/', 'https://mkeo.io/framework/']
'name':   'MKEO (Machine-ready Knowledge Engine Optimization)'
```
geo / google-seo 两个服务页已验证未受影响。中英双版均验证，已部署并线上复核。

**部署命令**：
```bash
cd sub-projects/mk-service/codes/mk-site
npm run build
CLOUDFLARE_API_TOKEN=... npx wrangler pages deploy out \
  --project-name=mkservice --branch=main --commit-dirty=true
```

**这是同一个错犯的第二次**：S3-N1 正文早写过「第一版把一个术语声明成了组织」，
这次换成 Service 又犯一次。已加叶子 `MKEO-S3-N1-L02` 记录这个失败模式，
要点是**要检查销售站，不只定义站**。

## 领英档案：人工项，无法自动核验（待办）

`linkedin.com/in/shifeng-lu` 对任何 UA（含自称 Googlebot 的）都返回
**451**（因法律原因不可用），不是 404。所以：

- 机器永远读不到它写了什么
- S3-N2 的「200 才计数」会把它判为不合格——严格说是对的，但报告里
  必须写清是「拒绝爬虫」而不是「档案不存在」，两者处理方式相反

**需要人做的事**（工具做不到）：
1. 手动打开领英，抄下个人简介第一段
2. 与 C1 定义句对照，看是否在讲同一件事
3. 若不一致，改领英上的简介；若一致，在清单里记一条「已人工核验 + 日期」

**不要为这件事去做反反爬。** 一条档案读不到，记录「读不到」比伪造一个
读数诚实得多。
