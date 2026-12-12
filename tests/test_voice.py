import sqlite3, unittest
from decimal import Decimal
from voice import Ledger, VoiceEngine, State
class VoiceTests(unittest.TestCase):
 def setUp(self):
  self.db=sqlite3.connect(':memory:'); self.ledger=Ledger(self.db); self.engine=VoiceEngine(self.ledger)
 def total(self,user=1):
  return sum((Decimal(x[0]) for x in self.db.execute('SELECT points FROM voice_ledger WHERE user=?',(user,))),Decimal(0))
 def observe(self,t,*users):
  self.engine.observe(1,t,{u:State(1) for u in users})
 def test_long_group_to_cap(self):
  self.observe(0,1,2); self.observe(180,1,2); self.observe(28800,1,2)
  self.assertEqual(self.total(),Decimal(480))
 def test_solo_five_hours(self):
  self.observe(0,1); self.observe(18000,1); self.assertEqual(self.total(),Decimal(96))
 def test_grace_short(self):
  self.observe(0,1,2); self.observe(180,1,2); self.observe(300,1); self.observe(400,1,2); self.observe(600,1,2)
  self.assertEqual(self.total(),Decimal(20))
 def test_pending_fails(self):
  self.observe(0,1); self.observe(180,1); self.observe(300,1,2); self.observe(360,1); self.observe(420,1)
  self.assertEqual(self.total(),Decimal('2.8'))
 def test_dedup(self):
  self.ledger.credit('a',1,1,0,600,'group','normal'); self.ledger.credit('a',1,1,0,600,'group','normal')
  self.assertEqual(self.total(),Decimal(20))
 def test_afk(self):
  self.engine.observe(1,0,{1:State(9,afk=True)}); self.engine.observe(1,1200,{1:State(9,afk=True)})
  self.assertEqual(self.total(),Decimal(2))
if __name__=='__main__': unittest.main()

class DisconnectTests(unittest.TestCase):
 def test_disconnect_does_not_pay_offline_time(self):
  db=sqlite3.connect(':memory:'); engine=VoiceEngine(Ledger(db)); states={1:State(1),2:State(1)}
  engine.observe(1,0,states);engine.observe(1,300,states);engine.disconnect()
  engine.observe(1,30000,states);engine.observe(1,30300,states)
  total=sum((Decimal(row[0]) for row in db.execute('SELECT points FROM voice_ledger WHERE user=1')),Decimal(0))
  self.assertEqual(total,Decimal(20))

class RestartTests(unittest.TestCase):
 def test_recover_pending_without_unknown_gap_or_duplicates(self):
  db=sqlite3.connect(':memory:'); ledger=Ledger(db); engine=VoiceEngine(ledger)
  engine.observe(1,0,{1:State(1)})
  engine.observe(1,180,{1:State(1)})
  engine.observe(1,200,{1:State(1),2:State(1)})
  engine.observe(1,260,{1:State(1),2:State(1)})
  # Restart finalizes the observed pending minute at solo rate.
  recovered=VoiceEngine(Ledger(db))
  self.assertEqual(sum((Decimal(row[0]) for row in db.execute('SELECT points FROM voice_ledger WHERE user=1')),Decimal(0)),Decimal('1.733333333333333333333333333'))
  prior=db.execute('SELECT count(*) FROM voice_ledger').fetchone()[0]
  VoiceEngine(Ledger(db))
  self.assertEqual(db.execute('SELECT count(*) FROM voice_ledger').fetchone()[0],prior)
  recovered.observe(1,10000,{1:State(1)})
  self.assertEqual(db.execute('SELECT count(*) FROM voice_ledger').fetchone()[0],prior)

class TimingTests(unittest.TestCase):
 def test_clock_rollback_does_not_pay_time_twice(self):
  db=sqlite3.connect(':memory:');engine=VoiceEngine(Ledger(db)); s={1:State(1),2:State(1)}
  engine.observe(1,0,s);engine.observe(1,300,s);engine.observe(1,100,s);engine.observe(1,360,s)
  amount=sum((Decimal(r[0]) for r in db.execute('SELECT points FROM voice_ledger WHERE user=1')),Decimal(0))
  self.assertEqual(amount,Decimal(12))
 def test_grace_expiry(self):
  db=sqlite3.connect(':memory:');engine=VoiceEngine(Ledger(db)); group={1:State(1),2:State(1)}
  engine.observe(1,0,group);engine.observe(1,180,group);engine.observe(1,300,{1:State(1)});engine.observe(1,600,{1:State(1)})
  amount=sum((Decimal(r[0]) for r in db.execute('SELECT points FROM voice_ledger WHERE user=1')),Decimal(0))
  self.assertEqual(amount,Decimal('15.2'))
