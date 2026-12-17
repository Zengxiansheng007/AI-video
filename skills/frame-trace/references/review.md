# 逐个问题补看

在当前任务目录建档，各问题使用不同编号。先查已有原帧、字幕和覆盖记录，核实用户前提。已有依据足够就直接回答。缺页、字形不清、切点遗漏、声音冲突、动作或步骤有疑问时，先用 `open` 登记缺少的事实和已查内容。原片时间必须在本次授权范围内。已归档或仅本地任务不得继续向会话提交衍生内容。

```powershell
python scripts/review.py open "$run" value --start 2 --end 4 --question "最终选中的值" --checked "首图只有旧值，字幕说要改，未见选中态" --core --high-impact
python scripts/review.py start "$run" value burst --start 3.5 --end 4
```

`--core` 表示缺失会让核心答案不可靠。反转、人物归属、因果、关键参数及操作结果标 `--high-impact`。两者可分别使用。以上为示例，按实际范围替换。每次 `start` 成功后再执行或读取对应证据，完成一次立即 `finish`。

| start 方法和参数 | 随后操作 |
|---|---|
| `frame --frame f000002`、`ocr --frame f000002` | 打开返回的原图。OCR 需另行在本机执行并核对字形，脚本只定位图片。 |
| `crop --frame f000002 --box 10 20 120 40` | 左上角 x、y、宽、高均为像素。打开本地两倍放大图，对照原图确认位置。 |
| `burst --start 3.5 --end 4` | 已向 coverage.json 追加原片该段的逐帧证据。按显示时间逐张核验。 |
| `listen`、`transcribe` 加起止参数 | 返回临时 WAV、编号和原片时段。按[核听流程](audio.md)回听或本地转写，实际听到后用 `note` 标注再 `finish`。转写只能辅助定位。 |

```powershell
python scripts/review.py finish "$run" value --gain time --new "3.7 秒后才弹出列表" --impact "还需核对勾选项"
python scripts/review.py start "$run" value frame --frame f000009
python scripts/review.py finish "$run" value --gain fact --new "横屏右侧有勾" --impact "确认选中，未证实导出" --solved --original f000009 --check "独立重读原图，勾选标记和横屏在同一行"
```

- 只有补齐事实、缩小时间、澄清归属、改变判断才分别用 `fact`、`time`、`attribution`、`change`。有效新增会清零该题的无进展次数。`start` 或 `clip` 在参数、范围和权限检查通过后提取失败（如无音轨），会自动记录原因和一次无进展，不能重复相同尝试，无需 `finish`。参数错误、重复请求和权限暂停不计次数。提取成功但后续无新增时，`finish` 只给 `--impact` 说明影响和原因。相同内容换个说法不能算进展。解决即加 `--solved`。每题连续两次无进展即停，不能改名重试。
- 高影响判断先独立回到原始证据，在最终已确认回答中引用复核原帧号或本次实际回听的条目编号。两工具读取同图得出相同结果仍需回看。若用户前提有误，指出冲突和依据，勿顺着错误前提补写未知细节。
- 权限、费用或工具限制导致无法继续时用 `python scripts/review.py pause "$run" sound --reason "需要额外付费" --impact "无法核实原话"`。不产生新费用，继续其他获准工作。已暂停问题如需新授权，另开任务。
- 用 [finalize](clip.md) 交付前结束所有尝试，按实际读取登记原帧。未解决的核心问题标分析受阻。其他未知随已核实部分交付，标部分完成。报告附逐题结果，`review.json` 留存每次新增和影响。脚本只检查记录的一致性，须自行核实语义和实际工具调用。

## 仅在必要且明确获准时使用 Video Understanding

```powershell
python scripts/review.py clip "$run" motion --start 2 --end 4 --allow-video
python scripts/review.py finish "$run" motion --calls metadata --impact "只查了片长，动作仍不清"
```

先为 motion 登记缺口。两条命令之间只把第一条返回的 `clip` 交给插件，元数据查询也一样。禁止传原片、整片副本、外置轨、档案或未获准内容。脚本只本机裁切，不会调用插件。默认无音轨，原声也必要且获准时加 `--with-audio`，使用指定外置音轨或内嵌第一音轨。裁片时间加 `offset_seconds` 回原片复核。按实际调用填 `none`、`metadata`、`analysis` 或 `both`，失败也要记录。用完立即 finish 清理，另在用量记录中注明插件不可见开销。

拒绝外发时改用 `python scripts/review.py clip "$run" motion --start 2 --end 4 --deny-video`。本任务后续不再出片，尚未调用的临时裁片立即清理。已调用的先如实登记，权限收紧后不再发起任何请求。若已有临时片且原件发生变化，用 pause 清理并重新核对版本。
