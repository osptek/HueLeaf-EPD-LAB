"""HueLeaf EPD Lab • camera-relative colour and USB rear-camera acquisition.

Coordinates use the physical panel's top left, right, bottom right and bottom left
in that order.  Host timestamps are perf_counter_ns at USB receive, not exposure.
The analysis functions have no dependency on a connected device or on PyAV.
"""
from __future__ import annotations

import atexit
import base64
from bisect import bisect_left
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import queue
import shutil
import re
import secrets
import socket
from statistics import median
import struct
import subprocess
import threading
import time

from PIL import Image, ImageOps, ImageStat


def _number(x, title="坐标"):
    if type(x) not in (int, float) or not math.isfinite(x):
        raise ValueError(f"{title}需为有限数字")
    return x


def _rgb_lab(rgb, gains=(1., 1., 1.)):
    """Approximate sRGB/D65. Gains, if any, are in linear-light space."""
    r, g, b = (_linear(c) * k for c, k in zip(rgb, gains))
    def f(x):
        return x ** (1/3) if x > (6/29)**3 else (841/108) * x + 4/29
    x = f((.4124564*r + .3575761*g + .1804375*b) / .95047)
    y = f(.2126729*r + .7151522*g + .0721750*b)
    z = f((.0193339*r + .1191920*g + .9503041*b) / 1.08883)
    return 116*y - 16, 500*(x-y), 200*(y-z)


def _linear(c):
    v = c / 255
    return v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4


def _photo(image):
    if isinstance(image, Image.Image):
        return ImageOps.exif_transpose(image).convert("RGB")
    with Image.open(image) as src:
        if src.width * src.height > 48_000_000:
            raise ValueError("单张照片上限为 4800 万像素")
        return ImageOps.exif_transpose(src).convert("RGB")


def _perspective(points, size, samples=480):
    """Exact square-to-quadrilateral homography in Pillow output→input form."""
    if isinstance(points, (list, tuple)) and len(points) == 8:
        points = list(zip(points[::2], points[1::2]))
    if (not isinstance(points, (list, tuple)) or len(points) != 4 or
            any(not isinstance(p, (list, tuple)) or len(p) != 2 for p in points)):
        raise ValueError("请依次选屏幕左上、右上、右下、左下四角")
    w, h = size
    for x, y in points:
        if not 0 <= _number(x) <= w or not 0 <= _number(y) <= h:
            raise ValueError("屏幕角点超出照片范围")
    edges = [(b[0]-a[0], b[1]-a[1]) for a, b in zip(points, points[1:]+points[:1])]
    side = min(math.hypot(*v) for v in edges)
    if side < 12 or any(ax*by-ay*bx < 40 for (ax, ay), (bx, by) in zip(edges, edges[1:]+edges[:1])):
        raise ValueError("角点过近、顺序错误或四边形不凸，请按左上、右上、右下、左下重选")
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = points
    dx, dy = x0-x1+x2-x3, y0-y1+y2-y3
    det = (x1-x2)*(y3-y2) - (x3-x2)*(y1-y2)
    g = (dx*(y3-y2) - (x3-x2)*dy) / det
    h = ((x1-x2)*dy - dx*(y1-y2)) / det
    if min(1+g, 1+h, 1+g+h) <= 1e-5:
        raise ValueError("透视过强，请重新取景")
    matrix = ((x1*(1+g)-x0)/samples, (x3*(1+h)-x0)/samples, x0,
              (y1*(1+g)-y0)/samples, (y3*(1+h)-y0)/samples, y0,
              g/samples, h/samples)
    return matrix, side


def _box(item, default_name):
    if isinstance(item, dict):
        name = str(item.get("name", default_name))[:80]
        xywh = [item.get(k) for k in ("x", "y", "w", "h")]
    elif isinstance(item, (tuple, list)) and len(item) == 4:
        name, xywh = default_name, item
    else:
        raise ValueError("区域需要 [x,y,w,h] 或含这四个字段的对象")
    x, y, w, h = [_number(v) for v in xywh]
    if min(w, h) < 1 or min(x, y) < 0 or x+w > 240 or y+h > 240:
        raise ValueError(f"{name} 区域需在 240×240 有效区内，宽高至少为 1")
    return name, [x, y, w, h]


