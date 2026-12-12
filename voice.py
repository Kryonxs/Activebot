"""Voice accrual engine. All amounts are decimal points, times are UTC seconds."""
from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import sqlite3
import json

D = Decimal
RATES = {'normal': (2,480,96,24),'vip': (3,720,144,36),'support': (4,960,192,48),'premium': (5,1200,240,60)}
FACTOR = {'group':D('1'),'solo':D('.2'),'afk':D('.05')}

@dataclass
class State:
    channel: int | None
    afk: bool = False
    eligible: bool = True
    role: str = 'normal'

class Ledger:
    def __init__(self, db, tz='UTC'):
        self.db = db
        self.zone = ZoneInfo(tz)
        db.executescript('''
        CREATE TABLE IF NOT EXISTS voice_ledger(id TEXT PRIMARY KEY, guild INTEGER NOT NULL, user INTEGER NOT NULL, day TEXT NOT NULL, mode TEXT NOT NULL, seconds TEXT NOT NULL, points TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS voice_interval_guard(id TEXT PRIMARY KEY,guild INTEGER,user INTEGER,start REAL,end REAL);
        CREATE INDEX IF NOT EXISTS voice_interval_overlap ON voice_interval_guard(guild,user,start,end);
        CREATE TABLE IF NOT EXISTS reputation(guild INTEGER NOT NULL,user INTEGER NOT NULL, points TEXT NOT NULL DEFAULT '10000',PRIMARY KEY(guild,user));
        ''')
        db.commit()
    def credit(self, key, guild, user, start, end, mode, role):
        if mode not in FACTOR or end <= start: return D(0)
        rate, total_cap, solo_cap, afk_cap = RATES[role]
        start_dt=datetime.fromtimestamp(start,timezone.utc); end_dt=datetime.fromtimestamp(end,timezone.utc)
        cursor=start_dt; total=D(0)
        while cursor < end_dt:
            local=cursor.astimezone(self.zone); day=local.date()
            boundary=datetime.combine(day+timedelta(days=1),datetime.min.time(),self.zone).astimezone(timezone.utc)
            finish=min(boundary,end_dt)
            seconds=D(str((finish-cursor).total_seconds()))
            item=f'{key}:{day.isoformat()}:{cursor.timestamp()}'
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
                used=sum((D(p) for _,p in rows),D(0)); specific=sum((D(p) for m,p in rows if m==mode),D(0))
                cap={'solo':D(solo_cap),'afk':D(afk_cap)}.get(mode,D(total_cap))
                amount=max(D(0),min(seconds*D(rate)*FACTOR[mode]/D(60),D(total_cap)-used,cap-specific))
                self.db.execute('INSERT INTO voice_ledger VALUES(?,?,?,?,?,?,?)',(item,guild,user,day.isoformat(),mode,str(seconds),str(amount)))
                self.db.execute("INSERT OR IGNORE INTO reputation(guild,user,points) VALUES(?,?, '10000')",(guild,user))
                current=D(self.db.execute('SELECT points FROM reputation WHERE guild=? AND user=?',(guild,user)).fetchone()[0])
                self.db.execute('UPDATE reputation SET points=? WHERE guild=? AND user=?',(str(min(D(15000),current+amount)),guild,user))
                total+=amount
            cursor=finish
        return total

