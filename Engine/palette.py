"""Packed still images with mathematical previews or a user-selected palette."""
from __future__ import annotations

from array import array
import base64
from collections import Counter
from functools import lru_cache
import hashlib
import io
import json
from math import isfinite
import os
from pathlib import Path
import tempfile
import zlib

from PIL import Image, ImageOps

SIZE = 240
PIXELS = SIZE * SIZE
FORMATS = {"e6n4": (2, 4), "e6f4": (9, 4), "e6q6": (13, 6), "e6f6": (3, 6)}
REFERENCE = Path(__file__).resolve().parent / "palettes"
NATIVE_CODES = (0, 1, 2, 3, 5, 6)
MAX_BYTES = 256 * 1024
SCHEMA = "hueleaf.community.palette/1"
_root = None


def configure(results):
    """Application lifecycle hook. No directories are created on read."""
    global _root
    root = Path(results).absolute()
    if root.resolve() != root or root.as_posix().startswith("//"):
        raise ValueError("请使用本机成果目录")
    _root = root


def _mode(mode):
    if type(mode) is int:
        mode = next((key for key, (fmt, _) in FORMATS.items() if fmt == mode), None)
    if not isinstance(mode, str) or mode not in FORMATS:
        raise ValueError("未知图像色档")
    return mode


def _file(key):
    path = _root / "palettes" / (key + ".json")
    if path.resolve() != path:
        raise ValueError("用户色表路径不能重定向")
    return path


def _valid(key):
    return list(_index(key)[1])


def image_size(mode):
    return PIXELS * FORMATS[_mode(mode)][1] // 8


def validate_wire(raw, mode, fmt, expected_table=None):
    """Check every original pixel code before preflight, sending, or auditing."""
    if (not isinstance(mode, str) or mode not in FORMATS or type(fmt) is not int or
            fmt != FORMATS[mode][0]):
        raise ValueError("色档与固件格式不匹配")
    meta, rows = _index(mode)
    if expected_table is not None and expected_table != meta["tableSHA256"]:
        raise ValueError("色表已更换，请重新生成并核对静图")
    _unpack(raw, mode, rows)


def _lightness(rgb):
    """Select a light card background without assuming any code order."""
    def linear(c):
        v = c / 255
        return v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4
    y = sum(linear(c)*w for c, w in zip(rgb, (.2126729, .7151522, .0721750)))
    return 116 * y ** (1/3) - 16 if y > (6/29)**3 else (29/3)**3 * y


def _rgb(sample):
    if (not isinstance(sample, (list, tuple)) or len(sample) != 3 or
            not all(type(x) is int and 0 <= x <= 255 for x in sample)):
        raise ValueError("RGB 需要 3 个 0–255 的整数")
    return tuple(sample)


def _validate(key, rows):
    n = 6 if FORMATS[key][1] == 4 else 48
    if not isinstance(rows, list) or len(rows) != n:
        raise ValueError(f"{key} 需要 {n} 行完整色表")
    mapping = {}
    for r in rows:
        if not isinstance(r, dict) or type(r.get("code")) is not int or not 0 <= r["code"] <= 63 or r["code"] in mapping:
            raise ValueError("色码须为 0–63 的不重复整数")
        mapping[r["code"]] = _rgb(r.get("rgb"))
    if n == 6 and sorted(mapping) != list(NATIVE_CODES):
        raise ValueError("色码与图像格式不符")
    return mapping


def set_table(mode, rows):
    """Create a table atomically; never replace a user's existing file."""
    key = _mode(mode)
    mapping = _validate(key, rows)
    if _root is None:
        raise ValueError("尚未选择成果目录")
    path = _file(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"schema": SCHEMA, "mode": key,
            "rows": [{"code": k, "rgb": mapping[k]} for k in sorted(mapping)]}
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, suffix=".tmp")
    try:
        with tmp:
            tmp.write(json.dumps(data, separators=(",", ":")).encode())
            tmp.flush()
            os.fsync(tmp.fileno())
        # Create the public name only if it does not exist. On Windows rename
        # fails if the destination is present. POSIX requires a link for that guarantee.
        if os.name == "nt":
            os.rename(tmp.name, _file(key))
        else:
            os.link(tmp.name, _file(key))
    except FileExistsError as exc:
        raise ValueError(f"已有 {key}.json，请先备份后移出 palettes 目录") from exc
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    return table(key)


def _read_table(path, key):
    if path.resolve() != path or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("色表需为 256 KiB 以内的 JSON 文件")
    obj = json.loads(path.read_text("utf-8-sig"))
    if (not isinstance(obj, dict) or obj.get("mode") != key or
            obj.get("schema", SCHEMA) != SCHEMA):
        raise ValueError("色表的 mode 或 schema 不匹配")
    return _validate(key, obj.get("rows"))


