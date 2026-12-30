"""Lab archives are process data only. No scripts, firmware or executable recipes are loaded."""
from __future__ import annotations
import base64, json, re, io, hashlib, zipfile
from functools import lru_cache
from itertools import groupby
from PIL import Image
from dw import compile_program, fnv, LEVELS, integer

BOOK = None
COLORS = ['#248875', '#4f79be', '#dea637', '#edf3f1', '#986dc4', '#d96d53', '#2a98b3', '#768357']


def sha(d):
    return hashlib.sha256(d).hexdigest()


def unpack_wire(wire):
    """DW1/DW2 lossless reader. Validate the entire file before exposing an editable draft."""
    if not isinstance(wire, bytes) or not 6 <= len(wire) <= 30000 or wire[:3] not in (b'DW1', b'DW2'):
        raise ValueError('文件不是合法 DW1 / DW2 执行包')
    pll, n, scans = wire[3:6]
    if not (pll in (7, 4) and 1 <= n <= 8 and 1 <= scans <= 210):
        raise ValueError('DW 头部参数超界')
    pos = 6

    def take(count):
        nonlocal pos
        end = pos + count
        if count < 1 or end > len(wire):
            raise ValueError('DW 包不完整')
        d = wire[pos:end]
        pos = end
        return d

    banks = []
    for _ in range(n):
        u = integer(take(1)[0], 1, 83, '波形宽度')
        rows = []
        for slot in range(8):
            fields = take(u)
            if max(fields) > 7 or slot == 3 and any(fields):
                raise ValueError('无效电平或 HOLD 槽')
            rows.append([[LEVELS[k], len(list(g))] for k, g in groupby(fields)])
        banks.append(dict(align='start', slots=rows))
    frames = []
    for _ in range(scans):
        b, num = take(2)
        if b >= n:
            raise ValueError('扫描表号超出范围')
        f = {'bank': b, 'repeat': 1}
        if num <= 28:
            f['rects'] = [list(take(5)) for _ in range(num)]
        elif wire[2] == 50 and num in (254, 255):
            # Bound expansion, including malformed repeat lengths, to one 240 × 240 frame.
            pixels = bytearray()
            if num == 254:
                buf = take(int.from_bytes(take(2), 'little'))
                i = 0
                while i < len(buf):
                    token = buf[i]
                    i += 1
                    run = (token >> 3) + 1
                    if run == 32:
                        if i >= len(buf):
                            raise ValueError('位面游程截断')
                        run += buf[i]
                        i += 1
                    if len(pixels) + run > 57600:
                        raise ValueError('位面游程越界')
                    pixels.extend(bytes((48 + (token & 7),)) * run)
            else:
                raw = take(21600)
                for i in range(0, len(raw), 3):
                    word = int.from_bytes(raw[i : i + 3], 'little')
                    pixels.extend(48 + ((word >> offset) & 7) for offset in range(0, 24, 3))
            if len(pixels) != 57600:
                raise ValueError('位面像素未覆盖全屏')
            f['pixels'] = [pixels[y : y + 240].decode('ascii') for y in range(0, 57600, 240)]
        else:
            raise ValueError('DW 动作类型无效')
        if (
            frames
            and frames[-1]['bank'] == b
            and frames[-1].get('rects') == f.get('rects')
            and frames[-1].get('pixels') == f.get('pixels')
        ):
            frames[-1]['repeat'] += 1
        else:
            frames.append(f)
    if pos != len(wire):
        raise ValueError('包尾有多余数据')
    p = dict(pll=pll, banks=banks, frames=frames)
    if compile_program(p)[0] != wire:
        raise ValueError('重新编码后载荷不同，请保留原始包')
    return p


def slot_frame(f):
    if 'pixels' in f:
        return bytes(ord(a) - 48 for r in f['pixels'] for a in r)
    pix = bytearray([3]) * 57600
    for x, y, w, h, c in f['rects']:
        line = bytes([c]) * w
        for row in range(y, y + h):
            pix[row * 240 + x : row * 240 + x + w] = line
    return bytes(pix)


def wire_hash(packets):
    h = hashlib.sha256()
    for w in packets:
        h.update(len(w).to_bytes(4, 'big'))
        h.update(w)
    return h.hexdigest()


def inspect_packets(packets, rate=24):
    if rate not in (12, 24):
        raise ValueError('不支持的 RAM 时钟')
    if not 1 <= len(packets) <= 16:
        raise ValueError('续传限 1–16 包')
    for packet in packets:
        if (
            type(packet) is not bytes
            or not 7 <= len(packet) <= 30000
            or packet[:3] not in (b'DW1', b'DW2')
            or not 1 <= packet[5] <= 210
        ):
            raise ValueError('无效 DW 包')
    first = packets[0]
    if len(packets) > 1:
        if rate != 24 or first[6] not in (1, 2):
            raise ValueError('分段只支持 24 MHz 单或双单位表')
        fixed = first[6 : 7 + first[6] * 8]
        if any(w[3:5] != bytes((7, 1)) or w[6 : 6 + len(fixed)] != fixed for w in packets):
            raise ValueError('各分段必须使用同一张 LUT 与 PLL 07，不能跨包热切')
    info = [
        dict(scans=w[5], bytes=len(w), fnv='%08x' % fnv(w), sha256=sha(w), dw=w[:3].decode(), units=w[6])
        for w in packets
    ]
    return dict(
        packets=info,
        scans=sum(w[5] for w in packets),
        bytes=sum(map(len, packets)),
        segments=len(packets),
        groups=['档案'],
        ram_mhz=rate,
        chain=wire_hash(packets),
    )


