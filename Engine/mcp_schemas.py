"""Tool definitions shared by the desktop engine and its JSON-RPC client."""
S = 'string'
I = 'integer'
B = 'boolean'
O = 'object'
N = 'number'


def arr(t):
    return {'type': 'array', 'items': {'type': t}}


def enum(*xs):
    return {'type': S, 'enum': list(xs)}


def number(lo, hi):
    return {'type': I, 'minimum': lo, 'maximum': hi}


kinds = enum('groups', 'advanced', 'motion', 'image')
modes = enum('e6n4', 'e6f4', 'e6q6', 'e6f6')
recipe = {'anyOf': [{'type': 'string'}, {'type': 'object'}]}
page = dict(offset=number(0, 1000000), limit=number(1, 1000000))
plan = dict(
    kind=kinds,
    only=number(0, 27),
    rev=I,
    serial=S,
    capture=B,
    imageToken=S,
    motionHash=S,
    wireSha256=dict(type=S, pattern='^[a-f0-9]{64}$'),
)
tools = {}


def add(name, description, fields=None, required=(), read=False):
    fields = fields or {}
    tools['epd_' + name] = dict(
        name='epd_' + name,
        description=description,
        inputSchema=dict(
            type=O,
            properties={k: dict(type=v) if isinstance(v, str) else v for k, v in fields.items()},
            required=list(required),
            additionalProperties=False,
        ),
        annotations=dict(readOnlyHint=read, openWorldHint=False),
    )