def _sample(im, box, side):
    x, y, w, h = box
    # The rectified raster is 2× nominal panel size. Drop the outer one eighth
    # to limit mixed pixels along the border of a tile.
    xl, yl = round(2*x), round(2*y)
    xr, yr = round(2*(x+w)), round(2*(y+h))
    ix, iy = int((xr-xl)/8), int((yr-yl)/8)
    tile = im.crop((xl+ix, yl+iy, xr-ix, yr-iy))
    hist = tile.histogram()
    stats = ImageStat.Stat(hist)
    rgb = stats.median
    clip = max(sum(hist[i:i+3])+sum(hist[i+253:i+256]) for i in (0,256,512)) / stats.count[0]
    warnings = []
    if clip > .05:
        warnings.append("局部通道接近饱和或压黑")
    if max(stats.stddev) > 12:
        warnings.append("区域内亮度或颜色不均")
    if min(w, h)*side/240 < 6:
        warnings.append("采样区在原图中过小")
    return rgb, warnings


def _rounded(v):
    return [round(c, 3) for c in v]


def measure(image, corners, regions, white=None, reference=None, *, palette=None):
    """Measure panel rectangles against same-position whites and/or a witness.

    With both references supplied, remove common illumination changes first by
    matching the stable witness in each linear colour channel.  Never infer
    residuals without an observed white.  Signed dL, da and db use sample−white.
    """
    if not isinstance(regions, (list, tuple)) or not 1 <= len(regions) <= 1024:
        raise ValueError("请选择 1–1024 个采样区域")
    source = _photo(image)
    matrix, side = _perspective(corners, source.size)

    def rectify(im):
        if im.size != source.size:
            raise ValueError("白底照片与本次照片分辨率不一致，需同一机位、同一缩放")
        return im.transform((480,480), Image.Transform.PERSPECTIVE, matrix,
                            resample=Image.Resampling.BILINEAR)

    test = rectify(source)
    base = rectify(_photo(white)) if white is not None else None
    warnings = []
    if side < 240:
        warnings.append("屏幕短边低于 240 个相机像素，仅宜比较大块区域")
    elif side < 720:
        warnings.append("屏幕短边低于 720 个相机像素，请留意细小区域混色")
    gains = (1., 1., 1.)
    reference_rgb = ref_before = None
    if reference is not None:
        _, ref = _box(reference, "邻白")
        reference_rgb, problems = _sample(test, ref, side)
        warnings.extend("邻白" + t for t in problems)
        if min(reference_rgb) < 24:
            raise ValueError("邻白区域过暗，请选择未经驱动的白色区域")
        if base is not None:
            ref_before, problems = _sample(base, ref, side)
            warnings.extend("基准邻白" + t for t in problems)
            if min(ref_before) < 24:
                raise ValueError("基准邻白过暗，请核对机位及屏幕位置")
            gains = tuple(_linear(a)/_linear(b) for a,b in zip(ref_before,reference_rgb))
            if max(abs(1-x) for x in gains) > .12:
                warnings.append("邻白曝光或色温漂移明显，建议锁定相机后重拍")
    elif base is None:
        warnings.append("未提供白底或邻白，无法估计残影")
    else:
        warnings.append("未给定邻白，无法扣除曝光与白平衡漂移")
    rows = []
    patches = palette["patches"] if palette else []
    for i, region in enumerate(regions, 1):
        name, box = _box(region, str(i))
        rgb, problems = _sample(test, box, side)
        lab = _rgb_lab(rgb, gains)
        if base is None:
            baseline = reference_rgb
        else:
            baseline, problems_base = _sample(base, box, side)
            problems.extend("白底" + p for p in problems_base)
            if min(baseline) < 24:
                problems.append("白底过暗，需检查基准照片")
        row = dict(name=name, region=box, rgb=rgb, lab=_rounded(lab), white=baseline,
                   delta=None, dL=None, da=None, db=None, dE=None, dark=None,
                   yellow=None, warnings=problems)
        if baseline is not None:
            difference = [a-b for a,b in zip(lab, _rgb_lab(baseline))]
            dL, da, db = _rounded(difference)
            row.update(delta=[dL,da,db], dL=dL, da=da, db=db,
                       dE=round(math.hypot(*difference),3), dark=max(0.,-dL), yellow=max(0.,db))
        if patches:
            values = [(math.dist(lab,p["lab"]),p["name"]) for p in patches]
            best, label = min(values)
            row.update(nearest=label, nearestDE=round(best,3))
        rows.append(row)
    return dict(rows=rows, warnings=warnings, referenceRGB=reference_rgb, referenceBefore=ref_before,
                gain=_rounded(gains), space="camera-relative sRGB D65 / ΔE76",
                mode="white+witness" if base and reference is not None else
                     "white" if base else "witness" if reference is not None else "raw",
                width=source.width, height=source.height, minSide=round(side,1))


