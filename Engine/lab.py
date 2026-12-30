"""Single owner of the USB device, revisioned experiments and evidence."""
from __future__ import annotations
import json, time, secrets, re, statistics, csv, io, zipfile, threading
from pathlib import Path
from datetime import datetime
from collections import deque
from copy import deepcopy
import core, hardware, optics, motion, dw, integration

VERSION = '2.0.0'
import desktop_dispatch as dispatch
import desktop_receipts as receipts


def uid():
    return datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '-' + secrets.token_hex(3)


def write(path, data):
    if path.resolve() != path:
        raise ValueError('不能重定向工作区文件')
    with path.open('x', encoding='utf8') as f:
        json.dump(data, f, ensure_ascii=False, allow_nan=False, indent=2)


def read(path):
    if path.resolve() != path:
        raise ValueError('不能重定向工作区文件')
    return json.loads(path.read_text(encoding='utf8'))


def safe(s):
    if not isinstance(s, str) or not re.fullmatch(r'[\w-]{1,96}', s, re.ASCII):
        raise ValueError('标识无效')
    return s


def summary(details):
    return {
        'batches': details,
        'scans': sum(x['scans'] for x in details),
        'bytes': sum(x['bytes'] for x in details),
        'count': len(details),
    }


def rank(rows):
    good = []
    for r in rows:
        if None in (r.get('dark'), r.get('yellow'), r.get('dE')):
            continue
        cost = round(r['dark'] + r['yellow'] + 0.25 * r['dE'], 3)
        good.append(dict(group=r['name'], loss=cost, dark=r['dark'], yellow=r['yellow'], dE=r['dE']))
    return sorted(good, key=lambda x: x['loss'])


def bundle(root):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for f in root.rglob('*'):
            if f.is_file() and f.resolve() == f and 'frames' not in f.relative_to(root).parts:
                z.write(f, f.relative_to(root).as_posix())
    return out.getvalue()


def advanced_dw(p):
    if not isinstance(p, dict):
        raise ValueError('多轨工程格式不正确')
    if p.get('cycles', 1) != 1 or p.get('cycle_gap', 'none') != 'none':
        raise ValueError('旧工程中的全局附加循环须先展开为步骤')
    if type(p.get('ram_mhz', 24)) is not int or p.get('ram_mhz', 24) not in (12, 24):
        raise ValueError('RAM 只支持 12 或 24 MHz')
    if not isinstance(p.get('banks'), list) or any(
        not isinstance(b, dict) or b.get('align', 'end') not in ('start', 'end') for b in p['banks']
    ):
        raise ValueError('波形表对齐方式应为 start 或 end')
    data, detail = dw.compile_program(p)
    detail['upperMs'] = detail.pop('estimatedMs')
    detail.update(
        groups=['LUT'],
        ram_mhz=p.get('ram_mhz', 24),
        slots=[sum(bool(t) for t in b['slots']) for b in p['banks']],
        steps=detail['scans'],
        cycles=1,
    )
    return data, detail


def clock_rows(item):
    """Count hardware scans by exact waveform. Coactive groups share time slots."""
    timing = item.get('timing', {}).get('timing', [])
    info = item['plan']
    groups = {}
    for i, t in enumerate(timing):
        bank = t['bank']
        if info.get('assignments'):
            j = i % info['steps']
            if bank != info['bankIndex'][j]:
                raise ValueError('下位机返回的波形表顺序不同')
            for name, code in zip(info['groups'], info['assignments'][j]):
                seq = ' '.join(f'{k}:{w}' for k, w in info['lut'][bank]['slots'][code])
                groups.setdefault((name, bank, code, seq), []).append(t)
        else:
            groups.setdefault(('DW2' if info.get('segments') else 'LUT', bank, '—', '整扫'), []).append(t)
    return [
        dict(
            group=g,
            bank=b,
            slot=c,
            pattern=p,
            scans=len(ts),
            busy=sum(r['busy_us'] for r in ts),
            elapsed=sum(r['elapsed_us'] for r in ts),
        )
        for (g, b, c, p), ts in groups.items()
    ]


