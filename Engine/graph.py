"""Restricted time-series inference for data-only, two-dimensional tensor graphs.

All values are numeric rows. Edges can only refer to earlier values. No user-defined
operators, file references, imports, object arrays, or user code are accepted.
"""
from __future__ import annotations

import math
import re
from collections import Counter

import numpy as np

MAX_CHANNELS = 512
MAX_STEPS = 4096
MAX_PARAMETERS = 600_000
MAX_OPS = 768
MAX_WORK_PER_STEP = 600_000
MAX_LIVE_CHANNELS = 4800
NAMES = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,47}')
UNARY = {'abs', 'exp', 'tanh', 'log1p', 'sqrt', 'sigmoid', 'norm', 'f32', 'clip',
         'lag', 'cumsum', 'pow', 'pick'}
BINARY = {'add', 'sub', 'mul', 'div', 'maximum', 'ne', 'gt', 'matmul', 'peak'}
INPUTS = {'slots':8, 'xy':2, 'area':1}


def require(ok, why='不支持的模型结构'):
    if not ok:
        raise ValueError(why)


def number(x):
    return type(x) in (int, float) and abs(x) <= 1e8 and math.isfinite(x)


def _ref(name):
    return isinstance(name, str) and NAMES.fullmatch(name) is not None


def _constant(value):
    if number(value):
        value = [[value]]
    require(type(value) is list and 1 <= len(value) <= MAX_CHANNELS)
    if type(value[0]) is not list:
        value = [value]
    width = len(value[0])
    require(1 <= width <= MAX_CHANNELS)
    for row in value:
        require(type(row) is list and len(row) == width and all(number(n) for n in row))
    return np.asarray(value, dtype=np.float64)


def _sigmoid(v):
    return 1. / (1. + np.exp(-np.clip(v, -50., 50.)))


def _gru(x, wi, bi, wh, bh):
    n = wh.shape[1]
    ident = x @ wi.T + bi
    out = np.empty((len(x), n))
    h = np.zeros((1, n))
    for j, row in enumerate(ident):
        previous = h @ wh.T + bh
        gates = _sigmoid(row[:2*n] + previous[:, :2*n])
        val = np.tanh(row[2*n:] + gates[:, :n] * previous[:, 2*n:])
        h = val + (h-val) * gates[:, n:2*n]
        out[j] = h[0]
    return out


def _op(op, xs, arg):
    x = xs[0]
    if op == 'add': return x + xs[1]
    if op == 'sub': return x - xs[1]
    if op == 'mul': return x * xs[1]
    if op == 'div': return x / xs[1]
    if op == 'maximum': return np.maximum(x, xs[1])
    if op == 'gt': return (x > xs[1]).astype(float)
    if op == 'ne': return (x != xs[1]).astype(float)
    if op == 'abs': return np.abs(x)
    if op == 'exp': return np.exp(x)
    if op == 'tanh': return np.tanh(x)
    if op == 'log1p': return np.log1p(x)
    if op == 'sqrt': return np.sqrt(x)
    if op == 'sigmoid': return _sigmoid(x)
    if op == 'norm': return np.linalg.norm(x, axis=1, keepdims=True)
    if op == 'f32': return x.astype(np.float32).astype(np.float64)
    if op == 'clip': return np.clip(x, *arg)
    if op == 'pow': return x ** arg
    if op == 'matmul': return x @ xs[1]
    if op == 'pick': return x[:, arg]
    if op == 'concat':
        rows = max(len(i) for i in xs)
        return np.concatenate([np.broadcast_to(a,(rows,a.shape[1])) for a in xs],axis=1)
    if op == 'lag': return np.concatenate([np.zeros_like(x[:1]), x[:-1]], axis=0)
    if op == 'cumsum': return np.cumsum(x, axis=0)
    if op == 'gru': return _gru(*xs)
    if op in ('peak','ema'):
        decay = xs[1][0]
        reset = np.broadcast_to(xs[2], x.shape) if op=='ema' else None
        out = np.empty_like(x)
        state = np.zeros(x.shape[1])
        for j, sample in enumerate(x):
            if op=='peak':
                state = np.maximum(state*decay,sample)
            else:
                state = (state*decay+sample)*reset[j]
            out[j] = state
        return out
    raise ValueError('未知运算')