def palette(image, corners, regions):
    """Make a measured six-patch reference, retaining each region's physical label."""
    if not isinstance(regions, (list,tuple)) or len(regions) != 6:
        raise ValueError("请按已知色块顺序提供六个参照区域")
    sample = measure(image, corners, regions)
    patches = [{k:r[k] for k in ("name","region","rgb","lab","warnings")} for r in sample["rows"]]
    if len({r["name"] for r in patches}) != 6:
        raise ValueError("六个颜色名称需要各不相同")
    warnings = [t for t in sample["warnings"] if not t.startswith("未提供白底")]
    sep = min(math.dist(a["lab"],b["lab"]) for i,a in enumerate(patches) for b in patches[:i])
    if sep < 5:
        warnings.append("至少两块参照色接近，需复核分色")
    return dict(space=sample["space"], patches=patches, minSeparation=round(sep,3), warnings=warnings)


def trace(folder, corners, regions, reference, run, steps, cycles, formed_step=None,
          exit_step=None, latency_ms=0, white=None):
    """Sample the end of two scans in every cycle from an indexed acquisition.

    Estimate a common host-time axis by fitting a constant offset to stream PTS
    and USB receipt times. This suppresses arrival jitter but cannot establish
    the absolute exposure-to-host delay. Never replace a missing point by the
    closest available frame if it is more than ¾ nominal frame period away.
    """
    if any(type(n) is not int or n < 1 for n in (steps, cycles)) or steps*cycles > 3360:
        raise ValueError("请核对循环数与每轮扫描数")
    formed = (steps+1)//2 if formed_step is None else formed_step
    end = steps if exit_step is None else exit_step
    if not all(type(n) is int and 1 <= n <= steps for n in (formed,end)):
        raise ValueError("显影和退场取样点应在每轮第 1 扫至末扫内")
    if formed > end:
        raise ValueError("显影采样不能晚于退场采样")
    if abs(_number(latency_ms,"相机延时")) > 5000:
        raise ValueError("相机延时需在 ±5000 ms 内")
    if reference is None and white is None:
        raise ValueError("分析残影需要邻白参照或同机位白底照片")
    first = run.get("poweredHostNs")
    timing = run.get("timing", [])
    if type(first) is not int or first <= 0 or len(timing) != steps*cycles:
        raise ValueError("缺少驱动开始时间或完整扫描记录")
    ends = []
    for i,t in enumerate(timing,1):
        start, duration = t.get("start_us"), t.get("elapsed_us")
        if (t.get("scan",i) != i or type(start) is not int or type(duration) is not int
                or start < 0 or duration <= 0 or (ends and start+duration <= ends[-1])):
            raise ValueError(f"第 {i} 扫时序缺失或错序")
        ends.append(start+duration)
    path = Path(folder)
    frames = []
    with (path/"index.jsonl").open(encoding="utf-8") as src:
        for line in src:
            item = json.loads(line)
            if (not re.fullmatch(r"[0-9]{6}\.jpg", item.get("file","")) or
                    type(item.get("received_ns")) is not int or type(item.get("pts_us")) is not int or
                    (frames and item["pts_us"] <= frames[-1]["pts_us"])):
                raise ValueError("相机索引格式或时间顺序异常")
            frames.append(item)
    if len(frames) < 2:
        raise ValueError("相机时序样本不足两帧，无法估计采样时刻")
    offsets = [f["received_ns"] - 1000*f["pts_us"] for f in frames]
    offset = round(median(offsets))
    instants = [1000*f["pts_us"] + offset for f in frames]
    gaps = [b-a for a,b in zip(instants,instants[1:])]
    period = median(gaps)
    jitter = sorted(abs(t-offset) for t in offsets)[int((len(offsets)-1)*.95)]
    warnings = ["按相机 PTS 和主机收包时间估算，未独立校准曝光与 USB 延时，不能认定逐扫显色"]
    if max(gaps) > 1.5*period:
        warnings.append("相机时间戳存在跳帧，缺失的采样点保留为空")
    if jitter > period*.5:
        warnings.append("相机传输时延波动较大")
    if period > median(t["elapsed_us"] for t in timing)*1000:
        warnings.append("相机采样速度低于板端扫描速度")
    if formed == end:
        warnings.append("显影与退场选择了同一扫描时刻")
    blank = _photo(white) if white is not None else None
    used = set()
    missing = 0
    cached = {}

    def point(scan):
        nonlocal missing
        target = first + ends[scan-1]*1000 + round(latency_ms*1e6)
        idx = bisect_left(instants,target)
        if idx and (idx == len(instants) or instants[idx]-target >= target-instants[idx-1]):
            idx -= 1
        delta = instants[idx]-target
        file = frames[idx]["file"]
        frame_path = path/file
        if abs(delta) > min(.75*period, 75_000_000) or not frame_path.is_file():
            missing += 1
            return None, None, [{} for _ in regions]
        if frame_path.resolve().parent != path.resolve():
            raise ValueError("相机索引不应指向实验目录外")
        if idx not in cached:
            probe = measure(frame_path,corners,regions,white=blank,reference=reference)
            warnings.extend(probe["warnings"])
            cached.clear()
            cached[idx] = probe["rows"]
        used.add(idx)
        return file,round(delta/1e6,3),cached[idx]

    rows = []
    keys = ("dL","da","db","dE","dark","yellow")
    for i in range(cycles):
        a,b = i*steps + formed, i*steps + end
        file1,err1,set1 = point(a)
        file2,err2,set2 = point(b)
        for j,(shown,cleared) in enumerate(zip(set1,set2)):
            issues = list(shown.get("warnings",[])) + list(cleared.get("warnings",[]))
            if not file1 or not file2:
                issues.append("对应时间窗无有效帧")
            elif file1 == file2:
                issues.append("两个采样点落在同一帧")
            rows.append(dict(name=_box(regions[j],str(j+1))[0], cycle=i+1,
                             formedScan=a, exitScan=b, formedFile=file1, exitFile=file2,
                             formedErrorMs=err1, exitErrorMs=err2,
                             formedDark=shown.get("dark"), formedDE=shown.get("dE"),
                             formedDL=shown.get("dL"), formedDa=shown.get("da"),
                             formedDb=shown.get("db"), formedYellow=shown.get("yellow"),
                             warnings=list(dict.fromkeys(issues)), **{k:cleared.get(k) for k in keys}))
    if missing:
        warnings.append(f"缺少 {missing} 个取样点，不做插值")
    summary = []
    for i in range(len(regions)):
        series = rows[i::len(regions)]
        old,new = series[0],series[-1]
        def drift(key):
            if old[key] is not None and new[key] is not None and cycles > 1:
                return round(new[key]-old[key],3)
            return None
        summary.append(dict(name=new["name"], formedDark=new["formedDark"], formedDE=new["formedDE"],
                            darkDrift=drift("dark"), yellowDrift=drift("yellow"),
                            validCycles=sum(r["dE"] is not None and r["formedDE"] is not None for r in series),
                            **{k:new[k] for k in keys}))
    return dict(rows=rows, summary=summary, steps=steps, cycles=cycles,
                formedStep=formed, exitStep=end, latencyMs=latency_ms, usedFrames=len(used),
                frameIntervalMs=round(period/1e6,3), maxGapMs=round(max(gaps)/1e6,3),
                jitterP95Ms=round(jitter/1e6,3), missingPoints=missing,
                warnings=list(dict.fromkeys(warnings)))