class VoiceEngine:
    """Observe the full guild voice state at each event, and at regular checkpoints.

    A restart loses uncommitted grace/pending/qualification time; it is never guessed.
    """
    def __init__(self,ledger):
        self.ledger=ledger; self.guilds={}; self.seq=0
        ledger.db.execute('CREATE TABLE IF NOT EXISTS voice_checkpoint(guild INTEGER PRIMARY KEY, data TEXT NOT NULL)')
        ledger.db.commit()
        # Resolve only intervals observed before the previous process stopped.
        for guild,payload in ledger.db.execute('SELECT guild,data FROM voice_checkpoint').fetchall():
            sessions={}
            for user,entry in json.loads(payload).items():
                entry['state']=State(**entry['state'])
                sessions[int(user)]=entry
            self.guilds[guild]=sessions
        if self.guilds: self.disconnect()
    def _save(self,guild):
        sessions=self.guilds.get(guild,{})
        payload={}
        for user,session in sessions.items():
            item=dict(session); item['state']=vars(session['state']); payload[str(user)]=item
        with self.ledger.db:
            if payload:
                self.ledger.db.execute('INSERT OR REPLACE INTO voice_checkpoint VALUES(?,?)',(guild,json.dumps(payload)))
            else:
                self.ledger.db.execute('DELETE FROM voice_checkpoint WHERE guild=?',(guild,))
    def observe(self,guild,now,states):
        old=self.guilds.setdefault(guild,{})
        if old: now=max(now,max(session['last'] for session in old.values()))
        # Existing users: settle time under their previous mode before updating presence.
        for user, session in list(old.items()): self._advance(guild,user,session,now)
        for user in list(old):
            if user not in states or states[user].channel is None:
                self._finish_pending(guild,user,old[user],now)
                del old[user]
        for user, state in states.items():
            if state.channel is None: continue
            count=sum(1 for candidate in states.values() if candidate.channel==state.channel)
            target='afk' if state.afk else ('group' if count>=2 else 'solo')
            if user not in old:
                old[user]={'start':now,'last':now,'mode':'afk' if state.afk else 'solo','phase':None,'phase_start':None,'chunks':[],'state':state,'eligible':state.eligible,'target':target}
                if target=='group': old[user].update(phase='pending',phase_start=now)
                continue
            s=old[user]; previous=s['state']; s['state']=state; s['eligible']=state.eligible
            moved=previous.channel != state.channel
            if state.afk or not state.eligible:
                self._finish_pending(guild,user,s,now); s['mode']=target; s['phase']=None
            elif previous.afk or not previous.eligible:
                s.update(mode='solo',phase='pending' if target=='group' else None,phase_start=now if target=='group' else None)
            elif target=='group':
                if s['phase']=='grace': s.update(mode='group',phase=None)
                elif s['mode']!='group' and s['phase']!='pending': s.update(phase='pending',phase_start=now)
            elif target=='solo':
                if s['phase']=='pending': self._finish_pending(guild,user,s,now)
                if s['mode']=='group' and s['phase']!='grace': s.update(phase='grace',phase_start=now)
            s['target']=target
        self._save(guild)
    def disconnect(self):
        """End only already observed periods; never pay for a gateway outage."""
        for guild, sessions in list(self.guilds.items()):
            for user, session in list(sessions.items()):
                self._finish_pending(guild,user,session,session['last'])
        guilds=list(self.guilds)
        self.guilds.clear()
        for guild in guilds: self._save(guild)
    def _add(self,s,a,b,mode,role,eligible):
        if b>a and eligible: s['chunks'].append((a,b,mode,role))
    def _advance(self,guild,user,s,now):
        cursor=s['last']
        while cursor<now:
            expiry=(s['phase_start']+120) if s['phase'] else now
            end=min(now,expiry) if expiry>cursor else cursor
            if end>cursor:
                mode='pending' if s['phase']=='pending' else s['mode']
                self._add(s,cursor,end,mode,s['state'].role,s['eligible'])
                cursor=end
            if s['phase'] and cursor>=expiry:
                if s['phase']=='pending': self._resolve(s,'group'); s['mode']='group'
                else: s['mode']='solo'
                s['phase']=None; s['phase_start']=None
            elif end==cursor and cursor<now and not s['phase']:
                continue
        s['last']=now
        self._flush(guild,user,s,now)
    def _resolve(self,s,mode):
        s['chunks']=[(a,b,mode if m=='pending' else m,r) for a,b,m,r in s['chunks']]
    def _finish_pending(self,guild,user,s,now):
        if s['phase']=='pending': self._resolve(s,'solo'); s['phase']=None; s['mode']='solo'
        self._flush(guild,user,s,now)
    def _flush(self,guild,user,s,now):
        if now-s['start']<180: return
        remaining=[]
        for a,b,mode,role in s['chunks']:
            if mode=='pending': remaining.append((a,b,mode,role)); continue
            self.seq+=1
            key=f'{guild}:{user}:{a:.6f}:{b:.6f}:{mode}'
            self.ledger.credit(key,guild,user,a,b,mode,role)
        s['chunks']=remaining
