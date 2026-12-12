import sqlite3, tempfile, unittest
from pathlib import Path
from backup import backup_database
class BackupTests(unittest.TestCase):
 def test_snapshot_and_retention(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'database.sqlite'; con=sqlite3.connect(p);con.execute('CREATE TABLE x(n INTEGER)');con.execute('INSERT INTO x VALUES (1)');con.commit()
   out=Path(d)/'backups'
   for i in range(3): target=backup_database(p,out,keep=2)
   self.assertEqual(len(list(out.iterdir())),2)
   snap=sqlite3.connect(target)
   try: self.assertEqual(snap.execute('SELECT n FROM x').fetchone()[0],1)
   finally: snap.close()
   con.close()
