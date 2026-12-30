"""Adapters for imported media, user templates and native image codes."""
from __future__ import annotations
import hashlib, threading
from collections import OrderedDict
from copy import deepcopy
import library, motion_profiles, palette, dw


def image_token(mode, raw, table):
    return hashlib.sha256(b'HUELEAF-CE-IMAGE\0' + mode.encode('ascii') + b'\0' + table.encode('ascii') + raw).hexdigest()


def matrix(draft, bank=0, first=1, second=1):
    """Make all ordered pairs from a user-selected bank."""
    b = draft['banks'][dw.integer(bank, 0, len(draft['banks']) - 1, '表号')]
    first = dw.integer(first, 1, 105, '首段扫描')
    second = dw.integer(second, 1, 105, '次段扫描')
    slots = list(range(8))
    # 8 × 8 cells of 26 × 26 px, surrounded by a 16-pixel HOLD margin.
    out = {
        'name': '8 × 8 同底动作矩阵',
        'pll': draft.get('pll', 7),
        'ram_mhz': draft.get('ram_mhz', 24),
        'banks': [deepcopy(b)],
        'frames': [
            dict(bank=0, repeat=first, rects=[[16, 16 + i * 26, 208, 26, i] for i in slots]),
            dict(bank=0, repeat=second, rects=[[16 + i * 26, 16, 26, 208, i] for i in slots]),
        ],
    }
    dw.compile_program(out)
    return out


class Images:
    # Only a small number of finished frames is cached. Files never become executable DW payloads.
    def __init__(self):
        self.lock = threading.Lock()
        self.data = OrderedDict()

    def build(self, lab, args):
        mode = args['mode']
        if not isinstance(mode, str) or mode not in palette.FORMATS:
            raise ValueError('请选择原生六色或 48 色的全刷、快刷色档')
        kind = args.get('type', 'chart')
        if kind == 'chart':
            raw, meta = palette.chart(mode, page=args.get('page', 0), repeat=args.get('repeat', 0))
        elif kind == 'bin':
            path = lab.asset(args['file'])
            if path.suffix != '.bin' or path.stat().st_size != palette.image_size(mode):
                raise ValueError('请选择原始静图 BIN')
            raw, meta = palette.from_bin(path.read_bytes(), mode)
        elif kind == 'image':
            raw, meta = palette.quantize(
                lab.asset(args['file']),
                mode,
                **{k: args[k] for k in ('fit', 'dither', 'brightness', 'contrast') if k in args},
            )
        else:
            raise ValueError('未知静图输入')
        palette.validate_wire(raw, mode, meta['format'], meta['tableSHA256'])
        token = image_token(mode, raw, meta['tableSHA256'])
        meta.update(token=token, fnv='%08x' % dw.fnv(raw), input=kind)
        with self.lock:
            self.data[token] = (raw, meta)
            self.data.move_to_end(token)
            while len(self.data) > 6:
                self.data.popitem(last=False)
        return meta

    def fetch(self, token):
        with self.lock:
            if not isinstance(token, str) or token not in self.data:
                raise ValueError('静图已过期，请重新生成')
            raw, info = self.data[token]
            if image_token(info['mode'], raw, info['tableSHA256']) != token:
                raise ValueError('色档或图像发生变化')
            palette.validate_wire(raw, info['mode'], info['format'], info['tableSHA256'])
            return raw, info

    def job(self, token):
        raw, out = self.fetch(token)
        meta = {
            k: out[k]
            for k in (
                'token',
                'label',
                'mode',
                'crc',
                'fnv',
                'sha256',
                'format',
                'bits',
                'bytes',
                'count',
                'page',
                'repeat',
                'input',
                'warnings',
                'verified',
                'tableSHA256',
                'source',
            )
            if k in out
        }
        meta.update(native='image', title=out['label'], scans=0, groups=['静图'], buffer=1024)
        return [raw], meta


def catalog_ops(lab, op, a, source):
    if op == 'palette_set':
        with lab.mutex:
            lab.idle()
            return palette.set_table(a['mode'], a['rows'])
    if op == 'library':
        return library.browse(
            **{k: a[k] for k in ('q', 'category', 'limit', 'offset', 'verified') if k in a}
        )
    if op == 'record':
        return library.detail(a['id'])
    if op == 'snapshot':
        return library.snapshot(a['id'], a.get('segment', 0), a.get('scan'))
    if op == 'palette_catalog':
        return palette.catalog()
    if op == 'palette_table':
        return palette.table(a['mode'], a.get('code'))
    if op == 'palette_pick':
        return palette.pick(a['mode'], a['rgb'])
    if op == 'profiles':
        return motion_profiles.catalog()
    if op == 'resolve_profile':
        return motion_profiles.resolve(a.get('profile', motion_profiles.DEFAULT), a.get('recovery'))
    if op == 'palette_build':
        with lab.mutex:
            lab.idle()
            lab.busy = True
        try:
            info = lab.images.build(lab, a)
            if source == 'MCP':
                return {
                    k: v
                    for k, v in info.items()
                    if k
                    not in (
                        'original',
                        'sourcePreview',
                        'preview',
                        'regions',
                        'tiles',
                        'samples',
                        'histogram',
                        'profile',
                    )
                }
            return info
        finally:
            lab.busy = False
    if op in ('open_record', 'matrix'):
        with lab.mutex:
            lab.version(a['rev'])
            if op == 'open_record':
                row = library.card(a['id'])
                if row.get('blocked'):
                    raise ValueError('异常档案仅保留在成果库供核对')
                index = a.get('segment', 0)
                p = library.open_draft(row['id'], index)
                dw.compile_program(p)
                origin = {
                    'id': row['id'],
                    'segment': index,
                    'segments': row.get('segments', 1),
                    'name': row['name'],
                }
            else:
                source_matrix = lab.doc['advanced']
                if a.get('id') is not None:
                    if library.card(a['id'])['type'] != 'table':
                        raise ValueError('矩阵须选原始波形表')
                    source_matrix = library.open_draft(a['id'])
                p = matrix(source_matrix, a.get('bank', 0), a.get('first', 1), a.get('second', 1))
                origin = None
            return lab.save(a['rev'], source, advanced=p, origin=origin)
    raise ValueError('无此接口')


OPS = frozenset(
    [
        'palette_set',
        'library',
        'record',
        'snapshot',
        'palette_catalog',
        'palette_table',
        'palette_pick',
        'profiles',
        'resolve_profile',
        'palette_build',
        'open_record',
        'matrix',
    ]
)


def capabilities(kind, options, info, device):
    if not device:
        raise ValueError('请连接实验板')
    if kind == 'image' and 'image-v1' not in device['flags']:
        raise ValueError('设备不支持静图')
