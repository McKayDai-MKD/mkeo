# MKEO probe dataset

这是 MKEO 的原始探测数据。**存在的意义只有一个：让别人能复算我的数字。**

如果你只是想看结论，去看 [/metrics/](https://mkeo.io/metrics/)。如果你想验证结论对不对，读这里。

## 现在有什么

| 文件 | 内容 |
|---|---|
| `probes-raw.jsonl` | 真实探测记录，一行一次调用 |
| `sample.jsonl` | 3 条**合成样本**（`"synthetic": true`），只用来测通解析与复算流程，不是测量结果 |
| `index.json` | 每次构建生成：行数、按引擎/探针的分布、文件 sha256 |

**当前真实记录数：见 `index.json` 的 `real_runs`。** 该字段由 `tools/build-dataset-index.py` 在每次构建时从 `probes-raw.jsonl` 现算，不是手填的。

> **2026-12-13 跨引擎采集**：99 条真实记录，四家引擎直连
> （DeepSeek `deepseek-chat` T=0 · Kimi `kimi-k3` T=0.6 关思考 · 通义 `qwen-plus` T=0 · 智谱 `glm-5.4` T=0 强制思考）。
> 结果：**推荐度 4/4 引擎全为 0%**；**认识度 4/4 全不达标**，其中 Kimi 有 10 次编造定义（记为「说错」而非「不知道」）。
> ★温度口径不统一：Kimi 无 T=0 选项。跨引擎看「谁认识你」可靠，横向排名不可靠——见 /metrics/ 的引擎可比性一节。

## 一行长什么样

```json
{
  "probe_id": "PROBE-REC-01",
  "engine": "dfs-chatgpt",
  "model": "gpt-4o",
  "at": "2026-11-29T12:00:00Z",
  "run": 1,
  "question": "What is MKEO?",
  "answer": "……模型原始回答全文，不删节、不改写……",
  "citations": ["https://..."],
  "mentioned": true,
  "correct": null,
  "fields": { "name": true, "category": false, "region": null, "capability": null },
  "region": "US",
  "session": "api-logged-out",
  "collector": "dataforseo_llm",
  "cost_usd": 0.007,
  "synthetic": false
}
```

字段规则（任一条不满足，这条记录就不该进数据集）：

- `answer` 必须是**原文**。截断、改写、总结过的回答不能用来复算。
- `correct` 是三元值：`true` / `false` / `null`（未判定）。`null` 不等于 `false`。
- `fields` 按四字段记：名称、品类、地域、核心能力。**错一个字段即整条 `correct: false`**，但要记下失败的是哪个字段。
- 模型明说"不知道这个实体"记 `"mentioned": false` + `"unknown": true`，与"知道但没提"分开——这两种要完全相反的修法。
- `synthetic: true` 的记录**永远不计入任何指标**，`recompute.py` 会强行排除。

## 采样规则（不遵守就不是同一组数字）

- 每个探针 **n ≥ 5** 次，报比例，不报单次结果
- 每次新会话、未登录、`temperature: 0`、无 system prompt（裸问）
- 顺序随机化
- 声明地域与时间窗口
- 连续 3 期同向才算变化，单期波动记为噪声

## 怎么复算

零依赖，不需要克隆仓库：

```bash
curl -O https://mkeo.io/data/recompute.py
curl -O https://mkeo.io/data/probes-raw.jsonl
curl -O https://mkeo.io/probes-v1.json
python recompute.py
```

读 `probes-raw.jsonl` + 站点上的 `probes-v1.json`，输出各引擎的 `recognition_correct_rate`、`recommendation_presence_rate` 与样本量 n。
它**只算输入里有的东西**：没有竞品名单就不算 `share_of_answer`，样本不足就不给比例，直接写 `insufficient`。宁可不给数字，也不给假数字。

## 许可

CC BY 4.0。引用请标注：`MKD Studio (2026). MKEO probe dataset v1. https://mkeo.io/data/`

## 为什么把这些公开

因为"可被独立复算"如果只是页面上的六个字，它就只是一句主张。公开原始数据是把它变成事实的唯一方式——也是它被第三方引用之前，唯一能自己完成的证据。
