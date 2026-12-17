"""Read-only regression report for the two old cohorts. Never runs a respondent."""
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from blind import seconds
from grading import distances, resolved
from history import load


@dataclass(frozen=True)
class Task:
    count: int
    window: bool = False
    clip: bool = False
    follows: str | None = None

    @property
    def trials(self):
        return (0,) if self.window else (1, 2, 3)


TASKS = {kind + case: task for case, count in zip("MRT", (4, 7, 7))
         for kind, task in (("W", Task(count, window=True)), ("P", Task(6, clip=True)),
                            ("X", Task(6)), ("F", Task(1, follows="X" + case)))}


def local(root, name):
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"path outside archive: {name}")
    return path


def checked(root, name, fingerprint):
    raw = local(root, name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != fingerprint:
        raise ValueError(f"invalid SHA-256: {name}")
    return raw


def inputs(root, task, spec):
    """Join the frozen packet to actual files, archive coverage and source PTS."""
    archive = local(root, spec["archive"])
    media, index, coverage = [load(local(archive, name + ".json")) for name in ("media", "index", "coverage")]
    packet = json.loads(checked(root, spec["packet"], spec["packet_sha256"]))
    origin = seconds(spec["origin"])
    span = spec["span"]
    mode = TASKS[task]
    expected = [origin, origin + 12] if mode.clip else [0, media["duration"]]
    if (any(record["version"] != spec["version"] for record in (media, index, packet))
            or media["sha256"] != spec["video"] or media["audio_sha256"] != spec["audio_track"]
            or span != media["range"] or span != index["range"] or span != expected
            or packet["origin"] != origin or (not mode.clip and origin != 0)
            or len(spec["questions"]) != (1 if mode.window else mode.count)
            or not all(q.strip() for q in spec["questions"]) or spec["questions"] != packet["questions"]):
        raise ValueError(f"{task}: task or source mismatch")
    scope = spec["scope"] if mode.window else span
    if not span[0] <= scope[0] < scope[1] <= span[1]:
        raise ValueError("invalid scope")
    pts = set(index["pts"])
    frames = {f["id"]: f for f in coverage["frames"]}
    if len(frames) != len(coverage["frames"]):
        raise ValueError("duplicate frame identity")
    pages = {}
    folder = local(root, spec["packet"]).parent
    for image in packet["images"]:
        checked(folder, image["name"], image["sha"])
        for slot, label in enumerate(image["times"], 1):
            pages.setdefault(seconds(label), []).append([image["name"], slot])
    cells = {}
    for cell in packet["cells"]:
        frame = frames[cell["id"]]
        t, label = seconds(cell["pts"]), seconds(cell["t"])
        if (t != frame["time"] or t not in pts or not scope[0] <= t < scope[1]
                or not any(a <= t < b for a, b in packet["ranges"])
                or cell["sha"] != frame["sha256"] or label != round(t - origin, 3)
                or label not in pages or label in cells):
            raise ValueError(f"{task}: invalid frame binding")
        checked(archive, frame["path"], frame["sha256"])
        cells[label] = dict(label=label, pts=t, id=cell["id"], sha256=cell["sha"],
                            file=frame["path"], pages=pages[label])
    if not cells or pages.keys() != cells.keys():
        raise ValueError("inconsistent pages")
    return cells


def listening(root, spec, paper):
    archive = local(root, spec["archive"])
    transcript = local(archive, "transcript.json")
    data = load(transcript) if transcript.exists() else {}
    clip = data.get("clips", {}).get(paper.get("clip"), {})
    a, b = spec["scope"]
    if (not spec["audio"].strip() or not spec["unknown"].strip() or b - a != 12
            or data.get("version") != spec["version"] or clip.get("range") != [a, b]
            or not clip.get("listener", "").strip() or clip.get("sent") is not True
            or clip.get("pending") is not False or not clip.get("sha256")
            or clip["sha256"] != paper.get("clip_sha256")
            or paper.get("audio_errors") != [] or not paper.get("listening", "").strip()
            or not paper.get("heard", "").strip()):
        return False
    return any(x["clip"] == paper["clip"] and x["status"] == "已核听"
               and [x["start"], x["end"]] == [a, b] and x["heard"] == paper["heard"]
               for x in data["items"])


def contains_literal(text, literal):
    if not literal.strip():
        return False
    signs = re.escape("+-−＋－﹢﹣±")
    if not re.match(rf"[{signs}]?\d", literal):
        return literal in text
    # Chinese text can touch a quantity on either side. Keep numeric and unit boundaries.
    pattern = rf"(?<![\d.．{signs}])" + re.escape(literal)
    pattern += r"(?!\s*[/／⁄∕·⋅²³^])"
    if re.search(r"[\dA-Za-z%％]$", literal):
        pattern += r"(?![\dA-Za-z%％]|[.．]\d)"
    return re.search(pattern, text) is not None


def assess(rule, answer, review, spec, cells, window):
    labels = list(map(seconds, review["direct"]))
    errors = []
    if not set(labels) <= cells.keys():
        errors.append("unavailable evidence")
    evidence = [cells[t] for t in dict.fromkeys(labels) if t in cells]
    direct = [Decimal(str(c["pts"])) - Decimal(str(spec["origin"])) for c in evidence]
    times = list(map(seconds, answer["t"]))
    windows = rule["windows"]
    if not windows or any(seconds(a) >= seconds(b) for a, b in windows):
        raise ValueError("invalid windows")
    timing, missing, deltas = distances(times, direct, windows, 0.5)
    if not timing:
        errors.append("time")
    text = answer["a"]
    if not text.strip():
        errors.append("missing answer")
    if not rule["expected"].strip():
        raise ValueError("missing reference")
    if not review.get("note", "").strip() or not isinstance(review.get("errors"), list):
        errors.append("missing review")
    else:
        errors.extend(review["errors"])
    if not resolved(review):
        errors.append("disputed")
    if review.get("unsupported") != []:
        errors.append("unsupported")
    if any(not contains_literal(text, x) for x in rule.get("literals", [])):
        errors.append("literal")
    if rule.get("motion") and not any(sum(Decimal(str(a)) <= t < Decimal(str(b)) for t in direct) >= 2
                                      for a, b in windows):
        errors.append("motion")
    if "unknown" in rule or window:
        quote = (window or review).get("unknown", "")
        if not quote.strip() or quote not in text:
            errors.append("unknown")
    if window and not window["matched"]:
        errors.append("audio")
    return dict(answer=answer, evidence=evidence, review=review, correct=not errors, errors=errors,
                time_errors=deltas, missing_windows=missing)


def receipts(root, current, tasks):
    documents = {key: json.loads(checked(root, paper["receipt"], paper["sha256"]))
                 for key, paper in current.items()}
    trials = {task + str(i): mode for task, mode in TASKS.items() for i in mode.trials}
    if not documents.keys() <= trials.keys():
        raise ValueError("unexpected trials")
    seen = Counter(session for key, doc in documents.items() if not trials[key].window
                   for session in doc["sessions"])
    invalid = set()
    for key, doc in documents.items():
        spec, mode = tasks[key[:2]], trials[key]
        prior = mode.follows + key[-1] if mode.follows else None
        sessions = doc["sessions"]
        if (doc["key"] != key or doc["version"] != spec["version"] or doc["prior"] != prior
                or doc["packet"] != spec["packet_sha256"] or doc["code"] != 0 or doc["tools"] != []
                or (not mode.window and (len(sessions) != 1 or not sessions[0].strip()
                                         or seen[sessions[0]] != 1))):
            invalid.add(key)
        if len(doc["answers"]) > len(spec["rules"]) or len(current[key]["reviews"]) > len(spec["rules"]):
            raise ValueError(f"{key}: too many responses")
    for key in documents:
        if parent := trials[key].follows:
            prior = parent + key[-1]
            if prior in invalid or prior not in documents or len(documents[prior]["answers"]) != TASKS[parent].count:
                invalid.add(key)
    return documents, invalid


def response(i, rule, spec, cells, paper, receipt, window):
    if not receipt:
        return dict(correct=False, errors=["missing paper"])
    if i >= len(receipt["answers"]):
        return dict(correct=False, errors=["missing answer"])
    answer = receipt["answers"][i]
    if i >= len(paper["reviews"]):
        return dict(correct=False, errors=["missing review"], answer=answer)
    return assess(rule, answer, paper["reviews"][i], spec, cells, window)


def regression(path, pin, ledger):
    root = path.resolve().parent
    reference = json.loads(checked(root, path.name, pin))
    tasks = reference["tasks"]
    counts = {key: mode.count for key, mode in TASKS.items()}
    if not reference["reference"].strip() or {k: len(v["rules"]) for k, v in tasks.items()} != counts:
        raise ValueError("incomplete reference")
    current = ledger["current"]
    documents, invalid = receipts(root, current, tasks)
    packets = {task: inputs(root, task, spec) for task, spec in tasks.items()}
    for case in "MRT":
        clip, full, follow = ("P" + case, "X" + case, "F" + case)
        versions = {tasks[t]["version"] for t in (clip, full, follow)}
        if (len(versions) != 1 or tasks[full]["archive"] != tasks[follow]["archive"]
                or any(t not in packets[full] or c["id"] != packets[full][t]["id"]
                       for t, c in packets[follow].items())):
            raise ValueError("inconsistent follow-up or clip source")
    rows, rounds, unresolved = {}, {}, []
    for task, mode in TASKS.items():
        spec = tasks[task]
        cells = packets[task]
        for trial in mode.trials:
            key = task + str(trial)
            group = (mode.follows or task) + str(trial)
            total = rounds.setdefault(group, dict(correct=0, required=0))
            paper, receipt = current.get(key), documents.get(key)
            window = None
            if mode.window and paper:
                window = {k: v for k, v in paper.items() if k != "reviews"}
                window["matched"] = listening(root, spec, paper)
            for i, rule in enumerate(spec["rules"]):
                uid = f"{key}.{i + 1}"
                result = response(i, rule, spec, cells, paper, receipt, window)
                if key in invalid:
                    result["errors"].append("identity")
                    result["correct"] = False
                rows[uid] = dict(task=task, trial=trial, version=spec["version"], rule=rule,
                                 question=spec["questions"][0 if mode.window else i],
                                 reference=reference["reference"], listening=window, **result)
                total["required"] += 1
                total["correct"] += int(result["correct"])
                if not result["correct"]:
                    unresolved.append(uid)
    identities = {k: dict(receipt=current[k]["receipt"], sha256=current[k]["sha256"], prior=d["prior"],
                          sessions=d["sessions"], packet=d["packet"], version=d["version"], valid=k not in invalid)
                  for k, d in documents.items()}
    return dict(reference_sha256=pin, tasks=tasks, identities=identities, rows=rows,
                independent_review="unverified", rounds=rounds, unresolved=unresolved,
                all_correct=not unresolved, history=ledger["history"], prompted=ledger["prompted"])
