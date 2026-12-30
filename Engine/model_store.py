"""One bounded, checksummed JSON payload per model. No object deserialization or executable plug-ins."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
import tempfile
import zlib

MAGIC = b'HLMD\x01\r\n\x1a'
HEADER = struct.Struct('>8sI32s')
LIMIT = 12 * 1024 * 1024
ENCODED_LIMIT = 8 * 1024 * 1024
FORMAT = 'hueleaf.model/1'
TOKEN = re.compile('[a-f0-9]{64}')


def need(ok, why):
    if not ok:
        raise ValueError(why)


def _bytes(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                      allow_nan=False).encode('utf-8')


def _object(pairs):
    data = dict(pairs)
    need(len(data) == len(pairs), '模型包含重复字段')
    return data


def _bad(value):
    raise ValueError('模型包含非法数字')


def check_name(name):
    need(isinstance(name, str) and 1 <= len(name) <= 72 and name.strip() == name
         and name.isprintable() and not any(c in name for c in '\\/:*?"<>|'), '请使用 1–72 个可见字符作为模型名')


def _check(doc):
    need(isinstance(doc, dict) and set(doc) == {'schema','name','model'}
         and doc['schema'] == FORMAT, '不支持的模型包版本')
    check_name(doc['name'])
    m = doc['model']
    need(type(m) is dict, '模型内容不完整')
    if m.get('kind')=='temporal-v1':
        import trainer
        trainer.validate(m)
    elif m.get('kind')=='sequence-v1':
        import graph
        graph.validate(m)
    else:
        raise ValueError('不支持的预测模型类型')
    return doc


def pack(name, model):
    raw = _bytes(_check(dict(schema=FORMAT, name=name, model=model)))
    need(len(raw) <= LIMIT, '模型数据超出容量')
    blob = HEADER.pack(MAGIC, len(raw), hashlib.sha256(raw).digest()) + zlib.compress(raw, 6)
    need(len(blob) <= ENCODED_LIMIT, '模型包超出容量')
    return blob


def unpack(blob):
    need(type(blob) is bytes and HEADER.size < len(blob) <= ENCODED_LIMIT, '模型包为空或超过 8 MiB')
    magic,size,digest=HEADER.unpack_from(blob)
    need(magic==MAGIC and 0<size<=LIMIT,'文件格式不符或模型数据过大')
    try:
        inflater=zlib.decompressobj()
        raw=inflater.decompress(blob[HEADER.size:], size+1)
        need(len(raw)==size and inflater.eof and not inflater.unused_data and not inflater.unconsumed_tail,
             '模型长度不符或含附加内容')
        need(hashlib.sha256(raw).digest()==digest,'模型校验失败')
        doc=json.loads(raw.decode('utf-8'),object_pairs_hook=_object,parse_constant=_bad)
        return _check(doc)
    except (zlib.error,UnicodeError,json.JSONDecodeError,TypeError,RecursionError,OverflowError,IndexError,KeyError) as e:
        raise ValueError('模型损坏或结构不受支持') from e


def predict(doc,slots,area=1.0,point=None):
    point=[118,118] if point is None else point
    need(type(slots) is str and re.fullmatch('[0-7]{1,4096}',slots),'需要 1–4096 个动作槽号')
    need(type(area) in (int,float) and 0<area<=1, '面积为 0 到 1 之间的正数')
    need(type(point) is list and len(point)==2 and all(type(v) is int and 0<=v<240 for v in point), '请检查采样中心')
    m=doc['model']
    if m['kind']=='temporal-v1':
        import trainer
        values=trainer.predict(m,slots,area,point)
    elif m['kind']=='sequence-v1':
        import graph
        values=graph.run(m,slots,area,point)
    else:
        raise ValueError('不支持的预测类型')
    need(len(values)==len(slots) and all(len(v)==3 and all(math.isfinite(x) and abs(x)<1e5 for x in v) for v in values),
         '模型输出无效')
    return values


def _atomic(path, content):
    path.parent.mkdir(exist_ok=True,parents=True)
    need(path.parent.resolve()==path.parent and path.resolve()==path,'模型路径不允许重定向')
    fd,tmp=tempfile.mkstemp(dir=path.parent, prefix='.write-')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class Store:
    """Local per-archive store. A change of directory never imports a model implicitly."""
    def __init__(self, archive):
        self.root=Path(archive).absolute()/'models'
        self.index=self.root/'collection.json'
        self._key=None
        self._doc=None

    def _file(self,key):
        need(isinstance(key,str) and TOKEN.fullmatch(key),'模型编号无效')
        p=self.root/(key+'.hlmodel')
        need(p.resolve()==p,'模型路径不允许重定向')
        return p

    def catalog(self):
        need(self.index.resolve()==self.index,'模型索引路径无效')
        if not self.index.exists():
            return {'active':None,'items':[]}
        need(self.index.stat().st_size<=1024*1024,'模型索引过大')
        j=json.loads(self.index.read_bytes())
        need(type(j) is dict and type(j.get('items')) is list and len(j['items'])<=128, '模型索引无效')
        ids=set()
        for row in j['items']:
            check_name(row['name'])
            self._file(row['id'])
            need(row['id'] not in ids,'模型索引重复')
            ids.add(row['id'])
        need(j['active'] is None or j['active'] in ids,'找不到已选模型')
        return j

    def blob(self,key):
        p=self._file(key)
        need(p.is_file() and p.stat().st_size<=ENCODED_LIMIT,'模型文件丢失或容量无效')
        blob=p.read_bytes()
        need(hashlib.sha256(blob).hexdigest()==key,'模型文件指纹已改变')
        return blob

    def load(self,key):
        data=self.blob(key)
        if self._key!=key or self._doc is None:
            doc=unpack(data)
            self._key,self._doc=key,doc
        return self._doc

    def install(self,blob):
        doc=unpack(blob)
        m=doc['model']
        point=m.get('points',[[118,118]])[0]
        # A numerical smoke check is independent of the training and of hardware.
        predict(doc,'33333333',1.0,point)
        key=hashlib.sha256(blob).hexdigest()
        j=self.catalog()
        row={'id':key,'name':doc['name'],'kind':m['kind'],'bytes':len(blob),
             'temperatureC':m.get('temperatureC'),'points':m.get('points')}
        if not any(r['id']==key for r in j['items']):
            need(len(j['items'])<128,'已达到 128 个本地模型')
            j['items'].append(row)
        _atomic(self._file(key),blob)
        j['active']=key
        _atomic(self.index,_bytes(j))
        self._key,self._doc=key,doc
        return dict(row, active=True)

    def select(self,key):
        j=self.catalog()
        if key is not None:
            need(any(r['id']==key for r in j['items']),'所选模型未安装')
            self.load(key)
        j['active']=key
        _atomic(self.index,_bytes(j))
        return j

    def remove(self,key):
        j=self.catalog()
        need(any(r['id']==key for r in j['items']),'所选模型未安装')
        target=self._file(key)
        j['items']=[r for r in j['items'] if r['id']!=key]
        if j['active']==key:
            j['active']=None
        _atomic(self.index,_bytes(j))
        target.unlink(missing_ok=True)
        self._key=self._doc=None
        return j
