"""Single-owner, local stdio transport for the Windows desktop and its MCP clients."""
from __future__ import annotations

import sys
import argparse
from contextlib import contextmanager
import json

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl
import os
from pathlib import Path
import queue
import threading
import time

APP = Path(__file__).resolve().parent
sys.path.insert(0, str(APP))
sys.dont_write_bytecode = True
for key in ('OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'OMP_NUM_THREADS'):
    os.environ[key] = '1'
# Keep any accidental diagnostic prints out of the JSON transport.
OUTPUT = sys.stdout.buffer
sys.stdout = sys.stderr
OUTPUT_LOCK = threading.Lock()
MAX_LINE = 172 * 1024 * 1024


def folder(raw, role):
    path = Path(raw)
    if not path.is_absolute() or path.as_posix().startswith('//') or ':' in path.as_posix()[2:]:
        raise ValueError('请选择本机的绝对目录')
    p = path.resolve()
    if (
        path != p
        or p == APP
        or APP in p.parents
        or p.parent == p
        or (p.name.lower() == 'data' and (p.parent / 'lab.py').is_file())
    ):
        raise ValueError('请选择独立的本机文件夹，不能使用重定向路径')
    other = 'results' if role == 'archive' else 'archive'
    own = p / ('.hueleaf-community-' + role)
    for q in (p, p.parent):
        if (
            (q / 'extensions').exists()
            or (q / 'data' / 'extensions').exists()
            or (q / '.labdesktop.lock').exists()
        ):
            raise ValueError('此目录含其他工作台的数据')
    if (p / ('.hueleaf-community-' + other)).exists():
        raise ValueError('成果与归档不能共用目录')
    if (role == 'results' or not own.exists()) and any(
        (p / k).exists() for k in ('runs', 'versions', 'review')
    ):
        raise ValueError('此目录已经包含其他归档记录，请另选目录')
    if role == 'archive' and not own.exists() and p.is_dir() and any(p.iterdir()):
        raise ValueError('首次启用历史归档请选择空目录')
    if (
        role == 'results'
        and not own.exists()
        and (p / 'assets').is_dir()
    ):
        raise ValueError('请选择没有其他工作台数据的成果目录')
    for child in ('runs', 'versions', 'assets', 'review', 'models', 'catalog.zip', 'palettes'):
        if (p / child).resolve() != p / child:
            raise ValueError('不能使用重定向的子目录')
    if own.resolve() != own:
        raise ValueError('无效的工作区标记')
    if own.exists() and (
        not own.is_file() or own.stat().st_size > 96 or own.read_bytes() != marker(role)
    ):
        raise ValueError('无法识别的工作区标记')
    return p


def marker(role):
    return ('HueLeaf Community ' + role + ' 1\n').encode('ascii')


def prepare(path, role):
    path.mkdir(parents=True, exist_ok=True)
    flag = path / ('.hueleaf-community-' + role)
    if not flag.exists():
        with flag.open('xb') as stream:
            stream.write(marker(role))


@contextmanager
def owner(data):
    # A second desktop cannot write revisions or issue commands on behalf of
    # another process. The OS releases this byte-range lock on process exit.
    path = data / '.community.lock'
    if path.resolve() != path:
        raise ValueError('不能重定向桌面工作区锁文件')
    with path.open('a+b') as handle:
        handle.seek(0)
        try:
            if sys.platform == 'win32':
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise ValueError('该历史目录已有工作台正在使用') from e
        try:
            yield
        finally:
            handle.seek(0)
            if sys.platform == 'win32':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def emit(ident, *, result=None, error=None):
    obj = dict(id=ident, ok=error is None)
    if error is None:
        obj['result'] = result
    else:
        obj['error'] = str(error)[:1200] or type(error).__name__
    try:
        packet = json.dumps(obj, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode(
            'utf-8'
        )
    except (ValueError, TypeError, UnicodeError):
        packet = json.dumps(dict(id=ident, ok=False, error='结果包含无法编码的数据')).encode('utf-8')
    try:
        with OUTPUT_LOCK:
            OUTPUT.write(packet + b'\n')
            OUTPUT.flush()
        return True
    except (BrokenPipeError, OSError):
        return False


def invalid(value):
    raise ValueError('参数含非有限数字')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--data', required=True)
    p.add_argument('--results', required=True)
    args = p.parse_args()
    data = folder(args.data, 'archive')
    results = folder(args.results, 'results')
    if data == results or data in results.parents or results in data.parents:
        raise ValueError('成果与归档请选择两个独立目录')
    prepare(data, 'archive')
    prepare(results, 'results')
    with owner(data):
        # Initialise native numerical libraries before the stdin reader can block.
        # On Windows the first import in the worker can wait for the CRT stream lock.
        import numpy
        from desktop_api import Desktop

        engine = Desktop(data, results)
        lost = engine.app.parent_lost
        jobs = queue.Queue(maxsize=32)
        pending = threading.Lock()
        outstanding = 0

        def send(ident, **reply):
            if not lost.is_set() and not emit(ident, **reply) and not engine.closed:
                engine.app.lose_parent()

        def process():
            nonlocal outstanding
            while True:
                task = jobs.get()
                if task is None or lost.is_set():
                    return
                ident, op, a = task
                try:
                    result = engine.call(op, a)
                except Exception as exc:
                    reply = {'error': exc}
                else:
                    reply = {'result': result}
                # Write the reply before allowing shutdown, so the parent can
                # immediately follow a completed call with a close request.
                with pending:
                    outstanding -= 1
                    send(ident, **reply)

        worker = threading.Thread(target=process, name='desktop-api')
        worker.start()
        try:
            while not lost.is_set():
                line = sys.stdin.buffer.readline(MAX_LINE + 1)
                if not line or lost.is_set():
                    break
                ident = None
                try:
                    if len(line) > MAX_LINE:
                        while line and not line.endswith(b'\n'):
                            line = sys.stdin.buffer.readline(65536)
                        raise ValueError('请求过大，请选择不超过 128 MiB 的文件')
                    msg = json.loads(line.decode('utf-8-sig'), parse_constant=invalid)
                    if (
                        type(msg) != dict
                        or type(msg.get('id')) != int
                        or not -(2**63) <= msg['id'] < 2**63
                    ):
                        raise ValueError('请求需带整数 id')
                    ident = msg['id']
                    op, a = msg['op'], msg.get('args', {})
                    if type(op) != str or type(a) != dict:
                        raise ValueError('参数需为对象')
                    if op == 'shutdown':
                        with pending:
                            if outstanding:
                                raise ValueError('工作台仍在处理请求')
                        send(ident, result=engine.close())
                        break
                    if op == 'stop' or op == 'mcp_call' and a.get('name') == 'epd_stop':
                        # The driver's preflight runs on the other thread. This
                        # must not wait behind a slow compile/preflight action.
                        send(ident, result=engine.call(op, a))
                        continue
                    with pending:
                        try:
                            jobs.put_nowait((ident, op, a))
                        except queue.Full as e:
                            raise ValueError('请求过多，请稍后再试') from e
                        outstanding += 1
                except Exception as exc:
                    send(ident, error=exc)
        finally:
            # Never wait for a blocked preflight or drain queued work before
            # cancelling. The latch also rejects a job dequeued during EOF.
            if not engine.closed:
                engine.app.lose_parent()
            while True:
                try:
                    jobs.get_nowait()
                except queue.Empty:
                    break
            jobs.put(None)
            worker.join()
            # Broken parent pipe: stop at a protected boundary, do not abandon
            # a physical batch or release data ownership while it is writing.
            if not engine.closed:
                while engine.app.active or engine.app.preparing or engine.app.busy:
                    time.sleep(0.05)
                engine.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