add('status', '当前工程、任务、端口、内存及日志。不会自动连接。', read=True)
add('document', '读取当前工程及修订号 rev。相位为 [电平码, 宽度]，0 表示保持。', read=True)
add(
    'save',
    '按修订号保存波形组、多轨工程或相机设置。相机显式提交四角与 desktopCalibrated=true 时才启用联动采集。',
    dict(rev=I, key=enum('project', 'advanced', 'camera'), value=O, sameOrigin=B),
    ['rev', 'key', 'value'],
)
add(
    'patch',
    '修改工程参数或单组电平。group 从 0 起，单段宽度 1–83。',
    dict(
        rev=I,
        name=S,
        cycles=number(1, 210),
        ticks=number(1, 83),
        pll=I,
        mode=enum('parallel', 'serial', 'abba'),
        group=number(0, 27),
        wave=arr('array'),
    ),
    ['rev'],
)
add(
    'sweep',
    '批量变更相位宽度。group 和 phase 从 0 起。balance 为补偿相位。apply=true 且修订匹配才保存。',
    dict(
        rev=I, group=number(0, 27), phase=number(0, 127), values=arr(I), balance=number(0, 127), apply=B
    ),
    ['group', 'phase', 'values'],
)
add(
    'point',
    '按坐标检查已保存波形组的逐扫动作。批次索引从 0 起。',
    dict(x=number(0, 239), y=number(0, 239), batch=number(0, 55)),
    ['x', 'y'],
    True,
)
add('plan', '离线编译不传 serial。实板预检要传完整序列号、rev、类型与载荷参数。核对设备与指纹后再确认本次执行。', plan)
add(
    'run',
    'offline 只归档。hardware 必须先预检，经用户明确确认后，传入完整原参数、wireSha256 与一次性 confirmToken。',
    dict(**plan, mode=enum('offline', 'hardware'), confirmToken=S),
    ['rev', 'mode', 'kind'],
)
add('stop', '在保护边界请求停止。请查询 status 确认实际结果。')
add('pending', '查看等待核对的设备回执。', read=True)
add(
    'reconcile',
    '从本地原始记录验证执行回执。仅对用户确认无法恢复的回执，用完整 serial 和 unknown 登记缺失，不重复下发。',
    dict(runId=S, disposition=enum('verify', 'unknown'), serial=S),
    ['runId'],
)
add(
    'library',
    '检索成果目录中的可选 catalog.zip 模板库。',
    dict(q=S, category=S, offset=number(0, 100000), limit=number(1, 500), verified=B),
    read=True,
)
add('record', '查看模板库中指定的记录。', dict(id=S), ['id'], True)
add(
    'snapshot', '预览模板动作位面。segment 从 0 起，scan 从 1 起。颜色仅表示槽号。', dict(id=S, segment=I, scan=I), ['id'], True
)
add('open_record', '复制可编辑模板到多轨工程，创建修订，不下发。', dict(id=S, rev=I, segment=I), ['id', 'rev'])
add(
    'matrix',
    '将当前多轨工程指定动作表展开为 8×8 分组对照，创建修订。',
    dict(rev=I, bank=number(0, 7), first=number(1, 105), second=number(1, 105)),
    ['rev'],
)
add('profiles', '查看动画槽号与模板。预演模板不能下发。', read=True)
add('resolve_profile', '校验自定义动作和调度规则。', dict(profile=recipe, recovery=enum('off')), read=True)
add(
    'motion_build',
    '编译素材或内置图案。未指定活动轨时只生成保持预演。',
    dict(
        files=arr(S),
        block=I,
        frames=I,
        fps=I,
        start=N,
        cleanup=B,
        pattern=enum('lanes', 'phase'),
        profile=recipe,
        recovery=enum('off'),
    ),
)
add('palette_catalog', '查看原生六色、48 色的全刷与快刷模式，以及用户色表状态。', read=True)
add('palette_table', '读取指定模式的色表。', dict(mode=modes, code=I), ['mode'], True)
add(
    'palette_set',
    '新建用户色表。原生六色使用标准码，48 色可从 0–63 选择 48 个不同的原码，rows 含 code 与 rgb，不覆盖同名文件。',
    dict(mode=modes, rows=arr(O)),
    ['mode', 'rows'],
)
add('palette_pick', '按 RGB 查找可用色码。', dict(mode=modes, rgb=arr(I)), ['mode', 'rgb'], True)
add(
    'palette_build',
    '编译校色板、已上传图片或原始静图 BIN。每档仅一页，repeat=0 首拍或 1 换位。返回 token 供 imageToken 使用。',
    dict(
        mode=modes,
        type=enum('chart', 'image', 'bin'),
        page=number(0, 0),
        repeat=number(0, 1),
        file=S,
        fit=enum('contain', 'cover', 'stretch'),
        dither=B,
        brightness=N,
        contrast=N,
    ),
    ['mode', 'type'],
)
add('sleep_image', '结束静图前态，确认休眠。')
add('devices', '列举本机 ESP32 和 USB ADB 手机。只看串口请使用 epd_ports。')
add('connect', '握手并占用选定的 E6 USB 端口，不驱屏。', dict(port=S), ['port'])
add('probe', '读取当前设备的空闲状态和堆、DMA 与任务栈水位。')
add('disconnect', '释放空闲设备的端口。')
add(
    'camera',
    '操作已授权手机后摄，preview/capture 返回图片名。',
    dict(action=enum('open', 'zoom', 'preview', 'capture', 'status', 'close')),
    ['action'],
)
add(
    'measure',
    '使用当前保存的四角或本次 corners 测量相对白底的 Lab，结果保存到素材目录。',
    dict(file=S, corners=arr('array'), regions=arr(O), reference=O, white=S, palette=O, only=I, batch=I),
    ['file'],
)
add(
    'palette', '用六个具名色块生成实测参照表。', dict(file=S, corners=arr('array'), regions=arr(O)), ['file', 'regions']
)
add('versions', '读取工程历史修订列表。', page, read=True)
add('restore', '从指定历史版本新建修订，不删除旧档。', dict(rev=I, id=S), ['rev', 'id'])
add('history', '读取当前归档的运行记录与评分。', page, read=True)
add('result', '读取指定场次的时序、回执和测量数据。', dict(id=S), ['id'], True)
add('load_run', '从波形组或多轨场次提取新的工程修订。', dict(rev=I, id=S), ['rev', 'id'])
