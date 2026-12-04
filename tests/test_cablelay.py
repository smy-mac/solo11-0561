import concurrent.futures
from contextlib import redirect_stdout
from fractions import Fraction
from io import StringIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

from cablelay import audit, bed, deck, shape, store
from cablelay.__main__ import main
from cablelay.protocol import ProtocolError, load

ROOT = Path(__file__).resolve().parents[1]
BASE = load(ROOT / 'fixtures/joint-resume.json')['config']


class Exercise(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'exercise.sqlite'
        self.db = store.Store(self.path)
        self.addCleanup(self.db.db.close)
        self.db.init()

    def do(self, command, v, reason='OK', scene='x', event=None, **values):
        code, receipt = self.db.apply(command, dict(scene=scene, event=event or str(v), version=v, **values))
        self.assertEqual(receipt['reason'], reason)
        self.assertEqual(code, 0 if reason == 'OK' else 2 if reason in ('EVENT_CONFLICT', 'STALE_VERSION') else 1)
        return receipt

    def seed(self, reason='OK', scene='x', **config):
        return self.do('seed', 0, reason, scene, config=BASE | config)

    def move(self, v=1, scene='x'):
        return self.do('deck advance', v, scene=scene, s=0, H=16, q=12)

    def test_current_imports_and_exact_roots(self):
        for module in (deck, shape, bed, store, audit):
            actual = Path(module.__file__).resolve()
            print(f'{module.__name__}.__file__ = {actual}', flush=True)
            self.assertEqual(actual, ROOT / 'cablelay' / f'{module.__name__.split(".")[-1]}.py')
        for value, expected in ((Fraction(0),0), (Fraction(144),12), (Fraction(145),13),
                                (Fraction(14401,100),13), (Fraction(14399,100),12)):
            self.assertEqual(shape.ceil_root(value), expected)

    def test_stop_revalidate_and_payout(self):
        initial = self.seed()
        chosen = initial['report']['selected']
        self.assertEqual([chosen[k] for k in ('t','G','D','T','R','segments')], [3,30,42,32,'18',[17,13,12]])
        failure = self.do('deck advance', 1, 'TENSION_LIMIT', s=0,H=16,q=0)
        chosen = failure['report']['selected']
        self.assertEqual([chosen[k] for k in ('t','D','e','T')], [2,54,-12,68])
        self.assertEqual((failure['state']['s'],failure['state']['t'],failure['remaining']), (1,3,30))
        self.do('deck resume', 2, 'STALE_GENERATION', generation=0)
        resumed = self.do('deck resume',3,generation=1)
        self.assertEqual(resumed['state']['geometry_event'],'0')
        self.assertEqual(resumed['report']['selected']['T'],32)
        moved = self.move(4)
        self.assertEqual((moved['state']['t'],moved['remaining'],moved['state']['T']), (2,18,32))
        self.do('bed cut',5,i=2,d=4)
        self.assertEqual(audit.audit(self.db,'x')[0],0)

    def test_traction_coverage_erosion_and_mass(self):
        self.seed()
        self.move()
        bad = self.do('bed cut',2,'TRACTION_LIMIT',i=2,d=5)
        self.assertEqual(bad['F'],47)
        self.assertEqual(self.db.show('x')['cells'],[])
        self.assertEqual(self.db.show('x')['soil_entries'],[])
        actions = [('cut',dict(d=4),(4,0,0),'OPEN'), ('fill',dict(b=2),(2,2,0),'COVERED'),
                   ('scour',dict(r=8),(2,0,2),'REEXPOSED'), ('fill',dict(b=2),(0,2,2),'COVERED')]
        for v,(operation, params, amounts, coverage) in enumerate(actions,3):
            receipt = self.do('bed '+operation,v,i=2,**params)
            cell = receipt['cell']
            self.assertEqual(tuple(cell[k] for k in 'PCE'), amounts)
            self.assertEqual(sum(amounts),cell['d'])
            self.assertEqual(cell['coverage'],coverage)
            self.assertEqual(receipt['remaining']+receipt['state']['L'],72)
            if operation == 'cut':
                self.assertEqual(receipt['F'],44)
        self.do('deck hold',7)
        self.do('bed cut',8,'INVALID_STATE',i=3,d=1)
        self.do('bed fill',9,'FILL_LIMIT',i=2,b=1)
        self.do('bed scour',10,i=2,r=1)
        self.assertEqual(audit.audit(self.db,'x')[0],0)

    def test_protection_and_precommit_recovery(self):
        for scene in ('protected','free'):
            self.seed(scene=scene)
            self.move(scene=scene)
        self.do('bed cut',2,scene='protected',i=2,d=4)
        self.do('deck hold',3,scene='protected')
        rejected = self.do('deck recover',4,'PROTECTED_CELL',scene='protected',s=1,H=16,q=12,generation=1)
        self.assertEqual((rejected['state']['t'],rejected['remaining']), (2,18))
        self.assertEqual(self.db.show('protected')['cells'][0]['data']['P'],4)
        self.do('deck hold',2,scene='free')
        req = dict(scene='free',event='retry',version=3,s=1,H=16,q=12,generation=1)
        before = self.db.show('free')

        def fail():
            raise sqlite3.OperationalError('simulated interruption')

        with self.assertRaises(sqlite3.OperationalError):
            with store.Store(self.path) as writer:
                writer.apply('deck recover',req,fail)
        with store.Store(self.path) as reopened:
            self.assertEqual(reopened.show('free'),before)
            result = reopened.apply('deck recover',req)
            self.assertEqual(reopened.apply('deck recover',dict(reversed(list(req.items())))),result)
            self.assertEqual((result[1]['remaining'],result[1]['state']['t'],result[1]['state']['status']), (30,3,'HOLD'))
            final = reopened.show('free')
            self.assertEqual([span['i'] for span in final['current_spans']],[3])
            self.assertEqual([e['data']['delta'] for e in final['cable_entries'] if e['event']=='retry'],[-12])
            self.assertEqual(audit.audit(reopened,'free')[0],0)

    def test_survey_selection_slack_and_bend(self):
        self.seed(mode='shape')
        receipt = self.do('shape survey',1,s=0,H=16,L=58)
        selected = receipt['report']['selected']
        self.assertEqual([selected[k] for k in ('t','G','D','S','T','R')],[1,20,56,2,22,'9'])
        self.do('shape survey',2,'SLACK_LIMIT',s=0,H=16,L=60)
        self.seed(scene='bend',mode='shape',Rmin=10)
        self.do('shape survey',1,'BEND_LIMIT',scene='bend',s=0,H=16,L=58)
        self.assertEqual(self.db.show('bend')['current_geometry']['selected']['t'],3)
        self.seed(scene='equal',mode='shape',Rmin=9,Smax=2,Tmax=32)
        self.do('shape survey',1,scene='equal',s=0,H=16,L=58)
        self.seed(scene='tie',mode='shape')
        chosen = self.do('shape survey',1,scene='tie',s=0,H=16,L=55)['report']['selected']
        self.assertEqual(chosen['t'],1)

    def test_preferred_candidate_has_no_force_fallback(self):
        self.seed(mode='shape')
        receipt = self.do('shape survey', 1, 'TENSION_LIMIT', s=0, H=11, L=46)
        first, preferred = receipt['report']['candidates']
        self.assertEqual((first['t'], first['T'], first['R']), (1, 40, '144/11'))
        self.assertEqual((preferred['t'], preferred['T'], preferred['R']), (2, 48, '288/11'))
        self.assertEqual(receipt['report']['selected'], preferred)

    def test_soil_write_rollback_preserves_both_ledgers(self):
        self.seed()
        self.move()
        req = dict(scene='x', event='cut', version=2, i=2, d=4)
        before = self.db.show('x')

        def fail():
            raise sqlite3.OperationalError('interrupted cut')

        with self.assertRaises(sqlite3.OperationalError):
            self.db.apply('bed cut', req, fail)
        with store.Store(self.path) as reopened:
            self.assertEqual(reopened.show('x'), before)
            code, receipt = reopened.apply('bed cut', req)
            self.assertEqual((code, receipt['F'], receipt['remaining']), (0, 44, 18))
            self.assertEqual(len(reopened.show('x')['soil_entries']), 1)
            self.assertEqual(audit.audit(reopened, 'x')[0], 0)

    def test_bed_intersection_no_touch_and_slope(self):
        self.seed()
        failed = self.do('deck advance',1,'NO_TOUCH',s=0,H=0,q=0)
        self.assertEqual(failed['state']['status'],'HOLD')
        self.assertIsNone(failed['report']['selected'])
        config = BASE | dict(z=[0,5,0,3,0],m=[0,0,0,0],s=0)
        first, second = list(shape.candidates(config,0,16,54))
        self.assertEqual(first['reason'],'OK')
        self.assertEqual(second['reason'],'BED_INTERSECTION')
        self.assertEqual(second['intersection'],['1'])
        self.assertEqual(first['radii'], {'1':'24','2':'18','3':'24'})
        half = BASE | dict(z=[0,16,0,0,0],m=[8,0,0,0])
        hit = list(shape.candidates(half,0,8,54))[1]
        self.assertIn('1/2',hit['intersection'])

    def test_support_gap_and_current_geometry_only(self):
        for scene, gap, expected in [('equal',2,'OK'),('span',3,'UNSUPPORTED_SPAN')]:
            self.seed(scene=scene,mode='bed',s=0,L=54,m=[0,0,-gap,0])
            self.assertEqual(self.db.show(scene)['current_spans'][0]['data']['gap'],str(gap))
            self.do('bed cut',1,expected,scene=scene,i=2,d=4)
        self.seed()
        self.do('shape survey',1)
        self.assertEqual(self.db.show('x')['current_geometry']['geometry_event'],'0')
        self.do('bed cut',2,'NOT_GROUNDED',i=2,d=4)
        with self.assertRaises(ProtocolError):
            self.do('shape survey',3,s=0,H=16,L=54)
        self.move(3)
        self.do('bed cut',4,i=2,d=4)

    def test_move_order_and_reel_limits(self):
        self.seed(s=0,L=58)
        self.do('deck advance',1,'INVALID_MOVE',s=1,H=0,q=31)
        self.do('deck advance',2,'CABLE_SHORTAGE',s=0,H=0,q=15)
        self.do('deck advance',3,'TOUCH_DIRECTION',s=0,H=21,q=0)
        self.do('deck hold',4)
        self.do('deck recover',5,'INVALID_QUANTITY',s=1,H=16,q=0,generation=1)
        self.do('deck recover',6,'CABLE_SHORTAGE',s=1,H=16,q=59,generation=1)
        self.assertEqual(len(self.db.show('x')['cable_entries']),1)

    def test_two_connections_and_duplicate_precedence(self):
        self.seed()
        barrier = Barrier(2)

        def worker(event):
            with store.Store(self.path) as actor:
                barrier.wait(timeout=5)
                return actor.apply('deck hold',dict(scene='x',event=event,version=1))

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(worker,['a','b']))
        self.assertEqual(sorted(code for code,_ in results),[0,2])
        receipt = next(r for code,r in results if code==0)
        self.assertEqual(self.do('deck hold',1,event=receipt['event']),receipt)
        self.do('deck hold',0,'EVENT_CONFLICT',event=receipt['event'])
        self.assertEqual(self.db.show('x')['scenes'][0]['version'],2)

    def test_readonly_audit_and_tampering(self):
        self.seed()
        self.move()
        self.do('bed cut',2,i=2,d=4)
        old = self.path.read_bytes()
        with store.Store(self.path,readonly=True) as reader:
            self.assertEqual(audit.audit(reader,'x'),(0,dict(reason='OK',scene='x',events_verified=3)))
        self.assertEqual(self.path.read_bytes(),old)
        self.db.db.execute("UPDATE soil_entries SET data='{}' WHERE scene='x' AND event='2'")
        code, result = audit.audit(self.db,'x')
        self.assertEqual((code,result['table'],result['event']),(2,'soil_entries','2'))

    def test_strict_protocol_and_invalid_seed(self):
        for bad in (dict(a=True),dict(N=65),dict(J=0),dict(z=[0,0]),dict(m=[0,0,1,0]),
                    dict(Ctarget=6),dict(unknown=0)):
            with self.assertRaises(ProtocolError):
                self.seed(**bad)
        self.assertEqual(self.db.rows('scenes','x'),[])
        receipt = self.seed('NO_TOUCH',H=0)
        self.assertEqual((receipt['version'],receipt['remaining']), (1,None))
        self.assertEqual(audit.audit(self.db,'x')[0],0)
        path = self.path.with_suffix('.json')
        path.write_text('{"x":1,"x":2}',encoding='utf8')
        with self.assertRaises(ProtocolError):
            load(path)

    def test_cli_demo_idempotent(self):
        def cli(*args):
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(['--db', str(self.path), *args]), 0)
            return json.loads(output.getvalue())

        first = cli('demo','--case','all')
        self.assertTrue(any(r['reason']=='ROLLED_BACK' for r in first['results']))
        snapshot = cli('show','--scene','joint-recover')
        second = cli('demo','--case','all')
        self.assertEqual([r for r in first['results'] if r['reason']!='ROLLED_BACK'],second['results'])
        self.assertEqual(cli('show','--scene','joint-recover'),snapshot)
        self.assertEqual(cli('audit','--scene','joint-recover')['events_verified'],4)
