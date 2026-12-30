"""Local six-colour motion compiler for the 240 × 240 H2 lab.

The renderer returns target colours and actual drive *codes* separately. Neither
is an optical simulation. No serial or network access is performed here.
"""
from __future__ import annotations

import base64
import io
import json
import math
import os
import re
import subprocess
import zipfile
from hashlib import sha256
from pathlib import Path
from threading import Timer

from PIL import Image, ImageDraw, ImageOps

import dw
import motion_profiles as profiles
import motion_schedule

SIZE = 240
COLORS = "WKRYBG"
RGB = [(255, 255, 255), (18, 18, 22), (218, 34, 34),
       (246, 206, 18), (26, 90, 206), (36, 158, 68)]
SLOT_RGB = [(18, 18, 22), (176, 75, 206), (98, 174, 235), (247, 247, 244),
            (240, 124, 48), (37, 168, 110), (47, 76, 208), (246, 198, 34)]
SLOTS = profiles.SLOTS
BANK = {"align": "end", "slots": [[["0", 1], ["0", 1]] for _ in range(8)]}
IMAGES = {".png", ".gif", ".apng", ".jpg", ".jpeg", ".webp", ".bmp"}
MOVIES = {".mov", ".mp4", ".m4v", ".mkv", ".webm", ".avi"}
PACKET_LIMIT = 30000
SEGMENT_LIMIT = 16
NEAREST = Image.Resampling.NEAREST
PIXELS = SIZE * SIZE
RAW_SIZE = PIXELS * 3 // 8
# DW2 uses a fixed two-unit table and one bank, accepted by both DPLAY and DSTREAM.
HEADER = b"DW2" + bytes((7, 1, 0, 2)) + bytes(16)
RUNS = re.compile(b"|".join(bytes((i,)) + b"{1,287}" for i in range(8)))
ASCII_SLOTS = bytes.maketrans(bytes(range(8)), b"01234567")


def _local_file(path, extensions):
    name = os.fspath(path)
    if not isinstance(name, str) or name.replace("\\", "/").startswith("//"):
        raise ValueError("素材仅支持本机文件")
    if "://" in name or ":" in name[2:]:
        raise ValueError("素材仅支持本机文件")
    p = Path(name).resolve()
    if p.as_posix().startswith("//") or p.suffix.lower() not in extensions or not p.is_file():
        raise ValueError("请选择支持的本地视频、GIF 或图片")
    return p


def _video(path, frames, fps, start):
    import sys
    from importlib.util import find_spec
    if find_spec('av') is None:
        raise ValueError("视频解码需要安装可选依赖 PyAV")
    cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).with_name("decode_movie.py")),
           str(path), str(frames), str(fps), str(start)]
    # Bounded pipe backpressure so a 210-frame clip never stages all its RGB frames.
    try:
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        raise ValueError("视频解码进程启动失败") from exc
    with process:
        deadline = Timer(45, process.kill)
        deadline.daemon = True
        deadline.start()
        try:
            while data := process.stdout.read(PIXELS * 3):
                if len(data) != PIXELS * 3:
                    raise ValueError("解码器返回了不完整的画面")
                yield Image.frombytes("RGB", (SIZE, SIZE), data)
            if process.wait():
                raise ValueError("视频解码失败或超时，请检查视频格式和起始时间")
        finally:
            deadline.cancel()
            if process.poll() is None:
                process.kill()


