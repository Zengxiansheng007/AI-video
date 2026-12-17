# 八组同题对照

验收者从同一条自然语言请求开始，用 [片段入口](../skills/video-analysis/references/clip.md) 的 `prepare` 分别建立获准片段与整片档案。没有整片权限时不做配对。只在私有目录保留原题、图包、源文件摘要、试次记录、盲答与评审。以下命令从仓库根目录执行。Python 脚本离线核对材料，没有发起模型、插件或联网请求的能力。严格本地任务停在本机，不向当前会话传入材料，`freeze` 和 `select` 也拒绝此类档案。

## 1. 先冻结，再隔离取证

```powershell
$cmp = 'evaluation/compare.py'
python $cmp freeze "$clipRun" "$fullRun" "$p/policy.json" --out "$p/frozen.json"
```

一份策略对应一个版本、一轮、同题同交付约定。以下是假想样例。提前将事实、关键窗口、允许未知和容差按[评测规则](README.md)另行冻结。保存两份摘要到实验登记簿。

```json
{
  "model":"model-x", "reasoning":"low", "device":"station-1", "output":"分项列出时间、证据及缺口",
  "trial":1, "order":"交替片段和整片，打乱组序", "allow_clip":true,
  "tracks":"视频轨 0、原声轨 1，无字幕", "review":"图包内复查，无法判断则保留未知",
  "windows":{"clip":[[2,3],[3,6],[6,7]],"full":[[0,3],[3,6],[6,9]]},
  "strategies":{"A":"授权裁片 1 fps","B":"FFmpeg fps=1","C":"均衡","D":"local 均衡",
    "E":"probe plan sheet","F":"JPEG frames 1 fps","G":"独立均衡索引、切点与声音探测、边界查漏",
    "H":"按秒采样、场景变化与边界"}
}
```

明确绑定多轨的选择。两份档案必须同问题、同源、同轨、同工具，片段严格小于整片。额外费用上限为零。每组独立取证、补看、复核、回答。使用全新上下文，只给本组原题和允许的证据。隔离目录、禁用历史、保存调用日志，按轮交替顺序。更换策略另开批。

|组|本轮复现步骤与边界|
|---|---|
|A|仅在必要且明确允许时经 [review.py](../skills/video-analysis/references/review.md) 提取本地裁片。Video Understanding 的元数据和分析只接收该裁片。记录原片偏移、调用、失败和清理。整片留空。|
|B|FFmpeg `-vf fps=1 -q:v 2`。用过滤器前后的 `showinfo`、像素校验值和解码时间戳核对来源。|
|C|video-insight 的 `analyze.py`，balanced，`--no-whisper`，以 watch-result.json 的入选独立图片为准。保留回退和去重。|
|D|claude-video 的 `watch.py --engine local`，balanced，`--no-whisper`，只取日志列出的图片。按实际选择过滤器重放显示时间戳，避开整秒标签取整误差。|
|E|video-watch-plus 的 `vw.py probe`、`plan`、`sheet`。分别登记切点、时间和实际返回的格图，按 shotlist 顺序核对每格。|
|F|本地 media-context-mcp 的 `analyze_media`，`mode=frames, format=jpeg, fps=1`。只登记实际返回的帧。另测连续帧、裁剪和分页时单列输入和实读。|
|G|单独运行 C、E 探测及 audio_probe。使用真实首末、切点两侧和空档补图。按问题触发 OCR、核听、Whisper、F、获准的 A。记录每项未触发原因。|
|H|按秒取第一张实际画面，独立运行 FFmpeg `gt(scene,0.25)` 检测变化，再核查切点两侧和端点。|

片段使用同一版同一范围的本机裁片，整片使用同一原件。冻结各工具版本及选项。将返回结果换算回原片时间。FFmpeg 的 `fps` 可能选取接近每个采样桶中点的帧。24 fps 受控样片中，1 fps 首张对应 0.458333 秒。不得统一加固定帧差。无法核实的时间标为近似。

### G、H 重建查验点

```powershell
python skills/video-analysis/scripts/timeline.py scan "$run"
python $cmp select "$run" "$p/signals.json" --out "$p/selection.json"
```

每组独立运行。signals.json 的 `version`、`range` 对应该组 media.json，`base` 和 `cuts` 为本组候选与切点的秒数数组。使用裁片建立扫描档案时两项均为裁片内时间，打包时统一加回偏移。选点按解码显示时间戳，保留首末、切点前一帧和切点起第一帧。超过两秒的空档补查内部整秒。用返回的 `times` 回到本组媒体实际取图。做移除对照时重新运行剩余组件，重新计算 `gaps`、`additions` 并独立答题。

## 2. 回放证据和答卷

每个图包保存在 `packs/clip/A` 等目录，范围名为 `clip` 或 `full`。作答前保留各组 index.json 的 SHA-256。例中哈希、题目等需换为实际值。

```json
{"range":[2,7],"question":"画面有什么变化？","frames":[
  {"id":"f001","file":"001.png","t":0.458333,"time":2.458333,"sha256":"图片哈希","approx":false}
]}
```

只使用包内同级图片，`t` 相对于本次范围起点，`time` 是原片秒。保管者填写 observations.json。示例仅列一个试次，`version` 取 frozen.json 的 plan.version。