# Users may install their own camera tools. Never scan PATH or connect on import.
def _tools():
    root = Path(__file__).resolve().parent / "camera"
    local = os.environ.get("HUELEAF_CE_CAMERA")
    if local:
        if not Path(local).is_absolute() or local.replace("\\", "/").startswith("//"):
            raise ValueError("HUELEAF_CE_CAMERA 应指向本机绝对路径")
        root = Path(local)
    if root.resolve() != root:
        raise ValueError("请使用摄像工具的真实目录")
    exe = root / "adb.exe"
    server = root / "scrcpy-server"
    if exe.resolve() != exe or server.resolve() != server:
        raise ValueError("摄像工具文件不能重定向")
    return root, str(exe) if exe.is_file() else None, server


def _av():
    try:
        return importlib.import_module("av")
    except ImportError as exc:
        raise RuntimeError("USB 后摄需要安装可选依赖 PyAV") from exc


def _run(command, timeout=6):
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                                timeout=timeout, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("ADB 应答超时，请检查数据线与手机授权") from exc
    if result.returncode:
        raise RuntimeError("ADB 执行失败，" + (result.stderr or result.stdout).strip()[:240])
    return result.stdout.strip()


def devices():
    """Restrict selection to local ADB USB handsets. Never auto-pair or start Wi-Fi ADB."""
    _, adb, server = _tools()
    result = dict(adb=adb, devices=[], backend="scrcpy 5.0.1", server=server.is_file())
    if not adb:
        result["error"] = "找不到 adb，请检查 HUELEAF_CE_CAMERA"
        return result
    for key in ("ADB_SERVER_SOCKET","ANDROID_ADB_SERVER_ADDRESS"):
        if os.environ.get(key):
            result["error"] = "请移除自定义 ADB 服务器设置，实验室仅连接本机 USB"
            return result
    try:
        lines = _run([adb, "devices", "-l"], timeout=10).splitlines()
    except (OSError, RuntimeError) as exc:
        result["error"] = str(exc)
        return result
    for line in lines:
        tokens = line.strip().split()
        if len(tokens) < 2 or tokens[1] not in {"device","unauthorized","offline","recovery","sideload"}:
            continue
        serial = tokens[0]
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", serial) or serial.startswith("emulator-"):
            continue
        model = next((s[6:] for s in tokens if s.startswith("model:")), "")
        result["devices"].append({"serial":serial, "state":tokens[1], "model":model})
    return result