def _index(key):
    fmt, bits = FORMATS[key]
    logical = _read_table(REFERENCE / (key + ".json"), key)
    if bits == 6 and sorted(logical) != list(range(48)):
        raise ValueError("内置示意色表应使用连续码 0–47。自定义色表请导入成果目录。")
    path = _file(key) if _root is not None else None
    custom = path is not None and path.exists()
    mapping = _read_table(path, key) if custom else logical
    valid = sorted(mapping)
    rows = {code: {"code": code, "rgb": list(mapping[code])} for code in valid}
    source = "user" if custom else "logical"
    level = {4: "原生六色", 6: "48 色"}[bits]
    label = level + (" · 快刷" if key[2] == "f" else " · 全刷")
    digest = hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()
    # The native code identities are fixed. The 48 custom codes need not be sequential.
    light = {code: _lightness(mapping[code]) for code in valid}
    white, dark = (1, 0) if bits == 4 else (max(valid, key=light.get), min(valid, key=light.get))
    meta = dict(schema=SCHEMA, mode=key, label=label, format=fmt, bits=bits,
                count=len(rows), bytes=image_size(key), pages=1,
                whiteCode=white, darkCode=dark,
                source=source, calibrated=False, tableSHA256=digest)
    return meta, rows


def catalog():
    return {"modes": [_index(key)[0] for key in FORMATS],
            "codes": sum(len(_valid(k)) for k in FORMATS), "schema": SCHEMA}


def table(mode, code=None):
    meta, rows = _index(_mode(mode))
    if code is not None and (type(code) is not int or code not in rows):
        raise ValueError("所选档位没有该色码")
    return dict(meta, rows=list(rows.values()) if code is None else [rows[code]])


def _lookup(rows):
    # A small 3D tree gives deterministic nearest RGB.
    def tree(ids, depth):
        if not ids:
            return None
        axis = depth % 3
        ids.sort(key=lambda code: rows[code]["rgb"][axis])
        mid = len(ids) // 2
        i = ids[mid]
        return axis, i, rows[i]["rgb"], tree(ids[:mid], depth+1), tree(ids[mid+1:], depth+1)

    root = tree(list(rows), 0)
    anchors = {}
    for i in sorted(rows):
        anchors.setdefault(tuple(rows[i]["rgb"]), i)

    @lru_cache(maxsize=32768)
    def closest(rgb):
        if rgb in anchors:
            return anchors[rgb]
        r, g, b = rgb
        best = (3*255*255+1, -1)
        def visit(branch):
            nonlocal best
            if branch is None:
                return
            axis, i, sample, left, right = branch
            d = (r-sample[0])**2 + (g-sample[1])**2 + (b-sample[2])**2
            if (d, i) < best:
                best = d, i
            delta = rgb[axis]-sample[axis]
            if delta > 0:
                left, right = right, left
            visit(left)
            if delta*delta <= best[0]:
                visit(right)
        visit(root)
        return best[1]

    return closest


def pick(mode, rgb):
    meta, rows = _index(_mode(mode))
    triple = _rgb(rgb)
    row = rows[_lookup(rows)(triple)]
    return dict(row, mode=meta["mode"], format=meta["format"], source=meta["source"],
                tableSHA256=meta["tableSHA256"],
                exact=tuple(row["rgb"]) == triple)


def pack(codes, mode):
    """Encode one image, MSB first, with no header or row padding."""
    key = _mode(mode)
    bits = FORMATS[key][1]
    allowed = set(_valid(key))
    data = bytearray()
    acc = used = count = 0
    for code in codes:
        if type(code) is not int or code not in allowed:
            raise ValueError(f"像素 {count} 含无效的 {bits} 位色码")
        count += 1
        if count > PIXELS:
            raise ValueError("图像超过 240×240")
        acc = (acc << bits) | code
        used += bits
        while used >= 8:
            used -= 8
            data.append((acc >> used) & 255)
        acc &= (1 << used)-1
    if count != PIXELS or used:
        raise ValueError("需要 240×240 个图像色码")
    return bytes(data)


def unpack(raw, mode):
    key = _mode(mode)
    return _unpack(raw, key, set(_valid(key)))


def _unpack(raw, key, allowed):
    bits = FORMATS[key][1]
    need = PIXELS * bits // 8
    if not isinstance(raw, (bytes, bytearray)) or len(raw) != need:
        raise ValueError(f"{key} 的原始 BIN 应为 {need} 字节")
    mask = (1 << bits)-1
    acc = used = 0
    result = []
    for b in raw:
        acc = (acc << 8) | b
        used += 8
        while used >= bits:
            used -= bits
            code = (acc >> used) & mask
            if code not in allowed:
                raise ValueError(f"像素 {len(result)} 含当前色档以外的图像码")
            result.append(code)
        acc &= (1 << used)-1
    return result


def _png(im):
    out = io.BytesIO()
    im.save(out, format="PNG", compress_level=3)
    return base64.b64encode(out.getvalue()).decode("ascii")