```json
{"frozen":"冻结摘要","rows":[{
  "run":"trial1-clip-b","route":"B","scope":"clip","mode":"visual","version":"素材版本",
  "settings":{"model":"model-x","reasoning":"low","device":"station-1","output":"分项列出时间、证据及缺口"},
  "packet_index_sha256":"索引文件哈希","engine":"ffmpeg-fps","candidates":5,
  "attempts":[{"step":"extract","status":"ok","seconds":1.4}],
  "sent":["f001"],"read":["f001"],"events":[{"text":"出现红色画面","evidence":["f001"]}],
  "gaps":["仅有一帧，动静未知"],"usage":null,
  "review":{"by":"ai","note":"首帧颜色可查","supported":["f001"],"missing":["动静"]}
}]}
```

- `run` 唯一，`engine` 填来源家族。按实际顺序保存 `attempts`，包括 failed、skipped 及 reason，重试追加。受阻项写 `status: "blocked"` 和 `reason`，保留 run、route、scope、mode、settings、version、attempts 与可见用量。无答卷时不填事件或复核结论。
- `candidates` 是去重或送入前该策略实际候选数，未知写 null。组合另附各组件记录。按真实发送与实际确认读取分别填 sent、read。events 仅引用已读图。语义复核可省略，已复核时列出真正支持答复的证据和遗漏。正式评分按匿名流程另行执行。
- 同条件原声试次使用 `mode: "audio"`，另附 `"audio":{"sent":[[2,7]],"heard":[[2,4]],"note":"只核听前两秒"}`。单独探测到声音不能算核听。原声和只读图分批作答。A 或 G 调插件时在 `plugin` 数组逐次登记，例如 `{"kind":"metadata","range":[2,7]}`、`{"kind":"analysis","range":[2,7]}`。插件内部用量不可见时写 null。
- `usage` 使用 [用量字段](README.md)，记录可见输入和输出。额外计量的复核、补看、失败和重试分别进用量表，使用 `evaluate.py usage` 复算。记录档案、核听和工具日志的私有定位。由保管者核实图包来源、读取和设置的真实性。

```powershell
python $cmp report "$p/frozen.json" "$p/packs" "$p/observations.json" --out "$p/report.json"
python -m unittest discover -s tests -p test_compare.py -v
```

visual、audio 按片段和整片分列。A 整片为 null。missing 表示缺记录，blocked 表示有受阻依据，recorded 仅表示已登记。windows 按窗分列打包、近似时间、发送、读取、引用和复核支持。read_unknown 列出已发送但读取不明的帧。缺复核或计量保留 null。不同设置进入 incompatible。shared 标出共同来源家族、共同时间及同图，均不构成独立复核。

## 受控回归实测

同一合成素材 9 秒、24 fps，片段为原片 [2,7) 秒。题目涉及三段画面的动静变化，原声另列。下表是本轮实际候选与图包，未用帧数推断语义或模型用量。

|组|片段候选 / 入包|整片候选 / 入包|观察|
|---|---:|---:|---|
|A|5 / 5||本地裁片，插件返回近似标时，内部计量未知|
|B|5 / 5|9 / 9|均匀抽取，首尾未贴边|
|C|10 / 8|12 / 6|均衡策略回退均匀采样，去除近似图|
|D|10 / 8|12 / 6|独立取证，与 C 同源，首帧标时不同。目录权限失败后重试成功|
|E|18 / 18|18 / 18|两处切点均被探测，格图需另核内容|
|F|5 / 5|9 / 9|JPEG 单帧。子进程和相对路径失败后重试成功|
|G|14 / 14|16 / 16|含两处切点，整片两段空档补四帧。已做声音探测，未用作核听|
|H|8 / 8|12 / 12|本机变化检测找到两处切点，补查前一帧和首末|

## 本轮实际读图与答复

15 个独立 Codex 会话使用同一模型和推理设置，只读各组自己的图包。每个组合只运行一轮。表中读取数以答卷明确列出的编号计，Token 为各次可见输入加输出，含上下文，已缓存输入不重复相加。

|组|片段读取|片段 Token|整片读取|整片 Token|开头与末尾各有几个取样时刻（片段 / 整片）|
|---|---:|---:|---:|---:|---|
|A|5|15333|||1 / 未测|
|B|5|15359|9|16654|1 / 3|
|C|8|15445|6|15072|1 / 1|
|D|8|15420|6|14971|1 / 1|
|E|18|15211|18|15203|4 / 6|
|F|5|14266|9|14668|1 / 3|
|G|14|18332|16|18864|3 / 5|
|H|8|16314|12|17535|2 / 4|

全体答卷均按顺序描述了红底、运动的彩条图案和蓝底。单张图片只能支持该时刻的状态，不能独立验证静止和持续时间。G、H 同时保留了两次切换前后相邻的解码帧。C、D 的片段和整片均缺少首尾各段的第二个时刻。插件返回的时间是近似值。

这里未给作答者原声，插件内部消耗不可见。表中用量只覆盖读图作答，不能用来估算完整周期成本，也不能据此选定默认方案。已知合成样片、正式留出片、单独的原声核听分别记录。
