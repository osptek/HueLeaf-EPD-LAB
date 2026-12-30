"""Lab 2.0 native request extensions. No HTTP, web UI, remote files or task automation."""
from __future__ import annotations

import base64
import binascii
import copy
import io
import json
import threading
import zipfile
from pathlib import Path

import hardware
import lab
import library
import motion
import optics
import solver_port
import model_store
import model_tools
import palette
from mcp_schemas import tools as base_tools

LIMIT = 128 * 1024 * 1024
FILES = {'library', 'record', 'open_record', 'snapshot', 'plan', 'run', 'download'}
MCP_EXTRAS = {
    'ports': ('仅列出 ESP32 USB 候选串口，不握手、不启动 ADB。', {}, []),
    'asset': ('读取成果目录中的已导入素材，以 Base64 返回。', {'name': 'string'}, ['name']),
    'upload': (
        '导入本地图片、视频或静图 BIN。ext 为无点后缀，data 为 Base64。',
        {'ext': 'string', 'data': 'string'},
        ['ext', 'data'],
    ),
    'download': (
        '导出 groups、advanced、movie、image-令牌、lib-档案号或实验 ID。返回文件名与 Base64。',
        {'kind': 'string'},
        ['kind'],
    ),
    'evidence': (
        '读本机实验的一帧 JPEG，以 Base64 返回。batch 从 1 起，frame 使用原帧编号。',
        {'run': 'string', 'batch': 'integer', 'frame': 'integer'},
        ['run', 'batch', 'frame'],
    ),
}


def make_tools():
    table = copy.deepcopy(base_tools)
    for name, (desc, fields, required) in MCP_EXTRAS.items():
        key = 'epd_' + name
        table[key] = dict(
            name=key,
            description=desc,
            inputSchema=dict(
                type='object',
                properties={k: {'type': v} for k, v in fields.items()},
                required=required,
                additionalProperties=False,
            ),
            annotations=dict(readOnlyHint=name not in ('upload', 'ports'), openWorldHint=False),
        )
    table.update(solver_port.describe())
    table.update(model_tools.describe())
    return table


def binary(blob, **meta):
    if len(blob) > LIMIT:
        raise ValueError('文件超过 128 MiB，请从本机目录查看')
    return dict(data=base64.b64encode(blob).decode('ascii'), **meta)


