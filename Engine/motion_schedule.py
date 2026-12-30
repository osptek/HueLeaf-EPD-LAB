"""Offline white-to-colour-to-white scheduling for known targets.

All timing offsets are scans. Rules operate on complete *command* histories,
never on inferred optical colour. There is no I/O or board access in this file.
"""
from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
import re

MAX_RULES = 64
_HISTORY = ("first", "later", "any")
_EVENTS = re.compile(rb"([\x01-\x05])\1*")


def normalize(plan, mode):
    if mode != "off":
        raise ValueError("轨道调度仅支持完整轨迹，请先将恢复策略切换为 off。")
    if not isinstance(plan, dict) or set(plan) - {"rules", "tile"}:
        raise ValueError("schedule 仅支持 rules 与 tile")
    rules = plan.get("rules")
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise ValueError("rules 须为列表，最多 64 条规则")
    tile = plan.get("tile", 1)
    if type(tile) is not int or tile not in (1, 2, 3, 4, 8):
        raise ValueError("tile 仅支持 1、2、3、4 或 8 个物理像素")
    out = []
    keys = {"color", "min", "max", "lead", "early", "form", "exit", "history", "parity"}
    for index, rule in enumerate(rules, 1):
        if not isinstance(rule, dict) or set(rule) - keys:
            raise ValueError(f"规则 {index} 有未知字段或格式不正确")
        r = dict({"min": 1, "max": 210, "lead": 0, "early": 0, "history": "any"}, **rule)
        if r.get("color") not in ("K", "R", "Y", "B", "G") or r["history"] not in _HISTORY:
            raise ValueError(f"规则 {index} 的颜色或历史条件错误")
        for key, lo, hi in (("min", 1, 210), ("max", 1, 210),
                            ("lead", 0, 6), ("early", 0, 6), ("parity", 0, 1)):
            if key in r and (type(r[key]) is not int or not lo <= r[key] <= hi):
                raise ValueError(f"规则 {index} 的 {key} 必须是 {lo}–{hi} 的整数")
        if r["min"] > r["max"]:
            raise ValueError(f"规则 {index} 的最短驻留超过最长驻留")
        for k in ("form", "exit"):
            if k in r and (not isinstance(r[k], str) or not re.fullmatch(r"[0-7]{1,24}", r[k])
                           or set(r[k]) == {"3"}):
                raise ValueError(f"规则 {index} 的 {k} 应为 1–24 个槽号且不能全为保持")
        out.append(r)
    return {"rules": out, "tile": tile}


def _digits(text):
    return bytes(map(int, text))


def _row(i):
    return dict(index=i, matched=0, applied=0, skipped=0, unchanged=0, reasons={},
                advancedEntries=0, advancedExits=0, leadPixelScans=0, earlyPixelScans=0,
                formOverrides=0, exitOverrides=0, changedPixelScans=0)


def _skip(row, reason, weight):
    row["skipped"] += weight
    reasons = row["reasons"]
    reasons[reason] = reasons.get(reason, 0) + weight


class _Scheduler:
    def __init__(self, profile, colors, machine, count, pending):
        self.count = count  # original target count, before drain / cleanup
        self.machine = machine
        self.colors = colors
        self.form = {colors.index(k): _digits(v) for k, v in profile["form"].items()}
        self.exit = {colors.index(k): _digits(v) for k, v in profile["exit"].items()}
        self.rules = profile["schedule"]["rules"]
        self.tile = profile["schedule"]["tile"]
        self.by_parity = any("parity" in rule for rule in self.rules)
        self.rows = [_row(i) for i in range(len(self.rules))]
        self.pending = pending[:]
        self.changed = [0] * len(pending)
        self.unmatched = 0
        # Key domain is bounded by five colours, 210 scans, two histories, two parities.
        @lru_cache(maxsize=4200)
        def select(c, dwell, prior, parity):
            history = "later" if prior else "first"
            for i, rule in enumerate(self.rules):
                if (rule["color"] == colors[c] and rule["min"] <= dwell <= rule["max"]
                        and rule["history"] in ("any", history)
                        and rule.get("parity", parity) == parity):
                    return i
            return None
        self.select = select

    def rewrite(self, target, old, parity, weight):
        """Plan a single pixel trajectory shared by weight physical pixels."""
        n = len(target)
        if n != len(old) or n != len(self.pending):
            raise ValueError("调度的目标与位面长度不一致")
        # Replay the real FSM. A HOLD slot can be internal to an unfinished track.
        # Only settled white with white target is available as padding.
        before = bytearray(n+1)
        occupied = bytearray(n)
        first_done = {}
        for i, c in enumerate(target):
            prev = before[i]
            code, after, _ = self.machine[prev][c]
            if old[i] != code:
                raise ValueError("原始像素动作与状态机不一致，停止轨道调度")
            before[i+1] = after
            occupied[i] = bool(prev or c)
            if not prev and c:
                first_done.setdefault(c, i + len(self.form[c]))

        new = bytearray(old)
        reserved = 0
        for m in _EVENTS.finditer(target, 0, self.count):
            s, e = m.span()
            color = target[s]
            i = self.select(color, e-s, first_done.get(color, n+1) <= s, parity)
            if i is None:
                self.unmatched += weight
                continue
            rule, row = self.rules[i], self.rows[i]
            row["matched"] += weight
            base_in, base_out = self.form[color], self.exit[color]
            old_end = e + len(base_out)
            # Only an actual white-bounded target can be modified. A final
            # cleanup white following a fully formed target is valid, but drain
            # scans may not be counted as extra dwell to hide a short run.
            if s == 0 or e == n or target[s-1] or target[e]:
                _skip(row, "notWhiteBounded", weight)
                continue
            if (before[s] or e-s < len(base_in) or before[e] != color or old_end > n
                    or before[old_end] or any(target[e:old_end])
                    or old[s:s+len(base_in)] != base_in or old[e:old_end] != base_out
                    or old[s+len(base_in):e] != b"\x03"*(e-s-len(base_in))):
                _skip(row, "incompleteSource", weight)
                continue
            lead, early = rule["lead"], rule["early"]
            # The exit cannot consume the entire requested display window,
            # even if the requested lead would make the commands fit.
            if early >= e-s:
                _skip(row, "earlyCoversDwell", weight)
                continue
            pin = _digits(rule["form"]) if "form" in rule else base_in
            pout = _digits(rule["exit"]) if "exit" in rule else base_out
            start = s-lead
            leave = e-early
            stop = leave+len(pout)
            right = max(stop, old_end)
            if start < 0 or right > n:
                _skip(row, "outOfBounds", weight)
                continue
            if start + len(pin) > leave:
                _skip(row, "tooShort", weight)
                continue
            if (start < reserved or any(occupied[start:s]) or any(occupied[old_end:right])):
                _skip(row, "conflict", weight)
                continue
            segment = pin + b"\x03"*(leave-start-len(pin)) + pout + b"\x03"*(right-stop)
            if old[start:right] == segment:
                row["unchanged"] += weight
                continue
            reserved = right
            new[start:right] = segment
            row["applied"] += weight
            row["advancedEntries"] += weight * bool(lead)
            row["advancedExits"] += weight * bool(early)
            row["leadPixelScans"] += weight * lead
            row["earlyPixelScans"] += weight * early
            row["formOverrides"] += weight * (pin != base_in)
            row["exitOverrides"] += weight * (pout != base_out)
            # After sending this scan, count unfinished commands and a
            # completed command whose destination differs from the raw target.
            for j in range(start, right):
                was = before[j+1] != target[j]
                if j < leave:
                    now = j+1 < start+len(pin) or target[j] != color
                else:
                    now = j+1 < stop or target[j] != 0
                self.pending[j] += (int(now) - int(was))*weight
                if old[j] != new[j]:
                    self.changed[j] += weight
                    row["changedPixelScans"] += weight
        return bytes(new)


