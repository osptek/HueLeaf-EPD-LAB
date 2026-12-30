"""Read verified local group runs and recover a complete, masked temporal CSV.

No dispatch, camera or device calls. Each independently prepared batch and region
gets a fresh history. Timing follows optics.trace, extended to every scan.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter
import csv
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import re
from statistics import median

from PIL import Image

import core
import desktop_receipts
import library
from motion_profiles import SLOTS
import optics
import trainer

_HEADER = ("episode", "scan", "slot", "dL", "da", "db", "valid", "area", "x", "y", "source")
_LOGICAL = {tuple(pair.split("·")): str(i) for i, pair in enumerate(SLOTS)}
_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9]{6}-[0-9a-f]{6}")
_SIZE = (1920, 1080)
_MIB = 1024 * 1024


def _need(ok, message):
    if not ok:
        raise ValueError(message)


def _local(path):
    _need(
        path.is_absolute()
        and not path.as_posix().startswith("//")
        and not path.is_symlink()
        and path.resolve() == path,
        "仅接受本地原路径，不能重定向",
    )
    return path


def _file(path, limit):
    _need(_local(path).is_file() and 0 < path.stat().st_size <= limit, f"{path.name} 缺失或文件大小异常")
    return path


def _json(path, limit=4 * _MIB):
    value = json.loads(_file(path, limit).read_bytes())
    _need(type(value) is dict, f"{path.name} 格式错误")
    return value


def _source(record):
    # Lab's "source" is GUI or MCP. It does not describe the origin of the labels.
    _need(
        not any(record.get(k) for k in ("synthetic", "simulated", "offline", "previewOnly"))
        and record.get("labelSource", "camera") == "camera"
        and record.get("source", "camera") in ("GUI", "MCP", "camera"),
        "不能将模拟、离线或来源不明的数据作为实拍",
    )


def _wire_slots(blob, plan):
    """Expand the actual bank codes, even if the compiler permuted their slot numbers."""
    wire = library.unpack_wire(blob)
    boxes = [(r["x"], r["y"], r["w"], r["h"]) for r in plan["regions"]]
    sequences = [[] for _ in boxes]
    for frame in wire["frames"]:
        bank = wire["banks"][frame["bank"]]
        used = {tuple(r[:4]): r[4] for r in frame["rects"]}
        for box, values in zip(boxes, sequences, strict=True):
            phases = bank["slots"][used.get(box, 3)]
            pair = tuple(code for code, width in phases for _ in range(width))
            if pair not in _LOGICAL:
                raise ValueError(f"第 {len(values)+1} 扫的电平对 {'·'.join(pair)} 不在公共动作表内")
            values.extend([_LOGICAL[pair]] * frame["repeat"])
    _need(all(len(seq) == plan["scans"] for seq in sequences), "槽序列长度与回执不一致")
    return ["".join(row) for row in sequences]


def _verify(folder):
    """Recheck persisted proof, including the actual bytes and the raw board log.

    Do not use audit() or reconcile(): both can update the receipt or pending ticket.
    """
    result = _json(folder / "result.json", 64 * _MIB)
    _need(
        result.get("mode") == "hardware"
        and result.get("kind") == "groups"
        and result.get("capture") is True
        and result.get("status") == "completed"
        and not result.get("error")
        and not result.get("cameraError"),
        "仅接受完整结束且同步采集成功的实板分组实验",
    )
    _source(result)
    _source(result["device"])
    receipt = _json(folder / "receipt.json")
    _need(
        receipt.get("status") == "verified"
        and receipt.get("runId") == folder.name
        and not receipt.get("reason"),
        "需要已核验的设备回执",
    )
    doc = _json(folder / "document.json", 16 * _MIB)
    _need(type(result["rev"]) is int and doc["rev"] == result["rev"], "工程修订不一致")
    cam = doc["camera"]
    _source(cam)
    _need(
        cam["desktopCalibrated"] is True
        and type(cam["fps"]) is int
        and cam["fps"] in (30, 60)
        and type(cam["zoom"]) in (float, int)
        and 1 <= cam["zoom"] <= 10
        and type(cam["latency"]) in (float, int)
        and -1500 <= cam["latency"] <= 1500,
        "缺少有效的相机标定、帧率或时差",
    )
    optics._perspective(cam["corners"], _SIZE)
    project = core.valid(doc["project"])
    _need(project["pll"] == 7 and project["ticks"] == 2, "目前支持 PLL 07、每扫 2 单位的分组实验")
    batches = result["batches"]
    _need(type(batches) is list and 1 <= len(batches) <= 56, "缺少完整批次")
    # A single-group preflight has no 'only' field in result.json. Recover it
    # from the compiler's stable group labels, then check the plan byte for byte.
    labels = batches[0]["plan"]["groups"]
    only = None
    if len(batches) == len(labels) == 1:
        all_labels = [core.label(i) for i in range(len(project["groups"]))]
        _need(labels[0] in all_labels, "无法匹配原工程实验组")
        only = all_labels.index(labels[0])
    jobs = core.plan(project, only)
    _need(len(jobs) == len(batches), "原工程与运行批次数不同")
    for index, (job, item) in enumerate(zip(jobs, batches, strict=True), 1):
        path = _local(folder / f"{index:02d}")
        _source(item)
        _source(item["timing"])
        if "trace" in item:
            trace = item["trace"]
            _need(
                (trace["latencyMs"], trace["steps"], trace["cycles"])
                == (cam["latency"], job[1]["steps"], job[1]["cycles"]),
                "光学报告与标定或批次设置不符",
            )
        _need(not item.get("opticalError") and not item.get("clockError"), "光学或时钟记录异常")
        _need(job[1] == item["plan"], "批次计划与工程快照不符")
        _file(path / "plan.json", 4 * _MIB)
        _file(path / "timing.json", 4 * _MIB)
        _file(path / "serial.jsonl", 8 * _MIB)
        packet = _file(path / "packet-01.dw1", 14_000)
        _need(
            list(path.glob("packet-*")) == [packet] and packet.read_bytes() == job[0], "归档下发包与工程重编译结果不同"
        )
    checked = desktop_receipts._verify(folder, receipt)
    _need(
        all(receipt[k] == checked[k] for k in ("receiptSHA", "evidenceSHA", "scans", "events")),
        "原始回执或运行记录在核验后发生变化",
    )
    return cam, batches, jobs


def _timeline(folder, item, cam):
    """Nearest PTS matched to board end + latency. A photo can label at most one scan."""
    rec = _json(folder / "capture.json")
    _source(rec)
    _need(
        rec == item["recording"]
        and rec["writerComplete"] is True
        and not rec.get("error")
        and rec["dropped"] == 0
        and rec["recording"] is False
        and rec["index"] == "index.jsonl",
        "录像未完整写入、存在队列丢帧或报告不一致",
    )
    _need(
        (rec["width"], rec["height"]) == _SIZE
        and rec["fps"] == cam["fps"]
        and rec["zoom"] == cam["zoom"]
        and (not cam.get("serial") or cam["serial"] == rec["serial"]),
        "录像规格或相机与标定不匹配",
    )
    _need(
        type(rec["frames"]) is int
        and 2 <= rec["frames"] <= 1_000_000
        and type(rec["started_ns"]) is int
        and type(rec["stopped_ns"]) is int
        and 0 < rec["started_ns"] < rec["stopped_ns"],
        "相机帧数无效",
    )
    pts, offsets, files = [], [], []
    with _file(folder / "index.jsonl", 32 * _MIB).open(encoding="utf-8") as src:
        for number, line in enumerate(src):
            _need(number < rec["frames"] and len(line) <= 4096, "录像索引长度异常")
            frame = json.loads(line)
            _source(frame)
            time, arrival = frame["pts_us"], frame["received_ns"]
            _need(
                type(frame["n"]) is int
                and frame["n"] == number
                and frame["file"] == f"{number:06d}.jpg"
                and type(time) is int
                and type(arrival) is int
                and rec["started_ns"] <= arrival <= rec["stopped_ns"]
                and (not pts or time > pts[-1]),
                "相机索引或时间顺序异常",
            )
            pts.append(time)
            offsets.append(arrival - 1000 * time)
            files.append(folder / frame["file"])
    _need(len(files) == rec["frames"], "帧索引与录像报告不符")
    offset = round(median(offsets))
    times = [t * 1000 + offset for t in pts]
    period = median(b - a for a, b in zip(times, times[1:]))
    limit = min(0.75 * period, 0.75e9 / rec["fps"], 75_000_000)
    timing = item["timing"]
    _need(
        rec["started_ns"] <= timing["poweredHostNs"]
        and timing["poweredHostNs"] + timing["elapsedUs"] * 1000 <= rec["stopped_ns"],
        "驱动不在录像区间内",
    )
    shift = timing["poweredHostNs"] + round(cam["latency"] * 1e6)
    chosen = {}
    reasons = ["timing"] * len(timing["timing"])
    for i, scan in enumerate(timing["timing"]):
        target = shift + (scan["start_us"] + scan["elapsed_us"]) * 1000
        j = bisect_left(times, target)
        if j and (j == len(times) or times[j] - target >= target - times[j - 1]):
            j -= 1
        miss = abs(times[j] - target)
        if miss > limit or abs(offsets[j] - offset) > limit:
            continue
        if j in chosen:
            prior_miss, prior_i = chosen[j]
            if miss >= prior_miss:
                reasons[i] = "repeat"
                continue
            reasons[prior_i] = "repeat"
        chosen[j] = (miss, i)
    matches = [None] * len(reasons)
    for j, (_, i) in chosen.items():
        file = _local(files[j])
        if file.is_file() and file.stat().st_size:
            matches[i] = file
            reasons[i] = ""
        else:
            reasons[i] = "missing"
    return matches, reasons, period / 1e6, limit / 1e6


def _readout(path, geometry, *, asset=False):
    """Use the exact perspective and sampling convention of optics.measure."""
    matrix, side, rectangles = geometry
    _file(path, 32 * _MIB)
    with Image.open(path) as image:
        _need(
            image.size == _SIZE and image.format in (("JPEG", "PNG") if asset else ("JPEG",)),
            "原图与标定规格不同",
        )
        _need(image.getexif().get(274, 1) == 1, "原图方向与机位不一致")
        raster = image.convert("RGB").transform(
            (480, 480), Image.Transform.PERSPECTIVE, matrix, resample=Image.Resampling.BILINEAR
        )
    result = []
    for box in rectangles:
        value, warnings = optics._sample(raster, box, side)
        result.append(None if warnings else value)
    return result


def _check_white(samples):
    _need(all(v is not None and min(v) >= 24 for v in samples), "白底过暗、过曝或取样不均")
    witness = optics._rgb_lab(samples[-1])
    _need(
        all(math.dist(optics._rgb_lab(v), witness) <= 12 for v in samples[:-1]), "起始白底与邻白差异过大，请检查机位或白底"
    )


def _white(app, cam, tracks, readouts, geometry):
    name = cam.get("white", "")
    if name:
        _need(type(name) is str and re.fullmatch(r"[A-Za-z0-9_-]+\.(?:png|jpg|jpeg)", name), "同位白底文件名无效")
        _need(getattr(app, "files", None) is not None, "此记录需要原成果目录中的同位白底")
        result = _readout(Path(app.files) / name, geometry, asset=True)
        _check_white(result)
        return result, "asset"
    # Keep one slot of separation from the first active drive. Do not choose
    # a reference by looking at colours after the transition under study.
    leading = min(len(t) - len(t.lstrip("3")) for t in tracks)
    good = [v for v in readouts[: max(0, leading - 1)] if v and all(x is not None for x in v)][:5]
    _need(len(good) >= 2, "缺少同位白底。请保存白底照片或在各组开头保留至少 3 扫共同保持")
    for sample in good:
        _check_white(sample)
    result = [[median(c) for c in zip(*region)] for region in zip(*good, strict=True)]
    _need(
        all(
            math.dist(optics._rgb_lab(v), optics._rgb_lab(b)) <= 5
            for frame in good
            for v, b in zip(frame, result, strict=True)
        ),
        "起始保持段白底不稳定",
    )
    return result, "hold"


def _batch(app, folder, batch, wire, cam, stats):
    plan = batch["plan"]
    tracks = _wire_slots(wire, plan)
    regions = plan["regions"]
    matrix, side = optics._perspective(cam["corners"], _SIZE)
    geometry = matrix, side, [optics._box(v, "")[1] for v in [*regions, plan["white"]]]
    matches, reasons, period, limit = _timeline(folder / "frames", batch, cam)
    readings = []
    for i, path in enumerate(matches):
        if getattr(app, "parent_lost", None) and app.parent_lost.is_set():
            raise ValueError("工作台连接已断开")
        if path is None:
            readings.append(None)
            continue
        try:
            readings.append(_readout(path, geometry))
        except (OSError, SyntaxError):
            readings.append(None)
            reasons[i] = "unreadable"
    blank, method = _white(app, cam, tracks, readings, geometry)
    stats["whiteSources"][method] += 1
    stats["frameIntervalsMs"].add(round(period, 3))
    stats["selectionLimitsMs"].add(round(limit, 3))
    stats["latenciesMs"].add(cam["latency"])
    labels = [[] for _ in regions]
    masks = stats["invalidReasons"]
    for i, sample in enumerate(readings):
        reason = reasons[i]
        gain = None
        if not reason:
            witness = sample[-1]
            if witness is None or min(witness) < 24:
                reason = "witness"
            else:
                gain = [
                    optics._linear(b) / optics._linear(a)
                    for b, a in zip(blank[-1], witness, strict=True)
                ]
                if any(abs(k - 1) > 0.12 for k in gain):
                    reason = "drift"
        for j, row in enumerate(labels):
            if reason or sample[j] is None:
                row.append(None)
                masks[reason or "region"] += 1
            else:
                observed = optics._rgb_lab(sample[j], gain)
                base = optics._rgb_lab(blank[j])
                row.append(optics._rounded([a - b for a, b in zip(observed, base, strict=True)]))
    _need(any(v is not None for row in labels for v in row), "此批没有有效光学标签")
    return zip(regions, tracks, labels, strict=True)


def export_csv(app, run_ids: list[str]) -> tuple[bytes, dict]:
    """Read only app.runs and, if explicitly configured, app.files. No workspace writes."""
    _need(
        type(run_ids) is list
        and 1 <= len(run_ids) <= 64
        and all(type(v) is str and _ID.fullmatch(v) for v in run_ids),
        "请选择 1–64 个有效运行编号",
    )
    _need(len(set(run_ids)) == len(run_ids), "运行编号不能重复")
    _need(not any(getattr(app, k, False) for k in ("active", "preparing", "busy")), "请等待实验结束")
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(_HEADER)
    stats = dict(
        runs=len(run_ids),
        batches=0,
        episodes=0,
        samples=0,
        validSamples=0,
        invalidReasons=Counter(),
        whiteSources=Counter(),
        latenciesMs=set(),
        frameIntervalsMs=set(),
        selectionLimitsMs=set(),
    )
    all_tracks, usable = set(), set()
    for ordinal, run_id in enumerate(run_ids, 1):
        try:
            root = _local(Path(app.runs) / run_id)
            cam, batches, jobs = _verify(root)
            # Stable anonymous identifiers. Neither editable names nor serials enter the CSV.
            token = sha256(run_id.encode("ascii")).hexdigest()[:20]
            for idx, (batch, job) in enumerate(zip(batches, jobs, strict=True), 1):
                stats["batches"] += 1
                plan = job[1]
                count = len(plan["regions"])
                stats["episodes"] += count
                stats["samples"] += count * plan["scans"]
                _need(
                    stats["episodes"] <= trainer.MAX_EPISODES and stats["samples"] <= trainer.MAX_ROWS,
                    "超过训练器容量，请减少场次数",
                )
                for box, slots, labels in _batch(app, root / f"{idx:02d}", batch, job[0], cam, stats):
                    all_tracks.add(slots)
                    _need(len(all_tracks) <= trainer.MAX_TRAJECTORIES, "不同轨迹超过训练器容量")
                    episode = f"e{token}-{idx:02d}-{box['name']}"
                    area = box["w"] * box["h"] / (240 * 240)
                    x, y = box["x"] + box["w"] // 2, box["y"] + box["h"] // 2
                    for scan, (slot, label) in enumerate(zip(slots, labels, strict=True), 1):
                        valid = label is not None
                        if valid:
                            usable.add(slots)
                            stats["validSamples"] += 1
                        writer.writerow(
                            [
                                episode,
                                scan,
                                slot,
                                *(label if valid else ["", "", ""]),
                                int(valid),
                                area,
                                x,
                                y,
                                "camera",
                            ]
                        )
                    _need(output.tell() <= trainer.MAX_CSV_BYTES, "CSV 超过 16 MiB，请减少场次数")
        except ValueError as exc:
            raise ValueError(f"第 {ordinal} 场 · {exc}") from None
        except (
            OSError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
            OverflowError,
            ArithmeticError,
            RecursionError,
            RuntimeError,
            Image.DecompressionBombError,
        ):
            raise ValueError(f"第 {ordinal} 场 · 原始档案不完整、格式错误或不能读取") from None
    for key in ("latenciesMs", "frameIntervalsMs", "selectionLimitsMs"):
        stats[key] = sorted(stats[key])
    for key in ("invalidReasons", "whiteSources"):
        stats[key] = dict(stats[key])
    raw = output.getvalue().encode("utf-8")
    warnings = []
    if len(usable) < 2:
        warnings.append("训练至少需要两条各有有效观测的不同完整槽序列")
    if stats["invalidReasons"]:
        masked = stats["samples"] - stats["validSamples"]
        warnings.append(f"{masked} / {stats['samples']} 个观测无效，已保留动作并标为 valid=0")
    if len(stats["latenciesMs"]) > 1:
        warnings.append("所选录像的延时设置不同，请核对机位与对时")
    stats.update(
        labelSource="camera",
        alignment="estimated: PTS + median USB offset; board scan end + configured latency",
        colorSpace="camera-relative Lab / D65 minus same-position white",
        trajectories=len(usable),
        trainable=len(usable) >= 2,
        invalidSamples=stats["samples"] - stats["validSamples"],
        csvSHA256=sha256(raw).hexdigest(),
        warnings=warnings,
    )
    return raw, stats