def upload(app, args):
    encoded = args.get('data')
    ext = args.get('ext')
    if not isinstance(ext, str) or not isinstance(encoded, str) or len(encoded) > 4 * ((LIMIT + 2) // 3):
        raise ValueError('请选择不超过 128 MiB 的文件')
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as e:
        raise ValueError('无效的 Base64 文件内容') from e
    if not 0 < len(raw) <= LIMIT:
        raise ValueError('文件为空或超过 128 MiB')
    if ext.lower() == 'bin':
        # A BIN has no header. Accept only retained image formats; the final
        # import repeats the per-mode check against the selected palette.
        modes = {28800: ('e6n4',), 43200: ('e6q6', 'e6f6')}.get(len(raw), ())
        for k in modes:
            try:
                palette.unpack(raw, k)
                break
            except ValueError:
                continue
        else:
            raise ValueError('只接受当前六色或 48 色档内的有效裸图')
    return app.upload(ext, raw)


def evidence(app, args):
    run = lab.safe(args.get('run'))
    batch, frame = args.get('batch'), args.get('frame')
    if type(batch) != int or type(frame) != int or not (1 <= batch <= 99999 and 0 <= frame <= 99999999):
        raise ValueError('批次或帧编号无效')
    if run not in app.library:
        raise ValueError('未找到此场实验')
    path = app.runs / run / f'{batch:02d}' / 'frames' / f'{frame:06d}.jpg'
    if not path.is_file() or path.resolve() != path or path.stat().st_size > LIMIT:
        raise ValueError('原帧不存在或无法读取')
    raw = path.read_bytes()
    if not raw.startswith(bytes((255, 216, 255))):
        raise ValueError('原始记录不是 JPEG')
    return binary(raw)


def download(app, args):
    item = lab.safe(args.get('kind'))
    if item.startswith('lib-'):
        payload = library.export(item[4:])
    elif item.startswith('image-'):
        raw, meta = app.images.fetch(item[6:])
        return binary(raw, name='HueLeaf-' + meta['mode'] + '-' + meta['fnv'] + '.bin')
    elif item == 'movie':
        if not app.movie:
            raise ValueError('请先编译动画')
        payload = motion.export_zip(app.movie)
    elif item in ('groups', 'advanced'):
        buf = io.BytesIO()
        with app.mutex, zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
            # Export the requested document only, never include a camera identity or unrelated draft.
            section = 'project' if item == 'groups' else 'advanced'
            selected = {'rev': app.doc['rev'], section: app.doc[section]}
            z.writestr('document.json', json.dumps(selected, ensure_ascii=False, indent=2))
            for n, (packets, info) in enumerate(app.packets(item), 1):
                z.writestr(f'{n:02d}-plan.json', json.dumps(info, ensure_ascii=False, indent=2))
                z.writestr(f'{n:02d}.dw{chr(packets[0][2])}', packets[0])
        payload = buf.getvalue()
    else:
        folder = app.runs / item
        if (
            item not in app.library
            or folder.resolve() != folder
            or not (folder / 'result.json').is_file()
        ):
            raise ValueError('实验未结束或不存在')
        payload = lab.bundle(folder)
    return binary(payload, name=f'EPD-{item}.zip')


class DesktopLab(lab.Lab):
    """A broken parent pipe is a permanent stop, independent of per-run tokens."""

    def __init__(self, data, results):
        self.parent_lost = threading.Event()
        super().__init__(data, results)

    def lose_parent(self):
        # No mutex: _schedule holds it during potentially slow preflight.
        # Set the latch first. A concurrent run could replace self.cancel.
        self.parent_lost.set()
        self.cancel.set()
        super().invoke('stop', {}, 'GUI')

    def _schedule(self, a, source):
        # Lab.invoke allocates a new self.cancel just before entering here.
        # EOF before that assignment is caught by the latch. EOF after it
        # signals this token throughout preflight and physical execution.
        if self.parent_lost.is_set():
            self.cancel.set()
            raise ValueError('工作台连接已断开，未启动实验')
        return super()._schedule(a, source)


class Desktop:
    def __init__(self, data: Path, results: Path):
        self.app = DesktopLab(data, results)
        palette.configure(results)
        self.models = model_store.Store(data)
        library.BOOK = results / 'catalog.zip'
        self.last_book = object()
        self.tools = make_tools()
        self.closed = False

    def refresh_catalog(self):
        try:
            st = library.BOOK.stat()
            current = (st.st_mtime_ns, st.st_ino, st.st_size)
        except FileNotFoundError:
            current = None
        if current != self.last_book:
            for func in (library._index, library._by_id, library._validated):
                func.cache_clear()
            self.last_book = current

    def close(self):
        app = self.app
        if self.closed:
            return {'closed': True}
        if app.active or app.busy or app.preparing:
            raise ValueError('当前任务未完成，请稍后再关闭')
        with app.mutex:
            app.idle()
            if optics.camera('status').get('recording'):
                raise ValueError('正在采集，请先结束当前实验')
            optics.camera('close')
            app.device.release()
            self.closed = True
        return {'closed': True}

    def call(self, op, args):
        if self.app.parent_lost.is_set():
            raise ValueError('工作台连接已断开')
        if not isinstance(op, str) or not isinstance(args, dict):
            raise ValueError('需要操作名和参数对象')
        if op == 'shutdown':
            return self.close()
        if op == 'mcp_list':
            return dict(tools=list(self.tools.values()))
        origin = 'GUI'
        if op == 'mcp_call':
            name = args.get('name')
            if type(name) != str or name not in self.tools:
                raise ValueError('未找到此 MCP 工具')
            schema = self.tools[name]['inputSchema']
            args = args.get('arguments', {})
            if (
                not isinstance(args, dict)
                or set(args) - schema['properties'].keys()
                or set(schema['required']) - args.keys()
            ):
                raise ValueError('参数不符合工具定义')
            op = name[4:]
            origin = 'MCP'
        if 'epd_' + op in model_tools.TOOLS:
            return model_tools.invoke(self.models, self.app, op, args)
        if op == 'status':
            result = self.app.invoke(op, args, origin)
            try:
                catalog = self.models.catalog()
                result['activeModelId'] = catalog['active']
                result['model'] = next((r['name'] for r in catalog['items'] if r['id'] == catalog['active']), None)
            except (OSError, ValueError, KeyError, TypeError):
                result['warning'] = '模型索引异常，请核对本地模型目录'
            return result
        if op in ('solver_request', 'solver_check', 'solver_apply'):
            return solver_port.invoke(self.app, op, args, origin)
        if op in FILES:
            self.refresh_catalog()
        if op == 'ports':
            return dict(ports=hardware.ports())
        if op == 'asset':
            f = self.app.asset(args.get('name'))
            if f.resolve() != f or f.stat().st_size > LIMIT:
                raise ValueError('素材路径或大小无效')
            return binary(f.read_bytes())
        if op == 'upload':
            return upload(self.app, args)
        if op == 'download':
            return download(self.app, args)
        if op == 'evidence':
            return evidence(self.app, args)
        if op in ('versions', 'history'):
            offset = args.get('offset', 0)
            limit = args.get('limit')
            if (
                type(offset) != int
                or offset < 0
                or limit is not None
                and (type(limit) != int or limit < 1)
            ):
                raise ValueError('起始位置或每页数量无效')
            with self.app.mutex:
                if op == 'history':
                    keys = sorted(self.app.library, reverse=True)
                    return [
                        self.app.library[k]
                        for k in keys[offset : None if limit is None else offset + limit]
                    ]
                names = sorted(
                    (p.stem for p in self.app.versions.glob('*.json') if p.is_file()), reverse=True
                )
                return names[offset : None if limit is None else offset + limit]
        return self.app.invoke(op, args, origin)