def apply(compiler, baseline, targets, count, finish, fps, cleanup, block, colors, size, decode):
    """Reschedule complete white-bounded visits, preserving the old timing grid."""
    initial = baseline["summary"]
    config = compiler.profile["schedule"]
    scheduler = _Scheduler(compiler.profile, colors, compiler.steps, count, initial["pendingPixels"])
    # Each target sequence is handled once, or twice for a checkerboard.
    # Maximum physical pixels = 57,600; the full source never leaves the host.
    planes = [bytearray(p) for wire in baseline["wires"] for p in decode(wire)]
    if not len(planes) == len(targets) == initial["scans"]:
        raise ValueError("原始位面数量与目标帧数不一致")
    groups = {}
    tile = scheduler.tile
    for index, values in enumerate(zip(*targets)):
        if not any(values):
            continue
        parity = ((index % size)//tile + (index//size)//tile) % 2 if scheduler.by_parity else 0
        groups.setdefault((bytes(values), parity), []).append(index)
    for (target, parity), pixels in groups.items():
        old = bytes(p[pixels[0]] for p in planes)
        new = scheduler.rewrite(target, old, parity, len(pixels))
        if new == old:
            continue
        for p, src, dst in zip(planes, old, new):
            if src != dst:
                for i in pixels:
                    p[i] = dst
    if not all(0 <= q <= size*size for q in scheduler.pending):
        raise ValueError("调度后待完成计数异常")

    if any(scheduler.changed):
        # Reuse the ordinary packetizer and preview renderer. Targets have
        # already been block-quantized and expanded to physical panel pixels.
        second = type(compiler)(1, compiler.profile)
        for target, plane, pending in zip(targets, planes, scheduler.pending):
            second.emit(target, bytes(plane), pending)
        result = second.result(count, finish, fps, cleanup, block)
        result["previews"] = baseline["previews"]
    else:
        result = baseline

    info = result["summary"]
    stats = dict(tile=tile, rules=scheduler.rows, unmatched=scheduler.unmatched,
                 changedPixels=scheduler.changed, baselinePendingPixels=initial["pendingPixels"][:],
                 baselineWireSha256=initial["wireSha256"], baselinePlaneSha256=initial["planeSha256"],
                 pendingDefinition="unfinished_or_target_mismatch_after_scan")
    for key in ("matched", "applied", "skipped", "unchanged", "advancedEntries", "advancedExits",
                "leadPixelScans", "earlyPixelScans", "formOverrides", "exitOverrides", "changedPixelScans"):
        stats[key] = sum(r[key] for r in scheduler.rows)
    info["schedule"] = stats
    if stats["skipped"]:
        info["warnings"].append(f"轨道调度已保留 {stats['skipped']} 个不完整、越界或冲突的像素段，未截断原波形。")
    hidden = sum(r["reasons"].get("earlyCoversDwell", 0) for r in scheduler.rows)
    if hidden:
        info["warnings"].append(f"{hidden} 个像素段的退场提前量达到或超过驻留扫数，已保留原轨迹。")
    if not stats["changedPixelScans"]:
        info["warnings"].append("规则没有改变动作位面，保留原始分包。")
    return result
