# 匿名评测与可见用量复算

供验收者离线核对 AC-10 至 AC-14、AC-16 和 AC-17。使用 Python 3.10+ 标准库。只读已交付的答复、证据索引和记录，不运行模型或输入目录中的代码。正式验收仍从用户的自然语言请求发起。

在仓库外建立私有目录，按角色隔离。命令从仓库根目录执行，路径均为示例。JSON 采用 UTF-8，`--out` 只创建新文件，省略时完整结果会打印到终端。禁止将私有目录、命令输出、题目、逐题报告、身份映射、素材和日志提交到仓库或粘贴到公开工单。仅共享脱敏汇总和合成样例。

重放常规片窗口和已知失败时，按[两轮旧片回归追溯](regression.md)核对每题每轮的原帧、时间、语义、原声与复用记录。

比较取证策略时先冻结条件，按[八组同题对照](comparison.md)回放。同源图片不提供第二份独立证据。需要判断各组件作用时，按[单项移除对照](ablation.md)重新取证和作答。

在[旧片回归](regression.md)中单列初答、复测、事后定点检查和仍有争议的题目。留出素材另行封存。按[整片盲验与连续追问](holdout.md)核对真实周期、匿名裁决和未验证项目。

## 新一批答卷

### 1. 先冻结再作答

用一份规则对应一项固定任务。以下均为虚构数据。把规则写入私有目录下的 `rules.json`。

```json
{
  "request": "最后设置成多少？能判断是谁改的吗？",
  "conditions": {
    "sample": "合成演示片 v1，视频轨 1，无声无字幕，整片",
    "protocol": "离线读图，固定设备和模型，固定推理设置，三轮交替运行",
    "output": "原文、时间和证据，无法判断时说明原因"
  },
  "questions": {
    "q": {
      "tolerance": 0.5,
      "windows": [[1, 2], [5, 6]],
      "facts": {
        "scale": {"kind": "parameter", "value": "-0.5 %", "ignore": " "},
        "who": {"kind": "unknown", "value": null}
      }
    }
  }
}
```

真实任务在 `conditions` 记录素材版本和轨道、范围、样本用途、固定追问、各组策略、顺序、设备、模型和推理配置、权限及交付约定。每类、每任务和不可比配置分批。自设条件的完整性由验收者检查。标注者在看答卷前确定参考、证据窗及容差，保留原始依据。对外的 `request` 仅填要问的原话。

```powershell
$ev = 'evaluation/evaluate.py'
$p = '../private-evaluation'
python $ev freeze "$p/rules.json" --out "$p/frozen.json"
python $ev request "$p/frozen.json" --out "$p/request.json"
```

把冻结文件的 `digest` 另存到实验登记簿，防止事后替换。每名作答者使用隔离的新上下文，仅接收 `request.json` 中的原话和本组获准的输入。禁用历史记忆和跨组读取。仅同组同轮追问可使用自己的资料。独立组不共享组合证据。脚本只分离文件，操作系统上的访问控制、上下文隔离和自由文本脱敏由调度者执行。

### 2. 将同批答卷一次匿名化

在 `batch.json` 中按题忠实摘录答复。删去可识别组别的前后缀和工具名，保留原文、否定词和附带断言。保管者另存原稿和映射用于复查。每个 `id` 对应本次试次。时间统一用原片秒，`times` 为答案引用，`evidence` 限实际能确认读到的证据点，漏题可省略。未查清时填空数组。

```json
[{"id":"attempt-1","answers":{"q":{"text":"-0.5%，人物未知","times":[1.5,5],"evidence":[1,4.99,5.2]}}}]
```

```powershell
python $ev blind "$p/frozen.json" --answers "$p/batch.json" --key "$p/key.json" --out "$p/anon.json"
```

保管者保留 `key.json` 和用量表。复核者仅接收 `anon.json`、冻结判据和按匿名编号整理的原始证据。匿名编号随机生成，按编号排序以打乱组别次序。不要把历史成绩、组别、轮次、原始文件名交给复核者。

