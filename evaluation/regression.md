# 两轮旧片回归追溯

供验收者离线核对 AC-10 到 AC-14 的既有窗口及题目。先核对本机冻结原稿、勘误理由和修订后的整套判据。历史答卷用 [history 回放](README.md#本机历史回放)。当前批次按相同判据复核所有轮次，补看实验、事后定点提示和改动后的无提示复跑单独建批。只在私有目录中保存输入、逐项结果和原件，切勿向作答者提供此目录。公开材料仅保留脱敏汇总。

```powershell
$dir = '../private-regression'
python evaluation/evaluate.py regression "$dir/reference.json" --sha256 $pinnedHash --reviews "$dir/ledger.json" --out "$dir/report.json"
python -m unittest discover -s tests -p test_regression.py -v
```

`$pinnedHash` 为验收者事先另存的 `reference.json` 文件 SHA-256。转换旧档时需同时校验原始冻结记录，注明转换时间和来源。事后生成的索引只能证明此后文件一致。所有路径位于参考文件所在目录之内。复跑使用新文件名，保留原始失败。完整合成输入构造见[公开入口测试](../tests/test_regression.py)。

## 1. 冻结参考和图包

`reference.json` 含非空版本说明 `reference` 及 `tasks`。每类各有四项任务，任务键由以下前缀和 M、R、T 之一组成。M 是漫画，R 是短剧，T 是教程。两批样本各自绑定实际版本。

|前缀|范围和时标|每类项目数|轮号|
|---|---|---|---|
|W|整片索引回查 12 秒，使用原片秒|4、7、7 个窗口，共 18 个|0，已看参考的回查|
|P|指定 12 秒，片内秒加 `origin` 回到原片|6 道题|1、2、3|
|X|整片索引中指定的跨段题，原片秒|6 道题|1、2、3|
|F|复用同轮 X 的部分原帧，原片秒|1 道固定追问|1、2、3|

每个任务填写以下字段。

- `archive` 指向对应 Skill 档案，内含 `media.json`、`index.json`、`coverage.json` 和实际帧文件。`version`、`video`、`audio_track` 对应媒体的版本、视频及音频 SHA-256。`span` 是档案的原片起止秒。`origin` 仅 P 为片头偏移，其他为 0。P、X、F 必须为同版，F 与 X 共用同一档案。
- `packet` 为图包索引路径，`packet_sha256` 为索引文件散列。`questions` 是原问题数组，W 只含一个总问题。`rules` 按上表项目逐项填写。W 另填 `scope`（12 秒原片区间）、`audio`（原声要求）和 `unknown`（应保留的未知）。
- 每条规则有 `expected` 和非空 `windows`。如 `{"expected":"显示红灯，未知操作人","windows":[[1,2],[5,6]],"unknown":"操作人"}`。可选 `literals` 数组列出必须直接出现在回答中的完整字串，保留数字、符号和字形。可选 `motion: true` 要求至少一个窗口内有两个不同证据点。原文位置、标点约定、运动方向和多处状态仍需逐项复核。

图包索引的 `questions`、`version`、`origin` 与任务一致。`ranges` 是实际取图的原片区间数组。`cells` 中每条为 `{"t":1,"pts":11,"id":"f1","sha":"原帧文件散列"}`，依次为图上秒数（偏移后保留三位）、真实原片秒、档案帧编号及 SHA-256。`images` 按送入顺序列出 `{"name":"page.jpg","sha":"图页文件散列","times":[1]}`，路径相对索引文件，时间按格顺序。每个标签必须能唯一定位到送入帧，允许同帧另附放大图。索引中的时间、原图、图页和证据必须能相互核对。图页实际构图和是否被读到仍需比对运行记录。

## 2. 先匿名复核，再由保管者关联真实记录

`ledger.json` 包含 `history`、`prompted`、`current`。前两项按题号分别附上旧失败和提示修复原记录，仅保留供对照，不参与本批判分。`current` 以任务键和轮号定位。每项给出原始回执路径 `receipt`、回执文件 `sha256` 和按题排列的 `reviews`。下例仅展示一次追问的虚构回执与复核意见。

```json
{
  "key":"FM1", "version":"同版指纹", "prior":"XM1",
  "packet":"图包索引文件散列", "sessions":["本次独立会话编号"],
  "tools":[], "code":0, "answers":[{"a":"红灯亮着，看不出谁操作","t":[1,5]}]
}
```

```json
{
  "receipt":"answers/FM1.json", "sha256":"回执文件散列",
  "reviews":[{
    "note":"两个时段均显示红灯，未出现操作者",
    "direct":[1,5], "unknown":"看不出谁操作", "errors":[], "unsupported":[]
  }]
}
```

- 除 F 外 `prior` 为 null。答题使用全新会话，只允许同组同轮 F 引用首答，且复用帧须能在 X 图包中找到。使用本批隔离读图协议时，回执须含唯一会话、零退出码及空工具调用列表。W 为单独的原件回查，可用空会话数组，按窗摘录实际回答及共用的未知结论。
- `direct` 只填经复核可直接作证的送入图上秒数。另记录语义、缺答、原文、动作、归属、未知处理和附带断言。`errors` 逐项列明不符，`unsupported` 逐项列无依据断言。应保留未知时，摘录回答中表达未知的原话到 `unknown`。如有争议保留 `dispute` 和 `decision`。未决争议不能通过。判据修订后应全组复判。
- W 在每份回执对应的账本项填写共用的 `unknown`、实际核听的 `clip` 编号、`clip_sha256`、`heard`、`listening`（语义核对理由）和 `audio_errors` 数组。脚本回查档案 `transcript.json` 中同版、同区间且已核听的记录，不要求重新保存临时音频。声源、对白、听到的原话和语义由复核者听辨。

## 3. 阅读结果

`rows` 逐项保留版本、问题、判据、原回答、复核意见、错误、直接证据和时间偏差。`PM2.3` 表示漫画片段第二轮第三题。图页位置从 1 起，原图路径相对 `tasks` 中对应的 `archive`。每条引用距直接证据不得超过 0.5 秒，按原始 PTS 判定左闭右开区间，每个窗口都要有对应引用。额外上下文不能填补窗内缺口。

`identities` 保留回执和会话关联。缺答、缺评或复用错误仍留在 `unresolved`。`rounds` 按类按轮保留原分母，F 合入同轮 X 后须 7/7。参考、档案或图包损坏时命令报错，修复记录前不得计分。

`all_correct` 仅表示本批项目全部符合所记判据。脚本无法证明会话外隔离、阅卷者身份、人工独立性或实际理解，`independent_review` 保持未验证。正式 Skill 入口、基础行为与十一组用例、未预告整片覆盖和独立真人裁决仍需另行验收。