def _fit(image):
    if image.width * image.height > 25_000_000:
        raise ValueError("单幅图片超过 2500 万像素")
    im = ImageOps.exif_transpose(image).convert("RGBA")
    im = ImageOps.contain(im, (SIZE, SIZE), method=Image.Resampling.LANCZOS)
    out = Image.new("RGB", (SIZE, SIZE), "white")
    out.paste(im, ((SIZE - im.width) // 2, (SIZE - im.height) // 2), im.getchannel("A"))
    return out


def _pictures(source, frames, fps, start):
    if isinstance(source, (list, tuple)):
        first = int(start * fps)
        for name in source[first:first + frames]:
            with Image.open(_local_file(name, IMAGES)) as image:
                yield _fit(image)
        return
    path = _local_file(source, IMAGES | MOVIES)
    if path.suffix.lower() in MOVIES:
        yield from _video(path, frames, fps, start)
        return
    with Image.open(path) as image:
        if not getattr(image, "is_animated", False):
            yield _fit(image)
            return
        # Decode composited GIF/APNG frames in order, honouring their durations.
        count, end_ms = 0, 0
        first = 1 if image.info.get("default_image", False) else 0
        for i in range(first, first + 3000):
            try:
                image.seek(i)
            except EOFError:
                return
            end_ms += max(1, int(image.info.get("duration", 0) or 100))
            target = None
            while (start + count / fps) * 1000 < end_ms:
                if target is None:
                    target = _fit(image)
                yield target
                count += 1
                if count == frames:
                    return
        raise ValueError("动画超过单次解码范围，请先裁剪到要测试的片段")


def _test_pattern(frames):
    """Five lanes, alternate directions, common dwell; white margin is a reference."""
    for i in range(frames):
        im = Image.new("RGB", (SIZE, SIZE), RGB[0])
        pen = ImageDraw.Draw(im)
        x = round(14 + min(i, max(0, frames - 19), 63) * 2)
        for j, c in enumerate("KRYBG"):
            left = 154 - x if j % 2 else x
            top = 15 + j * 45
            pen.rounded_rectangle((left, top, left + 85, top + 29), radius=9,
                                  fill=RGB[COLORS.index(c)])
        yield im


def _phase_chart(frames):
    """Three age columns, with a shared switch after scan 18 and a blue reference."""
    for i in range(frames):
        im = Image.new("RGB", (SIZE, SIZE), RGB[0])
        pen = ImageDraw.Draw(im)
        for col, age in enumerate((4, 9, 14)):
            x = 16 + col * 72
            for row, after in enumerate((4, 0)):
                y = 16 + row * 80
                target = after if i >= 18 else 2 if i >= 18 - age else 0
                pen.rectangle((x, y, x+63, y+63), fill=RGB[target])
        if i >= 18:
            pen.rectangle((16, 176, 79, 223), fill=RGB[4])
        yield im


def _palette(colors):
    image = Image.new("P", (1, 1))
    image.putpalette(bytes(channel for rgb in colors for channel in rgb))
    return image


def _png(indices, dim, palette):
    im = Image.frombytes("P", (dim, dim), indices)
    im.putpalette(palette.getpalette())
    buff = io.BytesIO()
    if dim != SIZE:
        im = im.resize((SIZE, SIZE), NEAREST)
    im.save(buff, format="PNG", bits=4)
    return "data:image/png;base64," + base64.b64encode(buff.getvalue()).decode("ascii")


def _machine(form, exit_tracks):
    """Precompute (last state, new target) -> (action, next state).

    A nonwhite colour always exits before another colour is formed. New requests
    during an in-flight action are coalesced at the next complete boundary.
    'Settled' means command-complete only; the panel may still carry residuals.
    """
    states = [(i, "") for i in range(len(COLORS))]
    transitions = []
    for dest, remaining in states:  # intern reachable states until closure
        row = []
        for target in range(len(COLORS)):
            next_color, seq = dest, remaining
            if not seq:
                if target == dest:
                    seq = "3"
                elif dest:
                    next_color, seq = 0, exit_tracks[COLORS[dest]]
                else:
                    next_color, seq = target, form[COLORS[target]]
            next_state = (next_color, seq[1:])
            if next_state not in states:
                states.append(next_state)
            row.append((int(seq[0]), states.index(next_state), None))
        transitions.append(row)
    if len(states) > 256:
        raise ValueError("相位状态超过单字节索引的容量")
    return transitions


def _encode_plane(plane):
    """Equivalent to dw.encode_raster(0, rows) for compiler-owned binary slots.

    The bounded runs can cross row boundaries. Dense content switches to raw at
    exactly the DW2 byte threshold, without building the rest of a losing RLE.
    """
    out = bytearray(b"\x00\xfe\x00\x00")
    for run in RUNS.finditer(plane):
        n = run.end() - run.start()
        out.append((min(31, n - 1) << 3) | plane[run.start()])
        if n >= 32:
            out.append(n - 32)
        if len(out) >= RAW_SIZE + 2:
            break
    else:
        out[2:4] = (len(out) - 4).to_bytes(2, "little")
        return bytes(out)
    out = bytearray(b"\x00\xff")
    for at in range(0, PIXELS, 8):
        a, b, c, d, e, f, g, h = plane[at:at+8]
        out.append(a | (b << 3) | ((c & 3) << 6))
        out.append((c >> 2) | (d << 1) | (e << 4) | ((f & 1) << 7))
        out.append((f >> 1) | (g << 2) | (h << 5))
    return bytes(out)


def _wire_bank(wire):
    """Return only the active logical pairs actually stored in this DW2 header."""
    if (len(wire) < len(HEADER) or wire[:5] != HEADER[:5] or wire[6] != 2
            or not 1 <= wire[5] <= 210):
        raise ValueError("动画包头与波形表不匹配")
    slots = []
    for slot in range(8):
        pair = wire[7 + 2*slot:9 + 2*slot]
        if pair not in (bytes(2), bytes(dw.LEVELS.index(v) for v in SLOTS[slot].split("·"))):
            raise ValueError("动作槽的逻辑电平不匹配")
        slots.append([[dw.LEVELS[v], 1] for v in pair])
    return {"align": "end", "slots":slots}


def _decoded_planes(wire, with_bank=False):
    """Yield one numeric slot plane at a time only when exporting a project."""
    header = HEADER
    _wire_bank(wire)
    pos = len(header)
    for _ in range(wire[5]):
        if pos + 2 > len(wire) or wire[pos] >= header[4]:
            raise ValueError("动画位面缺失或波形表索引错误")
        bank = wire[pos]
        kind = wire[pos + 1]
        pos += 2
        plane = bytearray()
        if kind == 254:
            end = pos + 2 + int.from_bytes(wire[pos:pos+2], "little")
            if end > len(wire):
                raise ValueError("压缩位面数据不完整")
            pos += 2
            while pos < end:
                token = wire[pos]
                pos += 1
                count = 1 + (token >> 3)
                if count == 32:
                    if pos == end:
                        raise ValueError("压缩位面缺少游程长度")
                    count += wire[pos]
                    pos += 1
                if count + len(plane) > PIXELS:
                    raise ValueError("压缩位面越界")
                plane.extend(bytes((token & 7,)) * count)
        elif kind == 255 and pos + RAW_SIZE <= len(wire):
            for at in range(pos, pos + RAW_SIZE, 3):
                a, b, c = wire[at:at+3]
                plane.extend((a & 7, (a >> 3) & 7, (a >> 6) | ((b & 1) << 2),
                              (b >> 1) & 7, (b >> 4) & 7, (b >> 7) | ((c & 3) << 1),
                              (c >> 2) & 7, c >> 5))
            pos += RAW_SIZE
        else:
            raise ValueError("动画包位面格式错误")
        if len(plane) != PIXELS:
            raise ValueError("动画包位面尺寸错误")
        yield (bank, plane) if with_bank else plane
    if pos != len(wire):
        raise ValueError("动画包尾部有多余数据")


class _Compiler:
    def __init__(self, block, profile=None):
        self.profile = cfg = profiles.resolve(profile)
        self.steps = _machine(cfg["form"], cfg["exit"])
        self.used = set()
        self.dim = SIZE // block
        self.weight = block ** 2
        self.white = bytes(self.dim ** 2)
        self.state = bytearray(self.white)
        self.header = HEADER
        self.palette = _palette(RGB)
        self.actions = _palette(SLOT_RGB)
        self.previews, self.action_previews = [], []
        self.wires, self.packets = [], []
        self.packet = bytearray(self.header)
        self.previous_target = self.previous_slots = None
        self.last_plane = self.last_packed = None
        self.action_hash = sha256()
        self.delayed = []
        self.schedule_targets = [] if "schedule" in cfg else None

    def quantize(self, image):
        small = image if self.dim == SIZE else image.resize((self.dim, self.dim), Image.Resampling.BOX)
        return small.quantize(palette=self.palette, dither=Image.Dither.NONE).tobytes()

    def flush(self):
        if not self.packet[5]:
            return
        wire = bytes(self.packet)
        self.wires.append(wire)
        self.packet = bytearray(self.header)

    def add(self, target):
        state = self.state
        steps = self.steps
        lag = 0
        if state == target:
            indices = b"\x03" * len(target)
        else:
            slots = bytearray(len(target))
            for i, (s, color) in enumerate(zip(state, target)):
                slots[i], state[i], _ = steps[s][color]
                lag += state[i] != color
            indices = bytes(slots)
        self.emit(target, indices, lag)

    def emit(self, target, indices, lag, bank=0):
        self.delayed.append(lag * self.weight)
        if self.schedule_targets is not None:
            physical = (target if self.dim == SIZE else
                        Image.frombytes("L", (self.dim, self.dim), target)
                        .resize((SIZE, SIZE), NEAREST).tobytes())
            self.schedule_targets.append(physical)
        # Only cache the previous frame. Repeated HOLDs share immutable PNGs.
        self.previews.append(self.previews[-1] if target == self.previous_target else
                             _png(target, self.dim, self.palette))
        self.previous_target = target
        if indices == self.previous_slots:
            self.action_previews.append(self.action_previews[-1])
        else:
            self.previous_slots = indices
            self.used.update(indices)
            self.last_plane = (indices if self.dim == SIZE else
                               Image.frombytes("L", (self.dim, self.dim), indices)
                               .resize((SIZE, SIZE), NEAREST).tobytes())
            self.last_packed = _encode_plane(self.last_plane)
            self.action_previews.append(_png(self.last_plane, SIZE, self.actions))
        self.action_hash.update(self.last_plane)
        if len(self.packet) + len(self.last_packed) > PACKET_LIMIT or self.packet[5] >= 210:
            self.flush()
        offset = len(self.packet)
        self.packet.extend(self.last_packed)
        self.packet[offset] = bank
        self.packet[5] += 1

    def drain(self, target):
        # Complete pending commands for the final target.
        for _ in range(3 * profiles.MAX_TRACK + 6):
            if self.state == target:
                return
            self.add(target)
        raise ValueError("动作队列未能在单次显影和退场预算内结束")

    def result(self, count, finish, fps, cleanup, block):
        warnings = []
        self.flush()
        total = sum(map(len, self.wires))
        n, scans = len(self.wires), len(self.previews)
        preview = self.profile["previewOnly"] or not self.used.difference({3})
        # DSTREAM requires identical tables in all packets. Fill only slots
        # used anywhere in the user sequence. Preview tables remain all-zero.
        slots = [v if not preview and i in self.used else "0·0" for i,v in enumerate(SLOTS)]
        table = bytes(dw.LEVELS.index(level) for duo in slots for level in duo.split("·"))
        for idx, original in enumerate(self.wires):
            wire = original[:7]+table+original[len(HEADER):]
            self.wires[idx] = wire
            self.packets.append({"index": idx+1, "scans": wire[5], "bytes": len(wire),
                                 "fnv": f"{dw.fnv(wire):08x}", "sha256": sha256(wire).hexdigest()})
        streamable = not preview and n <= SEGMENT_LIMIT
        if preview:
            warnings.append("全保持预演，未产生有效驱动。")
        elif not streamable:
            warnings.append(f"共 {n} 包，超过单次连续执行的 16 包上限。请缩短片段或增大分块。")
        elif any(p["scans"] < 6 for p in self.packets[1:-1]):
            warnings.append("中间分包较短，USB 预取可能超时。建议增大分块。")
        if fps != 27:
            warnings.append("采样帧率只决定素材的取帧间隔，实际每扫速度由 H2 决定。")
        if not preview:
            warnings.append("用户轨迹未经光学验证。")
        wire_hash = sha256()
        for wire in self.wires:
            wire_hash.update(wire)
        return {"wires": self.wires, "previews": self.previews,
                "action_previews": self.action_previews,
                "summary": {"scans": scans, "contentFrames": count, "finishScans": finish,
                            "eraseScans": scans - count - finish, "cleanup": cleanup,
                            "sampleFps": fps, "block": block, "bytes": total, "segments": n,
                            "streamable": streamable, "warnings": warnings, "packets": self.packets,
                            "slots": slots, "slotRGB": SLOT_RGB, "palette": dict(zip(COLORS, RGB)),
                            "form": self.profile["form"].copy(), "exit": self.profile["exit"].copy(),
                            "profile": self.profile, "previewOnly": preview,
                            "pendingPixels": self.delayed,
                            "wireSha256": wire_hash.hexdigest(),
                            "planeSha256": self.action_hash.hexdigest(), "opticalVerified": False}}


def build(source=None, *, block=4, frames=54, start=0.0, fps=27, cleanup=True,
          profile=profiles.DEFAULT, recovery=None, pattern="lanes"):
    """Compile a local video, GIF, single picture, ordered picture paths or built-in target."""
    if type(block) is not int or block not in (1, 2, 4, 8):
        raise ValueError("像素分块可选 1、2、4 或 8")
    if type(frames) is not int or not 1 <= frames <= 210:
        raise ValueError("素材帧数上限须为 1–210 的整数")
    if type(fps) is not int or not 1 <= fps <= 120:
        raise ValueError("采样帧率须为 1–120 的整数")
    if type(start) not in (int, float) or not 0 <= start <= 86400 or not math.isfinite(start):
        raise ValueError("素材起始秒数无效")
    if type(cleanup) is not bool:
        raise ValueError("退白选项须为布尔值")
    if pattern not in ("lanes", "phase"):
        raise ValueError("只支持 lanes 或 phase。")
    if source is None and pattern == "phase" and frames < 19:
        raise ValueError("相位对照至少需 19 帧，以包含第 18 扫后的换色")
    compiler = _Compiler(block, profiles.resolve(profile, recovery))
    generator = _phase_chart if pattern == "phase" else _test_pattern
    if source is not None:
        inputs = _pictures(source, frames, fps, start)
    else:
        inputs = generator(frames)
    try:
        for image in inputs:
            target = compiler.quantize(image)
            compiler.add(target)
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("素材无法读取或尺寸过大") from exc
    count = len(compiler.previews)
    if not count:
        raise ValueError("所选时段内没有可用图像")
    compiler.drain(target)
    finish = len(compiler.previews) - count
    if cleanup:
        compiler.drain(compiler.white)
    result = compiler.result(count, finish, fps, cleanup, block)
    if compiler.schedule_targets is not None:
        result = motion_schedule.apply(compiler, result, compiler.schedule_targets, count, finish,
                                       fps, cleanup, block, COLORS, SIZE, _decoded_planes)
    info = result["summary"]
    info["pattern"] = pattern if source is None else "media"
    return result


def export_zip(result):
    """Portable packets, complete project JSON, both preview layers, and timing metadata."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        summary = result["summary"]
        if summary["segments"] != len(result["wires"]):
            raise ValueError("分包清单与编译工程不匹配")
        archive.writestr("manifest.json", json.dumps(summary, ensure_ascii=False, indent=2))
        archive.writestr("profile.json", profiles.dumps(summary["profile"]))
        for i, wire in enumerate(result["wires"], 1):
            if sha256(wire).hexdigest() != summary["packets"][i-1]["sha256"]:
                raise ValueError("编译后位面发生变化，请重新生成")
            archive.writestr(f"packets/{i:02d}.dw2", wire)
            with archive.open(f"projects/{i:02d}.json", "w") as project:
                banks = [_wire_bank(wire)]
                project.write(b'{"pll":7,"banks":' + json.dumps(banks, separators=(",", ":")).encode() +
                              b',"frames":[')
                for index, (bank, plane) in enumerate(_decoded_planes(wire, with_bank=True)):
                    digits = plane.translate(ASCII_SLOTS)
                    project.write((b',' if index else b'') + b'{"bank":%d,"pixels":["' % bank)
                    project.write(b'","'.join(digits[j:j+SIZE] for j in range(0, PIXELS, SIZE)))
                    project.write(b'"]}')
                project.write(b']}')
        for layer, folder in (("previews", "targets"), ("action_previews", "slot-maps")):
            for i, png in enumerate(result[layer], 1):
                archive.writestr(f"{folder}/{i:03d}.png", base64.b64decode(png.split(",", 1)[1]))
    return buffer.getvalue()
