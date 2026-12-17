# G 的五项移除对照

供验收者离线回放读图试验。产品入口和权限沿用原请求。每份报告对应一个版本、一个问题、一种范围。不同任务、原声、整片与片段分开。脚本只校核已有记录，不发起模型或插件请求。

## 取证与隔离

先按[八组对照](comparison.md)冻结策略和问题。片段在 policy 增加 `cut`（本机裁片 SHA-256），整片直接核对 plan.sha256。登记工具版本、各项触发条件、复查规则和顺序，正式未调参留出片才填 `sample: "holdout"`。三轮共用同一份冻结文件，重复轮号记在试次上。禁止把仅本地材料交给模型。插件即使只取元数据也须有授权，使用本机必要裁片，新增费用上限为零。

|试次|唯一移除项|重新取证的约束|
|---|---|---|
|G|无|C、E 独立运行，按问题启用其余组件|
|N1|E · video-watch-plus 探测|不运行切点和声音探测，保留 C|
|N2|C · video-insight|不提供均衡索引，保留 E|
|N3|F · media-context-mcp|不以 F 补图|
|N4|A · Video Understanding|不调用插件|
|N5|OCR · 本地识字|不运行 OCR|

每组从同一版本的授权源独立建档和扫描。只用本组信号运行 `compare.py select`，N1 的 cuts、N2 的 base 留空。重新计算切点两侧、首尾和两秒以上空档，再按显示时间戳提取实际原图。不从 G 删帧。保存本组信号、重新选点结果与执行日志。先封存索引和取证回执，再交全新上下文的独立作答者。只提供该组原题及证据，同轮同题共用一个完整 G 参照。候选收益交替顺序复测，保留失败和重试。保管者核查日志来源、独立会话、策略和答卷，按[匿名评审](README.md)核对事实与争议。文件一致性检查无法鉴别伪造日志或证明语义正确。

## 回放

从仓库根运行以下命令。所有数据放私有目录，输出文件使用新名称。

```powershell
python evaluation/ablation.py "$p/frozen.json" "$p/observations.json" --out "$p/paired.json"
python -m unittest discover -s tests -p test_ablation.py -v
```

首轮以 observations.json 所在目录为根，第二、三轮用同级 round2、round3 子目录。以下以 clip/N1 为例。

- `packs/clip/N1/index.json` 与同目录图片沿用八组对照格式。每轮重新记录有序的实际输入。
- `out/clip/N1/log.jsonl` 每次实际执行一行，例如 `{"g":"N1","scope":"clip","step":"C","code":0}`。保留原始参数、计时和错误详情。C、E、F、A、OCR 都用上表代号，兼容 index 代表 C、probe 和 audio 代表 E。另需成功的 scan 或 extract 行。
- `out/clip/N1/receipt.json` 登记取证标识 id、group、scope、本次取证耗时 seconds，以及源文件、索引、日志的 SHA-256，字段分别为 source、index、log。
- observations.json 使用 `{"frozen":"冻结摘要","scope":"clip","rows":[...]}`。各行沿用[八组记录](comparison.md)的 settings、version、engine、candidates、packet_index_sha256、attempts、sent、read、events、gaps、usage 等字段。route 固定 G，mode 固定 visual，scope 取外层。增加 group、trial（1 到 3）、run（取证 id）、session（独立作答会话）、prompt_sha256（含随附文字的实际提示 UTF-8 摘要）、answer_seconds（取证后作答含重试总耗时）。作答受阻记 blocked 和 reason，仍保留已完成的取证记录。
- attempts 为每个组件登记 step、status，跳过或失败写明 reason。移除项必须且只能有一次 `{"step":"E","status":"skipped","reason":"removed"}`，例中为 N1。策略未触发填具体原因。review 沿用原格式，missing 和新增字段 errors 逐项列出遗漏与错误的统一编号，未评审不填 review。匿名人工评审填 `by: "human"`、复核人代号 `reviewer` 和记录出处 `source`。存在争议时保留 `dispute` 和裁决 `decision`。缺证或未决时标记 unverified，不能认定收益。
- 可见输入与输出相加，缓存和推理子项不重复计入。额外补看、重试、复核等独立计量在 extra 中逐条登记 step、status、usage。plugin 逐次登记 kind、range、usage 和是否已含在总量的 included。未知填 null。只有全程开销已核齐才填 `usage_complete: true`。

pairs 固定五项，按轮列出完整 G 与移除组的运行标识、触发、输入和实际读取变化、用量与秒数。fixed_missing、new_missing、fixed_errors、new_errors 均从移除组往完整 G 看。same_input_different_answer 和跨轮 same_input_variations 标记相同输入的答卷或缺口文本差异，措辞变化也会触发。known_tokens 只合计可见且确认独立的用量，plugin_tokens 逐次保留，无法核齐的 total_tokens 为 null。

结合 limits 阅读结果。输入按实际提示摘要、图片顺序、时标和文件摘要比较，组内帧号仅用于查找原图。未触发、配置改变、同输入、未裁决或未满三轮，均不据此增删依赖。仅在三轮可比的留出任务上，完整 G 每轮达标且补齐同一关键遗漏，或两组均达标且完整 G 每轮可比总用量更低，才列候选 benefit。其余留空。

## 已知合成片段回归

原片 [2,7) 秒，只读图。每轮重新取证，12 个独立作答会话，全部 138 个送入编号均有读取记录。首轮额外检查三项未触发组件。下表逐轮顺序一致，秒数为各组独立取证加作答时间，未计入共用的裁片准备和事后评审。

|组|每轮实读帧数|可见作答 Token|耗时（秒）|复查结果|
|---|---:|---|---|---|
|G|14|18209 / 18374 / 18230|137.30 / 137.12 / 135.51|三轮均保留两处切换前后相邻帧|
|N1|10|16950 / 16971 / 16958|131.91 / 130.83 / 132.02|三轮均只能给出两个较宽区间，无法把切点定到 0.1 秒内|
|N2|8|16262 / 16286 / 16291|132.85 / 131.02 / 130.28|中段空档重新补图。切点帧仍在，首轮答到对应时点又保留不确定|
|N3|14|18225|132.47|F 未触发|
|N4|14|18183|136.91|插件未触发|
|N5|14|18207|134.11|OCR 未触发|

核查的三段动静和顺序未见新增关键错误。N3 至 N5 与首轮 G 的图片、时标和提示一致，表述仍有波动。每份回执另有四条错误事件，无法核实独立用量。209146 个可见 Token 只覆盖本批答卷。未给原声，未作匿名真人裁决，未逐条判定附带断言，样片已知。五项均无正式稳定收益结论。
