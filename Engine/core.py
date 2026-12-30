"""Compile logical electrode codes into the eight IST7513 slots of a DW1 plan."""
from math import ceil, sqrt
from itertools import groupby
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
from dw import compile_program, LEVELS, integer

SLOTS = (0, 1, 2, 4, 5, 6, 7)  # slot 3 always idle
BASE = json.loads(
    (Path(__file__).resolve().parent / 'examples' / 'wave.json').read_text(encoding='utf-8')
)


def label(i):
    return chr(65 + i) if i < 26 else 'G' + str(i + 1)


def named(v):
    if not isinstance(v, str) or not v.strip() or len(v) > 70 or any(ord(c) < 32 for c in v):
        raise ValueError('名称请输入 1–70 个可见字符')
    return v.strip()


def valid(project):
    if not isinstance(project, dict) or project.get('mode') not in ('parallel', 'serial', 'abba'):
        raise ValueError('请选择同屏、串行或正反序')
    if project.get('pll') not in (4, 7) or type(project['pll']) is not int:
        raise ValueError('PLL 只支持 04 和 07')
    groups = project.get('groups')
    if not isinstance(groups, list) or not 1 <= len(groups) <= 28:
        raise ValueError('需要 1–28 组波形')
    out = dict(
        name=named(project.get('name')),
        mode=project['mode'],
        pll=project['pll'],
        ticks=integer(project.get('ticks'), 1, 83, '单扫单位'),
        cycles=integer(project.get('cycles'), 1, 210, '循环次数'),
        groups=[],
    )
    for group in groups:
        if not isinstance(group, dict):
            raise ValueError('组格式错误')
        w = group.get('wave')
        if not isinstance(w, list) or not 1 <= len(w) <= 128:
            raise ValueError('每组请保留 1–128 段波形')
        for seg in w:
            if not isinstance(seg, list) or len(seg) != 2 or seg[0] not in LEVELS:
                raise ValueError('电平码必须是 0、K、S、SK、W、WK、SW、SWK')
            integer(seg[1], 1, 83, '单段宽度')
        out['groups'].append(dict(name=named(group.get('name')), wave=deepcopy(w)))
    return out


def slots(patterns):
    width = len(patterns[0])
    table = [[['0', width]] for _ in range(8)]
    for i, p in enumerate(patterns):
        table[SLOTS[i]] = [[k, len(list(g))] for k, g in groupby(p)]
    return dict(slots=table, align='start')