### 3. 逐题复核并记录争议

用 `anon.json` 内 `forms` 的实际编号作 `reviews.json` 第一层键。每份答卷的每道题都要有意见，漏题仍需写明。此例仅展示 AI 初判。

```json
{
  "替换成匿名编号": {
    "q": {
      "by":"ai", "note":"两帧支持读数，未出现操作者",
      "facts":{"scale":"-0.5%","who":null},
      "direct":[1,5.2], "unsupported":[]
    }
  }
}
```

- 复核者独立看原始证据，核实语义、运动、人物归属、因果、错误前提、结果和附带陈述。把答卷实际表达的事实填入 `facts`，语义等价时按预标值记录。类型可用 `semantic`、`motion`、`ownership`、`order`、`cause`、`premise`、`result`。填错值按类型计错，不可把参考值直接复制给缺答者。
- 原文 `text` 和参数 `parameter` 取完整字面值，先核对位置、语境和符号。程序检查与参考值相同且在原答中出现，默认逐字比较。事先可在 `ignore` 列出无意义空白，原文还可列出无意义的 `，,。！？!?、`。保留小数点、负号、大小写和字形。多次出现同一参数时需人工判断实际选中值。
- 答卷明确表达无法判断时记 `null`，漏答则省略键。已知事实报未知仍计 `missing`。参考 `unknown` 要求明确未知，未作答计 `unknown_omitted`，妄下结论计 `unknown` 且计一次无据断言。其他无据断言逐条列入 `unsupported`，避免重复。
- `direct` 仅填复核确认能直接支持判断的本组证据点。每个左闭右开证据窗须有直接依据，回答时间容差不扩大证据窗。每项引用到最近直接证据的绝对秒差记入 `time_errors`，无依据为 `null`。无法匹配的证据窗从 1 编号列入 `missing_windows`。
- 真人实际复核后填 `by: human`，附匿名 `reviewer`、私有意见出处 `source` 和 `note`。保留 `dispute` 原意见及 `decision` 裁决。未决争议不能通过。脚本检查记录是否齐全，无法证明身份和独立性，最终需验收者回查原始意见。

```powershell
python $ev score "$p/frozen.json" --answers "$p/anon.json" --reviews "$p/reviews.json" --out "$p/result.json"
```

`papers` 按匿名编号列出逐题结果、意见和错误分布。`recall` 按事实键去重，分母仅含已知必答项，分子要求至少一次有完整证据和时间匹配。`exact` 单独统计原文参数字面命中。命中率为 `matched / required`，分母零时无此指标。重复题仍各自判分。`all_correct` 仅表示本次题目判定，正式通过还需逐项核对资格、覆盖、三轮及真人复核。AI 初判和历史回放的 `human_reviewed` 均为假。

### 4. 统一勘误

保留最初冻结包。另存 `corrected.json` 修正事实或窗口，重评全组并提供新意见。沿用同一匿名包。改变任务、题号或条件应重新开批。

```powershell
python $ev freeze "$p/corrected.json" --out "$p/revised.json"
python $ev score "$p/frozen.json" --answers "$p/anon.json" --reviews "$p/reviews.json" --revision "$p/revised.json" --reason '原标注遗漏负号' --rejudgments "$p/review2.json" --out "$p/comparison.json"
```

`before` 和 `after` 保存两版判据、逐题意见及重判结果，核实后才按私有映射解盲。定点提示后的修复另开批，不能替换原答。

## 复算用量

每批只含同口径试次，连续会话和新上下文复用分开。把模型报告的每步增量填入 `attempts.json`。如只有累计量，先核实同一会话再取差，不能重复加入历史。下例中失败、首问、另计复核与追问分别消耗 3、11、5、7，总量为 26。