def _layout(op, sizes, arg):
    # Row count 0 represents the time axis. Only weights can have fixed
    # non-singleton rows, and only affine/GRU operands may consume them.
    rows, width = sizes[0]
    extra = 0
    count = 1 if op in UNARY else 2 if op in BINARY else {'ema':3, 'gru':5}.get(op)
    require((op == 'concat' and 1 <= len(sizes) <= 48) or count == len(sizes))
    if op not in ('pow', 'clip', 'pick'):
        require(arg is None)
    require(rows in (0,1))
    if op=='gru':
        require(rows==0)
        hidden = sizes[3][1]
        require(1 <= hidden <= 128 and sizes[1:]==[(3*hidden,width),(1,3*hidden),
                                                     (3*hidden,hidden),(1,3*hidden)])
        extra = 3*hidden*(width+hidden)
        width = hidden
    elif op=='matmul':
        require(sizes[1][0] == width)
        extra = width*sizes[1][1]
        width = sizes[1][1]
    elif op in ('peak','ema'):
        require(rows==0 and sizes[1][0]==1 and sizes[1][1] in (width,1))
        if op=='ema':
            require(sizes[2][0] in (0,1) and sizes[2][1] in (1,width))
    elif op=='concat':
        require(all(a in (0,1) for a,_ in sizes))
        rows = min(a for a,_ in sizes)
        width = sum(w for _,w in sizes)
    elif op in BINARY:
        r,w=sizes[1]
        require(r in (0,1) and (width==1 or w==1 or w==width))
        rows,width=min(rows,r),max(width,w)
    elif op=='pick':
        require(type(arg) is list and 1<=len(arg)<=MAX_CHANNELS)
        require(all(type(k) is int and 0<=k<width for k in arg))
        width=len(arg)
    elif op=='clip':
        require(type(arg) is list and len(arg)==2 and all(number(k) for k in arg) and arg[0]<=arg[1])
    elif op=='pow':
        require(type(arg) is int and arg in (2,3))
    elif op=='norm':
        width=1
    elif op not in UNARY:
        raise ValueError('未知模型算子')
    require(width<=MAX_CHANNELS)
    return (rows,width),extra+width


def _compile(model):
    require(isinstance(model,dict) and set(model)=={'kind','points','temperatureC','constants','nodes','output'})
    require(model['kind']=='sequence-v1' and number(model['temperatureC']))
    points=model['points']
    require(type(points) is list and 0<len(points)<=256)
    require(all(type(p) is list and len(p)==2 and all(type(i) is int and 0<=i<240 for i in p) for p in points))
    require(len(set(map(tuple,points)))==len(points))
    raw,nodes=model['constants'],model['nodes']
    require(type(raw) is dict and 0<len(raw)<=768 and type(nodes) is list and 0<len(nodes)<=MAX_OPS)
    sizes={k:(0,v) for k,v in INPUTS.items()}
    weights={}
    total=0
    for name,val in raw.items():
        require(_ref(name) and name not in sizes)
        a=_constant(val)
        total+=a.size
        require(total<=MAX_PARAMETERS,'权重数量超限')
        sizes[name]=a.shape
        weights[name]=a
    refs=Counter()
    work=0
    for rec in nodes:
        require(type(rec) is list and len(rec)==4)
        key,op,src,arg=rec
        require(_ref(key) and key not in sizes and _ref(op))
        require(type(src) is list and 0<len(src)<=48 and all(_ref(n) and n in sizes for n in src))
        sizes[key],cost=_layout(op,[sizes[n] for n in src],arg)
        work+=cost
        require(work<=MAX_WORK_PER_STEP,'模型计算量超限')
        refs.update(src)
    out=model['output']
    require(_ref(out) and sizes.get(out)==(0,3) and nodes[-1][0]==out)
    refs[out]+=1
    require(all(refs[k]>0 for k in sizes if k not in INPUTS),'模型有未使用的数值')
    remaining=refs.copy()
    live=sum(INPUTS.values())
    for name,op,src,arg in nodes:
        live+=sizes[name][1]
        require(live<=MAX_LIVE_CHANNELS,'模型临时内存超限')
        for key in src:
            remaining[key]-=1
            if not remaining[key] and key not in weights:
                live-=sizes[key][1]
    return weights,refs


def validate(model):
    _compile(model)
    return model


def run(model, slots, area, point):
    weights,ref=_compile(model)
    require(type(slots) is str and re.fullmatch('[0-7]{1,4096}',slots), '需要 1–4096 位动作槽号')
    require(number(area) and 0<area<=1,'面积占比应在 0 到 1 之间')
    require(type(point) in (list,tuple) and list(point) in model['points'] and
            all(type(v) is int for v in point),'采样中心不在该模型的标定网格上')
    env=dict(weights)
    env['slots']=np.eye(8)[np.frombuffer(slots.encode('ascii'),np.uint8)-48]
    env['area']=np.full((len(slots),1),float(area))
    env['xy']=np.broadcast_to(np.asarray(point,float),(len(slots),2))
    with np.errstate(divide='raise',invalid='raise',over='raise',under='ignore'):
        for key,op,src,arg in model['nodes']:
            value=_op(op,[env[n] for n in src],arg)
            require(np.isfinite(value).all(), '模型输出包含无效数值')
            env[key]=value
            for k in src:
                ref[k]-=1
                if not ref[k]:
                    del env[k]
    y=env[model['output']]
    require(y.shape==(len(slots),3))
    return y.tolist()
