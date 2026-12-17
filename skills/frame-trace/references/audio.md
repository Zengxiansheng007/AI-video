# 原声核验与音画冲突

只对已选素材和授权区间操作。先核对 `media.json`。绑定了外置轨时听该轨，否则听内嵌第一音轨。先查语言、起点与同步，不确定是否正确就保留缺口。无音轨、受限有轨未听、实听后核实无语音、实听但听不清分别报告。未获准提交原声就不要提交，按[补看](review.md)记录暂停原因和影响。仅本地任务不向会话传入任何内容。

## 取得短段

```powershell
python scripts/audio.py extract "$run" --start 12 --end 16
python scripts/audio.py transcribe "$run" "$id" --model "$localModel" --language zh
python scripts/audio.py note "$run" "$id" "$notes"
```

1. 常规核听用第一行。针对已登记缺口，用 `python scripts/review.py start "$run" sound listen --start 12 --end 16` 代替，重新转写时换成 `transcribe`。接收返回的 `id`、临时 `wav` 和实际 `range`。WAV 的零秒对应返回的原片起点。提取按解码采样时间向内取整，遇缺帧、延迟或截短，按实际范围报告。
2. 第二行可选。仅使用已有的离线 faster-whisper、NumPy 和本机模型目录。查 `transcript.json` 中 `clips[id].asr.segments`，时间已加回偏移。转写用于检索，无结果不能证明静音。同音字、否定词、数字和重复句回听原声。
3. 在当前获准会话用可返回音频的工具实际听 WAV。例如 Node REPL 运行 `await nodeRepl.emitAudio("data:audio/wav;base64," + (await (await import("node:fs/promises")).readFile(wav)).toString("base64"))`。只返回路径、字节串、波形或音频被省略都不能算已听。没有听到时执行 `python scripts/audio.py discard "$run" "$id" --reason "未能读取原声"`。已成功送入但读取不明再加 `--sent`。
4. 仅在实听后，用第三行提交 UTF-8 JSON。下面是假想记录。成功记录或放弃时会核验并清理本次临时文件。补看需随后 `finish` 或 `pause`。

```json
{
  "listener": "当前会话回听原声",
  "items": [
    {"start": 12.3, "end": 14, "kind": "对白", "status": "已核听",
     "heard": "先别动，末字拖长", "speaker": "未知", "reason": "两人声音重叠",
     "picture": "反打听者", "relation": "声音在切镜前先入，切后延续",
     "subtitle": {"start": 12.6, "end": 14.3, "source": "主画面下方", "text": "先动"},
     "conflict": "字幕晚约 0.3 秒，并且漏了否定词"},
    {"start": 14, "end": 16, "kind": "配乐", "status": "核实无语音", "heard": "弦乐渐弱"}
  ]
}
```

- 用原片秒数逐段记录实际核听范围，可以重叠。分开记对白、旁白、歌词、配乐、环境音、提示音、静音或未知。记录停顿、音调和混响等实听变化，心理推断另列。听不清用 `status` 填“听不清”并写 `reason`。歌词不归人物对白。纯音乐与静音均需实听后才可写“核实无语音”，注明区别。
- 对白和旁白写 `speaker`。有归属时写 `basis`，对照口型、音色、上下句和画外延续，不能按画中人猜。未知写原因。字幕有独立起止和来源，错位或冲突并列记录。及时补看相邻原帧，争议未解保留未知。
- 用 `note` 返回的 `items[].id` 填[答卷](clip.md)事件和回答的 `evidence`，可与帧号并用。事件须包住整条核听记录。顶层 `sent/read` 仍只填帧号。声音结论在 `claims[].kind` 写声音类型或“声音”“发声者”。操作结果在事件与回答中统一写“输出”。画面输出附原帧。实际输出本身可听时，核听条目加 `output_basis` 说明为何可直接判断，例如试听的配乐在片尾由响变静。只确认实际听到的变化，不据此推定保存或导出成功。口播、提示音、听不清或无关背景声均不足。高影响判断独立复核，`--original` 可引本次核听条目或原帧。
- `coverage.json` 的 `audio` 按片段列本次提取、提交和读取未知，按听辨条目列本次已读、支持。`audio.inherited` 单列沿用记录，`transcript.json` 中相应片段标记 `inherited: true`。合并可用记录后，`unheard` 是没有听过的区间，`unverified` 还包含只登记过“听不清”的区间。报告和时间线回链 `transcript.json`。脚本核对范围与引用关系，不能独立验证实际听辨、语义或原生音视频能力。
