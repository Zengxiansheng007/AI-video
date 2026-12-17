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

## 归档前核对

答卷另列 sheet_sent、sheet_read 两个原帧编号数组，分别填实际送出的拼图格和确实看到的格。整面送读按该面全部有效格登记。sent、read 仅列实际提交与读到的单张原图，逐字项引已读原图。运行 `python scripts/pages.py check "$run" "$answer"` 核对。

检查 unseen_pages（没送拼图）、missing_pages（缺失或损坏）、unread（两种方式都没确认读到的格）。缺页可按格补读原图。补不齐就写 gaps，说明位置、原因及影响，按影响标部分完成或分析受阻。核对通过只表示记录一致。按片段指南 finalize 后回查 pages.json、coverage.json 的 pagination 和时间线，实际语义与归属仍须独立复核。
