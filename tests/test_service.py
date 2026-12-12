import unittest
from db import DB
from service import Service, duration_seconds
class ServiceTests(unittest.TestCase):
 def setUp(self):
  self.t=100000.; self.db=DB(':memory:'); self.s=Service(self.db,lambda:self.t)
 def test_manual_change_and_log(self):
  delta,n=self.s.change(1,2,-20000,'manual',42)
  self.assertEqual((delta,n),(-10000,0)); row=self.db.con.execute('SELECT actor,delta FROM v3_log').fetchone();self.assertEqual(tuple(row),(42,-10000))
 def test_freeze_and_expiration(self):
  self.s.freeze(1,2,60,42); self.assertEqual(self.s.change(1,2,20,'automatic',automatic=True)[0],0)
  self.t+=61; self.assertFalse(self.s.frozen(1,2)); self.assertEqual(self.s.change(1,2,20,'automatic',automatic=True)[0],20)
 def test_privileges_expire(self):
  self.s.set_privilege(1,2,'vip',self.t+10,9); self.assertEqual(self.s.role(1,2),'vip');self.t+=11;self.assertEqual(self.s.role(1,2),'normal')
 def test_message_dedup(self):
  self.assertEqual(self.s.message(1,2,3,'hello'),5); self.t+=61
  self.assertEqual(self.s.message(1,2,4,'hello'),0); self.assertEqual(self.s.message(1,2,4,'different'),0)
  self.assertEqual(self.db.con.execute('SELECT messages FROM v3_daily_stats').fetchone()[0],2)
 def test_offline_does_not_decay(self):
  self.s.observe_inactivity(1,2,86399,False); self.assertEqual(self.db.user(1,2)['rep'],10000)
  self.s.observe_inactivity(1,2,2,False);self.assertEqual(self.db.user(1,2)['rep'],9800)
 def test_duration(self):
  self.assertEqual(duration_seconds('2h'),7200)
  with self.assertRaises(ValueError):duration_seconds('0h')

class AdditionalTests(unittest.TestCase):
 def test_configured_start_preserves_old(self):
  db=DB(':memory:'); svc=Service(db);db.user(1,1);svc.set_config(1,'start_rep','12000',9)
  self.assertEqual(db.user(1,1)['rep'],10000); self.assertEqual(db.user(1,2)['rep'],12000)
 def test_low_reputation_notification_only_on_new_crossing(self):
  db=DB(':memory:');svc=Service(db);svc.change(1,2,-5001,'inactivity',automatic=True)
  self.assertEqual(db.con.execute('SELECT COUNT(*) FROM v3_notice').fetchone()[0],1)
  svc.change(1,2,-10,'inactivity',automatic=True);self.assertEqual(db.con.execute('SELECT COUNT(*) FROM v3_notice').fetchone()[0],1)
  svc.change(1,2,20,'manual');svc.change(1,2,-20,'inactivity',automatic=True)
  self.assertEqual(db.con.execute('SELECT COUNT(*) FROM v3_notice').fetchone()[0],2)
 def test_excluded_channels_and_roles(self):
  db=DB(':memory:');svc=Service(db);svc.set_config(1,'excluded_channels','8,9',3);svc.set_config(1,'excluded_roles','42',3)
  self.assertTrue(svc.excluded(1,8,[]));self.assertTrue(svc.excluded(1,2,[42]));self.assertFalse(svc.excluded(1,2,[10]))
 def test_afk_channels_without_points(self):
  db=DB(':memory:');svc=Service(db);svc.set_config(1,'no_points_channels','55,56',3)
  self.assertTrue(svc.excluded(1,55,[]));self.assertTrue(svc.excluded(1,56,[]));self.assertFalse(svc.excluded(1,57,[]))
 def test_message_is_logged_with_channel(self):
  db=DB(':memory:');svc=Service(db)
  svc.message(1,2,100,'привет',now=1000,channel=55)
  row=db.con.execute("SELECT * FROM v3_log WHERE kind='message'").fetchone()
  self.assertIsNotNone(row);self.assertEqual(row['channel'],55);self.assertEqual(row['reason'],'message')

class AtomicTests(unittest.TestCase):
 def test_message_log_failure_rolls_back_message_and_points(self):
  import sqlite3
  db=DB(':memory:');svc=Service(db)
  db.con.execute("CREATE TRIGGER fail_log BEFORE INSERT ON v3_log BEGIN SELECT RAISE(ABORT, 'simulated'); END")
  with self.assertRaises(sqlite3.IntegrityError): svc.message(1,1,1,'hi')
  self.assertEqual(db.user(1,1)['rep'],10000)
  self.assertEqual(db.con.execute('SELECT COUNT(*) FROM v3_message').fetchone()[0],0)

class MigrationTests(unittest.TestCase):
 def test_legacy_grants_once_without_resurrection(self):
  db=DB(':memory:');db.add_admin(1,2);svc=Service(db)
  self.assertTrue(svc.has(1,2,'give'));self.assertTrue(svc.has(1,2,'delete'))
  self.assertFalse(svc.has(1,2,'privileges'));svc.grant(1,2,'give',99,False)
  self.assertFalse(Service(db).has(1,2,'give'))
