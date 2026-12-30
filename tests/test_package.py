"""Synthetic, untrained arithmetic graphs and the Community storage boundary."""
from pathlib import Path
import hashlib
import copy
import json
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'Engine'))
import model_store as store
import graph


def tiny():
    # Each row maps the ordinal of one synthetic symbol to three dummy coordinates.
    return dict(kind='sequence-v1', points=[[5,7]],temperatureC=25,
                constants={'index':[[i] for i in range(8)],'decay':.5, 'keep':1},
                nodes=[['x','matmul',['slots','index'],None],['h','ema',['x','decay','keep'],None],
                       ['old','lag',['h'],None],['xyz','concat',['x','old','h'],None]],output='xyz')


class Packages(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.location=Path(self.temp.name).resolve()
        self.bank=store.Store(self.location)
        self.bundle=store.pack('A',tiny())

    def test_toy_model(self):
        y=store.predict(store.unpack(self.bundle),'121',1,[5,7])
        self.assertEqual(y,[[1,0,1],[2,1,2.5],[1,2.5,2.25]])

    def test_file_format_fail_closed(self):
        real=self.bundle
        for bad in [b'',b'PK\x03\x04',b'{}',b'\x80\x04K\x00.',real[1:],real[:-1],real+b'1',
                    real[:12]+bytes(32)+real[44:],real[:8]+(store.LIMIT+1).to_bytes(4,'big')+real[12:]]:
            with self.subTest(size=len(bad)),self.assertRaises(ValueError):
                self.bank.install(bad)
        self.assertEqual(self.bank.catalog(),{'active':None,'items':[]})

    def test_duplicate_and_untrusted_fields(self):
        for payload in [b'{"model":"x","model":"x"}',b'{"x":NaN}',b'{"op":"import"}']:
            blob=store.HEADER.pack(store.MAGIC,len(payload),hashlib.sha256(payload).digest())+zlib.compress(payload)
            with self.assertRaises(ValueError):
                store.unpack(blob)
        g=tiny()
        g['script']='unsupported'
        with self.assertRaises(ValueError):
            store.pack('X',g)

    def test_file_limit(self):
        raw=b'A'*20000
        blob=store.HEADER.pack(store.MAGIC,15,hashlib.sha256(raw).digest())+zlib.compress(raw)
        with self.assertRaises(ValueError):
            store.unpack(blob)

    def test_reject_invalid_edges(self):
        for n,field,value in [(0,1,'open'),(0,2,['h','index']),(0,2,['x','index']),(0,3,'cmd'),
                              (2,1,'run'),(2,0,'area'),(1,2,['x','decay']),(3,2,['h'])]:
            g=tiny()
            g['nodes'][n][field]=value
            with self.subTest(node=n,field=field),self.assertRaises(ValueError):
                graph.validate(g)

    def test_reject_invalid_constants(self):
        for v in [[],[True],None,{},[1]*513,float('inf'),[[3],[1,2]],1e14]:
            g=tiny()
            g['constants']['decay']=v
            with self.subTest(type=type(v)),self.assertRaises(ValueError):
                graph.validate(g)

    def test_corrupt_input_keeps_active(self):
        key=self.bank.install(self.bundle)['id']
        with self.assertRaises(ValueError):
            self.bank.install(self.bundle[2:])
        self.assertEqual(self.bank.catalog()['active'],key)
        self.assertEqual(self.bundle,self.bank.blob(key))

    def test_external_change_is_detected(self):
        key=self.bank.install(self.bundle)['id']
        self.bank.load(key)
        (self.location/'models'/(key+'.hlmodel')).write_bytes(b'damaged')
        with self.assertRaises(ValueError):
            self.bank.load(key)

    def test_file_key_safety(self):
        for key in ['..','',None,"file",'/','B'*64]:
            with self.assertRaises(ValueError):
                self.bank.blob(key)
        with self.assertRaises(ValueError):
            store.pack('../x',tiny())

    def test_invalid_prediction_inputs(self):
        d=store.unpack(self.bundle)
        for x,a,point in [('',1,[5,7]),('9',1,[5,7]),('0',0,[5,7]),('1',1,[0,0]),('2'*4097,1,[5,7])]:
            with self.assertRaises(ValueError):
                store.predict(d,x,a,point)

    def test_public_examples_only_hold(self):
        for file in ('Engine/examples/wave.json','examples/merge-hold.json'):
            project=json.loads((ROOT/file).read_bytes())
            self.assertTrue(all(phase[0]=='0' for g in project['groups'] for phase in g['wave']))
        motion=json.loads((ROOT/'Engine/examples/advanced.json').read_bytes())
        self.assertTrue(all(v[0]=='0' for b in motion['banks'] for slot in b['slots'] for v in slot))
        for code in ('e6n4','e6f4','e6q6','e6f6'):
            table=json.loads((ROOT/'Engine/palettes'/(code+'.json')).read_bytes())
            if code.endswith('6'):
                colors={n:[round(255*(n//12)/3),round(255*(n//4%3)/2),round(255*(n%4)/3)]for n in range(48)}
            else:
                colors={0:[0,0,0],1:[255,255,255],2:[255,255,0],3:[255,0,0],5:[0,0,255],6:[0,255,0]}
            self.assertEqual(table,{'schema':'hueleaf.community.palette/1','mode':code,
                                     'rows':[{'code':n,'rgb':v}for n,v in colors.items()]})


if __name__=='__main__':
    unittest.main()
