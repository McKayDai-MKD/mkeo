# mkeo-site-src

mkeo.io 的源码目录。**`../mkeo-site/` 是构建产物 + Cloudflare Pages 部署根，不要手改。**

> 本目录在 monorepo 里的原路径是 `sub-projects/mkeo-site-src/`，提取到本仓库后为 `site/`。
> 下文出现的 `../mkeo-site/`（构建产物）、`sub-projects/mkeo-site-src/`（即本目录）按此对应关系理解；构建命令改为在本目录执行 `node build.mjs`。

```
framework.yaml     架构真相：5 主干（冻结）+ 18 节点 + 6 叶子
core-lock.json     主干文本指纹，改文本未升版 → 构建阻断
build.mjs          构建器
pages/             8 个 HTML 模板（含 <!--MKEO:JSONLD--> 标记）
static/            assets / robots.txt / 404.html / _headers / 域名验证文件
```

## 构建

```bash
node sub-projects/mkeo-site-src/build.mjs
```

顺序：**跑注册表硬闸 → 不过就中止 → 渲染 pages → 复制 static → 生成 sitemap / llms.txt / llms-full.txt / probes-v1.json → 写 .build-manifest.json（并按清单清陈旧文件）**

构建器不整目录删除，只覆盖写入 + 按清单清理。这样沙箱或 CI 里的删除拦截不会打碎产物。

## 部署

```bash
python scripts/cf-deploy-mkeo.py            # 先构建，构建失败不部署
python scripts/cf-deploy-mkeo.py --no-build # 跳过构建，直接推现有产物
```

## 九个会拦住你的闸

| 闸 | 拦什么 | 怎么过 |
|---|---|---|
| 1 | 叶子/节点缺 parent，或 parent 不存在 | 补 `parent` |
| 2 | 节点数 > node_cap（当前 25） | 拆「面」，别加节点 |
| 3 | 节点缺 `gate` / `metric` / `verify` | 填不出来就说明它是建议，不是方法 |
| 4 | 主干文本改了但 `version` 没升 | 升 version + changelog 写清哪句引用失效，然后 `--freeze` 重锁 |
| 6 | slug 重复或不合法 | 只允许小写字母数字与单个连字符 |
| 7 | 有 slug 但没 `body` | 节点页会是一页空壳 |
| 8 | 节点缺 `updated` | 页面会回落冻结日，看起来几个月没更新 |
| 9 | `gate` / `verify` 是单语言字符串 | 改成 `{en, zh}`，否则英文页冒中文 |
| 10 | `paths` 指向不存在的页面、role 非法或缺双语说明 | 目标必须是真实页面（节点页或固定页），role ∈ needs/evidence/support，且给 `en`+`zh` |

> 闸 6–9 是 2026-11-29 补的，起因是三个真实事故：slug 被写错并上线、九页缺正文、英文页显示中文验收方式。闸 10 是 2026-12-13 补的：paths 写错会产生构建期看不出的死链（`EN_ONLY` 页曾出现 `/zh/data/` 404）。**每一条都对应一次已经发生的错，不是想象出来的风险。**
>
> 闸 5（answer_unit 长度 lint）是告警，不改 exit code，所以不在这张拦截表里。

```bash
python scripts/check-framework.py           # 校验 + 缺口报告
python scripts/check-framework.py --freeze  # 主干升版后重新锁定
```

## 加一条内容，加在哪

| 你想加的 | 加到 | 说明 |
|---|---|---|
| 一个新的判断，需要被单独引用、单独验证 | `nodes:` | 必须给 gate / metric / verify，占一个节点名额（当前 24/25） |
| 一个具体做法、命令、模板、行业差异 | `leaves:` | 必须给 `parent` 和 `updated`，不占名额，随便长 |
| 改定义句或面的划分 | `core:` | 先想清楚：改完谁之前引用的句子会失效 |

节点 24/25。**到 25 再次封板**——超了说明该拆面，不该继续加节点。

> 2026-11-29 记：名额从 20 扩到 25 是因为拆出了第五个面（S5 纠错）。
> 这是正确用法——**扩名额的唯一正当理由是拆面，不是"这个想法也挺重要"**。

## 现在生成什么

- 8 个静态页（两个首页的 JSON-LD 由 C1 注入，四处措辞不会漂）
- **节点页**：注册表里带 `slug` 的节点，自动生成 `/framework/<slug>/` 与 `/zh/framework/<slug>/`
- sitemap.xml（真实 lastmod，取自 git）· llms.txt（注册表即索引，带稳定 ID 与节点页链接）· llms-full.txt · probes-v1.json

## 加一个节点页

1. 在 `framework.yaml` 的节点里加 `slug: your-node`
2. `node sub-projects/mkeo-site-src/build.mjs`

页面结构固定：面包屑 → 标题 → ID/版本/状态行 → `#answer` 答案单元 → 门/数字/验收表 → 所属面与同面节点 → 引用块。
**版式不在页面里改，在 `node-page.mjs` 里改** —— 18 个节点靠同一个模板，改一次全站生效。

## 构建时还会检查孤岛

`linkAudit()` 会统计每个页面的站内入链数，**不足 2 条直接构建失败**（noindex 页除外）。
这就是 MKEO-S1-N1-L01 那条叶子：孤岛禁令从文案变成构建闸。

## 还没做的

节点正文还是"目标写法"（节点页上方有黄色提示）。18 个节点里 9 个 `state: target`，页面上只有目标段落、没有正式文章——跑 `check-framework.py` 看缺口清单。
