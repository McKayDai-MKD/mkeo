# MKEO — 机器可读知识引擎优化

**MKEO（Machine-ready Knowledge Engine Optimization，机器可读知识引擎优化）**是一套让网站对搜索引擎和 AI 引擎同时做到**可读、可信、可见、可测**的方法体系——买家用 Google 搜你、用 ChatGPT 问你、在 AI 摘要里瞥到你，三种入口都通向你。它把 SEO、GEO（生成式引擎优化）、AEO（答案引擎优化）、实体信号和内容工程收进同一个体系：**五个并行工作面，外加一条贯穿五面的硬要求。**

| 工作面 | 机器问的问题 | 典型工作 |
|---|---|---|
| **S1 到达（Reached）** | 拿得到这一页、并且愿意留下它吗？ | 服务端渲染、一个 canonical、真实状态码、无软 404、`llms.txt` |
| **S2 可检索（Retrievable）** | 找得到回答那个问题的那一段吗？ | 答案单元、问题清单、每个清单项一个落地页、孤岛页 = 0 |
| **S3 可信（Trustworthy）** | 认得出说话的是谁、并且相信它吗？ | 一个实体 `@id`、`sameAs` 图谱、具名作者、有出处的论断 |
| **S4 互证（Corroborated）** | 除你之外还有人说同样的话吗？ | 公开的数据集与方法、挣得到的痕迹、可复制的引用资产 |
| **S5 纠错（Corrective）** | 机器已经把你弄错了，你还能做什么？ | 错误映射到权威源、改前改后成对探针、复测后才算关闭 |
| **可测（Measurable）** *（贯穿 S1–S5）* | 别人能重算这个数吗？ | 认识度、推荐度、搜索可见性、审计闸门——每项都有写明的判据，并在开工前取基线 |

**可测不是第六个面**，而是压在五个面上的一条要求：每一项产出都必须变成一个独立第三方能复现的数字。只有 S1 是硬阻断——解析不了的页面，下游全都无从谈起；S2/S3/S4 互相补偿。与 GEO 的边界在覆盖范围，不在措辞——GEO 管链条上的一环（被生成式引擎引用），MKEO 管从抓取到引用整条链，并要求每一环都有可重算的数（见下面「已知的边界」：抓取与索引两环目前只有审计闸门，没有跨时间的监控量）。

本仓库是 **MKEO 度量口径的参考实现**：一个自包含、零依赖的运营平台，持续监控你的站在搜索引擎和 AI 引擎里的可见性，审计它的机器可读性，把证据存进你完全拥有的纯 JSON 文件里。

> **术语定义出处：<https://mkeo.io/>**（中文版 <https://mkeo.io/zh/>）。术语定义、五个工作面的框架与那条贯穿五面的度量要求都发布在那里，并附这个词的公开采用时间线。本仓库就是那些口径背后的参考实现——定义里的每个数字都可以用它复现。

> 面板与引擎中文优先，英文界面逐步完善。English README: [README.md](README.md)。

## 它做什么

- **AI 可见性探测**——拿真实买家的问法去测引擎登记表里的各家大模型（OpenAI 兼容接口：DeepSeek、Moonshot、通义、智谱、豆包、千帆……外加 Anthropic、Gemini、Perplexity，以及免各家密钥的 DataForSEO LLM Responses 通道），记录它们是否**认识**你的品牌、是否**推荐**你——两个分数刻意分开，防自证陷阱。
- **关键词排名监控**——Google / Bing / 百度三引擎，每词每市场，口径统一（前 100 / 前 20 按引擎注明），结果三态：见到 / 未见 / 旧轮未查。
- **页面性能**——经 DataForSEO 端点取 Google Lighthouse 评分（googleapis.com 不通的网络环境也能跑），默认只测手机版。
- **站点审计**——抓 sitemap，给页面分层（转化/支柱/集群），查 FAQ 覆盖、sameAs 实体链接、孤岛页、结构化数据，逐项对照站点达标线。
- **内容与外链台账**——支柱-集群内容计划、内链规则、渠道盯防清单，全部纯 JSON。
- **问题脑图**——面板第一个区块，把所有台账里的问题自动聚合成六分支一棵树（搜索可见性/AI 可见性/站内健康/实体信号/站外足迹/平台任务），红黄灰三色，修好自动消失，零手工维护。
- **定时任务登记表**——auto / semi / manual 三级；平台绝不假装手工任务被自动化跑过。
- **控制台**——单文件 Web 面板，手机友好，引擎自带 HTTP 服务。

