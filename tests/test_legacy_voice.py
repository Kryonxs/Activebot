import unittest
from decimal import Decimal
from db import DB
from legacy_voice import ExistingDBLedger
from voice import State, VoiceEngine

class ExistingDBTests(unittest.TestCase):
 def setUp(self):
  self.db=DB(':memory:'); self.ledger=ExistingDBLedger(self.db); self.engine=VoiceEngine(self.ledger)
 def test_preserves_existing_rep_and_limits(self):
  self.db.user(1,10); self.db.change(1,10,-2500)
  self.engine.observe(1,0,{10:State(1),20:State(1)})
  self.engine.observe(1,3600,{10:State(1),20:State(1)})
  self.assertEqual(self.db.user(1,10)['rep'],7620)
 def test_idempotent_and_atomic_to_existing_user(self):
  self.ledger.credit('test',1,10,0,600,'group','normal')
  self.ledger.credit('test',1,10,0,600,'group','normal')
  self.assertEqual(self.db.user(1,10)['rep'],10020)
  self.assertEqual(self.db.con.execute('SELECT count(*) FROM voice_ledger').fetchone()[0],1)
 def test_fractional_solo(self):
  for i in range(5): self.ledger.credit(str(i),1,10,i*60,(i+1)*60,'solo','normal')
  self.assertEqual(self.db.user(1,10)['rep'],10002)
 def test_reset_on_utc_midnight(self):
  self.ledger.credit('one',1,10,0,14400,'group','normal')
  self.ledger.credit('two',1,10,86400,86520,'group','normal')
  self.assertEqual(self.db.user(1,10)['rep'],10484)

class AdvancedVoiceTests(unittest.TestCase):
 def setUp(self):
  from service import Service
  self.db=DB(':memory:');self.svc=Service(self.db);self.ledger=ExistingDBLedger(self.db,service=self.svc);self.engine=VoiceEngine(self.ledger)
 def total(self,user=1):
  return sum((Decimal(r[0]) for r in self.db.con.execute('SELECT points FROM voice_ledger WHERE user=?',(user,))),Decimal(0))
 def test_eight_hour_group_without_hidden_threshold(self):
  self.svc.set_config(1,'voice_cap_normal',2000,99)
  states={1:State(1),2:State(1)}; self.engine.observe(1,0,states);self.engine.observe(1,28800,states)
  self.assertEqual(self.total(),Decimal(960))
 def test_change_privilege_does_not_reset_cap(self):
  self.ledger.credit('normal',1,1,0,14400,'group','normal')
  self.ledger.credit('vip',1,1,14400,20000,'group','vip')
  self.assertEqual(self.total(),Decimal(720))
 def test_frozen_user_still_counts_as_real_member(self):
  self.svc.set_config(1,'voice_cap_normal',2000,99)
  states={1:State(1),2:State(1,eligible=False)}
  self.engine.observe(1,0,states);self.engine.observe(1,600,states)
  self.assertEqual(self.total(),Decimal(20));self.assertEqual(self.total(2),Decimal(0))
 def test_move_between_groups_keeps_group_mode(self):
  states={1:State(1),2:State(1),3:State(2)}
  self.engine.observe(1,0,states);self.engine.observe(1,300,states)
  moved={1:State(2),2:State(1),3:State(2)}
  self.engine.observe(1,300,moved);self.engine.observe(1,600,moved)
  self.assertEqual(self.total(),Decimal(20))

class OverlapTests(unittest.TestCase):
 def test_overlapping_intervals_not_paid_twice(self):
  db=DB(':memory:'); ledger=ExistingDBLedger(db)
  ledger.credit('first',1,1,0,600,'group','normal')
  ledger.credit('different_id',1,1,300,500,'group','normal')
  self.assertEqual(db.user(1,1)['rep'],10020)
 def test_partial_overlap_pays_uncovered_tail(self):
  db=DB(':memory:'); ledger=ExistingDBLedger(db)
  ledger.credit('first',1,1,0,600,'group','normal')
  ledger.credit('second',1,1,300,900,'group','normal')
  self.assertEqual(db.user(1,1)['rep'],10030)
