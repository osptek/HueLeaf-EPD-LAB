"""Offline solver exchange. The host accepts data only and never runs plug-in code."""
import hashlib
import json
import core

REQUEST = 'hueleaf.solver.request/1'
REPLY = 'hueleaf.solver.candidate/1'
KEYS = {'schema', 'requestId', 'rev', 'project'}


def describe():
    def spec(op, description, props, write=False):
        name = 'epd_solver_' + op
        return name, {
            'name': name, 'description': description,
            'inputSchema': {'type': 'object', 'properties': {
                key: {'type': value} for key, value in props.items()},
                'required': list(props), 'additionalProperties': False},
            'annotations': {'readOnlyHint': not write, 'openWorldHint': False},
        }
    check = dict(rev='integer', candidate='object')
    return dict([
        spec('request', '导出当前波形工程供外部求解。仅包含波形和约束，不读照片、设备或历史。', dict(rev='integer')),
        spec('check', '复核外部候选，返回编译摘要和指纹。不存档、不下发。', check),
        spec('apply', '确认候选后作为新修订保存。需传 check 返回的 candidateSha256 和 confirm=true。不驱屏。',
             dict(check, candidateSha256='string', confirm='boolean'), True),
    ])


def _sha(obj):
    data = json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def _request(doc, rev):
    if type(rev) is not int or rev != doc['rev']:
        raise ValueError('修订已变化，请重新导出请求')
    body = dict(schema=REQUEST, rev=rev, project=core.valid(doc['project']),
                capabilities=dict(width=240, height=240, maxGroups=28, maxPhases=128,
                                  maxPhaseWidth=83, maxScansPerBatch=210, hold='0'))
    body['requestId'] = _sha(body)
    return body


def _check(req, c):
    if not isinstance(c, dict) or set(c) != KEYS or c.get('schema') != REPLY:
        raise ValueError('候选格式无效，须使用 ' + REPLY)
    if type(c['rev']) is not int or c['rev'] != req['rev'] or c['requestId'] != req['requestId']:
        raise ValueError('候选与当前请求不匹配')
    if not isinstance(c['project'], dict):
        raise ValueError('缺少候选工程')
    project = core.valid(c['project'])
    if _sha(project) != _sha(c['project']):
        raise ValueError('工程含多余字段或未规范化的参数')
    batches = core.plan(project)
    sha = _sha(c)
    counts = [{'scans': plan['scans'], 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
              for raw, plan in batches]
    return dict(rev=req['rev'], requestId=req['requestId'], candidateSha256=sha,
                groups=len(project['groups']), batches=counts, scans=sum(v['scans'] for v in counts),
                bytes=sum(v['bytes'] for v in counts), hardware=False)


def invoke(app, op, args, origin):
    schema = describe().get('epd_' + op)
    if schema is None or type(args) is not dict or set(args) != set(schema['inputSchema']['required']):
        raise ValueError('外部候选参数不完整')
    req = _request(app.invoke('document', {}, origin), args['rev'])
    if op == 'solver_request':
        return req
    c = args['candidate']
    report = _check(req, c)
    if op == 'solver_check':
        return report
    if args['confirm'] is not True or args['candidateSha256'] != report['candidateSha256']:
        raise ValueError('请先复核并确认同一份候选文件')
    # save checks the revision again while holding the document lock.
    saved = app.invoke('save', dict(rev=req['rev'], key='project', value=c['project']), origin)
    return dict(saved, hardware=False, candidateSha256=report['candidateSha256'])
