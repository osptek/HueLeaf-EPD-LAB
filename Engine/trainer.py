"""Offline temporal colour regression for a single E6 region.

All model parameters are plain JSON numbers or strings. Each episode starts
with zero history. The input contains every slot including HOLD. Training,
evaluation and prediction share the same causal feature generator.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from hashlib import sha256
import io
import math
import random
import re

import numpy as np

KIND = "temporal-v1"
MAX_CSV_BYTES = 16 * 1024 * 1024
MAX_ROWS = 200_000
MAX_SCANS = 65_536
MAX_EPISODES = 16_384
MAX_TRAJECTORIES = 4096
TIME_SCALES = (2, 8, 32, 128)
SLOT_COUNT = 8
N_FEATURES = 1 + SLOT_COUNT * (1 + len(TIME_SCALES) + SLOT_COUNT + 4)
_DIGEST = re.compile(r"[0-9a-f]{64}")
_MODEL_KEYS = frozenset({"kind", "weights", "seed", "ridge", "csvSHA256", "trainDigests"})
_HEADER = {"scan", "slot", "dL", "da", "db"}
_OPTIONS = {"valid", "area", "x", "y", "source"}
_BATCH = 1024


@dataclass(frozen=True)
class _Episode:
    slots: str
    area: float
    x: int
    y: int
    labels: np.ndarray
    valid: np.ndarray
    digest: str


def _fail(line, why):
    raise ValueError(f"CSV 第 {line} 行 · {why}")


def _number(value, lo, hi):
    return type(value) in (int, float) and lo <= value <= hi and math.isfinite(value)


def _row_value(text, lo, hi, line, field):
    try:
        number = float(text)
    except ValueError:
        _fail(line, f"{field} 应为数字")
    if not _number(number, lo, hi):
        _fail(line, f"{field} 应在 {lo} 至 {hi} 之间")
    return number


def _read(csv_bytes):
    if type(csv_bytes) is not bytes or not 0 < len(csv_bytes) <= MAX_CSV_BYTES:
        raise ValueError("请使用 1 字节至 16 MiB 的 UTF-8 CSV")
    try:
        text = csv_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise ValueError("CSV 需采用 UTF-8 编码") from e
    if "\x00" in text:
        raise ValueError("CSV 中不能有空字节")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        fields = [x.strip() for x in next(reader, [])]
        columns = set(fields)
        names = columns & {"episode", "sequence"}
        if (
            len(names) != 1
            or len(fields) != len(columns)
            or not _HEADER <= columns
            or columns - (_HEADER | _OPTIONS | names)
        ):
            raise ValueError("CSV 表头应含 episode（或 sequence）、scan、slot、dL、da、db，可附 valid、area、x、y、source")
        name = next(iter(names))
        groups = {}
        sources = set()
        count = 0
        for row in reader:
            if not row:
                continue
            line = reader.line_num
            if len(row) != len(fields):
                _fail(line, "字段数与表头不一致")
            rec = dict(zip(fields, (v.strip() for v in row), strict=True))
            ident = rec[name]
            if not ident or len(ident) > 120 or not ident.isprintable():
                _fail(line, "每条序列需一个 1–120 字符的名称")
            number = rec["scan"]
            if not re.fullmatch(r"[0-9]{1,8}", number) or not 1 <= int(number) <= MAX_SCANS:
                _fail(line, f"scan 应为 1–{MAX_SCANS} 的整数")
            scan = int(number)
            slot = rec["slot"]
            if not re.fullmatch(r"[0-7]", slot):
                _fail(line, "slot 须为 0–7 之一，缺帧也需保留槽号")
            mask = rec.get("valid", "1").lower()
            if mask not in {"0", "1", "false", "true"}:
                _fail(line, "valid 须为 0 或 1")
            ok = mask in {"1", "true"}
            # A masked camera sample never enters the loss or the state.
            label = (
                tuple(_row_value(rec[k], -512, 512, line, k) for k in ("dL", "da", "db")) if ok else None
            )
            area = _row_value(rec.get("area", "1"), 0, 1, line, "area")
            if area == 0:
                _fail(line, "area 必须大于 0")
            xy = []
            for key in ("x", "y"):
                field = rec.get(key, "118")
                if not re.fullmatch(r"[0-9]{1,3}", field) or not 0 <= int(field) <= 239:
                    _fail(line, f"{key} 须为 0–239 的整数")
                xy.append(int(field))
            context = (area, *xy)
            source = rec.get("source", "unspecified").lower()
            if source not in {"synthetic", "camera", "user", "unspecified"}:
                _fail(line, "source 仅接受 synthetic、camera、user 或 unspecified")
            sources.add(source)
            meta, rows = groups.setdefault(ident, (context, {}))
            if len(groups) > MAX_EPISODES or count >= MAX_ROWS:
                raise ValueError("文件上限为 200,000 行、16,384 条序列")
            if context != meta:
                _fail(line, "同一序列的 area、x、y 需保持不变")
            if scan in rows:
                _fail(line, "同一序列中 scan 重复")
            rows[scan] = (slot, label)
            count += 1
    except csv.Error as e:
        raise ValueError(f"CSV 第 {reader.line_num} 行格式错误") from e
    if not groups:
        raise ValueError("CSV 没有扫描记录")
    episodes = []
    for ident in sorted(groups):
        (area, x, y), rows = groups[ident]
        n = len(rows)
        if max(rows) != n:
            raise ValueError(f"{ident} 的 scan 须从 1 连续编号。缺少照片时用 valid=0 保留该扫")
        slots = "".join(rows[i][0] for i in range(1, n + 1))
        digest = sha256(slots.encode("ascii")).hexdigest()
        valid = np.zeros(n, dtype=bool)
        values = np.zeros((n, 3), dtype=np.float64)
        for i, (_, label) in rows.items():
            if label is not None:
                valid[i - 1] = True
                values[i - 1] = label
        episodes.append(_Episode(slots, area, x, y, values, valid, digest))
    if len({q.digest for q in episodes}) > MAX_TRAJECTORIES:
        raise ValueError("完整轨迹数量不能超过 4,096")
    if not any(q.valid.any() for q in episodes):
        raise ValueError("没有有效光学标签")
    return episodes, next(iter(sources)) if len(sources) == 1 else "mixed"


def _features(slots, area, x, y):
    """Stream rows in chronological order. Never use future slots or any label."""
    decay = np.exp(-1.0 / np.asarray(TIME_SCALES, dtype=np.float64))[:, None]
    gain = 1.0 - decay
    memory = np.zeros((len(decay), SLOT_COUNT), dtype=np.float64)
    context = np.asarray((area, (x - 119.5) / 119.5, (y - 119.5) / 119.5))[:, None]
    eye = np.eye(SLOT_COUNT)
    for start in range(0, len(slots), _BATCH):
        part = slots[start : start + _BATCH]
        rows = np.empty((len(part), N_FEATURES), dtype=np.float64)
        for i, slot in enumerate(part):
            u = eye[ord(slot) - 48]
            # The prior 8-scan trace lets the response depend on which pulse followed which state.
            gated = u[:, None] * memory[1]
            memory *= decay
            memory += gain * u
            rows[i] = np.concatenate(
                (
                    [1.0],
                    u,
                    memory.ravel(),
                    gated.ravel(),
                    memory[0] * memory[2],
                    (context * memory[1]).ravel(),
                )
            )
        yield start, rows


def _check_config(seed, ridge):
    if type(seed) is not int or not 0 <= seed <= 2**31 - 1:
        raise ValueError("seed 须为 0 至 2147483647 的整数")
    if not _number(ridge, 1e-6, 1000.0):
        raise ValueError("ridge 须为 1e-6 至 1000 的有限数字")


def validate(model):
    """Enforce the entire data schema before converting any supplied matrix to NumPy."""
    if type(model) is not dict or len(model) != len(_MODEL_KEYS) or model.keys() != _MODEL_KEYS:
        raise ValueError("模型字段与 temporal-v1 不符")
    if model["kind"] != KIND:
        raise ValueError("不支持此模型版本")
    _check_config(model["seed"], model["ridge"])
    checksum = model["csvSHA256"]
    if type(checksum) is not str or not _DIGEST.fullmatch(checksum):
        raise ValueError("训练数据摘要格式错误")
    ident = model["trainDigests"]
    if (
        type(ident) is not list
        or not 1 <= len(ident) < MAX_TRAJECTORIES
        or any(type(v) is not str or not _DIGEST.fullmatch(v) for v in ident)
        or ident != sorted(set(ident))
    ):
        raise ValueError("训练轨迹摘要格式错误")
    weights = model["weights"]
    if (
        type(weights) is not list
        or len(weights) != N_FEATURES
        or any(
            type(row) is not list or len(row) != 3 or any(not _number(v, -1e8, 1e8) for v in row)
            for row in weights
        )
    ):
        raise ValueError(f"权重需为 {N_FEATURES} × 3 的有限数值矩阵")
    return model


def predict(model, slots: str, area: float = 1.0, point=None):
    validate(model)
    if type(slots) is not str or not 1 <= len(slots) <= MAX_SCANS or not re.fullmatch(r"[0-7]+", slots):
        raise ValueError(f"请输入 1–{MAX_SCANS} 个连续槽号 0–7")
    if not _number(area, 0, 1) or area == 0:
        raise ValueError("area 须为大于 0 且不超过 1 的面积占比")
    if point is None:
        point = [118, 118]
    if (
        type(point) not in (list, tuple)
        or len(point) != 2
        or any(type(v) is not int or not 0 <= v <= 239 for v in point)
    ):
        raise ValueError("point 需含两个 0–239 的整数")
    w = np.asarray(model["weights"], dtype=np.float64)
    return np.concatenate([rows @ w for _, rows in _features(slots, area, *point)]).tolist()


def _split(episodes, seed):
    keys = {e.digest for e in episodes if e.valid.any()}
    if len(keys) < 2:
        raise ValueError("至少需要两条不同且各含有效标签的完整槽序列。重复拍摄只算同一组")
    # The sort key depends only on the seed and slot string, never its labels or location.
    order = sorted(keys, key=lambda key: sha256(f"{seed}:{key}".encode("ascii")).digest())
    holdout = max(1, (len(order) + 2) // 5)
    return sorted(order[holdout:])


def _fit(episodes, train_ids, ridge):
    # Give each unique drive path total weight 1, even when it has many retakes.
    counts = {k: 0 for k in train_ids}
    for e in episodes:
        if e.digest in counts:
            counts[e.digest] += int(e.valid.sum())
    gram = np.zeros((N_FEATURES, N_FEATURES), dtype=np.float64)
    cross = np.zeros((N_FEATURES, 3), dtype=np.float64)
    for e in episodes:
        if e.digest not in counts or not e.valid.any():
            continue
        norm = counts[e.digest]
        for start, rows in _features(e.slots, e.area, e.x, e.y):
            sl = slice(start, start + len(rows))
            ok = e.valid[sl]
            if not ok.any():
                continue
            x = rows[ok]
            gram += (x.T @ x) / norm
            cross += (x.T @ e.labels[sl][ok]) / norm
    gram[np.diag_indices_from(gram)] += ridge
    return np.linalg.solve(gram, cross)


def _score(model, episodes, source, csv_hash):
    train_ids = set(model["trainDigests"])
    external = csv_hash != model["csvSHA256"]
    if external and any(e.digest in train_ids for e in episodes):
        raise ValueError("新 CSV 含训练时使用过的完整轨迹。请提供原文件复测留出集，或移除重合轨迹")
    if not external and sorted(train_ids) != _split(episodes, model["seed"]):
        raise ValueError("训练轨迹清单与文件不一致")
    usable = [e for e in episodes if e.valid.any()]
    train_set = [e for e in usable if e.digest in train_ids]
    test_set = [e for e in usable if e.digest not in train_ids]
    if not test_set:
        raise ValueError("没有可用于评分的独立轨迹")
    w = np.asarray(model["weights"], dtype=np.float64)
    errors = {}
    for e in test_set:
        parts = errors.setdefault(e.digest, [])
        for start, rows in _features(e.slots, e.area, e.x, e.y):
            sl = slice(start, start + len(rows))
            ok = e.valid[sl]
            if ok.any():
                parts.append(np.linalg.norm(rows[ok] @ w - e.labels[sl][ok], axis=1))
    grouped = [np.concatenate(part) for part in errors.values()]
    all_de = np.concatenate(grouped)
    return dict(
        version=KIND,
        evaluation="external" if external else "holdout",
        labelSource=source,
        csvSHA256=csv_hash,
        fitSHA256=model["csvSHA256"],
        featureCount=N_FEATURES,
        splitSeed=model["seed"],
        ridge=model["ridge"],
        episodes=len(episodes),
        skippedEpisodes=len(episodes) - len(usable),
        trajectories=len({e.digest for e in usable}),
        samples=sum(len(e.slots) for e in episodes),
        validSamples=sum(int(e.valid.sum()) for e in usable),
        trainEpisodes=len(train_set),
        testEpisodes=len(test_set),
        trainTrajectories=len(train_ids),
        testTrajectories=len(errors),
        trainSamples=sum(int(e.valid.sum()) for e in train_set),
        testSamples=len(all_de),
        meanDE=float(all_de.mean()),
        medianDE=float(np.median(all_de)),
        p95DE=float(np.percentile(all_de, 95)),
        maxDE=float(all_de.max()),
        perTrajectoryMeanDE=float(np.mean([v.mean() for v in grouped])),
    )


def train(csv_bytes: bytes, name: str, seed: int = 2026, ridge: float = 0.01):
    """Return parameters and metrics. The surrounding model container owns the display name."""
    from model_store import check_name

    check_name(name)
    _check_config(seed, ridge)
    episodes, source = _read(csv_bytes)
    ids = _split(episodes, seed)
    model = dict(
        kind=KIND,
        weights=_fit(episodes, ids, ridge).tolist(),
        csvSHA256=sha256(csv_bytes).hexdigest(),
        trainDigests=ids,
        seed=seed,
        ridge=float(ridge),
    )
    validate(model)
    return model, _score(model, episodes, source, model["csvSHA256"])


def evaluate(model, csv_bytes: bytes):
    """Replay the primary holdout or evaluate a new file with disjoint input trajectories."""
    validate(model)
    episodes, source = _read(csv_bytes)
    return _score(model, episodes, source, sha256(csv_bytes).hexdigest())


def demo_csv():
    """Generate fictional response data. The numbers are unrelated to panel measurements."""
    rng = random.Random(7501)
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["episode", "scan", "slot", "dL", "da", "db", "valid", "area", "x", "y", "source"])
    # This deliberately simple synthetic process differs from the regression being fitted.
    targets = [
        (-42.0, 8.0, 1.0),
        (-13.0, 18.0, -10.0),
        (3.0, -3.0, 1.0),
        (0.0, 0.0, 0.0),
        (-17.0, 13.0, 4.0),
        (-15.0, 2.0, -18.0),
        (-21.0, -15.0, 8.0),
        (-5.0, -7.0, 24.0),
    ]
    for index in range(48):
        codes = "3" * 5
        for _ in range(13):
            codes += str(rng.randrange(8)) * rng.randint(1, 4) + "3" * rng.randint(0, 3)
        codes = codes[:68].ljust(72, "3")
        for rep in range(2):
            area = [0.025, 0.1, 0.25, 0.5][rng.randrange(4)]
            x, y = rng.randrange(240), rng.randrange(240)
            fast = [0.0] * 3
            slow = [0.0] * 3
            for i, code in enumerate(codes, 1):
                slot = int(code)
                sample = []
                for j, target in enumerate(targets[slot]):
                    fast[j] += (0.07 if code == "3" else 0.35) * (target - fast[j])
                    slow[j] += 0.048 * (target - slow[j])
                    base = (0.7 * fast[j] + 0.3 * slow[j]) * (1 - 0.18 * area)
                    value = (
                        base * (1 + 0.04 * (x - y) / 240)
                        + 0.01 * slow[j] * fast[(j + 2) % 3]
                        + rng.uniform(-0.3, 0.3)
                    )
                    sample.append(f"{value:.5f}")
                valid = int((i + 5 * index + rep) % 23 != 0)
                writer.writerow(
                    [
                        f"demo-{index:02d}-{rep}",
                        i,
                        slot,
                        *(sample if valid else ["", "", ""]),
                        valid,
                        area,
                        x,
                        y,
                        "synthetic",
                    ]
                )
    return out.getvalue().encode("utf-8")
