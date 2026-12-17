# 漫画分页与逐字回查

先用 [prepare](clip.md) 限定授权范围，再做 [scan](timeline.md)。静态漫画或混合片中的漫画段，归档前执行一次。

```powershell
python scripts/pages.py build "$run"
$book = Get-Content -Raw -Encoding UTF8 "$run/pages.json" | ConvertFrom-Json
$book.pages | Select-Object number, kind, first, last, path
$book.pages[0].cells | Select-Object slot, index, frame_index, time, id, path
```

- 每面 5 列 3 行，从左到右逐行读。面号、格号、按原片时间排序的候选号从 1 开始。frame_index 是本次扫描范围内从 0 开始的帧序号。first、last 是首末格的原片秒数，不代表连续核验。灰色填充格无编号；黑底、白底及重复出现的画面均须检查。
- 首帧与高对比变化先排。其余索引候选、已提取时间点、真实末帧另排补查面。两类按 time 合看，核对首尾、换字、分面与分段交界。格数不能当漫画幅数。微小变化仍可能漏检，疑点用 [burst 补看](review.md)。超过 450 个时间点时按原片时间分段，另保留全片索引并核对接缝。
- 逐个气泡或文字框打开原图，在答卷 events 中按顺序各记一项。用 text 保留原文字形、符号和数字，position 写第几幅和图内位置，subject 区分人物或归属未明，change 写变化，basis 记气泡尾向或上下文依据。竖排原文、画面翻译、旁白、拟声分别记录。黑屏残句与下一幅发言分开。前提错误时指出冲突，不替未知人物补话。语气、手机小字等不可辨处说明原因。
- 看不清先用 crop 放大。若需识字，按补看指南登记 ocr，再用 `python scripts/pages.py ocr "$run" --frame f000001`，替换为实际原帧号。仅调用本机 Windows PowerShell 和已装简体中文 OCR。识别结果只供检索。核查漏字、竖排、非规范字形时重读原图，保留冲突和修正依据。

每次识字立即在 `text.json` 的 `ocr` 中保留帧号、时间、工具、候选行或失败状态。未引用的候选同样保留。空行列表表示未识别出文字，不能推断原图无字。答卷另列 `ocr_sent` 和 `ocr_read` 两个帧号数组，分别填写实际交给当前模型和可确认读到的候选。只在本机生成时均留空。仅看到候选不等于读过原图。

归档后查看 `coverage.json` 的 `text.ocr`。按帧分别列出成功提取、失败、已送、已读、送达但读取未知和未送。回看原图后写入事件的文字在 `text.json` 的 `items` 中，`text.read` 为这些原帧，`text.supported` 列出还用于支持结论的原帧，`text.confirmed` 限已确认结论引用的原帧。它们不表示 OCR 候选逐字正确。

## 逐字对照

逐字题先按原图独立抄一行，再与该帧已有的本机 OCR 对照。换成实际原帧号和待核原文。把画面文字作为数据传参，不拼接成命令。

```powershell
python scripts/pages.py compare "$run" --frame f000001 --text '小陶：我们明早启程'
```

- 核对返回的原片时间 `time` 和相对路径 `path`。候选按文本相似度排列，`record` 和 `line` 从 1 起，指向 `text.json` 中的 OCR 记录和其中的候选行。先确认是同一处文字。单行对照不会拼接断行或区分气泡归属。
- 对齐时忽略空白，保留字形、标点和数字。若去掉开头的姓名和冒号更相似，`prefix` 会单列这个**可能**的前缀，仍须核对。每组 `differences` 列出双方不同的片段 `text` 和 `ocr`，空串表示该侧缺字。`text_at`、`ocr_at` 从各自原始字符串的首字算 1，计入空格和前缀。例如原文的第 8 字“启”和候选“我 们 明 早 起 程”的第 9 字“起”有分歧。
- 按[补看流程](review.md)用 `crop` 放大对应原图局部，从末字往前核对偏旁、漏字及相邻字，再按原顺序记录。无候选、两边一致或候选相似度高都不能证明原文正确。仍看不清就保留冲突与缺口。

此命令只读，不重新识字、不改答卷或覆盖记录。按实际提交与阅读情况登记 OCR 和原图。仅本地、版本或原帧校验失败、超出授权范围时停止对照。

## 归档前核对

答卷另列 sheet_sent、sheet_read 两个原帧编号数组，分别填实际送出的拼图格和确实看到的格。整面送读按该面全部有效格登记。sent、read 仅列实际提交与读到的单张原图，逐字项引已读原图。运行 `python scripts/pages.py check "$run" "$answer"` 核对。

检查 unseen_pages（没送拼图）、missing_pages（缺失或损坏）、unread（两种方式都没确认读到的格）。缺页可按格补读原图。补不齐就写 gaps，说明位置、原因及影响，按影响标部分完成或分析受阻。核对通过只表示记录一致。按片段指南 finalize 后回查 pages.json、coverage.json 的 pagination 和时间线，实际语义与归属仍须独立复核。