```json
[
  {"id":"a","case":"demo","route":"x","trial":1,"stage":"full","status":"failed","usage":{"input_tokens":3,"output_tokens":0}},
  {"id":"b","case":"demo","route":"x","trial":1,"stage":"full","status":"ok","usage":{"input_tokens":10,"output_tokens":1,"cached_input_tokens":5}},
  {"id":"c","case":"demo","route":"x","trial":1,"stage":"review","charge_to":"b","status":"ok","usage":{"input_tokens":4,"output_tokens":1}},
  {"id":"d","case":"demo","route":"x","trial":1,"stage":"follow","status":"ok","usage":{"input_tokens":6,"output_tokens":1}}
]
```

```powershell
python $ev usage "$p/attempts.json" --out "$p/usage-report.json"
```

- `id` 全批唯一。`case` 标识同版同配置样本任务，`route` 标识组别，`trial` 为正整数。同一组同一轮的 `full`、`follow` 各一次成功才配对，失败重试计入对应步骤。不完整配对列在 `unpaired` 并保留消耗。先合计各轮，再列 `groups` 的轮数、中位数、最小值及最大值。未满三轮、费用口径不全或质量未达标时不排名。
- `clip` 指定片段、`version` 换版、`extra` 补看实验、`repair` 修复等另列。属于首问或追问且独立计量的补看、插件、复核等用 `charge_to` 指向对应尝试。已包含在父项的明细用 `included_in` 指向父项，不重复累加。记录 `retry_events`、耗时、会话方式、维护负担及实际额外费用等自定义字段，原样保留在 `attempts`。
- 仅累加可见输入和输出。缓存输入、推理输出、已含上下文与工具及各模态消耗不重复相加。缺失用量填 `null`，缺独立子项也应登记。未知试次见 `unknown_ids`，总量和受影响周期统计留空，`known_total` 只含有完整输入输出的已知试次。不可从订阅用量、扣缓存后数值或帧数估算账单。

## 本机历史回放

```powershell
python $ev history "$p/archive" --out "$p/replay.json"
python -m unittest discover -s tests -p test_evaluation.py -v
```

指定含原始 `records/`、匿名答卷与冻结初判 `review/`、更正 `exceptions.json` 及对照 `usage.csv`、`cycle.csv` 的本机归档。程序按会话散列校对匿名副本，重放内容和时间初判，统一应用更正后逐位相与。逐次用量从原始记录计算，最后才对照两张表。核查 `differences` 是否为空，差异按试次编号和字段定位。每条答卷的 `text`、`time_match`、`mask` 按原题顺序记录内容、时间和最终位图，1 为命中。

本次另在私有环境只读调用原判题规则，用实际答卷和送入帧索引核对 914 项初判，全部一致。以下为历史脱敏汇总。内容错误和时间错误可同时发生，不相加。旧初判沿用当时的规则，不能由旧位图补推去重事实召回、附带断言或独立真人意见。

|历史任务|答卷|答对题数|内容错误|时间错误|可见 Token|
|---|---:|---:|---:|---:|---:|
|片段|72|339/432|93|60|1,208,987|
|跨段首问|41|191/246|53|36|1,018,119|
|同轮追问|30|30/30|0|0|483,320|
|补看及消融|33|179/198|19|3|694,311|
|事后修复|3|8/8|0|0|58,313|

179 条作答、30 个配对周期逐字段核对无差异。输入 3,424,485 已含缓存 1,566,464，输出 38,565 已含推理 1,617，合计 3,463,050。首问为已知时段的跨段题，复用冻结图包。追问在新上下文读取同轮资料。标注、调度、无计量失败、插件内部成本未完整计入。历史复核为 AI，未获独立真人裁决。

|样本|组|三轮中位数|最小–最大|七题全对轮数|
|---|---|---:|---:|---:|
|漫画|B|51,088|51,077–51,138|3|
|漫画|C|33,134|33,131–33,202|3|
|漫画|D|33,127|33,125–33,136|3|
|漫画|G|48,702|48,686–48,740|3|
|漫画|H|51,084|51,067–51,093|3|
|真人|B|41,780|41,780–41,820|3|
|真人|G|42,867|42,856–42,874|3|
|教程|B|44,481|44,472–44,501|0|
|教程|G|45,693|45,691–45,705|3|
|教程|H|48,078|48,051–48,080|3|