def export_clocks(item, dest):
    rows = clock_rows(item)
    if not rows:
        return
    with (dest / 'clocks.csv').open('x', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


class Lab:
    def __init__(self, root, results=None):
        self.root = Path(root).resolve()
        self.versions = self.root / 'versions'
        self.runs = self.root / 'runs'
        self.files = (Path(results) if results is not None else self.root) / 'assets'
        for p in (self.versions, self.runs, self.files):
            p.mkdir(parents=True, exist_ok=True)
        self.mutex = threading.RLock()
        self.device = hardware.Device()
        self.images = integration.Images()
        self.cancel = threading.Event()
        self.preparing = False
        self.gridSession = None
        self._confirmation = None
        self.live = None
        self.active = False
        self.busy = False
        self.movie = None
        self.events = deque(maxlen=32)
        self.error = ''
        for path in sorted(self.versions.glob('*.json'), reverse=True):
            try:
                doc = read(path)
                core.valid(doc['project'])
                if (
                    not isinstance(doc['camera'], dict)
                    or not isinstance(doc['advanced'], dict)
                    or type(doc['rev']) is not int
                ):
                    raise ValueError('工程格式不正确')
                self.doc = doc
                break
            except (TypeError, KeyError, ValueError, IOError):
                self.error = '已跳过不完整存档，原件已保留'
        else:
            self.doc = {
                'rev': 0,
                'project': deepcopy(core.BASE),
                'advanced': read(Path(__file__).resolve().parent / 'examples' / 'advanced.json'),
                'camera': {
                    'serial': '',
                    'zoom': 2.0,
                    'fps': 60,
                    'desktopCalibrated': False,
                    'corners': [],
                    'latency': 95,
                    'white': '',
                    'formed': 5,
                    'exit': 0,
                },
                'source': '初始化',
            }
        self.library = {}
        for f in sorted(self.runs.glob('*/result.json'), reverse=True):
            try:
                t = read(f)
                if safe(t['id']) != f.parent.name:
                    continue
                self.library[t['id']] = self._brief(t)
            except (KeyError, ValueError, IOError):
                continue

    def _overlay(self, t):
        # Keep source receipts immutable, even after manual review. Show later review state.
        if t.get('mode') != 'hardware' or 'confirmedWire' not in t:
            return
        sidecar = self.runs / safe(t['id']) / 'receipt.json'
        if sidecar.is_file() and sidecar.resolve() == sidecar:
            try:
                t['receipt'] = read(sidecar)
            except (ValueError, IOError):
                t['receipt'] = {'status': 'needs_review', 'reason': '回执文件不完整'}
        if t.get('status') == 'completed' and t.get('receipt', {}).get('status') != 'verified':
            t.update(status='needs_review', error=t.get('receipt', {}).get('reason', '尚未确认完整回执'))

    def _brief(self, t):
        self._overlay(t)
        return {
            k: t.get(k)
            for k in (
                'id',
                'title',
                'status',
                'rev',
                'kind',
                'mode',
                'scans',
                'countUnit',
                'done',
                'created',
                'error',
                'scores',
                'speed',
                'capture',
                'source',
                'cameraError',
                'receipt',
            )
        }

    def asset(self, name):
        if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]+\.[a-z0-9]{2,6}', name):
            raise ValueError('文件名无效')
        path = self.files / name
        if not path.is_file() or path.resolve() != path:
            raise ValueError('未找到本次导入的文件')
        return path

    def upload(self, ext, buf):
        ext = ext.lower()
        if ext not in (
            'png',
            'apng',
            'jpeg',
            'jpg',
            'gif',
            'webp',
            'bmp',
            'mp4',
            'm4v',
            'mov',
            'mkv',
            'avi',
            'webm',
            'bin',
        ):
            raise ValueError('不支持这种文件类型')
        name = uid() + '.' + ext
        with (self.files / name).open('xb') as f:
            f.write(buf)
        return {'file': name}

    def idle(self):
        if self.active or self.busy or self.preparing:
            raise ValueError('设备或相机正忙，等待当前操作完成')

    def version(self, rev):
        if type(rev) is not int or rev != self.doc['rev']:
            raise ValueError('其他窗口或 MCP 已修改，请刷新后重试')

    def save(self, rev, source, **changes):
        self.version(rev)
        d = {**self.doc, **changes, 'rev': rev + 1, 'source': source, 'stamp': uid()}
        write(self.versions / f'{rev+1:010d}-{d["stamp"]}.json', d)
        self.doc = d
        return {'rev': d['rev'], 'source': source}

    def status(self):
        return dict(
            version=VERSION,
            edition='community',
            model=None,
            defaults={},
            rev=self.doc['rev'],
            source=self.doc['source'],
            active=self.active,
            preparing=self.preparing,
            device=deepcopy(self.device.info),
            extensions=[],
            job=deepcopy(self.live),
            log=list(self.events),
            warning=self.error,
            motion=deepcopy(self.movie['summary']) if self.movie else None,
            cameraBusy=self.busy,
        )

    def packets(self, kind, only=None, options=None):
        if kind == 'image':
            return [self.images.job(options['imageToken'])]
        if kind == 'groups':
            return [([data], info) for data, info in core.plan(self.doc['project'], only)]
        if kind == 'advanced':
            data, info = advanced_dw(self.doc['advanced'])
            return [([data], info)]
        if kind == 'motion':
            if not self.movie:
                raise ValueError('请先编译素材')
            s = self.movie['summary']
            if s.get('previewOnly') is not True and not s['streamable']:
                raise ValueError('请缩短片段或增大像素分块')
            return [(self.movie['wires'], dict(s, groups=['DW2']))]
        raise ValueError('未知运行模式')

    def invoke(self, op, a, source='GUI'):
        if not isinstance(a, dict):
            raise ValueError('需要参数对象')
        if op in ('plan', 'run'):
            dispatch.check_request(op, a)
        if op in ('pending', 'reconcile'):
            with self.mutex:
                if op == 'pending':
                    return {'items': receipts.pending(self.root)}
                self.idle()
                value = receipts.reconcile(self.root, a)
                rid = value['runId']
                path = self.runs / rid / 'result.json'
                if path.is_file():
                    self.library[rid] = self._brief(read(path))
                    if self.live and self.live.get('id') == rid:
                        self.live.update(self.library[rid])
                if not receipts.pending(self.root) and self.error.startswith('驱动回执'):
                    self.error = ''
                return value
        if op in integration.OPS:
            return integration.catalog_ops(self, op, a, source)
        if op == 'devices':
            return {'ports': hardware.ports(), 'camera': optics.devices()}
        if op == 'stop':
            requested = self.active or self.preparing
            # Stop also revokes a preflight that is awaiting user confirmation.
            revoked = self._confirmation is not None
            self._confirmation = None
            if requested:
                self.cancel.set()
            return {'requested': requested or revoked, 'confirmationRevoked': revoked}
        if op in ('camera', 'motion_build', 'connect', 'disconnect', 'probe', 'sleep_image'):
            with self.mutex:
                self.idle()
                self.busy = True
                cam = self.doc['camera']
            try:
                if op == 'sleep_image':
                    return self.device.sleep_image()
                if op == 'probe':
                    return self.device.probe()
                if op == 'connect':
                    self._confirmation = None
                    dev = self.device.connect(a.get('port'))
                    self.gridSession = None
                    if 'grid-boot-v1' in dev.get('flags', []):
                        try:
                            self.gridSession = receipts.grid_state(self.device)
                        except Exception:
                            self.device.release()
                            raise
                    return dev
                if op == 'disconnect':
                    self._confirmation = None
                    self.gridSession = None
                    self.device.release()
                    return {'connected': False}
                if op == 'camera':
                    action = a['action']
                    if action not in ('open', 'close', 'status', 'preview', 'capture', 'zoom'):
                        raise ValueError('未知相机动作')
                    dest = self.files / (uid() + '.png') if action in ('preview', 'capture') else None
                    reply = optics.camera(
                        action, serial=cam['serial'], zoom=cam['zoom'], fps=cam['fps'], path=dest
                    )
                    return reply
                paths = [self.asset(f) for f in a.get('files', [])]
                movie = motion.build(
                    paths if len(paths) > 1 else paths[0] if paths else None,
                    **{
                        k: a[k]
                        for k in (
                            'frames',
                            'block',
                            'start',
                            'fps',
                            'cleanup',
                            'pattern',
                            'profile',
                            'recovery',
                        )
                        if k in a
                    },
                )
                with self.mutex:
                    self.movie = movie
                return {
                    k: movie[k]
                    for k in (
                        ('summary',) if source == 'MCP' else ('summary', 'previews', 'action_previews')
                    )
                }
            finally:
                self.busy = False
        with self.mutex:
            if op == 'status':
                return self.status()
            if op == 'document':
                return deepcopy(self.doc)
            if op == 'save':
                key = a['key']
                v = a['value']
                if key == 'project':
                    v = core.valid(v)
                elif key == 'advanced':
                    if (
                        not isinstance(v, dict)
                        or not isinstance(v.get('banks'), list)
                        or not isinstance(v.get('frames'), list)
                    ):
                        raise ValueError('需要 banks 与 frames')
                    # Validate the table and individual steps even for drafts whose aggregate is over budget.
                    dw.compile_program(
                        dict(pll=v.get('pll', 7), banks=v['banks'], frames=[dict(bank=0, rects=[])])
                    )
                    dw.integer(len(v['frames']), 1, 210, '步骤数')
                    for frame in v['frames']:
                        if not isinstance(frame, dict):
                            raise ValueError('步骤格式不正确')
                        dw.integer(frame.get('repeat', 1), 1, 210, '重复次数')
                        dw.integer(frame.get('bank'), 0, len(v['banks']) - 1, '表索引')
                        if 'pixels' in frame:
                            rows = frame['pixels']
                            if (
                                'rects' in frame
                                or not isinstance(rows, list)
                                or len(rows) != 240
                                or any(
                                    not isinstance(r, str) or not dw.RASTER_ROW.fullmatch(r)
                                    for r in rows
                                )
                            ):
                                raise ValueError('无效的 240×240 动作位面')
                        else:
                            dw.compile_program(
                                dict(
                                    banks=[v['banks'][frame['bank']]],
                                    frames=[dict(bank=0, rects=frame.get('rects'))],
                                )
                            )
                elif key == 'camera':
                    saved = v.get('desktopCalibrated')
                    if 'desktopCalibrated' in v and type(saved) is not bool:
                        raise ValueError('请确认本次是否明确保存了四角标定')
                    if saved is True and 'corners' not in v:
                        raise ValueError('保存标定需要同时提交本次四个角点')
                    prior = self.doc['camera']
                    # A camera can crop differently at another frame rate even
                    # with the same lens and a 1920 x 1080 output.
                    change = any(v.get(k, prior.get(k)) != prior.get(k) for k in ('serial', 'zoom', 'fps'))
                    old_points = prior.get('corners', [])
                    if change and saved and prior.get('desktopCalibrated') and v.get('corners') == old_points:
                        raise ValueError('采集设置已变化，请先保存设置，重新取景后标定四角')
                    if change and v.get('white') and v.get('white') == prior.get('white'):
                        raise ValueError('采集设置已变化，请重新拍摄同位白底')
                    v = {**prior, **({'white': '', 'corners': []} if change else {}), **v}
                    if change and not saved:
                        v['corners'] = []
                    v['desktopCalibrated'] = saved is True or (
                        saved is None and not change and prior.get('desktopCalibrated', False)
                        and v.get('corners') == old_points
                    )
                    if type(v.get('paced', False)) != bool:
                        raise ValueError('无效的分片设置')
                    if (
                        type(v['zoom']) not in (int, float)
                        or not 1 <= v['zoom'] <= 10
                        or type(v['fps']) is not int or v['fps'] not in (30, 60)
                    ):
                        raise ValueError('相机参数错误')
                    if not isinstance(v['serial'], str) or not re.fullmatch(
                        r'[a-zA-Z0-9_.-]{0,80}', v['serial']
                    ):
                        raise ValueError('USB ID 格式错误')
                    if v.get('white'):
                        self.asset(v['white'])
                    pts = v.get('corners')
                    if (
                        not isinstance(pts, list)
                        or len(pts) not in (0, 4)
                        or any(
                            not isinstance(p, list)
                            or len(p) != 2
                            or any(type(n) not in (float, int) or not 0 <= n <= 60000 for n in p)
                            for p in pts
                        )
                    ):
                        raise ValueError('请提供四个图像坐标')
                    if type(v['latency']) not in (int, float) or not -1500 <= v['latency'] <= 1500:
                        raise ValueError('时差超界')
                    for k in ('formed', 'exit'):
                        dw.integer(v[k], 0, 210, k)
                    if v['desktopCalibrated']:
                        optics._perspective(pts, (1920, 1080))
                else:
                    raise ValueError('未知的存档类型')
                if key == 'advanced' and not a.get('sameOrigin'):
                    return self.save(a['rev'], source, advanced=v, origin=None)
                return self.save(a['rev'], source, **{key: v})
            if op == 'patch':
                self.version(a['rev'])
                p = deepcopy(self.doc['project'])
                for k in ('pll', 'cycles', 'ticks', 'mode', 'name'):
                    if k in a:
                        p[k] = a[k]
                if 'wave' in a:
                    i = dw.integer(a['group'], 0, len(p['groups']) - 1, '组号')
                    p['groups'][i]['wave'] = a['wave']
                return self.save(a['rev'], source, project=core.valid(p))
            if op == 'sweep':
                p = core.sweep(
                    self.doc['project'], a['group'], a['phase'], a['values'], a.get('balance')
                )
                if a.get('apply') is True:
                    return self.save(a['rev'], source, project=p)
                return p
            if op == 'point':
                return core.inspect_point(self.doc['project'], a.get('batch', 0), a['x'], a['y'])
            if op == 'plan':
                return dispatch.plan(self, a, source, summary)
            if op == 'versions':
                return [p.stem for p in sorted(self.versions.glob('*.json'), reverse=True)]
            if op == 'restore':
                data = read(self.versions / (safe(a['id']) + '.json'))
                return self.save(
                    a['rev'],
                    source,
                    project=data['project'],
                    advanced=data['advanced'],
                    camera=data['camera'],
                    origin=data.get('origin'),
                )
            if op == 'history':
                return [self.library[k] for k in sorted(self.library, reverse=True)]
            if op == 'result':
                result = read(self.runs / safe(a['id']) / 'result.json')
                self._overlay(result)
                for item in result['batches']:
                    try:
                        item['clocks'] = clock_rows(item)
                    except (IndexError, KeyError, ValueError, TypeError) as exc:
                        item['clockError'] = str(exc)
                        item['clocks'] = []
                        if result.get('status') == 'completed':
                            result.update(status='needs_review', error=str(exc))
                return result
            if op == 'load_run':
                doc = read(self.runs / safe(a['id']) / 'document.json')
                kind = read(self.runs / safe(a['id']) / 'result.json')['kind']
                if kind == 'advanced':
                    return self.save(
                        a['rev'], source, advanced=doc['advanced'], origin=doc.get('origin')
                    )
                if kind == 'groups':
                    return self.save(a['rev'], source, project=doc['project'])
                raise ValueError('动画记录保留编译包，请从原素材重新编译')
            if op in ('measure', 'palette'):
                cam = self.doc['camera']
                image = self.asset(a['file'])
                if 'corners' not in a and not cam.get('desktopCalibrated'):
                    raise ValueError('请标定本机位四角或显式传入本次几何角点')
                corners = a.get('corners', cam['corners'])
                if op == 'palette':
                    res = optics.palette(image, corners, a['regions'])
                else:
                    info = (
                        core.plan(self.doc['project'], a.get('only'))[a.get('batch', 0)][1]
                        if 'regions' not in a
                        else {}
                    )
                    white = a.get('white', cam.get('white'))
                    res = optics.measure(
                        image,
                        corners,
                        a.get('regions', info.get('regions')),
                        self.asset(white) if white else None,
                        a.get('reference', info.get('white')),
                        palette=a.get('palette'),
                    )
                    res['ranking'] = rank(res['rows'])
                write(
                    self.files / (uid() + '-' + op + '.json'),
                    dict(image=image.name, corners=corners, result=res),
                )
                return res
            if op == 'run':
                self.idle()
                self.version(a['rev'])
                self.cancel = threading.Event()
                self.preparing = True
                try:
                    return self._schedule(a, source)
                finally:
                    self.preparing = False
            raise ValueError('未知操作')

    def _schedule(self, a, source):
        mode = a.get('mode', 'offline')
        kind = a.get('kind', 'groups')
        if mode not in ('hardware', 'offline'):
            raise ValueError('模式无效')
        if mode == 'hardware' and (
            not self.device.info or not a.get('serial') or self.device.info['serial'] != a['serial']
        ):
            raise ValueError('请连接 E6 实验板并核对 USB 序列号')
        if kind == 'motion' and (
            not self.movie or a.get('motionHash') != self.movie['summary']['wireSha256']
        ):
            raise ValueError('动画已变化，请重新预览')
        jobs = self.packets(kind, a.get('only'), a)
        if mode == 'hardware':
            dispatch.authorize(self, a, jobs, source)
        capture = mode == 'hardware' and a.get('capture') is True
        if capture and self.doc['camera'].get('paced'):
            for packets, info in jobs:
                if not info.get('native'):
                    hardware.pace_budget(packets)
        title = jobs[0][1].get('title') or {'motion': '六色动画', 'advanced': '多轨编排'}.get(
            kind, self.doc['project']['name']
        )
        run = dict(
            id=uid(),
            title=title,
            mode=mode,
            kind=kind,
            status='running',
            rev=a['rev'],
            scans=sum(info['scans'] for _, info in jobs),
            countUnit=jobs[0][1].get('countUnit', 'image' if kind == 'image' and mode == 'offline' else 'scan'),
            done=0,
            source=source,
            capture=capture,
            created=datetime.now().isoformat(timespec='seconds'),
            batch=0,
            count=len(jobs),
            scores=[],
            error='',
        )
        # Revisions are replaced as whole objects, never mutated during a run.
        runtime_doc = self.doc
        if mode == 'hardware':
            run['confirmedWire'] = a['wireSha256']
        if self.cancel.is_set():
            raise ValueError('预检已停止，未驱动实验板')
        self.active = True
        self.events.clear()
        self.live = deepcopy(run)
        threading.Thread(target=self._execute, args=(run, runtime_doc, jobs), daemon=False).start()
        return run.copy()

    def _execute(self, t, doc, jobs):
        folder = self.runs / t['id']
        cam = doc['camera']
        scores = []
        t['batches'] = []
        t['device'] = self.device.info if t['mode'] == 'hardware' else None
        stream = None

        def log(line, ns=None):
            stream.write(
                json.dumps(dict(ns=ns or time.perf_counter_ns(), text=line), ensure_ascii=False) + '\n'
            )
            if ' scan=' not in line and ' SCREDIT ' not in line and ' SREADY ' not in line:
                if self.mutex.acquire(blocking=False):
                    try:
                        self.events.append(line)
                        if 'powered' in line:
                            self.live['phase'] = '扫描中'
                        if 'POF:' in line:
                            self.live['phase'] = '面板下电'
                    finally:
                        self.mutex.release()

        try:
            if folder.resolve() != folder:
                raise ValueError('不能重定向运行目录')
            folder.mkdir()
            write(folder / 'document.json', doc)
            for j, (packets, info) in enumerate(jobs, 1):
                if self.cancel.is_set():
                    raise hardware.Halt()
                dest = folder / f'{j:02d}'
                dest.mkdir()
                log_file = dest / 'serial.jsonl'
                if stream:
                    stream.close()
                stream = log_file.open('x', encoding='utf8', buffering=65536)
                t['batch'] = j
                with self.mutex:
                    phase = '静图刷新' if t['kind'] == 'image' else '准备白底'
                    self.live.update(batch=j, phase=phase if t['device'] else '离线编译')
                item = dict(plan=info)
                t['batches'].append(item)
                for k, data in enumerate(packets, 1):
                    filename = (
                        'image-' + info['mode'] + '.bin'
                        if t['kind'] == 'image'
                        else f'packet-{k:02d}.dw{chr(data[2])}'
                    )
                    with (dest / filename).open('xb') as f:
                        f.write(data)
                write(dest / 'plan.json', info)
                quantity = '1 幅' if t['kind'] == 'image' else f'{info["scans"]} 扫'
                log(f'第 {j}/{len(jobs)} 批 · {quantity} · {info["bytes"]} B')
                if t['device']:
                    if self.cancel.is_set():
                        raise hardware.Halt()
                    if t['capture']:
                        optics.camera(
                            'start',
                            serial=cam['serial'],
                            zoom=cam['zoom'],
                            fps=cam['fps'],
                            path=dest / 'frames',
                        )
                    try:
                        if t['capture']:
                            optics.await_archive()
                        if self.cancel.is_set():
                            raise hardware.Halt()
                        if j == 1:
                            receipts.reserve(self.root, t, self.device, self.gridSession)
                        if self.cancel.is_set():
                            raise hardware.Halt()
                        if info.get('native'):
                            outcome = self.device.native(
                                packets[0] if packets else None, info, log, self.cancel
                            )
                            if t['kind'] == 'image':
                                t['scans'] = outcome['completed']
                        else:
                            self.device.paced = bool(t['capture'] and cam.get('paced'))
                            try:
                                if self.device.paced:
                                    log('USB 相机并用 · 每次最多写 64 字节')
                                outcome = self.device.play(
                                    packets, log, self.cancel, info.get('ram_mhz', 24)
                                )
                            finally:
                                self.device.paced = False
                        outcome['confirmedIdle'] = dispatch.finish_batch(self, log_file, stream)
                        item['timing'] = outcome
                        write(dest / 'timing.json', outcome)
                        export_clocks(item, dest)
                        t['done'] += outcome['completed']
                        if not info.get('native'):
                            t['speed'] = round(
                                sum(x['timing']['completed'] for x in t['batches'])
                                * 1e6
                                / sum(x['timing']['elapsedUs'] for x in t['batches']),
                                3,
                            )
                        if t['capture']:
                            time.sleep(0.4)
                    finally:
                        if t['capture']:
                            item['recording'] = optics.camera('stop')
                            rec = item['recording']
                            if rec.get('error') or rec.get('dropped') or not rec.get('frames'):
                                t['cameraError'] = rec.get('error') or (
                                    f"写入丢失 {rec['dropped']} 帧，保留原件且不作光学评分"
                                    if rec.get('dropped')
                                    else '没有可用后摄帧'
                                )
                                item['opticalError'] = t['cameraError']
                    if t.get('cameraError'):
                        if j < len(jobs):
                            raise RuntimeError('采集异常，未运行后续批次')
                        continue
                    if t['capture'] and t['kind'] == 'groups' and not self.cancel.is_set():
                        with self.mutex:
                            self.live.update(phase='光学分析')
                        try:
                            white = self.asset(cam['white']) if cam['white'] else None
                            trace = optics.trace(
                                dest / 'frames',
                                cam['corners'],
                                info['regions'],
                                info['white'],
                                outcome,
                                info['steps'],
                                info['cycles'],
                                min(info['steps'], cam['formed']) or None,
                                min(info['steps'], cam['exit']) or None,
                                cam['latency'],
                                white,
                            )
                            item['trace'] = trace
                            passed = [
                                row
                                for row in trace['summary']
                                if row.get('validCycles') == info['cycles']
                                and (row.get('formedDark') or 0) >= 3
                                and trace['formedStep'] != trace['exitStep']
                                and all(
                                    r['formedFile'] != r['exitFile']
                                    for r in trace['rows']
                                    if r['name'] == row['name']
                                )
                            ]
                            if len(passed) != len(trace['summary']):
                                trace['warnings'].append('有缺帧、同帧或末轮显影暗差不足 3 的组，仅显示原始观测，不进行整组排名')
                            write(dest / 'trace.json', trace)
                            scores.extend(rank(passed))
                            with (dest / 'optical.csv').open('x', encoding='utf-8-sig', newline='') as f:
                                writer = csv.DictWriter(f, fieldnames=list(trace['rows'][0]))
                                writer.writeheader()
                                writer.writerows(trace['rows'])
                        except Exception as exc:
                            item['opticalError'] = str(exc)
                with self.mutex:
                    self.live.update(done=t['done'], speed=t.get('speed'))
            if scores and len(scores) == sum(len(i['groups']) for _, i in jobs):
                # Median across forward/reverse repeats. Do not elect a winner from a missing group.
                unique = sorted(set(s['group'] for s in scores))
                t['scores'] = sorted(
                    [
                        dict(
                            group=k,
                            observations=sum(x['group'] == k for x in scores),
                            **{
                                col: round(
                                    statistics.median(x[col] for x in scores if x['group'] == k), 3
                                )
                                for col in ('loss', 'dark', 'yellow', 'dE')
                            },
                        )
                        for k in unique
                    ],
                    key=lambda x: x['loss'],
                )
            t['status'] = 'compiled' if t['mode'] == 'offline' else 'completed'
        except hardware.Halt:
            t['status'] = 'stopped'
        except Exception as exc:
            t.update(status='failed', error=str(exc))
        finally:
            if t['capture']:
                try:
                    optics.camera('close')
                except Exception as exc:
                    t['cameraError'] = str(exc)
            try:
                if stream:
                    stream.close()
                write(folder / 'result.json', t)
                if t['mode'] == 'hardware':
                    try:
                        update = receipts.audit(self.root, folder, t)
                        if update:
                            t['receipt'] = update
                            if update['status'] == 'needs_review':
                                self.error = '驱动回执待核对 · ' + update['reason']
                                if t['status'] == 'completed':
                                    t.update(status='needs_review', error=self.error)
                        elif t['status'] == 'completed':
                            raise ValueError('缺少执行前登记')
                    except Exception as exc:
                        self.error = '驱动回执未通过 · ' + str(exc)[:200]
                        t['receipt'] = {'status': 'needs_review', 'reason': self.error}
                        if t['status'] == 'completed':
                            t.update(status='needs_review', error=self.error)
            except Exception as exc:
                t.update(status='failed', error='存档失败 ' + str(exc))
            with self.mutex:
                self.library[t['id']] = self._brief(t)
                self.live = {**self._brief(t), 'phase': '结束'}
                self.active = False