def layout(ids):
    # Reserve a separate untouched white patch, even for a single treatment.
    n = len(ids)
    cols = ceil(sqrt(n + 1))
    rows = ceil((n + 1) / cols)
    boxes = []
    for j in range(n + 1):
        w, h = 224 // cols, 224 // rows
        edge = min(12, min(w, h) // 6)
        boxes.append(
            dict(
                name=label(ids[j]) if j < n else '白',
                x=8 + (j % cols) * w + edge,
                y=8 + (j // cols) * h + edge,
                w=w - 2 * edge,
                h=h - 2 * edge,
            )
        )
    return boxes[:-1], boxes[-1]


def compile_batch(project, ids):
    width = project['ticks']
    cycles = project['cycles']
    regions, white = layout(ids)
    waves = []
    stats = []
    for i in ids:
        wave = project['groups'][i]['wave']
        seq = tuple(code for code, d in wave for _ in range(d))
        waves.append(seq)
        unit = Counter(seq)
        pulses = Counter(k for k, g in groupby(seq))
        stats.append(
            {
                'group': label(i),
                'ticks': len(seq),
                'active': len(seq) - unit['0'],
                'levels': {
                    k: {'count': pulses[k] * cycles, 'units': v * cycles} for k, v in unit.items()
                },
            }
        )
    steps = ceil(max(map(len, waves)) / width)
    if steps * cycles > 210:
        raise ValueError(f'本组共 {steps*cycles} 扫，单次上限 210 扫。请减少循环或增加单扫单位')
    zero = ('0',) * width
    padded = [s + ('0',) * (steps * width - len(s)) for s in waves]
    for i, stat in enumerate(stats):
        stat['padding'] = steps * width - stat['ticks']
        stat['executed'] = {
            k: {
                'count': v * cycles,
                'units': padded[i].count(k) * cycles,
                'scans': sum(k in padded[i][a : a + width] for a in range(0, len(padded[i]), width))
                * cycles,
            }
            for k, v in Counter(x for x, _ in groupby(padded[i])).items()
        }
    patterns = []
    maps = []
    for j in range(steps):
        row = [s[j * width : (j + 1) * width] for s in padded]
        need = list(dict.fromkeys(p for p in row if p != zero))
        if len(need) > 7:
            raise ValueError(f'第 {j+1} 扫需要 {len(need)} 个动作槽。请拆组或改串行')
        # Greedily keep a single bank if all distinct patterns fit.
        choices = [
            (len(set(need) - set(bank)), i)
            for i, bank in enumerate(patterns)
            if len(set(bank) | set(need)) <= 7
        ]
        if choices:
            b = min(choices)[1]
        else:
            b = len(patterns)
            patterns.append([])
        if b >= 8:
            raise ValueError('超过 8 张 LUT，请拆组')
        patterns[b].extend(p for p in need if p not in patterns[b])
        rects = []
        for box, p in zip(regions, row):
            if p != zero:
                rects.append([box['x'], box['y'], box['w'], box['h'], SLOTS[patterns[b].index(p)]])
        maps.append(dict(bank=b, rects=rects))
    banks = [slots(p or [zero]) for p in patterns]
    dw = dict(pll=project['pll'], banks=banks, frames=maps * cycles)
    binary, detail = compile_program(dw)
    detail.update(
        groups=[label(i) for i in ids],
        regions=regions,
        white=white,
        slots=[len(p) for p in patterns],
        stats=stats,
        steps=steps,
        cycles=cycles,
        ticks=width,
        mode=project['mode'],
        lut=banks,
        assignments=[
            [next((r[4] for r in f['rects'] if r[:2] == [b['x'], b['y']]), 3) for b in regions]
            for f in maps
        ],
        bankIndex=[f['bank'] for f in maps],
    )
    detail['upperMs'] = detail.pop('estimatedMs')
    return binary, detail


def plan(project, only=None):
    p = valid(project)
    ids = list(range(len(p['groups'])))
    if only is not None:
        ids = [integer(only, 0, len(ids) - 1, '选择的组')]
    order = [ids] if p['mode'] == 'parallel' else [[i] for i in ids]
    if only is None and p['mode'] == 'abba':
        order += order[::-1]
    return [compile_batch(p, idx) for idx in order]


def sweep(project, group, phase, values, balance=None):
    p = valid(project)
    base = p['groups'][integer(group, 0, len(p['groups']) - 1, '组')]
    w = base['wave']
    integer(phase, 0, len(w) - 1, '相位')
    if balance is not None:
        integer(balance, 0, len(w) - 1, '补偿相位')
        if phase == balance:
            raise ValueError('请选择另一个补偿相位')
    if not isinstance(values, list) or not 1 <= len(values) <= 28:
        raise ValueError('支持 1–28 个候选')
    gs = []
    for v in values:
        integer(v, 1, 83, '候选宽度')
        q = deepcopy(w)
        if balance is not None:
            q[balance][1] += w[phase][1] - v
            if not 1 <= q[balance][1] <= 83:
                raise ValueError('补偿后宽度超界，请缩小范围')
        q[phase][1] = v
        gs.append(dict(name=f"{base['name'][:45]} · {w[phase][0]} × {v}", wave=q))
    p['groups'] = gs
    return valid(p)


def inspect_point(project, batch, x, y):
    integer(x, 0, 239, 'X')
    integer(y, 0, 239, 'Y')
    batches = plan(project)
    batch = batches[integer(batch, 0, len(batches) - 1, '批次')][1]
    hit = next(
        (
            i
            for i, b in enumerate(batch['regions'])
            if b['x'] <= x < b['x'] + b['w'] and b['y'] <= y < b['y'] + b['h']
        ),
        None,
    )
    path = []
    for i, row in enumerate(batch['assignments']):
        bank = batch['bankIndex'][i]
        c = row[hit] if hit is not None else 3
        path.append({'bank': bank, 'code': c, 'wave': batch['lut'][bank]['slots'][c]})
    return dict(
        x=x,
        y=y,
        group=batch['groups'][hit] if hit is not None else None,
        path=path,
        cycles=batch['cycles'],
    )
