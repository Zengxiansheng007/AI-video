# 无提示整片与连续追问

供验收者离线复核 AC-14 至 AC-17。每批同一片、同一版、同一配置。脚本只读本机 JSON，既不调模型也不读媒体。运行样例不构成产品验收。私有材料、映射与报告留在仓库外。

## 先预演

在仓库根目录运行。示例生成到不存在的新目录，所有数据均属虚构。应得到空的 `qualified`、旧片限制和各项缺测原因。无新片或独立标注时直接运行最后一行，列出尚缺样本与核查项。

```powershell
$p = '../holdout-demo'
$h = 'evaluation/holdout.py'
python tests/test_holdout.py $p
python $h report "$p/frozen.json" "$p/ledger.json" --answers "$p/anon.json" --key "$p/key.json" --reviews "$p/reviews.json" --out "$p/check.json"
python $h inventory "$p/check.json"
python $h inventory
```

## 独立执行

1. **封存**。参考示例 `rules.json` 及[匿名评测说明](README.md)。每类备常规和难例，独立保管者至少留一部未曝光、未调参的片。旧片用 `regression`。按整片原始证据标完所有关键事件与可接受未知，`reference` 记原稿出处。逐事件标 `full` 或 `follow`、事实、原文参数、原片秒数的左闭右开证据窗与时间容差。各组仅用过初筛的策略，写入版本、工具、权限、模型、推理设置、设备、交付格式和固定追问。没有合格候选时 `strategies` 留空，另写明原因。
2. **隔离**。冻结后另存摘要。按 `conditions.order` 交替执行三轮。每次重新隔离上下文、归档目录和取证过程，禁用历史记忆与分析缓存。只提供固定首问、本组策略和获准原片。遮蔽文件名线索、原始标注、答案与其他试次。由独立 Codex 作答者实际调用 Skill。首问落档封存后，才在同一会话发固定追问一次。答案抽取与复核均由隔离的保管者在作答结束后处理。
3. **逐轮留证**。保留首问时间线、追问、各步日志、输入、原始证据和实际覆盖。将每步原始记录摘录成示例 `logs/` 下的 JSON，文件名为原始字节 SHA-256 加 `.json`，将摘要记入台账相应行的 `log`。每轮用独立的会话、归档和取证记录标识。追问引用同轮标识。`range` 是任务的整片范围，`coverage` 是实际排查区间并集，追问可沿用当轮覆盖；这不证明逐帧阅读。`gaps` 记仍影响答案的缺口。按事件从各自阶段原样摘录 `answers`，漏答省略。用首问 ID 合并成一份 `papers.json` 答卷，追问不能代填首问。
4. **匿名复核**。仅向真人复核者交匿名卷、脱敏标注和匿名原始证据。逐事件检查直接依据、原文、参数、人物、运动方向、错误前提、附带断言及争议。核实原意见来源并裁决后才填 `by: human` 与独立复核记录。标注纠错保留原稿和原因，按[统一勘误](README.md)重判整个批次。不能用定点修复替换首轮记录。

```powershell
$p = '../private-batch'
python $h freeze "$p/rules.json" --out "$p/frozen.json"
python $h request "$p/frozen.json" --out "$p/first.json"
python $h request "$p/frozen.json" --follow --out "$p/follow.json"
python evaluation/evaluate.py blind "$p/frozen.json" --answers "$p/papers.json" --key "$p/key.json" --out "$p/anon.json"
python $h report "$p/frozen.json" "$p/ledger.json" --answers "$p/anon.json" --key "$p/key.json" --reviews "$p/reviews.json" --out "$p/result.json"
python $h inventory "$p/result.json"
```

## 判读

- 交界事件至少给两个按时间排列、互不重叠的证据窗，可以首尾相接，如 `[[4,5],[5,6]]`。同一时间点只能落入一侧。冻结、发问及出报告均核对此约束。
- 每行都要有独立的 `log`，包括失败、补看、复核、插件、已含明细和单列任务。台账与封存日志须逐项一致，尤其是 `basis`、`complete`、`billing`、`usage`、`meter`、`maintenance`、`seconds`、`cost` 和插件调用清单 `plugin`。封存时即记录实际值，无调用填空数组。缺测保留未知，不能事后改填增量或零费用。缺少日志或日志不符时，所属周期或单列任务会标出 `missing_proof`，且 `measured` 为假。整批没有封存时仅回查逐条读数，不能据此核准周期成本或通过盲验。
- `charge_to` 可直接指向同轮同组的 `clip`、`version` 或 `reuse`。各类 `side_tasks` 的 `attempt_ids` 列出父项及独立计量的补看、复核和插件，已含明细只保留在 `attempts`。单列任务不进入主周期。`accounting.stages` 按原始步骤列示，不能再与任务合计相加。
- `accounting.attempts[].usage` 保留原始读数。累计量、计量缺口及封存问题对应的计费行列入 `unknown_ids`，受影响的全批、分步、任务总量和周期统计留空。`known_total` 只合计其中可核实的增量，没有可核实记录时留空。例如账面读数之和为 572，其中一条 102 是累计值，其余均为已核实增量，则 `total` 留空，`known_total` 为 470。
- `tags` 标明特殊核查项。混合交界 `boundary` 在交界两侧各给窗口，漫画画面与字变用 `comic_changes`，真人小窗文字用 `inset_text`，教程未抽查段用 `unsampled`。声音事件用 `audio`，可附 `dialogue`、`tone`、`pause`、`effect`、`conflict` 或 `subtitle_shift`。有轨时只认同条件获准原声、交付和实际听到的区间，以及复核者 `heard_original` 确认的窗内直接证据。无音轨记 `audio: "none"`，仅评无声任务。
- `ledger.json` 绑定冻结摘要。按发生顺序填 `attempts`，缺测原因填 `reasons`。没有答卷或意见时省去 `--answers --key --reviews`，未执行时 `attempts` 填空数组。首问和追问分别为 `full`、`follow`，新会话复用、限定区间、换版分别用 `reuse`、`clip`、`version`，单列在 `side_tasks`。
- 每次用宿主实际增量，`basis` 填 `increment`，`meter` 指向唯一计量记录。按[用量表](README.md)记录输入输出及其子项、失败重试、实际增量秒数、额外费用和维护负担。仅在核实全额计入后填 `complete: true`。`billing` 逐项列 `included` 已含、`none` 未用或 `unknown` 缺测；另计复核、补看、插件填 `separate`，相应行以 `charge_to` 关联，已含明细用 `included_in`。父行 `plugin` 填插件行 ID 列表。仅 G 可按授权列必要裁片，含 `metadata` 或 `analysis` 和原片 `range`，不允许拼成整片，额外付费上限为零。
- `accounting` 保留原始可见用量及未知项。按轮先加首问、追问和关联开销，三轮计量齐全才给 `cycle_stats`。结合批次与各轮 `limits` 查看限制，`grade.questions` 查遗漏和时间误差，`grade.stages` 分看首答和追问。`qualified` 仅指本片三轮均满足报告判据的候选。`inventory` 可接多份报告，概览样本和有通过记录的标签，不跨类评选。
- 脚本能核对记录的一致性，真人身份、独立性、留出历史、原始记录真实性、标注完整性及是否存在漏报费用仍由验收者核对。无真人、参考不全或计量缺失时保留未验证。六题跨段试验和机械转写均不能替代整片盲验。
