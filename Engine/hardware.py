"""HueLeaf EPD Lab USB session. Only the lab firmware may drive the screen."""
import hashlib, time, re, struct, statistics
from dw import fnv
import palette

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None
IDENT = 'hueleaf-epd-lab-v1'
COMMUNITY_VERSION = '2.0.0-ce.1'
COMMUNITY_FLAGS = frozenset({
    'community-v1', 'image-v1', 'image-otp-only', 'dashboard-raster-v2', 'stream-u1',
})
SUPPORTED_FIRMWARE = {
    '1.1.1': '7bfcdad83876f85977f716b13a34e7a772e0dd21d754eaab67ad011104bd1521',
    '1.1.1-grid.1': 'dd50e5b0cc6014f594e56385526f1d9143e0f0106f0b62544804bef3b2a8f69a',
    '2.0.0-ce.1': '6d4e975188a693c8bf948dd60aefc886998927dea3bb807f5a2465a2530eff8d',
}


def validate_firmware(flags):
    """Feature and build compatibility, not an authenticity proof."""
    if not isinstance(flags, (list, tuple)) or any(type(v) is not str for v in flags):
        raise ValueError('设备能力字段无效')
    needed = {
        IDENT,
        'dashboard-v1',
        'dashboard-ram24',
        'dashboard-rect28',
        'dashboard-stream-v1',
        'dashboard-scans210',
        'scan-timer-us',
        'mem-v1',
        'stop-can',
    }
    versions = [f[8:] for f in flags if f.startswith('version=')]
    identifiers = [f[4:] for f in flags if f.startswith('elf=')]
    if (
        len(versions) != 1
        or len(identifiers) != 1
        or not re.fullmatch('[0-9a-f]{64}', identifiers[0])
        or identifiers[0] == '0' * 64
        or not needed.issubset(flags)
        or 'image-external' in flags
        or SUPPORTED_FIRMWARE.get(versions[0]) != identifiers[0]
        or (versions[0] == '1.1.1-grid.1') != ('grid-boot-v1' in flags)
    ):
        raise ValueError('未识别的 E6 固件能力、版本或 ELF 指纹')
    if versions[0] == COMMUNITY_VERSION:
        if not COMMUNITY_FLAGS.issubset(flags):
            raise ValueError('社区固件未提供完整的静图或波形能力')
    elif 'community-v1' in flags or 'image-otp-only' in flags:
        raise ValueError('固件版本与声明的社区能力不匹配')
    return versions[0]


def image_formats(flags):
    """Derive the permitted formats from the verified build, never a request."""
    version = validate_firmware(flags)
    if 'image-v1' not in flags:
        return []
    if version == COMMUNITY_VERSION:
        return [2]
    return [2, 9, 13, 3]


def check_image(flags, info, data):
    formats = image_formats(flags)
    fmt = info.get('format')
    if not formats or info.get('native') != 'image':
        raise ValueError('设备不支持静图')
    if type(fmt) is not int or fmt not in formats:
        raise ValueError('社区固件仅支持原生六色全刷（格式 2）。其他色档可离线编译和导出。')
    table = info.get('tableSHA256')
    if not isinstance(table, str) or not re.fullmatch('[0-9a-f]{64}', table):
        raise ValueError('静图缺少色表指纹')
    palette.validate_wire(data, info.get('mode'), fmt, table)
    if (len(data) != info.get('bytes') or info.get('fnv') != '%08x' % fnv(data)
            or hashlib.sha256(data).hexdigest() != info.get('sha256')):
        raise ValueError('色档、长度或内容发生变化')


def playback_timeout(flags, scans):
    """An OTP white preparation is paid once, even for multi-packet streams."""
    return 120 + 0.15 * scans if validate_firmware(flags) == COMMUNITY_VERSION else 80 + scans * 0.12


def image_timeout(flags):
    return 135 if validate_firmware(flags) == COMMUNITY_VERSION else 120


