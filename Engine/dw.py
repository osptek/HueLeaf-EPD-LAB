"""Compile E6 rectangle and raster programs to DW1/DW2 packets."""

import re
from itertools import groupby

LEVELS = ('0', 'K', 'S', 'SK', 'W', 'WK', 'SW', 'SWK')
LIMITS = {'banks': 8, 'frames': 210, 'rects': 28, 'units': 83, 'bytes': 14000}
RASTER_LIMIT = 30000
RASTER_ROW = re.compile(r'[0-7]{240}')
PROTOCOL = 'HLUT/1'
ANIS = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')


def integer(value, low, high, title):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{title} 应为 {low}–{high} 的整数')
    return value


def encode_raster(bank, rows):
    if (
        not isinstance(rows, list)
        or len(rows) != 240
        or any(not isinstance(row, str) or RASTER_ROW.fullmatch(row) is None for row in rows)
    ):
        raise ValueError('逐像素位面应为 240 行，每行 240 个 0–7 的动作码')
    pixels = ''.join(rows).encode('ascii')
    runs = bytearray()
    for code, values in groupby(pixels):
        run = sum(1 for _ in values)
        slot = code - ord('0')
        while run:
            part = min(run, 287)
            runs.append((min(part - 1, 31) << 3) | slot)
            if part >= 32:
                runs.append(part - 32)
            run -= part
    if len(runs) + 2 < len(pixels) * 3 // 8:
        return bytes((bank, 254)) + len(runs).to_bytes(2, 'little') + runs
    raw = bytearray((bank, 255))
    for start in range(0, len(pixels), 8):
        packed = 0
        for i, code in enumerate(pixels[start : start + 8]):
            packed |= (code - ord('0')) << (3 * i)
        raw.extend(packed.to_bytes(3, 'little'))
    return raw


def compile_program(project):
    if (
        not isinstance(project, dict)
        or not isinstance(project.get('banks'), list)
        or not isinstance(project.get('frames'), list)
    ):
        raise ValueError('实验文件缺少 banks 或 frames')
    pll = project.get('pll', 7)
    if type(pll) is not int or pll not in (4, 7):
        raise ValueError('PLL 可设为 04 或 07')
    banks, frames = project['banks'], project['frames']
    integer(len(banks), 1, LIMITS['banks'], '波形表数量')
    integer(len(frames), 1, LIMITS['frames'], '序列步数')
    data = bytearray(b'DW1' + bytes((pll, len(banks), 0)))
    units_by_bank = []
    for n, bank in enumerate(banks, 1):
        if (
            not isinstance(bank, dict)
            or not isinstance(bank.get('slots'), list)
            or len(bank['slots']) != 8
        ):
            raise ValueError(f'表 {n} 必须包含 8 条动作轨')
        if bank.get('align', 'end') not in ('start', 'end'):
            raise ValueError('对齐方式应为 start 或 end')
        tracks = []
        for slot, phases in enumerate(bank['slots']):
            if not isinstance(phases, list):
                raise ValueError(f'表 {n} 码 {slot} 的相位格式不正确')
            track = []
            for phase in phases:
                if not isinstance(phase, (list, tuple)) or len(phase) != 2 or phase[0] not in LEVELS:
                    raise ValueError(f'表 {n} 码 {slot} 的电平不正确')
                length = integer(phase[1], 1, LIMITS['units'], '相位宽度')
                track.extend([LEVELS.index(phase[0])] * length)
                if len(track) > LIMITS['units']:
                    raise ValueError(f'表 {n} 码 {slot} 超过 {LIMITS["units"]} 单位')
            if slot == 3 and any(track):
                raise ValueError('码 3 用于未变化区域，保持零电平')
            tracks.append(track)
        units = max(map(len, tracks))
        integer(units, 1, LIMITS['units'], '扫描窗口')
        units_by_bank.append(units)
        data.append(units)
        for track in tracks:
            pad = [0] * (units - len(track))
            padded = track + pad if bank.get('align') == 'start' else pad + track
            if 1 + sum(a != b for a, b in zip(padded, padded[1:])) > 32:
                raise ValueError(f'表 {n} 每条动作轨最多 32 段')
            data.extend(padded)

    completed, duration, last, raster_frames = 0, 0, None, 0
    for frame in frames:
        if not isinstance(frame, dict) or ('rects' in frame) == ('pixels' in frame):
            raise ValueError('序列步需提供区域列表或逐像素位面')
        bank = integer(frame.get('bank'), 0, len(banks) - 1, '波形表索引')
        repeat = integer(frame.get('repeat', 1), 1, LIMITS['frames'], '重复扫描数')
        if 'pixels' in frame:
            plane = encode_raster(bank, frame['pixels'])
            raster_frames += repeat
        else:
            rects = frame['rects']
            if not isinstance(rects, list):
                raise ValueError('区域列表格式错误')
            integer(len(rects), 0, LIMITS['rects'], '每步区域数量')
            plane = bytearray((bank, len(rects)))
            for values in rects:
                if not isinstance(values, list) or len(values) != 5:
                    raise ValueError('区域格式为 [x, y, w, h, 动作码]')
                x, y, w, h, code = values
                integer(x, 0, 239, 'X')
                integer(y, 0, 239, 'Y')
                integer(w, 1, 240 - x, '宽度')
                integer(h, 1, 240 - y, '高度')
                integer(code, 0, 7, '动作码')
                plane.extend(values)
        if len(data) + len(plane) * repeat > RASTER_LIMIT:
            raise ValueError('位面数据过大，请分段运行')
        data.extend(plane * repeat)
        completed += repeat
        duration += repeat * (45 + (16 if pll == 4 else 10) * units_by_bank[bank]) + (
            60 if last != bank else 0
        )
        last = bank
    integer(completed, 1, LIMITS['frames'], '展开后的扫描数')
    if duration > 30000 or len(data) > (RASTER_LIMIT if raster_frames else LIMITS['bytes']):
        raise ValueError('位面数据或执行时长超限，请分段运行')
    data[5] = completed
    if raster_frames:
        data[2] = ord('2')
    return bytes(data), {
        'scans': completed,
        'estimatedMs': duration,
        'bytes': len(data),
        'units': units_by_bank,
        'fnv': f'{fnv(data):08x}',
        **({'rasterFrames': raster_frames} if raster_frames else {}),
    }


def fnv(data):
    value = 2166136261
    for byte in data:
        value = ((value ^ byte) * 16777619) & 0xFFFFFFFF
    return value
