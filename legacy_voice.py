"""Voice ledger adapter for the existing users table (atomic with voice history)."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from voice import Ledger, FACTOR, RATES

class ExistingDBLedger(Ledger):
    def __init__(self, db, tz='UTC', service=None):
        self.legacy=db
        self.service=service
        super().__init__(db.con,tz)
        self.db.execute('CREATE TABLE IF NOT EXISTS voice_fraction(guild INTEGER, user INTEGER, amount TEXT NOT NULL, PRIMARY KEY(guild,user))')
        self.db.commit()
    def credit(self,key,guild,user,start,end,mode,role):
        if mode not in FACTOR or end<=start: return D(0)
        rate,total_cap,solo_cap,afk_cap=RATES[role]
        rate=self.legacy.get(guild,'voice_points') if role=='normal' else rate
        if self.service:
            rate=D(self.service.config(guild,f'voice_rate_{role}',str(rate)))
            total_cap=D(self.service.config(guild,f'voice_cap_{role}',str(total_cap)))
            solo_cap=D(self.service.config(guild,f'solo_cap_{role}',str(solo_cap)))
            afk_cap=D(self.service.config(guild,f'afk_cap_{role}',str(afk_cap)))
        cursor=datetime.fromtimestamp(start,timezone.utc); end_dt=datetime.fromtimestamp(end,timezone.utc)
        total=D(0)
        while cursor<end_dt:
            zone=self.service.tz(guild) if self.service else self.zone
            day=cursor.astimezone(zone).date()
            boundary=datetime.combine(day+timedelta(days=1),datetime.min.time(),zone).astimezone(timezone.utc)
            finish=min(boundary,end_dt); seconds=D(str((finish-cursor).total_seconds()))
            item=f'{key}:{day.isoformat()}:{cursor.timestamp()}'
            # user() commits, so ensure the row exists before opening the transaction.
            self.legacy.user(guild,user)
            with self.db:
                if self.db.execute('SELECT 1 FROM voice_ledger WHERE id=?',(item,)).fetchone():
                    cursor=finish; continue
                overlaps=self.db.execute('SELECT start,end FROM voice_interval_guard WHERE guild=? AND user=? AND start<? AND end>? ORDER BY start',(guild,user,finish.timestamp(),cursor.timestamp())).fetchall()
                if overlaps:
                    point=cursor.timestamp(); stop=finish.timestamp()
                    for prior in overlaps:
                        left,right=prior[0],prior[1]
                        if left>point:
                            total+=self.credit(f'{key}:uncovered:{point}:{left}',guild,user,point,min(left,stop),mode,role)
                        point=max(point,right)
                    if point<stop:
                        total+=self.credit(f'{key}:uncovered:{point}:{stop}',guild,user,point,stop,mode,role)
                    cursor=finish; continue
                self.db.execute('INSERT INTO voice_interval_guard VALUES(?,?,?,?,?)',(item,guild,user,cursor.timestamp(),finish.timestamp()))
                rows=self.db.execute('SELECT mode,points FROM voice_ledger WHERE guild=? AND user=? AND day=?',(guild,user,day.isoformat())).fetchall()
                used=sum((D(r[1]) for r in rows),D(0)); specific=sum((D(r[1]) for r in rows if r[0]==mode),D(0))
                cap={'solo':D(solo_cap),'afk':D(afk_cap)}.get(mode,D(total_cap))
                points=max(D(0),min(seconds*D(rate)*FACTOR[mode]/D(60),D(total_cap)-used,cap-specific))
                self.db.execute('INSERT INTO voice_ledger VALUES(?,?,?,?,?,?,?)',(item,guild,user,day.isoformat(),mode,str(seconds),str(points)))
                row=self.db.execute('SELECT amount FROM voice_fraction WHERE guild=? AND user=?',(guild,user)).fetchone()
                balance=(D(row[0]) if row else D(0))+points
                whole=int(balance); remainder=balance-D(whole)
                self.db.execute('INSERT OR REPLACE INTO voice_fraction VALUES(?,?,?)',(guild,user,str(remainder)))
                old=self.db.execute('SELECT rep FROM users WHERE guild=? AND user=?',(guild,user)).fetchone()[0]
                maximum=int(self.service.config(guild,'max_rep','15000')) if self.service else 15000
                new=min(maximum,old+whole)
                self.db.execute('UPDATE users SET rep=?,peak=MAX(peak,?) WHERE guild=? AND user=?',(new,new,guild,user))
                if self.service:
                    self.service._log(guild,user,'voice',new-old,old,new,mode,now=finish.timestamp())
                    for reason,reached in [('total',used+points>=D(total_cap)),('mode',mode in ('solo','afk') and specific+points>=cap)]:
                        if reached:
                            inserted=self.db.execute('INSERT OR IGNORE INTO v3_limit_events VALUES(?,?,?,?,?)',(guild,user,day.isoformat(),mode,reason)).rowcount
                            if inserted: self.service._log(guild,user,'daily_limit',reason=mode+':'+reason,now=finish.timestamp())
                    self.db.execute('INSERT OR IGNORE INTO v3_daily_stats(guild,user,day) VALUES(?,?,?)',(guild,user,day.isoformat()))
                    field={'group':'group_seconds','solo':'solo_seconds','afk':'afk_seconds'}[mode]
                    old_points=self.db.execute('SELECT voice_points FROM v3_daily_stats WHERE guild=? AND user=? AND day=?',(guild,user,day.isoformat())).fetchone()[0]
                    self.db.execute('UPDATE v3_daily_stats SET voice_points=? WHERE guild=? AND user=? AND day=?',(str(D(old_points)+points),guild,user,day.isoformat()))
                total+=points
            cursor=finish
        return total