def ports():
    return (
        [
            dict(port=p.device, serial=p.serial_number or '', name=p.description)
            for p in list_ports.comports()
            if (p.vid, p.pid) == (0x303A, 0x1001)
        ]
        if serial
        else []
    )


class Halt(Exception):
    pass


def pace_budget(packets):
    # Reserve a timing margin for 64-byte USB transfers while recording.
    # Segment n+1 is received while n plays; first two are prefetched before PON.
    for current, nxt in zip(packets[1:], packets[2:]):
        if current[6] != 2 or (len(nxt) + 71) // 64 * 1.45 + 120 > current[5] * 35:
            raise ValueError("64 字节分片的预取窗口不足。请降低分块精度或关闭相机分片再试。")


class Device:
    def __init__(self):
        self.link = None
        self.info = None

    def connect(self, port):
        if self.link:
            raise ValueError('请先断开已有连接')
        dev = next((p for p in ports() if p['port'] == port), None)
        if not dev:
            raise ValueError('未找到所选的 ESP32 原生 USB 端口')
        ser = serial.Serial(baudrate=115200, timeout=0.055, write_timeout=4)
        ser.dtr = ser.rts = False
        ser.port = port
        self.link = ser
        try:
            ser.open()
            # Drain queued maintenance logs before the handshake. Never retry DPLAY.
            until = time.monotonic() + 0.5
            while time.monotonic() < until and ser.read(max(1, min(8192, ser.in_waiting))):
                pass
            for attempt in range(2):
                self.send(b'HLUT/1 HELLO\n')
                try:
                    for l in self.lines(3):
                        if l.startswith('HLUT/1 VALIDATOR '):
                            raise ValueError('检测到验包器。该固件不能驱动屏幕。')
                        if l.startswith('HLUT/1 CAPS e6 240 240 '):
                            flags = l.split()[5:]
                            if not {IDENT, 'dashboard-v1', 'dashboard-ram24'}.issubset(flags):
                                raise ValueError('设备未声明所需的 Lab 能力')
                            version = validate_firmware(flags)
                            self.info = {**dev, 'firmware': IDENT, 'flags': flags,
                                         'firmwareVersion': version, 'imageFormats': image_formats(flags)}
                            return self.info
                except TimeoutError:
                    if attempt:
                        raise
        except BaseException:
            self.close()
            raise

    def release(self):
        try:
            if self.info and self.info.get('imageMode'):
                self.sleep_image()
        finally:
            self.close()

    def close(self):
        if self.link:
            self.link.close()
        self.link = None
        self.info = None

    def send(self, data):
        if getattr(self, 'paced', False) and len(data) > 64:
            for i in range(0, len(data), 64):
                time.sleep(0.00050)
                piece = data[i : i + 64]
                if self.link.write(piece) != len(piece):
                    raise IOError('USB 片段写入不完整')
        elif self.link.write(data) != len(data):
            raise IOError('USB 写入不完整')

    def lines(self, timeout, poll=None):
        end = time.perf_counter() + timeout
        buf = bytearray()
        while time.perf_counter() < end:
            if poll:
                poll()
            if b'\n' not in buf:
                buf.extend(self.link.read(max(1, min(self.link.in_waiting, 4096))))
            if b'\n' not in buf:
                if len(buf) > 4096:
                    raise IOError('USB 行过长')
                continue
            raw, _, buf = buf.partition(b'\n')
            if len(raw) > 4096:
                raise IOError('USB 行过长')
            line = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', raw.decode('utf8', 'replace').strip())
            if line.startswith(('HLUT/1 ERR', 'ESP-ROM:', 'Guru Meditation', 'abort()')):
                raise IOError(line)
            if line:
                yield line
        raise TimeoutError('没有及时收到下位机回执，请检查连接和固件')

    def memory(self, line):
        v = {k: int(x) for k, x in re.findall(r'(\w+)=(\d+)', line)}
        if not {'free', 'min', 'largest', 'dma', 'dma_largest', 'stack'} <= v.keys():
            raise IOError('内存数据不完整')
        v['stage'] = line.split('stage=')[1].split()[0]
        self.info = {**self.info, 'memory': v}
        return v

    def probe(self):
        if not self.info or 'mem-v1' not in self.info['flags']:
            raise ValueError('请先连接带内存探针的 H2 固件')
        try:
            self.send(b'HLUT/1 PROBE\n')
            for line in self.lines(4):
                if line.startswith('HLUT/1 MEM stage=idle '):
                    return self.memory(line)
        except Exception:
            self.close()
            raise

    def sleep_image(self):
        if not self.info or 'image-v1' not in self.info['flags']:
            raise ValueError('设备不支持静图前态控制')
        try:
            self.send(b'HLUT/1 SLEEP\n')
            for l in self.lines(12):
                if l.startswith('HLUT/1 SLEEP '):
                    if l != 'HLUT/1 SLEEP ESP_OK':
                        raise IOError(l)
                    self.info = {**self.info, 'imageMode': None}
                    return {'sleep': 'ESP_OK'}
        except Exception:
            self.close()
            raise

    def clear_staged(self, log):
        self.send(b'HLUT/1 DCLEAR\n')
        for line in self.lines(3):
            log(line, time.perf_counter_ns())
            if line == 'HLUT/1 DCLEARED':
                return
        raise IOError('未收到暂存清除回执')

    def native(self, data, info, log, stop):
        """Image codes are never submitted to DLOAD. Wait for the panel's quiesce/POF."""
        if not self.info or 'image-v1' not in self.info['flags'] or info.get('native') != 'image':
            raise ValueError('需要支持静图的 Lab 固件')
        if stop.is_set():
            raise Halt()
        check_image(self.info['flags'], info, data)
        otp = 'image-otp-only' in self.info['flags']
        fmt = info['format']
        size = len(data)
        h = '%08x' % fnv(data)
        try:
            kind = 'image'
            first = f'HLUT/1 ILOAD {fmt} {size} {h}'
            self.send((first + '\n').encode())
            loaded = False
            started = False
            offset = 0
            stages = []
            summary = None
            started_ns = None
            for line in self.lines(image_timeout(self.info['flags'])):
                ns = time.perf_counter_ns()
                if line.startswith('HLUT/1 IREADY '):
                    if loaded or line != f'HLUT/1 IREADY {offset}' or offset >= size:
                        raise IOError('静图上传偏移不符')
                    end = min(offset + 3072, size)
                    self.send(memoryview(data)[offset:end])
                    offset = end
                log(line, ns)
                if line.startswith('HLUT/1 ILOADED '):
                    if loaded or offset != size or line != f'HLUT/1 ILOADED {fmt} {h}':
                        raise IOError('静图色档或指纹回执不符，未执行')
                    # Do not commit an image if the user switched tables while loading.
                    if not stop.is_set():
                        try:
                            check_image(self.info['flags'], info, data)
                        except (OSError, ValueError):
                            self.clear_staged(log)
                            raise
                    if stop.is_set():
                        self.clear_staged(log)
                        raise Halt()
                    self.send(f'HLUT/1 IPLAY {h}\n'.encode())
                    loaded = True
                if line == f'HLUT/1 START e6 {kind}':
                    if not loaded or started:
                        raise IOError('启动顺序异常')
                    started = True
                    started_ns = ns
                if line.startswith('HLUT/1 MEM stage='):
                    stages.append(self.memory(line))
                match = re.search(
                    r'E6 IMAGE format=(\d+) bytes=(\d+) fnv=([0-9a-f]{8}) scans=(\d+) elapsed_us=(\d+) status=ESP_OK(?:\s|$)',
                    line,
                )
                if match:
                    if not started or summary is not None or match.groups()[:3] != (str(fmt), str(size), h):
                        raise IOError('下位机静图回执不一致')
                    summary = tuple(map(int, match.groups()[-2:]))
                    if otp and summary[0] != 1:
                        raise IOError('OTP 静图应完成一次原生刷新')
                if line.startswith('HLUT/1 DONE e6 '):
                    if line.endswith('ESP_ERR_NOT_FINISHED') and stop.is_set():
                        if otp:
                            self.close()
                        raise Halt()
                    if not started or line != f'HLUT/1 DONE e6 {kind} ESP_OK':
                        raise IOError(line)
                    if (
                        not summary
                        or min(summary) <= 0
                        or [s['stage'] for s in stages] != ['pre', 'ready', 'after']
                    ):
                        raise IOError('静图回执不完整')
                    self.info = {**self.info, 'imageMode': None if otp else info['mode']}
                    return dict(
                        native=kind,
                        countUnit='refresh' if otp else 'scan',
                        completed=summary[0],
                        elapsedUs=summary[1],
                        startHostNs=started_ns,
                        memory=stages,
                        stopAfterCommit=stop.is_set(),
                        timing=[],
                    )
        except Halt:
            raise
        except Exception:
            # No retransmission on an ambiguous data- or power-state failure.
            self.close()
            raise

    def play(self, packets, log, stop, ram_mhz=24):
        if self.info is None:
            raise ValueError('请先连接实验板')
        validate_firmware(self.info['flags'])
        if not 1 <= len(packets) <= 16:
            raise ValueError('分包数超出固件限制')
        n = sum(d[5] for d in packets)
        multi = len(packets) > 1
        if ram_mhz not in (12, 24) or (multi and ram_mhz != 24):
            raise ValueError('时钟不匹配')
        u = packets[0][6]
        end = 7 + 8 * u
        if multi and (
            u not in (1, 2)
            or any(d[3:5] != bytes([7, 1]) or d[6:end] != packets[0][6:end] for d in packets)
            or 'dashboard-stream-v1' not in self.info['flags']
            or (u == 1 and 'stream-u1' not in self.info['flags'])
        ):
            raise ValueError('续传需同一单/双单位 LUT、PLL 07，单单位需声明 stream-u1 能力')
        if any(d[:3] == b'DW2' for d in packets) and 'dashboard-raster-v2' not in self.info['flags']:
            raise ValueError('下位机缺少 DW2 位面能力')
        if stop.is_set():
            raise Halt()
        self.can_abort = False
        try:
            result = self._session(packets, n, log, stop, ram_mhz)
            self.info = {**self.info, 'imageMode': None}
            return result
        except Halt:
            raise
        except Exception:
            if self.can_abort:
                try:
                    self.send(b'\x18')
                except Exception:
                    pass
            self.close()
            raise

    def _session(self, packets, total, log, stop, ram_mhz):
        multi = len(packets) > 1
        name = 'stream' if multi else 'workbench'
        data = packets[0]
        fingerprint = f'{fnv(data):08x}'
        headers = (
            [struct.pack('<HHI', i, len(d), fnv(d)) for i, d in enumerate(packets, 1)] if multi else []
        )
        memory = []
        if multi:
            self.send(f'HLUT/1 DSTREAM {len(packets)} {total}\n'.encode())
        else:
            self.send(f'HLUT/1 DLOAD {len(data)} {fingerprint}\n'.encode())
        sent = seq = 0
        start = False
        cancelled = False
        loaded = False
        ready = False
        summary = None
        timing = []
        stamp = None
        metrics = {}

        def poll():
            nonlocal cancelled
            self.can_abort = start and not cancelled and (not multi or sent == len(data))
            if self.can_abort and stop.is_set():
                self.send(b'\x18')
                cancelled = True

        for line in self.lines(playback_timeout(self.info['flags'], total), poll):
            ns = time.perf_counter_ns()
            if line.startswith('HLUT/1 MEM stage='):
                memory.append(self.memory(line))
            if not line.startswith(('HLUT/1 SCREDIT ', 'HLUT/1 SREADY ')):
                log(line, ns)
            if re.search(r'E6 (?:DASH phase=|STREAM )powered', line):
                stamp = ns
            if line.startswith('HLUT/1 DREADY ') and not multi:
                if ready or line != f'HLUT/1 DREADY {len(data)}':
                    raise IOError('长度回执错误')
                ready = True
                self.send(data)
                continue
            if line.startswith('HLUT/1 DLOADED ') and not multi:
                if not ready or loaded or line != 'HLUT/1 DLOADED ' + fingerprint:
                    raise IOError('载荷指纹错误')
                if stop.is_set():
                    self.clear_staged(log)
                    raise Halt()
                rate = ' 24' if ram_mhz == 24 else ''
                loaded = True
                self.send(f'HLUT/1 DPLAY {fingerprint}{rate}\n'.encode())
                continue
            if line.startswith('HLUT/1 SREADY ') and multi:
                if cancelled:
                    continue
                if (
                    (seq and sent != len(data))
                    or seq >= len(packets)
                    or line != f'HLUT/1 SREADY {seq+1}'
                ):
                    raise IOError('分段顺序异常')
                if stop.is_set():
                    self.send(bytes(8))
                    cancelled = True
                    continue
                seq += 1
                data = packets[seq - 1]
                sent = min(3072, len(data))
                self.send(headers[seq - 1] + data[:sent])
                log(line, ns)
                continue
            if line.startswith('HLUT/1 SCREDIT ') and multi:
                if not seq or sent >= len(data) or line != f'HLUT/1 SCREDIT {seq} {sent}':
                    raise IOError('分段写入偏移不符')
                self.send(memoryview(data)[sent : sent + 3072])
                sent = min(len(data), sent + 3072)
                log(line, ns)
                continue
            if line == 'HLUT/1 START e6 ' + name:
                if start or (not multi and not loaded) or (multi and (seq < 2 or sent != len(data))):
                    raise IOError('开始回执异常')
                start = True
                continue
            if 'E6 DASH scan=' in line or 'E6 STREAM scan=' in line:
                timing.append({k: int(v) for k, v in re.findall(r'(\w+)=(\d+)', line)})
            match = re.search(
                r'(?:phase=stopped|STREAM stopped) scans=(\d+)/(\d+) elapsed_us=(\d+)', line
            )
            if match:
                summary = list(map(int, match.groups()))
            if 'E6 STREAM timing' in line:
                metrics.update({k: int(v) for k, v in re.findall(r'(\w+)=(\d+)', line)})
            if line.startswith('HLUT/1 DONE e6 ' + name + ' '):
                if cancelled and line.endswith(' ESP_ERR_NOT_FINISHED'):
                    # CE consumes HELLO on a cancelled execution. DCLEAR before
                    # execution still keeps the original connection usable.
                    if 'community-v1' in self.info['flags']:
                        self.close()
                    raise Halt()
                if not start or line != 'HLUT/1 DONE e6 ' + name + ' ESP_OK':
                    raise IOError('下位机未通过。' + line)
                if (
                    not summary
                    or summary[:2] != [total, total]
                    or summary[2] <= 0
                    or (multi and seq != len(packets))
                ):
                    raise IOError('缺少完整扫描计数')
                if len(timing) != total or [t.get('scan') for t in timing] != list(range(1, total + 1)):
                    raise IOError(f'执行结束，计时日志不完整 {len(timing)}/{total}')
                if not all({'busy_us', 'elapsed_us', 'start_us'} <= t.keys() for t in timing):
                    raise IOError('缺少逐扫时间')
                if (
                    not stamp
                    or any(x['elapsed_us'] < x['busy_us'] or x['busy_us'] <= 0 for x in timing)
                    or any(
                        x['start_us'] + x['elapsed_us'] > y['start_us']
                        for x, y in zip(timing, timing[1:])
                    )
                    or timing[-1]['start_us'] + timing[-1]['elapsed_us'] > summary[2] + 2
                ):
                    raise IOError('供电或逐扫时间记录不一致，请检查原始日志')
                return dict(
                    completed=total,
                    elapsedUs=summary[2],
                    scansPerSec=round(total * 1e6 / summary[2], 3),
                    busyUs=statistics.median(t['busy_us'] for t in timing),
                    poweredHostNs=stamp,
                    timing=timing,
                    metrics=metrics,
                    memory=memory,
                )