def _select(serial):
    info = devices()
    if info.get("error"):
        raise RuntimeError(info["error"])
    opts = [x for x in info["devices"] if not serial or x["serial"] == serial]
    if not opts:
        raise RuntimeError("未找到 USB 手机，请检查数据线和 USB 调试")
    if len(opts) != 1:
        raise ValueError("连接了多台手机，请指定设备序列号")
    if opts[0]["state"] != "device":
        raise RuntimeError("ADB 未就绪，请解锁手机确认此电脑的调试授权")
    return info["adb"], opts[0]["serial"]


# Audited camera bridge. With this version, cleanup=false prevents the Java
# helper from unlinking its own jar. Retain one file for reuse, even at exit.
_SERVER_HASH = "764eb6f79811d5211fe9df341120882ba9994c7a61b897d7bf3fb662e53bc536"
_BRIDGE = "/data/local/tmp/hueleaf-community-camera-" + _SERVER_HASH[:16] + ".jar"


def _bridge(device, server):
    data = server.read_bytes()
    if hashlib.sha256(data).hexdigest() != _SERVER_HASH:
        raise RuntimeError("本机后摄桥与已核对的 scrcpy 5.0.1 不一致，未启动")
    # Fixed command and path, no request data. Do not inspect other phone files.
    def inspect(path):
        check = (f"if [ -L {path} ]; then echo unsupported; "
                 f"elif [ -f {path} ]; then sha256sum {path}; "
                 f"elif [ -e {path} ]; then echo unsupported; else echo absent; fi")
        return _run([*device,"shell","-T",check])
    remote = _BRIDGE
    state = inspect(remote)
    # Windows adb can interpret a binary 0x1a as EOF. Leave the known
    # truncated prefix untouched. Unknown conflicts must still fail closed.
    eof = data.find(b"\x1a")
    if eof > 0 and state.split() == [hashlib.sha256(data[:eof]).hexdigest(),remote]:
        remote = _BRIDGE[:-4] + "-b64.jar"
        state = inspect(remote)
    if state == "absent":
        # Android mksh noclobber keeps concurrent launches from replacing files.
        # Transfer directly using stdin, without adb push (which can overwrite).
        proc = subprocess.run([*device,"shell","-T",f"set -C && base64 -d > {remote}"],
                              input=base64.b64encode(data),capture_output=True,timeout=20,
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        state = inspect(remote)
        if proc.returncode and state == "absent":
            raise RuntimeError("未能创建相机桥，请检查手机的 USB 调试权限")
    if state.split() != [_SERVER_HASH,remote]:
        raise RuntimeError("手机的相机桥路径被占用或校验未通过，未覆盖任何文件")
    return remote


def archive_capacity(fps, available=None):
    """Lazy YUV buffering. A larger queue is permitted only at 60 fps."""
    if fps < 60:
        return 80
    if available is None:
        try:
            if os.name == 'nt':
                import ctypes
                class Snapshot(ctypes.Structure):
                    _fields_ = [('length',ctypes.c_uint32),('load',ctypes.c_uint32),
                                ('total',ctypes.c_uint64),('available',ctypes.c_uint64),
                                ('tail',ctypes.c_uint64 * 5)]
                state=Snapshot()
                state.length=ctypes.sizeof(state)
                if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
                    return 80
                available=state.available
            else:
                available=os.sysconf('SC_AVPHYS_PAGES')*os.sysconf('SC_PAGE_SIZE')
        except (AttributeError,OSError,ValueError):
            return 80
    # Budget 4 MiB per decoded frame. Increase the old 80 slots only when
    # 1/8 of available host RAM can cover the expanded queue.
    return max(80,min(384,int(available)//(32*1024**2)))


class _Archive:
    """One bounded producer/consumer handoff. Never silently backfill lost frames."""
    def __init__(self, target, av, fps=30):
        self.root = Path(target)
        self.root.mkdir(parents=True, exist_ok=True)
        if any(self.root.iterdir()):
            raise ValueError("录制需要空目录，已有实验不会被覆盖")
        self.av = av
        self.jobs = queue.Queue(maxsize=archive_capacity(fps))
        self.max_queued = 0
        self.closed = threading.Event()
        self.count = self.dropped = self.peak_gap = 0
        self.prev_pts = self.first_pts = None
        self.error = None
        self.started_ns = time.perf_counter_ns()
        self.stopped_ns = None
        self.thread = threading.Thread(target=self._write, daemon=True, name="hueleaf-jpeg")
        self.thread.start()

    def offer(self, frame, timing):
        if self.error or self.closed.is_set():
            return
        try:
            self.jobs.put_nowait((frame, timing))
            self.max_queued=max(self.max_queued,self.jobs.qsize())
        except queue.Full:
            self.dropped += 1

    def _write(self):
        try:
            from fractions import Fraction
            jpeg = self.av.CodecContext.create("mjpeg","w")
            jpeg.width, jpeg.height, jpeg.pix_fmt = 1920, 1080, "yuvj420p"
            jpeg.time_base = Fraction(1, 60)
            jpeg.options = {"qmin":"3","qmax":"3"}
            with (self.root/"index.jsonl").open("x", encoding="utf-8") as index:
                while not self.closed.is_set() or not self.jobs.empty():
                    try:
                        frame, timing = self.jobs.get(timeout=.08)
                    except queue.Empty:
                        continue
                    if self.count % 120 == 0 and shutil.disk_usage(self.root).free < 128*1024*1024:
                        raise OSError("磁盘剩余空间不足 128 MiB，已停止录制")
                    converted = frame.reformat(format="yuvj420p")
                    # The camera decoder emits microsecond PTS. Assign both fields
                    # together or the encoder rounds adjacent small indices to 0.
                    converted.time_base = jpeg.time_base
                    converted.pts = self.count
                    data = bytes(jpeg.encode(converted)[0])
                    file = f"{self.count:06d}.jpg"
                    with (self.root/file).open("xb") as out:
                        out.write(data)
                    stamp = timing["pts_us"]
                    if self.prev_pts is None:
                        self.first_pts = stamp
                    else:
                        self.peak_gap = max(self.peak_gap,stamp-self.prev_pts)
                    self.prev_pts = stamp
                    index.write(json.dumps(dict(timing, file=file, n=self.count))+"\n")
                    if self.count%8==7:index.flush()
                    self.count += 1
        except Exception as exc:
            self.error = f"相机帧写入失败，{exc}"

    def finish(self, info):
        self.stopped_ns = time.perf_counter_ns()
        self.closed.set()
        self.thread.join(18)
        warnings = []
        if self.thread.is_alive():
            warnings.append("相机仍在写入，请等待磁盘响应")
        if self.error:
            warnings.append(self.error)
        if info.get("error"):
            warnings.append(info["error"])
        if not self.count:
            warnings.append("未收到完整相机帧")
        if self.dropped:
            warnings.append(f"写入队列曾满，丢失 {self.dropped} 帧")
        if self.peak_gap > 1_500_000 / info["fps"]:
            warnings.append("设备时间戳存在较大帧间隔，请勿推算逐扫光学结果")
        actual = ((self.count-1)*1e6/(self.prev_pts-self.first_pts)
                  if self.count > 1 and self.prev_pts > self.first_pts else None)
        out = dict(info, recording=False, frames=self.count, dropped=self.dropped, warnings=warnings, peakQueued=self.max_queued,
                   queueCapacity=self.jobs.maxsize,writerComplete=not self.thread.is_alive() and not self.error and self.jobs.empty(),
                   started_ns=self.started_ns, stopped_ns=self.stopped_ns, index="index.jsonl",
                   maxGapMs=round(self.peak_gap/1000,3), recordedFps=round(actual,3) if actual else None)
        if not out["writerComplete"]:
            out["error"] = self.error or "写入超时，原帧尚未完整归档"
        try:
            with (self.root/"capture.json").open("x",encoding="utf-8") as dest:
                json.dump(out,dest,ensure_ascii=False,indent=2)
        except OSError as exc:
            warnings.append(f"未写入录制报告，{exc}")
            out["error"] = warnings[-1]
        return out


def _packets(source):
    """Read framed scrcpy H.264. Decoder PTS is distinct from USB arrival time."""
    if source.read(4) != b"h264":
        raise RuntimeError("手机未返回 H.264 后摄流")
    prefix = b""
    while True:
        header = source.read(12)
        if len(header) != 12:
            raise RuntimeError("后摄数据流已断开")
        stamp, size = struct.unpack(">QI", header)
        if stamp & (1 << 63):
            continue  # scrcpy's 12-byte display metadata header
        if not 0 < size <= 16 * 1024 * 1024:
            raise RuntimeError("后摄数据包尺寸异常")
        raw = source.read(size)
        host = time.perf_counter_ns()
        if len(raw) != size:
            raise RuntimeError("后摄数据包不完整")
        if stamp & (1 << 62):
            prefix += raw
            if len(prefix) > 1024 * 1024:
                raise RuntimeError("后摄流描述过长")
            continue
        yield stamp & ((1 << 61)-1), host, prefix + raw
        prefix = b""


class _Camera:
    """One ephemeral, audio-free camera stream over one USB port forward."""
    def __init__(self, adb, serial, zoom, fps):
        self.adb, self.serial, self.zoom, self.fps = adb,serial,zoom,fps
        self.av = _av()
        self.mbps = int(os.environ.get("HUELEAF_CE_CAMERA_MBPS","16"))
        if self.mbps not in (4,6,8,12,16):raise ValueError("无效的后摄采集码率")
        self.lock = threading.Condition()
        self.finish = threading.Event()
        self.last_use = time.monotonic()
        self.timing = {}
        self.frame = self.error = self.archive = self.saved = None
        self.stream = None
        self.worker = threading.Thread(target=self._loop, daemon=True, name="hueleaf-camera")

    def _connect(self, port, process):
        deadline = time.monotonic()+7
        while time.monotonic() < deadline and not self.finish.is_set() and process.poll() is None:
            try:
                sock = socket.create_connection(("127.0.0.1",port),timeout=.8)
            except OSError:
                time.sleep(.09)
                continue
            try:
                if sock.recv(1) == b"\0":
                    sock.settimeout(4)
                    self.stream = sock
                    return sock
            except OSError:
                pass
            sock.close()
            time.sleep(.08)
        raise RuntimeError("后摄未启动，请检查手机相机权限、相机占用状态或降低帧率")

    def _loop(self):
        from fractions import Fraction
        device = [self.adb, "-s", self.serial]
        token = f"{secrets.randbelow(1<<31):08x}"
        port = process = None
        try:
            server = _tools()[2]
            if not server.is_file():
                raise RuntimeError("找不到 scrcpy 5.0.1 后摄组件，请检查 HUELEAF_CE_CAMERA")
            remote = _bridge(device,server)
            value = _run([*device,"forward","tcp:0",f"localabstract:scrcpy_{token}"])
            if not value.isdecimal() or not 0 < int(value) <= 65535:
                raise RuntimeError("ADB 未分配本机采集端口")
            port = int(value)
            process = subprocess.Popen(
                [*device,"shell",f"CLASSPATH={remote}","app_process","/",
                 "com.genymobile.scrcpy.Server","5.0.1",f"scid={token}","tunnel_forward=true",
                 "video_source=camera","camera_facing=back",f"camera_zoom={self.zoom:g}",
                 "camera_size=1920x1080",f"camera_fps={self.fps}",f"max_fps={self.fps}",
                 f"video_bit_rate={self.mbps*1000000}","audio=false","control=false","cleanup=false","send_device_meta=false"],
                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
            codec = self.av.CodecContext.create("h264","r")
            codec.thread_count = 1
            pending = {}
            seq = 0
            with self._connect(port, process) as sock, sock.makefile("rb") as source:
                for pts, arrive, data in _packets(source):
                    if self.finish.is_set():
                        break
                    if self.archive is None and time.monotonic()-self.last_use > 120:
                        self.error = "相机已空闲两分钟，自动关闭"
                        break
                    if self.archive and arrive-self.archive.started_ns > 900*10**9:
                        raise RuntimeError("连续录制达到 15 分钟，请启动新批次")
                    packet = self.av.Packet(data)
                    packet.pts, packet.time_base = pts, Fraction(1, 1_000_000)
                    pending[pts] = arrive
                    if len(pending) > 180:
                        raise RuntimeError("相机数据无法持续解码")
                    for frame in codec.decode(packet):
                        if (frame.width,frame.height) != (1920,1080):
                            raise RuntimeError("相机分辨率改变，请固定方向并重新标定")
                        seq += 1
                        ts = dict(frame=seq, pts_us=frame.pts, received_ns=pending.pop(frame.pts))
                        with self.lock:
                            self.frame, self.timing = frame, ts
                            if self.archive and ts["received_ns"] >= self.archive.started_ns:
                                self.archive.offer(frame,ts)
                            self.lock.notify_all()
        except Exception as exc:
            if not self.finish.is_set():
                self.error = f"后摄采集停止，{exc}"
        finally:
            self.finish.set()
            with self.lock:
                self.lock.notify_all()
            # Only release this temporary loopback forwarding rule. Keep the jar.
            if process is not None:
                try:
                    process.wait(1.5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(1)
            if port is not None:
                try:
                    _run([*device,"forward","--remove",f"tcp:{port}"],timeout=3)
                except (RuntimeError,OSError):
                    pass
            self.stop_recording()

    def snapshot(self, initial=False):
        with self.lock:
            self.last_use = time.monotonic()
            minimum = 12 if initial else self.timing.get("frame",0)+1
            ready = self.lock.wait_for(
                lambda: self.finish.is_set() or self.timing.get("frame",0) >= minimum,
                timeout=25 if initial else 5)
            if not ready or self.finish.is_set():
                raise RuntimeError(self.error or "后摄画面等待超时，请重新打开相机")
            return self.frame, self.timing.copy()

    def status(self):
        with self.lock:
            result = dict(serial=self.serial, zoom=self.zoom, fps=self.fps, mbps=self.mbps, width=1920, height=1080,
                          opened=not self.finish.is_set() and self.frame is not None,
                          recording=self.archive is not None, **self.timing)
            if self.error:
                result["error"] = self.error
            if self.archive:
                result.update(frames=self.archive.count, dropped=self.archive.dropped,
                              queued=self.archive.jobs.qsize(),queueCapacity=self.archive.jobs.maxsize,
                              started_ns=self.archive.started_ns)
                if self.archive.error:
                    result["error"] = self.archive.error
            return result

    def start_recording(self, path):
        with self.lock:
            if self.archive:
                raise ValueError("正在录制，请先结束本次采集")
            if self.finish.is_set():
                raise RuntimeError(self.error or "相机已关闭")
            self.saved = None
            self.last_use = time.monotonic()
            self.archive = _Archive(path,self.av,self.fps)
            return self.status()

    def stop_recording(self):
        with self.lock:
            if self.archive:
                archive, self.archive = self.archive, None
                self.last_use = time.monotonic()
                self.saved = archive.finish(self.status())
            return self.saved or self.status()

    def close(self):
        self.finish.set()
        if self.stream is not None:
            try:
                self.stream.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.worker.join(10)
        return self.stop_recording()


_guard = threading.RLock()
_camera = None


def camera(action, serial="", zoom=None, path=None, fps=None):
    """Start or reuse an explicit handset session. Caller chooses a private output path.

    preview/capture export the next decoded RGB frame. start saves JPEG frames in a
    new directory. stop flushes its time index and report. close releases the camera.
    """
    global _camera
    with _guard:
        idle = dict(opened=False, recording=False)
        if action == "status":
            return _camera.status() if _camera else idle
        if action == "stop":
            return _camera.stop_recording() if _camera else idle
        if action == "close":
            if _camera is not None:
                _camera.close()
                _camera = None
            return idle
        if action not in ("open","zoom","preview","capture","start"):
            raise ValueError("不支持的相机操作")
        if action in ("preview","capture","start") and not path:
            raise ValueError("需要指定本次采集的输出路径")
        if zoom is None:
            zoom = _camera.zoom if _camera else 1.0
        if fps is None:
            fps = _camera.fps if _camera else 30
        if not 1 <= _number(zoom,"倍率") <= 10 or type(fps) != int or fps not in (30,60):
            raise ValueError("倍率应为 1–10，采集帧率可选择 30 或 60")
        if _camera and (_camera.finish.is_set() or _camera.zoom != zoom or
                        _camera.fps != fps or (serial and _camera.serial != serial)):
            if _camera.archive:
                raise RuntimeError("录制期间不能切换机位或倍率，请先结束本次录制")
            _camera.close()
            _camera = None
        if not _camera:
            _av()
            adb, resolved = _select(serial)
            _camera = _Camera(adb,resolved,zoom,fps)
            _camera.worker.start()
            try:
                frame, stamp = _camera.snapshot(initial=True)
            except BaseException:
                _camera.close()
                _camera = None
                raise
        else:
            frame, stamp = _camera.snapshot()
        if action == "start":
            return _camera.start_recording(path)
        info = _camera.status()
        info.update(stamp)
        if action in ("preview","capture"):
            dst = Path(path)
            dst.parent.mkdir(parents=True, exist_ok=True)
            rgb = frame.to_image()
            if dst.suffix.lower() not in (".jpg",".jpeg",".png"):
                raise ValueError("请使用 PNG 或 JPEG 图像路径")
            with dst.open("xb") as dest:
                if dst.suffix.lower() in (".jpg",".jpeg"):
                    rgb.save(dest,"JPEG",quality=96,subsampling=0)
                else:
                    rgb.save(dest,"PNG",compress_level=2)
            info["file"] = dst.name
        return info


def await_archive(timeout=2.5):
    """Reject an inactive stream before sending a physical job."""
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        state=camera("status")
        if state.get("error") or not state.get("opened") or not state.get("recording"):
            raise RuntimeError("后摄采集未就绪，未驱屏")
        if state.get("frames",0)>=10 and state.get("dropped",0)==0:return
        time.sleep(.025)
    raise RuntimeError("后摄预录未达到 10 帧，未驱屏")

atexit.register(camera, "close")