def _result(codes, meta, rows):
    raw = pack(codes, meta["mode"])
    hist = Counter(codes)
    def render(field):
        image = Image.new("RGB", (SIZE, SIZE))
        image.putdata([tuple(rows[c][field]) for c in codes])
        return _png(image)

    warnings = (["逻辑色表 · 非实测。"] if meta["source"] == "logical"
                else ["使用用户色表，未核验实际显示。"])
    info = dict(meta, crc=f"{zlib.crc32(raw):08x}", sha256=hashlib.sha256(raw).hexdigest(),
                width=SIZE, height=SIZE, preview=render("rgb"),
                histogram=[dict(code=k, count=hist[k]) for k in sorted(hist)],
                warnings=warnings, verified=False)
    return raw, info


def from_bin(raw, mode):
    return _result(unpack(raw, mode), *_index(_mode(mode)))


def chart(mode, page=0, repeat=0):
    """Generate a new geometric test card. Repetition reverses the cell order."""
    meta, rows = _index(_mode(mode))
    if type(page) is not int or not 0 <= page < meta["pages"]:
        raise ValueError(f"校色板页序号应为 0–{meta['pages']-1}")
    if type(repeat) is not int or repeat not in (0, 1):
        raise ValueError("次序为 0 或 1")
    valid = list(rows)
    if repeat:
        valid.reverse()
    cols, lines = {6: (3, 2), 48: (8, 6)}[len(valid)]
    pixels = [meta["whiteCode"]] * PIXELS
    tiles, samples, regions = [], [], []
    for j, code in enumerate(valid):
        col, row = j % cols, j // cols
        x, y = 8 + col * (224//cols), 8 + row * (224//lines)
        w, h = 224//cols - 2, 224//lines - 2
        for r in range(y, y+h):
            pixels[r*SIZE+x:r*SIZE+x+w] = [code]*w
        tiles.append([code, x, y, x+w, y+h])
        regions.append(dict(name=str(code), code=code, x=x, y=y, w=w, h=h))
        samples.append(dict(name=str(code), code=code, x=x+w//2-3, y=y+h//2-3, w=7, h=7))
    raw, info = _result(pixels, meta, rows)
    info.update(page=page, repeat=repeat, tiles=tiles, regions=regions, samples=samples)
    return raw, info


def _prepare(image, fit):
    if fit not in ("contain", "cover", "stretch"):
        raise ValueError("请选择 contain、cover 或 stretch")
    def load(src):
        if src.width * src.height > 48_000_000:
            raise ValueError("照片上限为 4800 万像素")
        return ImageOps.exif_transpose(src).convert("RGBA")
    if isinstance(image, Image.Image):
        pic = load(image)
    else:
        input_ = io.BytesIO(image) if isinstance(image, (bytes, bytearray)) else image
        with Image.open(input_, formats=("JPEG", "PNG")) as src:
            pic = load(src)
    size = (SIZE, SIZE)
    if pic.size == size:
        return pic
    if fit == "cover":
        return ImageOps.fit(pic, size, method=Image.Resampling.LANCZOS)
    if fit == "stretch":
        return pic.resize(size, Image.Resampling.LANCZOS)
    scaled = ImageOps.contain(pic, size, method=Image.Resampling.LANCZOS)
    result = Image.new("RGBA", size, "white")
    result.paste(scaled, ((SIZE-scaled.width)//2, (SIZE-scaled.height)//2))
    return result


def quantize(image, mode, fit="contain", dither=False, brightness=0, contrast=1):
    """Apply optional serpentine Floyd-Steinberg error diffusion in RGB space."""
    if type(dither) is not bool:
        raise ValueError("抖动选项需为布尔值")
    for name, val, lo, hi in (("亮度", brightness, -255, 255), ("对比度", contrast, 0, 4)):
        if type(val) not in (int, float) or not isfinite(val) or not lo <= val <= hi:
            raise ValueError(f"{name}应在 {lo}–{hi} 以内")
    meta, rows = _index(_mode(mode))
    closest = _lookup(rows)
    pic = _prepare(image, fit)
    ground = Image.new("RGB", (SIZE, SIZE), "white")
    ground.paste(pic, mask=pic.getchannel("A"))
    src = ground.tobytes()
    codes = [0] * PIXELS
    empty = array("f", [0.])*((SIZE+2)*3)
    cur = empty[:]
    for y in range(SIZE):
        nxt = empty[:]
        direction = -1 if dither and y % 2 else 1
        step = 3 * direction
        for j in range(SIZE):
            x = j if direction == 1 else SIZE-1-j
            pos = y * SIZE + x
            k, e = 3 * pos, 3 * (x+1)
            pix = tuple(max(0, min(255, round((src[k+c]-128)*contrast + 128 + brightness + cur[e+c])))
                        for c in range(3))
            code = codes[pos] = closest(pix)
            if dither:
                for c, ref in enumerate(rows[code]["rgb"]):
                    error = pix[c]-ref
                    cur[e+step+c] += error*7/16
                    nxt[e-step+c] += error*3/16
                    nxt[e+c] += error*5/16
                    nxt[e+step+c] += error/16
        cur = nxt
    raw, info = _result(codes, meta, rows)
    info.update(fit=fit, dither=dither, brightness=brightness, contrast=contrast,
                sourcePreview=_png(ground))
    return raw, info
