# 时间线与首次定位

从技能目录运行。先按[片段操作](clip.md)准备一次独立任务。仅本地时禁止向会话返回任何索引、路径或内容。以下命令用于允许本次分析的任务。

## 从原片定位

```powershell
python scripts/timeline.py scan "$run" --segment 60
$index = Get-Content -Raw -Encoding UTF8 "$run/index.json" | ConvertFrom-Json
$index.candidates | Where-Object { $_.time -ge 0 -and $_.time -lt 60 }
```

- 每次建档只扫描一次，在补看与归档前运行。需 FFmpeg 支持 `-enc_time_base filter` 和 `framehash`，已用 7.1 验证。只处理本次 `prepare` 指定的分析范围。明确说“只看末段”时用 `prepare --last`，绝不加入额外上下文。一般局部问题若已获准查看更宽范围，如关注 [30,40) 秒且允许 [28,42)，先 `prepare --start 28 --end 42`，再 `scan "$run" --focus 30 40`，答复中明示返回的 `context` 两段。
- `pts` 按展示顺序保留实际原片秒数。每个 `states` 区间只合并相邻且解码像素 SHA-256 相同的画面。中间插入一帧也会断开。等长的 `pts` 与 `scores` 逐项对应，分数来自缩略图相邻帧 RGB 绝对差的局部峰值。它可能漏掉细字、慢变和弱对比。按段检查所有候选、实际首末帧、同构图小字、短状态、长空档和每个分段交界。不能只看示例的第一分钟。
- `candidates` 给出候选原片秒数 `time` 及实际相邻帧 `before`、`after`。变化、分段只提示取证位置。用 `video.py extract` 在允许范围内取两侧及必要的连续原帧，左边界稍早于首个目标点，右边界严格晚于末个目标点，均不得越界。按题查看必要的证据，不整片传图。跨段沿用同一主体和步骤，交界两侧未结束的动作合成一项，保留两侧证据。区分回放与新的发生。

## 检索和核验

按[片段操作](clip.md)填写所有事件，包含简答省略的内容。用 `basis` 记录判断依据，`uncertainty` 留下未确认项，缺页、不可读、未核听等影响另入 `gaps`。给每次独立且已确认的画面事件加同一标签，例如 `"tags": ["提交后红框闪现"]`。同义情形一并排查，附开始时的直接证据，记录排除相似候选的理由。不要给推断和疑似项加确认标签。

归档后运行，结果以 JSON 返回，路径相对本次目录。无过滤参数时按顺序返回所有事件。只把查阅所需内容带入当前会话。

```powershell
python scripts/timeline.py find "$run" --text "红框"
python scripts/timeline.py find "$run" --event "提交后红框闪现"
```

`--text` 检索事件原文和描述。每项的 `frames` 可回到原帧。`coverage` 区分提取、送读、实际读到、读取未知和支持简答的时间点，并保留文字、声音及缺口。`search_only` 是扫描过但无已读代表帧的状态，`identical_states` 是连续相同且有已读代表帧的时段，`unscanned` 是没有可对时画面的空档。不要把像素相同写成每一帧都读过。

`--event` 精确匹配确认标签。只有逐一核对目标画面、所有同类候选及前后、确认标签完整且没有歧义时，才可追加 `--checked`。脚本还要核对全片范围、每一连续状态均有已读原帧、无漏段及已知缺口，才给出全片首次、唯一或从未的判断。检查不全时只报 `earliest_evidence` 最早直接证据和实际范围。没有命中不等于从未发生。此判断仅限可见事件，涉及台词、画外音和故事时间时结合原声和上下文单独核实。
