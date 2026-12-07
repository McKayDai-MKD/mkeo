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
