"""Desktop hardware gate. A plan never sends USB commands. An explicit run consumes one approval."""
import hashlib
import json
import re
import secrets
import time

import hardware
import integration
import desktop_receipts as receipts
import library

TTL = 120
SERIAL = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{5,95}')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def identity(device, serial):
    require(
        device
        and type(serial) is str
        and SERIAL.fullmatch(serial)
        and device.get('serial') == serial
        and device.get('firmware') == hardware.IDENT,
        '请连接已核验的 240 × 240 E6 实验板，并核对完整 USB 序列号',
    )
    matches = [p['port'] for p in hardware.ports() if p.get('serial') == serial]
    require(matches == [device['port']], '设备不在原端口或存在相同 USB 序列号，请重新连接')
    return dict(port=device['port'], serial=serial, firmware=device['firmware'], flags=device['flags'])


def resident(app, a):
    device = identity(app.device.info, a.get('serial'))
    hardware.validate_firmware(device['flags'])
    require(
        not any(r['serial'] == device['serial'] for r in receipts.pending(app.root)),
        '此设备有待核验的驱动回执，请先检查本机记录',
    )
    return device


def fingerprint(jobs):
    hashes = [hashlib.sha256(b''.join(wires)).hexdigest() for wires, _ in jobs]
    if len(jobs) == 1 and jobs[0][0]:
        return hashes[0]
    doc = [[digest, plan] for digest, (_, plan) in zip(hashes, jobs, strict=True)]
    return hashlib.sha256(
        json.dumps(doc, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()
    ).hexdigest()


def memory_limits(flags, jobs):
    """Batches run in series. The board verifies its exact allocations again before PON."""
    limits = dict(free=120000, largest=30000, dma_largest=1920)
    if hardware.validate_firmware(flags) == hardware.COMMUNITY_VERSION:
        limits.update(dma_largest=8192, stack=1024)
        for wires, plan in jobs:
            if len(wires) > 1:
                # CE keeps two full segment buffers and 12 timing bytes per scan.
                timing = 12 * plan['scans']
                limits['free'] = max(limits['free'], 2 * 30000 + timing + 28 * 1024)
                limits['largest'] = max(limits['largest'], timing)
    return limits


def bound(app, a, jobs, source):
    app.version(a.get('rev'))
    kind = a.get('kind', 'groups')
    require(kind in ('groups', 'advanced', 'motion', 'image'), '归档载荷只能离线查看，请提取到新工程再执行')
    device = resident(app, a)
    if kind == 'image':
        require(len(jobs) == 1 and len(jobs[0][0]) == 1, '一次只能下发一幅静图')
    capture = a.get('capture', False)
    require(type(capture) is bool, '请明确选择是否采集')
    if capture:
        require(app.doc['camera'].get('desktopCalibrated') is True, '请先在光学采集中保存此机位的四角')
        import optics

        optics._perspective(app.doc['camera']['corners'], (1920, 1080))
    if kind == 'motion':
        require(jobs[0][1].get('previewOnly') is False, '纯保持预演不能下发')
        require(app.movie and a.get('motionHash') == app.movie['summary']['wireSha256'], '请先核对所选动画的编译指纹')
    for wires, plan in jobs:
        integration.capabilities(kind, a, plan, device)
        if kind == 'image':
            hardware.check_image(device['flags'], plan, wires[0])
            if 'image-otp-only' in device['flags']:
                # The panel's embedded full refresh has no per-scan host trace.
                plan.update(scans=1, countUnit='refresh')
        else:
            require(not plan.get('native'), '波形任务不能包含静图载荷')
            require(
                1 <= len(wires) <= 16
                and all(
                    w[:3] in (b'DW1', b'DW2')
                    and 1 <= w[5] <= 210
                    and len(w) <= (14000 if w[:3] == b'DW1' else 30000)
                    for w in wires
                )
                and sum(w[5] for w in wires) == plan['scans'] <= 3360,
                '分包、扫描或固件容量超出范围',
            )
            library.inspect_packets(wires, plan.get('ram_mhz', 24))
            if any(p[:3] == b'DW2' for p in wires):
                require('dashboard-raster-v2' in device['flags'], '下位机缺少 DW2 位面能力')
            if len(wires) > 1 and wires[0][6] == 1:
                require('stream-u1' in device['flags'], '设备不支持单单位连续分段')
    proof = dict(
        source=source,
        rev=a['rev'],
        kind=kind,
        serial=device['serial'],
        device=device,
        wireSha256=fingerprint(jobs),
        capture=capture,
        grid=app.gridSession,
        only=a.get('only'),
        camera=app.doc['camera'] if capture else None,
        plans=[p for _, p in jobs],
    )
    return hashlib.sha256(
        json.dumps(
            proof, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False
        ).encode()
    ).digest()


def check_request(op, args):
    """Prevent conflicting selectors from changing what a preflight describes."""
    specific = {'groups': {'only'}, 'advanced': set(), 'motion': {'motionHash'}, 'image': {'imageToken'}}
    kind = args.get('kind', 'groups')
    require(isinstance(kind, str) and kind in specific, '未知执行类型')
    allowed = {'kind', 'rev', 'serial', 'capture', 'wireSha256'} | specific[kind]
    if op == 'run':
        allowed |= {'mode', 'confirmToken'}
    require(not set(args) - allowed, '请勿混用不同类型的执行参数')
    require(type(args.get('capture', False)) is bool, '采集标记必须为布尔值')
    require(kind != 'image' or type(args.get('imageToken')) is str, '请选择已生成的静图')
    if op == 'run' and args.get('mode', 'offline') == 'offline':
        require(
            'serial' not in args and 'confirmToken' not in args and not args.get('capture'), '离线运行不用设备参数'
        )


def plan(app, a, source, summary):
    """Only create a short-lived confirmation handle for the explicitly selected live device."""
    if 'serial' in a:
        app._confirmation = None
    if a.get('rev') is not None:
        app.version(a['rev'])
    jobs = app.packets(a.get('kind', 'groups'), a.get('only'), a)
    if 'motionHash' in a:
        require(a['motionHash'] == jobs[0][1].get('wireSha256'), '动画指纹已变化')
    wire = fingerprint(jobs)
    if a.get('wireSha256') is not None:
        require(a['wireSha256'] == wire, '执行包指纹已变化，请重新预览')
    if 'serial' in a:
        app.idle()
        proof = bound(app, a, jobs, source)
    out = summary([info for _, info in jobs])
    out.update(wireSha256=wire, serial=None, hardware=False)
    if a.get('kind') == 'image':
        out.update(imageCount=1, countUnit=jobs[0][1].get('countUnit', 'image'))
    if 'serial' in a:
        flags = app.device.info['flags']
        out.update(firmwareVersion=hardware.validate_firmware(flags),
                   imageFormats=hardware.image_formats(flags), memoryMinimum=memory_limits(flags, jobs))
        if out['firmwareVersion'] == hardware.COMMUNITY_VERSION:
            if a.get('kind') == 'image':
                out.update(batchTimeoutSeconds=[hardware.image_timeout(flags)], perScanCapture=False)
            else:
                out.update(otpWhitePerBatch=True, batchTimeoutSeconds=[
                    hardware.playback_timeout(flags, p['scans']) for _, p in jobs
                ])
        nonce = secrets.token_hex(24)
        app._confirmation = (nonce, proof, app.device.link, time.monotonic() + TTL)
        out.update(confirmToken=nonce, expiresIn=TTL, serial=a['serial'], requiresConfirmation=True)
    return out


def authorize(app, a, jobs, source):
    """Always compare the newly compiled program before even probing connected hardware."""
    saved = getattr(app, '_confirmation', None)
    app._confirmation = None
    require(saved is not None, '须在计划页逐项确认本次下发')
    nonce, proof, link, until = saved
    require(
        link is not None and link is app.device.link and time.monotonic() <= until, '连接已切换或确认已过期，请重新生成计划'
    )
    require(type(a.get('confirmToken')) is str and a['confirmToken'] == nonce, '下发确认已变化，请重新生成计划')
    require(
        fingerprint(jobs) == a.get('wireSha256') and bound(app, a, jobs, source) == proof,
        '工程、采集、设备或执行内容与确认时不一致，请重新检查',
    )
    if app.cancel.is_set():
        raise hardware.Halt()
    limits = memory_limits(app.device.info['flags'], jobs)
    probe = app.device.probe()
    require(
        probe['stage'] == 'idle'
        and all(probe.get(k, -1) >= value for k, value in limits.items()),
        '板端未空闲或 RAM 不足，未启动',
    )
    if app.cancel.is_set():
        raise ValueError('预检已停止，未驱动实验板')


def finish_batch(app, log_file, stream):
    """Demand an explicit final POF and idle status before the next batch, independently of DONE."""
    stream.flush()
    lines = [json.loads(line)['text'] for line in log_file.read_bytes().splitlines()]
    require(
        lines
        and lines[-1].startswith('HLUT/1 DONE e6 ')
        and lines[-1].endswith(' ESP_OK')
        and not any(
            'power_unknown=1' in t or 'no_POF_ACK=1' in t or t.startswith('HLUT/1 ERR ') for t in lines
        ),
        '终止或供电状态异常，已禁止继续下发',
    )
    start = [i for i, t in enumerate(lines) if t.startswith('HLUT/1 START e6 ')]
    powered = [
        i for i, t in enumerate(lines) if 'E6 DASH phase=powered' in t or 'E6 STREAM powered' in t
    ]
    require(sum(t.startswith('HLUT/1 DONE ') for t in lines) == 1, '完成回执不唯一')
    if start and lines[start[0]].endswith(('workbench', 'stream')):
        require(len(powered) == 1, '波形通电回执不唯一')
    pof = [i for i, t in enumerate(lines) if re.search(r'\bPOF(?: 02/00)?: ESP_OK(?:\s|$)', t)]
    require(
        len(start) == 1
        and pof
        and start[0] <= (powered[-1] if powered else start[0]) < pof[-1] < len(lines) - 1,
        '缺少本批完整下电回执，已停止后续批次',
    )
    if hardware.validate_firmware(app.device.info['flags']) == hardware.COMMUNITY_VERSION:
        receipts.companion_order(lines)
    probe = app.device.probe()
    require(probe['stage'] == 'idle', '下电后设备未确认空闲')
    return probe
