"""Local model lifecycle shared by the GUI and MCP. No device or network calls."""
from __future__ import annotations

import base64
import binascii
import re

import model_store as ms


def describe():
    tools = {}
    text = {'type':'string'}
    encoded = {'type':'string', 'description':'文件的标准 Base64 内容，不传路径'}
    sha = {'type':'string', 'pattern':'^[a-f0-9]{64}$'}

    def add(name, desc, props, required, read):
        key = 'epd_' + name
        tools[key] = dict(name=key, description=desc, inputSchema=dict(
            type='object', properties=props, required=required, additionalProperties=False),
            annotations=dict(readOnlyHint=read, openWorldHint=False))
    add('model_list','当前归档的模型清单、活动 ID、采样点与文件大小。只返回元数据。',{},[],True)
    add('model_import','校验 .hlmodel 文件，检查通过后本地安装并启用。仅限获准使用的文件。',
        dict(data=encoded,sha256=sha),['data'],False)
    add('model_select','用文件 SHA-256 选择当前模型，空字符串停用推理。',dict(id=text),['id'],False)
    add('model_remove','仅移除安装副本，不删除原文件。须指定模型并明确确认。',
        dict(id=sha,confirm={'type':'boolean'}),['id','confirm'],False)
    add('model_export','返回所选模型的完整数据，仅用于用户明确授权的本地导出。',dict(id=sha),['id'],False)
    add('training_dataset','从已授权的分组实拍档案中提取逐扫 CSV。返回只包含电平、测量值和必要标志。',
        dict(runIds={'type':'array','items':text,'minItems':1,'maxItems':64}),['runIds'],True)
    add('training_sample','生成用于验证训练流程的合成 CSV，非实拍。',{},[],True)
    add('model_train','使用本地 CSV 训练时序基线，按完整槽序列分组留出。保存并启用新模型。',
        dict(data=encoded,name=text,seed={'type':'integer'},ridge={'type':'number'}),['data','name'],False)
    add('model_evaluate','复测时序基线，原文件只计留出组，新文件不得包含训练轨迹。',
        dict(data=encoded,id=sha),['data','id'],True)
    add('predict','用当前模型按槽序列离线预测相对白底 Lab。为防止切换后使用错误模型，可附带 id。',
        dict(id=sha,slots={'type':'string','pattern':'^[0-7]{1,4096}$'},
             area={'type':'number','exclusiveMinimum':0,'maximum':1},
             point={'type':'array','minItems':2,'maxItems':2,
                    'items':{'type':'integer','minimum':0,'maximum':239}}),['slots'],True)
    return tools


TOOLS = describe()


def _decode(data, limit):
    ms.need(isinstance(data,str) and len(data)<=4*((limit+2)//3),'文件过大')
    try:
        raw=base64.b64decode(data,validate=True)
    except (binascii.Error,ValueError) as exc:
        raise ValueError('请使用标准 Base64') from exc
    ms.need(0<len(raw)<=limit,'文件为空或过大')
    return raw


def invoke(store, app, op, args):
    spec=TOOLS['epd_'+op]['inputSchema']
    ms.need(set(spec['required'])<=set(args)<=set(spec['properties']),'请检查模型参数')
    if op=='model_list':
        return store.catalog()
    if op=='training_sample':
        import trainer
        return {'data':base64.b64encode(trainer.demo_csv()).decode('ascii'),'name':'synthetic.csv','synthetic':True}
    # Keep measurement timing isolated from intensive CPU and I/O work.
    ms.need(not (app.active or app.preparing or app.busy),'请等待当前实验结束')
    key=args.get('id')
    if op=='training_dataset':
        import dataset_export
        runs=args['runIds']
        ms.need(type(runs) is list and 1<=len(runs)<=64 and all(type(r) is str for r in runs),'请选择 1–64 场记录')
        csv,summary=dataset_export.export_csv(app,runs)
        ms.need(len(csv)<=16*1024*1024,'数据量过大，请减少场次数')
        return dict(data=base64.b64encode(csv).decode('ascii'),name='measurements.csv',summary=summary)
    if op=='model_import':
        import hashlib
        blob=_decode(args['data'],ms.ENCODED_LIMIT)
        if 'sha256' in args:
            ms.need(hashlib.sha256(blob).hexdigest()==args['sha256'],'模型文件与指定指纹不一致')
        return store.install(blob)
    if op=='model_select':
        ms.need(type(key) is str,'请指定模型 ID')
        return store.select(key or None)
    if op=='model_remove':
        ms.need(args['confirm'] is True,'请确认移除模型')
        return store.remove(key)
    if op in ('model_export','model_evaluate'):
        ms.need(any(r['id']==key for r in store.catalog()['items']),'模型未安装')
        if op=='model_export':
            return {'data':base64.b64encode(store.blob(key)).decode('ascii'),'name':key[:16]+'.hlmodel','id':key}
        import trainer
        model=store.load(key)['model']
        ms.need(model['kind']=='temporal-v1','此处仅支持训练工具生成的时序基线')
        return trainer.evaluate(model,_decode(args['data'],trainer.MAX_CSV_BYTES))
    if op=='model_train':
        import trainer
        name=args['name']
        ms.check_name(name)
        model,report=trainer.train(_decode(args['data'],trainer.MAX_CSV_BYTES),name,
                                  seed=args.get('seed',2026),ridge=args.get('ridge',0.01))
        installed=store.install(ms.pack(name,model))
        return dict(model=installed,report=report)
    if op=='predict':
        active=store.catalog()['active']
        ms.need(active is not None,'请先导入或训练模型')
        ms.need(key is None or key==active,'当前模型已切换，请重新选择')
        doc=store.load(active)
        point=args.get('point',[118,118])
        area=args.get('area',1.0)
        seq=args['slots']
        lab=ms.predict(doc,seq,area,point)
        return dict(id=active,model=doc['name'],kind=doc['model']['kind'],sequence=seq,scans=len(seq),
                    point=point,area=area,lab=lab,finalLab=lab[-1],predictedOnly=True,hardware=False,
                    temperatureC=doc['model'].get('temperatureC'),calibrated=False)
    raise ValueError('未知模型操作')