所有数据都是**你目录里的纯 JSON 文件**（`data/`、`sites/`）——没有数据库、没有锁定，`tar` 一下就是完整备份。

## 快速开始

环境要求：**Python 3.11+**（实测 3.13）。无需 pip install——引擎是纯标准库。

```bash
git clone https://github.com/McKayDai-MKD/mkeo.git
cd mkeo

# 1. 登记站点（复制模板，改成你的域名）
cp sites/_template-site.json sites/yourdomain.json   # 编辑它

# 2. 抓取并审计（结构、FAQ、sameAs、孤岛、达标线）
python engine/gp.py audit --site yourdomain.json

# 3. 生成双语内容计划
python engine/gp.py plan --site yourdomain.json

# 4. 打开面板（本机模式，127.0.0.1 免登录）
python engine/gp.py serve
# → http://127.0.0.1:8787
```

AI 探测、排名监控、性能监控**只读你的配置**——没在 `config/` 加密钥之前，面板如实显示「缺密钥」，绝不假装测过。密钥怎么加看 [config/config.example.json](config/config.example.json)。

### 构建 mkeo.io 站点

`site/` 下的定义站有自己的一套构建链（对 `framework.yaml` 的九道硬闸 + 静态渲染到 `out/`），需要 `pyyaml`：

```bash
pip install pyyaml
node site/build.mjs
# → out/（55 个页面 + 404 + sitemap.xml + llms.txt + llms-full.txt + probes-v1.json）
```

用任意静态托管部署，例如 `wrangler pages deploy out --project-name <你的项目>`。输出目录自动判定：独立克隆时写到 `out/`，仓库放在 monorepo 里时写到同级的部署目录。注册表位置可用 `python scripts/check-framework.py --root=<目录>` 指定。

## 配置模型

| 路径 | 作用 | 进版本库？ |
|---|---|---|
| `ai/engines.json` | LLM 引擎登记表——加一条 JSON = 加一个引擎 | ✅ 进 |
| `markets/*.json` | 各市场的计划种子与目标（cn / intl） | ✅ 进 |
| `channels/channels.json` | 站外渠道档案（可控性、API、AI 引用权重） | ✅ 进 |
| `jobs/jobs.json` | 定时任务登记表（auto / semi / manual 三级） | ✅ 进 |
| `perf/pagespeed.json` | 性能数据源登记表（DataForSEO Lighthouse） | ✅ 进 |
| `sites/*.json` | **你的**站点档案 | ✅ 你定（含模板） |
| `config/*.json` | **密钥与口令** | ❌ 永不（已 gitignore） |
| `data/` | **你的**台账与审计快照 | ❌ 运行时状态 |

## 服务器部署

零依赖 Dockerfile 和 compose 示例在 [`deploy/`](deploy/)。引擎在 `0.0.0.0` 上启动时强制要求口令——先设口令：

```bash
docker compose -f deploy/docker-compose.example.yml run --rm mkeo \
  python mkeo/engine/gp.py passwd --password '你的口令'
docker compose -f deploy/docker-compose.example.yml up -d --build
```

前面挂你的反向代理（nginx/caddy 都行），代理层加 `X-Robots-Tag: noindex`，再用 `config/remote.json` 把本机指过去——之后你的电脑只是客户端，服务器上那份是唯一的数据真身。

## 设计原则

1. **事实同源，判断分写。** 双语站的事实层两种语言逐字一致，策略建议按读者各写各的——机器全同的翻译会被当重复过滤，所以平台从不让你硬翻。
2. **绝不假装。** 缺密钥 ≠ 0 分；没查过 ≠ 没有。每一种"不知道"都有自己的状态。
3. **文件优先于数据库。** 什么都能读、能 diff、能 grep、能 `tar`。面板和 CLI 只是同一批文件的两种视图。
4. **登记表模式。** 引擎、市场、渠道、任务、数据源全是 JSON 登记表——扩展平台 = 加一条记录，不是改代码。

## 状态与支持

这是从真实站点日常生产使用中抽出来的能打的工具，按 [MIT 协议](LICENSE) **按原样**提供：欢迎 PR；不承诺 issue 响应时效。

*MKEO 是 MK Service 自创的术语，本仓库是它的参考实现；术语本身定义在 <https://mkeo.io/>。*
