"""Persist per-device intents before USB writes and verify archived wire-level evidence."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path

import dw
import hardware
import library
import palette

_RUN = re.compile(r'\d{8}-\d{6}-\d{6}-[0-9a-f]{6}')
_SCAN = re.compile(
    r'E6 (DASH|STREAM) scan=(\d+) bank=(\d+) busy_us=(\d+) start_us=(\d+) elapsed_us=(\d+)'
)
_STOP = re.compile(r'E6 (DASH phase=|STREAM )stopped scans=(\d+)/(\d+) elapsed_us=(\d+)')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _ticket(root, serial):
    path = root / 'review' / (digest(serial.encode('utf-8')) + '.json')
    require(path.resolve() == path, '待核验文件路径无效')
    return path


def _persist(path, obj, replace):
    data = json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False).encode('utf-8')
    require(path.resolve() == path, '存档路径发生重定向')
    dst = path.with_name(path.name + '.' + secrets.token_hex(4) + '.tmp') if replace else path
    with dst.open('xb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    if replace:
        os.replace(dst, path)


def pending(root):
    reviews = root / 'review'
    require(reviews.resolve() == reviews, '不能重定向回执目录')
    out = []
    for f in reviews.glob('*.json'):
        require(f.is_file() and f.resolve() == f, '回执文件无效')
        q = json.loads(f.read_bytes())
        require(
            _ticket(root, q['serial']) == f
            and _RUN.fullmatch(q['runId'])
            and q['status'] == 'needs_review',
            '待核验记录不完整',
        )
        out.append(q)
    return out


def grid_state(device):
    device.send(b'HLUT/1 GRID?\n')
    for line in device.lines(4):
        if line.startswith('HLUT/1 GRID '):
            fields = dict(kv.split('=', 1) for kv in line.split()[2:] if '=' in kv)
            require(fields.get('ready') == '1' and fields.get('gpio9') == '1', '请松开 BOOT 并等待离线程序结束')
            return int(fields['completed']), fields['last']
    raise ValueError('未收到有效的 GRID 状态')


def reserve(root, run, device, grid):
    from desktop_dispatch import identity

    serial = run['device']['serial']
    current = identity(device.info, serial)
    hardware.validate_firmware(current['flags'])
    if 'grid-boot-v1' in current['flags']:
        require(grid is not None and grid_state(device) == grid, '离线 BOOT 状态已改变，请重新连接并确认')
    ticket = _ticket(root, serial)
    ticket.parent.mkdir(parents=True, exist_ok=True)
    q = dict(
        runId=run['id'],
        kind=run['kind'],
        serial=serial,
        status='needs_review',
        wireSha256=run['confirmedWire'],
        reservedAt=time.time(),
        reason='等待完整回执，请勿重复下发',
    )
    _persist(ticket, q, False)


def _read(path, proof):
    require(path.is_file() and path.resolve() == path, '执行证据缺失或重定向')
    raw = path.read_bytes()
    proof.update((path.parent.name + '/' + path.name + ':' + digest(raw) + '\n').encode())
    return raw


def _one(matches, what):
    values = list(matches)
    require(len(values) == 1, what)
    return values[0]


def _common(log, name):
    require(
        log
        and all(type(v['ns']) is int and v['ns'] > 0 and isinstance(v['text'], str) for v in log)
        and all(a['ns'] <= b['ns'] for a, b in zip(log, log[1:])),
        '回执时钟异常',
    )
    texts = [q['text'] for q in log]
    require(
        not any(
            'power_unknown=1' in s or 'no_POF_ACK=1' in s or s.startswith('HLUT/1 ERR ') for s in texts
        ),
        '电源状态或串口回执异常',
    )
    start = _one((i for i, s in enumerate(texts) if s.startswith('HLUT/1 START ')), '启动回执不唯一')
    require(
        texts[start] == f'HLUT/1 START e6 {name}'
        and texts[-1] == f'HLUT/1 DONE e6 {name} ESP_OK'
        and sum(s.startswith('HLUT/1 DONE ') for s in texts) == 1,
        '启动或结束回执不匹配',
    )
    pof = [i for i, s in enumerate(texts) if re.search(r'\bPOF(?: 02/00)?: ESP_OK(?:\s|$)', s)]
    require(pof and start < pof[-1] < len(texts) - 1, '缺少本次下电回执')
    return texts, start, pof[-1]


def companion_order(texts):
    """Check the CE commit sequence before another batch and again during audit."""
    start = _one((i for i, t in enumerate(texts) if t.startswith('HLUT/1 START e6 ')), '启动回执不唯一')
    mem = [(i, t.split()[2]) for i, t in enumerate(texts) if t.startswith('HLUT/1 MEM stage=')]
    require([s for _, s in mem] == ['stage=pre', 'stage=ready', 'stage=after'], '内存回执不完整')
    (pre, _), (ready, _), (after, _) = mem
    pof = [i for i, t in enumerate(texts) if re.search(r'\bPOF(?: 02/00)?: ESP_OK(?:\s|$)', t)]
    if texts[start].endswith(' image'):
        origin = ready
        report = _one((i for i, t in enumerate(texts) if 'E6 IMAGE format=' in t), '静图回执不唯一')
        end = report
    else:
        origin = _one((i for i, t in enumerate(texts)
                       if 'E6 DASH phase=powered' in t or 'E6 STREAM powered' in t), '供电回执不唯一')
        require(ready < origin, '供电起点异常')
        scans = [i for i, t in enumerate(texts) if 'E6 DASH scan=' in t or 'E6 STREAM scan=' in t]
        end = _one((i for i, t in enumerate(texts) if _STOP.search(t)), '缺少唯一停止回执')
        require(scans and scans[-1] < end, '逐扫回执顺序异常')
        report = scans[0]
    require(pof and start < pre < ready <= origin < pof[-1] < report <= end < after < len(texts)-1,
            '社区固件的供电、下电或计时回执顺序异常')


def _wire(path, plan, timing, log, proof):
    files = sorted(path.glob('packet-*'))
    packets = [_read(f, proof) for f in files]
    info = library.inspect_packets(packets, plan.get('ram_mhz', 24))
    require(
        info['bytes'] == plan['bytes'] and info['scans'] == plan['scans'] == timing['completed'],
        '波形长度或扫描总数不符',
    )
    parts = plan.get('packets', [plan])
    require(len(packets) == len(parts) == plan.get('segments', 1), '分包数量不一致')
    banks = []
    planes = hashlib.sha256()
    for i, (f, p, a) in enumerate(zip(files, packets, parts, strict=True), 1):
        require(
            f.name == f'packet-{i:02d}.dw{chr(p[2])}'
            and a['bytes'] == len(p)
            and a['scans'] == p[5]
            and a['fnv'] == f'{dw.fnv(p):08x}',
            '分包顺序、长度或 FNV 指纹不符',
        )
        if 'sha256' in a:
            require(digest(p) == a['sha256'], '分包内容不一致')
        program = library.unpack_wire(p)
        for frame in program['frames']:
            banks.extend([frame['bank']] * frame['repeat'])
            if 'planeSha256' in plan:
                raw = library.slot_frame(frame)
                for _ in range(frame['repeat']):
                    planes.update(raw)
    if 'planeSha256' in plan:
        require(planes.hexdigest() == plan['planeSha256'], '位面指纹不符')
    if 'wireSha256' in plan:
        require(digest(b''.join(packets)) == plan['wireSha256'], '分包链指纹不符')
    multi = len(packets) > 1
    name = 'stream' if multi else 'workbench'
    token = 'E6 STREAM powered' if multi else 'E6 DASH phase=powered'
    texts, start, pof = _common(log, name)
    mark = _one((i for i, t in enumerate(texts) if token in t), '缺少唯一供电回执')
    require(start <= mark < pof and log[mark]['ns'] == timing['poweredHostNs'], '供电起点不匹配')
    config = {k: int(v) for k, v in re.findall(r'(\w+)=(\d+)', texts[mark])}
    require(config['ram_mhz'] == plan.get('ram_mhz', 24), '执行时钟不一致')
    n = len(banks)
    if multi:
        require(
            config['segments'] == len(packets)
            and config['total'] == n
            and config.get('units', packets[0][6]) == packets[0][6],
            '连续分段参数不符',
        )
        require(
            [s for s in texts if s.startswith('HLUT/1 SREADY ')]
            == [f'HLUT/1 SREADY {i+1}' for i in range(len(files))],
            '分段回执不完整',
        )
    else:
        require(config['frames'] == n and config['pll'] == packets[0][3], '扫描参数不符')
        ack = f'HLUT/1 DLOADED {dw.fnv(packets[0]):08x}'
        require(
            [s for s in texts if s.startswith('HLUT/1 DLOADED ')] == [ack] and texts.index(ack) < start,
            '未确认实际上传指纹',
        )
    rows = [s for s in texts if "E6 DASH scan=" in s or "E6 STREAM scan=" in s]
    steps = [
        list(map(int, r.groups()[1:]))
        for s in rows
        if (r := _SCAN.search(s)) and r[1] == ('STREAM' if multi else 'DASH')
    ]
    fields = ('scan', 'bank', 'busy_us', 'start_us', 'elapsed_us')
    require(
        len(rows) == len(steps) == n
        and steps == [[s[k] for k in fields] for s in timing['timing']]
        and [s[0] for s in steps] == list(range(1, n + 1))
        and [s[1] for s in steps] == banks,
        '实际扫描点、表号或逐扫记录不符',
    )
    require(
        all(0 < s[2] <= s[4] and s[3] >= 0 for s in steps)
        and all(a[3] + a[4] <= b[3] for a, b in zip(steps, steps[1:]))
        and steps[-1][3] + steps[-1][4] <= timing['elapsedUs'] + 2,
        '逐扫时间不符',
    )
    end = _one((r for s in texts if (r := _STOP.search(s))), '停止回执不唯一')
    require(
        end[1] == ('STREAM ' if multi else 'DASH phase=')
        and list(map(int, end.groups()[1:])) == [n, n, timing['elapsedUs']],
        '停止计数或时间与回执不符',
    )
    return packets, timing['poweredHostNs']


def _image(path, plan, timing, log, proof, flags):
    require(
        timing['native'] == plan['native'] == 'image'
        and not timing['timing']
        and not list(path.glob('packet-*')),
        '静图运行类型不一致',
    )
    texts, start, _ = _common(log, 'image')
    require(log[start]['ns'] == timing['startHostNs'], '静图启动时间不符')
    mode = plan['mode']
    require(isinstance(mode, str) and mode in palette.FORMATS, '静图色档无效')
    fmt, size = palette.FORMATS[mode][0], palette.image_size(mode)
    blob = _read(path / f'image-{mode}.bin', proof)
    hardware.check_image(flags, plan, blob)
    if 'image-otp-only' in flags:
        require(plan['scans'] == timing['completed'] == 1
                and plan.get('countUnit') == timing.get('countUnit') == 'refresh',
                '社区固件静图应为一次原生全刷')
    fnv = f'{dw.fnv(blob):08x}'
    require(
        size == len(blob) == plan['bytes']
        and fmt == plan['format']
        and fnv == plan['fnv']
        and digest(blob) == plan['sha256'],
        '静图格式或指纹不符',
    )
    require(texts[:start].count(f'HLUT/1 ILOADED {fmt} {fnv}') == 1, '静图上传回执不符')
    end = f"E6 IMAGE format={fmt} bytes={size} fnv={fnv} scans={timing['completed']} elapsed_us={timing['elapsedUs']} status=ESP_OK"
    require(sum(end in s for s in texts) == 1, '静图时序不符')
    return [blob], timing['startHostNs']


def _verify(folder, ticket):
    from desktop_dispatch import fingerprint

    proof = hashlib.sha256()
    logs = hashlib.sha256()
    data = json.loads(_read(folder / 'result.json', proof))
    require(
        data['mode'] == 'hardware' and data['status'] == 'completed' and not data['error'],
        '驱动未完整结束，请检查回执与下电状态',
    )
    require(
        data['id'] == ticket['runId'] == folder.name
        and data['kind'] == ticket['kind']
        and data['confirmedWire'] == ticket['wireSha256'],
        '执行记录与原确认不符',
    )
    dev = data['device']
    require(dev['serial'] == ticket['serial'] and dev['firmware'] == hardware.IDENT, '设备身份不符')
    firmware = hardware.validate_firmware(dev['flags'])
    batches = data['batches']
    require(
        batches
        and len(batches) == data['batch'] == data['count']
        and {p.name for p in folder.iterdir() if p.name.isdigit()}
        == {f'{i+1:02d}' for i in range(len(batches))},
        '记录批次不完整',
    )
    jobs = []
    total = 0
    last_ns = 0
    for i, entry in enumerate(batches, 1):
        path = folder / f'{i:02d}'
        plan = json.loads(_read(path / 'plan.json', proof))
        timing = json.loads(_read(path / 'timing.json', proof))
        require(
            plan == entry['plan']
            and timing == entry['timing']
            and all(type(timing[k]) is int and timing[k] > 0 for k in ('elapsedUs', 'completed')),
            '批次时序或计划不匹配',
        )
        require(timing['confirmedIdle']['stage'] == 'idle', '未确认空闲')
        raw = _read(path / 'serial.jsonl', proof)
        logs.update(raw)
        log = [json.loads(line) for line in raw.splitlines()]
        require(log and log[0]['ns'] > last_ns, '批次时钟倒序')
        last_ns = log[-1]['ns']
        if firmware == hardware.COMMUNITY_VERSION:
            companion_order([row['text'] for row in log])
        if data['kind'] == 'image':
            require(len(batches) == 1, '一次下发应只有一幅静图')
            packets, origin = _image(path, plan, timing, log, proof, dev['flags'])
        else:
            packets, origin = _wire(path, plan, timing, log, proof)
        require(last_ns + 50_000_000 >= origin + 1000 * timing['elapsedUs'], '驱动计时与主机时序不符')
        jobs.append((packets, plan))
        total += timing['completed']
    require(total == data['done'] == data['scans'] and total > 0, '总计与实际回执不符')
    require(fingerprint(jobs) == ticket['wireSha256'], '确认载荷与存档不符')
    return {
        **ticket,
        'status': 'verified',
        'reason': '',
        'scans': total,
        'countUnit': 'refresh' if data['kind'] == 'image' and firmware == hardware.COMMUNITY_VERSION else 'scan',
        'events': len(jobs),
        'evidenceSHA': proof.hexdigest(),
        'receiptSHA': logs.hexdigest(),
    }


def audit(root, folder, run):
    if run['mode'] != 'hardware':
        return None
    ticket = _ticket(root, run['device']['serial'])
    if not ticket.is_file():
        return None
    source = json.loads(ticket.read_bytes())
    require(source['runId'] == run['id'] == folder.name, '待核验文件属于其他场次')
    try:
        receipt = _verify(folder, source)
    except Exception as e:
        receipt = {**source, 'reason': str(e)[:256] or '尚未确认完整回执'}
        _persist(ticket, receipt, True)
    _persist(folder / 'receipt.json', receipt, True)
    if receipt['status'] == 'verified':
        ticket.unlink()
    return receipt


def reconcile(root, args):
    rid = args['runId']
    require(isinstance(rid, str) and _RUN.fullmatch(rid), '场次标识无效')
    q = next((item for item in pending(root) if item['runId'] == rid), None)
    require(q, '未找到待核验记录')
    path = root / 'runs' / rid
    require(path.is_dir() and path.resolve() == path, '运行记录路径异常')
    disposition = args.get('disposition', 'verify')
    require(disposition in ('verify', 'unknown'), '未知核对方式')
    result = path / 'result.json'
    if result.is_file() and result.resolve() == result:
        run = json.loads(result.read_bytes())
        require(run['device']['serial'] == q['serial'], '设备标识不匹配')
        receipt = audit(root, path, run)
        require(receipt is not None, '未找到待核验记录')
        if disposition == 'verify' or receipt['status'] == 'verified':
            return receipt
    require(disposition == 'unknown' and args.get('serial') == q['serial'], '回执缺失，登记未知事件须明确核对完整 USB 序列号')
    record = {**q, 'status': 'gap_recorded', 'reason': '操作者核对后登记回执缺失，实际扫数未知'}
    _persist(path / 'receipt.json', record, True)
    _ticket(root, q['serial']).unlink()
    return record