@lru_cache(maxsize=1)
def _index():
    if BOOK is None or not BOOK.exists():
        return dict(
            summary={
                k: 0
                for k in (
                    'projectFiles',
                    'experiments',
                    'sourceFingerprints',
                    'auditMatches',
                    'streams',
                    'manifests',
                    'wireFiles',
                    'entries',
                    'banks',
                    'payloads',
                    'executable',
                    'blocked',
                    'records',
                    'measured',
                )
            },
            categories={},
            entries=[],
        )
    if BOOK.resolve() != BOOK:
        raise ValueError('成果包路径不能重定向')
    with zipfile.ZipFile(BOOK) as book:
        if book.getinfo('index.json').file_size > 64 * 1024 * 1024:
            raise ValueError('成果索引过大')
        data = json.loads(book.read('index.json'))
        ids = set()
        for row in data['entries']:
            if (
                not isinstance(row['id'], str)
                or not re.fullmatch(r'[A-Za-z0-9_-]{1,88}', row['id'])
                or row['id'] in ids
            ):
                raise ValueError('模板标识无效或重复')
            ids.add(row['id'])
        return data


@lru_cache(maxsize=1)
def _by_id():
    return {row['id']: row for row in _index()['entries']}


def card(key):
    if not isinstance(key, str) or key not in _by_id():
        raise ValueError('无此档案编号')
    return _by_id()[key]


def browse(q='', category='', offset=0, limit=30, verified=False):
    if not isinstance(q, str) or not isinstance(category, str):
        raise ValueError('检索条件无效')
    index = _index()
    words = q[:180].lower().split()

    def match(row):
        if category and category != '精选' and row['category'] != category:
            return False
        if category == '精选' and not row.get('featured'):
            return False
        if verified and not row.get('measured'):
            return False
        return all(x in row['search'] for x in words)

    rows = [r for r in index['entries'] if match(r)]
    k = integer(offset, 0, 100000, '起点')
    end = k + integer(limit, 1, 500, '每页')
    return dict(
        summary=index['summary'],
        categories=index['categories'],
        total=len(rows),
        rows=[{a: v for a, v in it.items() if a != 'search'} for it in rows[k:end]],
    )


def detail(key):
    row = card(key)
    with zipfile.ZipFile(BOOK) as book:
        path = 'cards/' + row['id'] + '.json'
        if book.getinfo(path).file_size > 16 * 1024 * 1024:
            raise ValueError('模板文件过大')
        result = json.loads(book.read(path))
        if len(result.get('packets', [])) > 16:
            raise ValueError('模板分包数量超限')
    return {**{k: v for k, v in row.items() if k != 'search'}, **result}


@lru_cache(maxsize=3)
def _validated(key, seq):
    meta = detail(key)
    if not meta.get('packets'):
        raise ValueError('此条仅含索引，不含执行包')
    spec = meta['packets'][integer(seq, 0, len(meta['packets']) - 1, '分包')]
    if not re.fullmatch('[0-9a-f]{64}', spec['sha256']):
        raise ValueError('模板指纹无效')
    with zipfile.ZipFile(BOOK) as book:
        path = 'packets/' + spec['sha256'] + '.dw'
        if book.getinfo(path).file_size > 30000:
            raise ValueError('模板分包过大')
        data = book.read(path)
    if sha(data) != spec['sha256'] or '%08x' % fnv(data) != spec['fnv']:
        raise ValueError('归档内容与清单不符')
    unpack_wire(data)
    return data


def open_draft(key, seq=0):
    r = card(key)
    if r['type'] == 'table':
        integer(seq, 0, 0, '分包索引')
        return dict(
            name=r['name'],
            banks=[detail(key)['bank']],
            pll=7,
            frames=[dict(bank=0, rects=[], repeat=1)],
            ram_mhz=24,
        )
    p = unpack_wire(_validated(key, seq))
    p['name'] = r['name'] + (' · ' + str(seq + 1) if r['segments'] > 1 else '')
    if r['ram'] not in (12, 24):
        raise ValueError('RAM 时钟无效')
    p['ram_mhz'] = r['ram']
    return p


def snapshot(key, seq=0, scan=None):
    p = open_draft(key, seq)
    total = sum(f['repeat'] for f in p['frames'])
    focus = integer(scan, 1, total, '扫号') if scan is not None else (total + 1) // 2
    cur = focus
    for f in p['frames']:
        cur -= f['repeat']
        if cur <= 0:
            break
    pixels = slot_frame(f)
    im = Image.frombytes('P', (240, 240), pixels)
    im.putpalette(bytes.fromhex(''.join(s[1:] for s in COLORS)))
    out = io.BytesIO()
    im.save(out, format='PNG')
    return dict(
        index=seq,
        scan=focus,
        total=total,
        bank=f['bank'],
        slots=p['banks'][f['bank']]['slots'],
        counts=[pixels.count(i) for i in range(8)],
        image=base64.b64encode(out.getvalue()).decode('ascii'),
        colors=COLORS,
    )


def export(key):
    entry = detail(key)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as out:
        out.writestr('record.json', json.dumps(entry, ensure_ascii=False, indent=2))
        if entry['type'] == 'table':
            out.writestr('track.json', json.dumps(open_draft(key), ensure_ascii=False))
        for s, packet in enumerate(entry.get('packets', [])):
            data = _validated(key, s)
            out.writestr(f'packets/{s+1:02d}.{data[:3].decode().lower()}', data)
            out.writestr(
                f'projects/{s+1:02d}.json',
                json.dumps(open_draft(key, s), ensure_ascii=False, separators=(',', ':')),
            )
    return buf.getvalue()
