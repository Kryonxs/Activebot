"""SQLite-backed ActiveBot domain operations; no Discord dependency."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo
import hashlib, logging, re, time

log = logging.getLogger('activebot.service')

PRIVILEGES = ('normal', 'vip', 'support', 'premium')
MESSAGE_POINTS = {'normal':5,'vip':7,'support':8,'premium':10}
DECAY_POINTS = {'normal':200,'vip':150,'support':125,'premium':100}
PERMISSIONS = {'give','delete','reset','freeze','report','weekly','privileges','logs','tickets'}
DURATION = re.compile(r'^(\d+)([smhd])$')
PRIVILEGE_LABELS = {'normal':'Обычная','vip':'VIP','support':'Support','premium':'Premium'}
MONTHS = ('','январь','февраль','март','апрель','май','июнь','июль','август',
          'сентябрь','октябрь','ноябрь','декабрь')
TOP_AWARDS = {'week': {'text': (40, 20), 'voice': (40, 20)},
              'month': {'text': (100, 50), 'voice': (100, 50)}}
PERIOD_LABELS = {'week': 'неделя', 'month': 'месяц'}

def privilege_label(kind):
    return PRIVILEGE_LABELS.get(kind, str(kind).title())

def _msk(ts):
    """Human readable Moscow time for notification bodies."""
    value = datetime.fromtimestamp(int(ts), timezone.utc)
    try:
        value = value.astimezone(ZoneInfo('Europe/Moscow'))
        return value.strftime('%d.%m.%Y %H:%M МСК')
    except Exception:
        return value.strftime('%d.%m.%Y %H:%M UTC')

def duration_seconds(value):
    if value is None: return None
    match=DURATION.fullmatch(value.strip().lower())
    if not match or int(match.group(1))<=0: raise ValueError('Используйте формат 30s, 15m, 2h или 7d.')
    return int(match.group(1))*{'s':1,'m':60,'h':3600,'d':86400}[match.group(2)]

class Service:
    def __init__(self, db, clock=time.time):
        self.db=db; self.con=db.con; self.clock=clock
        self.con.executescript('''
        CREATE TABLE IF NOT EXISTS v3_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS v3_limit_events(guild INTEGER,user INTEGER,day TEXT,mode TEXT,reason TEXT,PRIMARY KEY(guild,user,day,mode,reason));
        CREATE TABLE IF NOT EXISTS v3_config(guild INTEGER,key TEXT,value TEXT NOT NULL,PRIMARY KEY(guild,key));
        CREATE TABLE IF NOT EXISTS v3_notice(id INTEGER PRIMARY KEY AUTOINCREMENT,guild INTEGER,user INTEGER,kind TEXT,text TEXT,status TEXT NOT NULL DEFAULT 'pending',created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS v3_grants(guild INTEGER,user INTEGER,permission TEXT,grantor INTEGER,created REAL,PRIMARY KEY(guild,user,permission));
        CREATE TABLE IF NOT EXISTS v3_role_grants(guild INTEGER,role INTEGER,permission TEXT,grantor INTEGER,created REAL,PRIMARY KEY(guild,role,permission));
        CREATE TABLE IF NOT EXISTS v3_privileges(guild INTEGER,user INTEGER,kind TEXT,created REAL,expires REAL,grantor INTEGER,PRIMARY KEY(guild,user));
        CREATE TABLE IF NOT EXISTS v3_freeze(guild INTEGER,user INTEGER,created REAL,expires REAL,grantor INTEGER,PRIMARY KEY(guild,user));
        CREATE TABLE IF NOT EXISTS v3_log(id INTEGER PRIMARY KEY AUTOINCREMENT,guild INTEGER NOT NULL,user INTEGER,at REAL NOT NULL,kind TEXT NOT NULL,delta INTEGER,old_value TEXT,new_value TEXT,reason TEXT,actor INTEGER,channel INTEGER);
        CREATE INDEX IF NOT EXISTS v3_log_guild_time ON v3_log(guild,at);
        CREATE TABLE IF NOT EXISTS v3_message(guild INTEGER,user INTEGER,message INTEGER,at REAL,day TEXT,credited INTEGER,content_hash TEXT,PRIMARY KEY(guild,message));
        CREATE INDEX IF NOT EXISTS v3_msg_day ON v3_message(guild,user,day,credited);
        CREATE INDEX IF NOT EXISTS v3_msg_top ON v3_message(guild,credited,at,user);
        CREATE TABLE IF NOT EXISTS v3_daily_stats(guild INTEGER,user INTEGER,day TEXT,messages INTEGER NOT NULL DEFAULT 0,voice_seconds REAL NOT NULL DEFAULT 0,group_seconds REAL NOT NULL DEFAULT 0,solo_seconds REAL NOT NULL DEFAULT 0,afk_seconds REAL NOT NULL DEFAULT 0,voice_points TEXT NOT NULL DEFAULT '0',PRIMARY KEY(guild,user,day));
        CREATE TABLE IF NOT EXISTS v3_report_calls(guild INTEGER,user INTEGER,subject INTEGER,at REAL);
        CREATE TABLE IF NOT EXISTS v3_reward(guild INTEGER,role INTEGER,threshold INTEGER,name TEXT NOT NULL DEFAULT '',duration INTEGER,remove_below INTEGER NOT NULL DEFAULT 1,PRIMARY KEY(guild,role));
        CREATE TABLE IF NOT EXISTS v3_reward_state(guild INTEGER,user INTEGER,role INTEGER,eligible INTEGER NOT NULL DEFAULT 1,PRIMARY KEY(guild,user,role));
        CREATE TABLE IF NOT EXISTS v3_reward_history(guild INTEGER,user INTEGER,role INTEGER,created REAL,expires REAL,removed REAL,PRIMARY KEY(guild,user,role,created));
        CREATE TABLE IF NOT EXISTS v3_voice_sessions(guild INTEGER,user INTEGER,current_seconds REAL NOT NULL DEFAULT 0,record_seconds REAL NOT NULL DEFAULT 0,connected INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(guild,user));
        CREATE TABLE IF NOT EXISTS v3_observation(guild INTEGER,user INTEGER,observed_inactive REAL NOT NULL DEFAULT 0,PRIMARY KEY(guild,user));
        CREATE TABLE IF NOT EXISTS v3_rep_warning(guild INTEGER,user INTEGER,last_value INTEGER NOT NULL,PRIMARY KEY(guild,user));
        CREATE TABLE IF NOT EXISTS v3_top_awards(id INTEGER PRIMARY KEY AUTOINCREMENT,guild INTEGER NOT NULL,user INTEGER NOT NULL,period_type TEXT NOT NULL,period_id TEXT NOT NULL,category TEXT NOT NULL,place INTEGER NOT NULL,points INTEGER NOT NULL,created REAL NOT NULL,UNIQUE(guild,period_type,period_id,category,user));
        CREATE TABLE IF NOT EXISTS v3_top_periods(guild INTEGER NOT NULL,period_type TEXT NOT NULL,period_id TEXT NOT NULL,category TEXT NOT NULL,finished REAL NOT NULL,winners TEXT NOT NULL DEFAULT '',PRIMARY KEY(guild,period_type,period_id,category));
        CREATE TABLE IF NOT EXISTS voice_ledger(id TEXT PRIMARY KEY,guild INTEGER NOT NULL,user INTEGER NOT NULL,day TEXT NOT NULL,mode TEXT NOT NULL,seconds TEXT NOT NULL,points TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS v3_voice_top ON voice_ledger(guild,day,user,mode);
        CREATE TABLE IF NOT EXISTS v3_tickets(id INTEGER PRIMARY KEY AUTOINCREMENT,guild INTEGER NOT NULL,user INTEGER NOT NULL,username TEXT NOT NULL DEFAULT '',display_name TEXT NOT NULL DEFAULT '',kind TEXT NOT NULL DEFAULT 'bug',text TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'new',channel INTEGER,message INTEGER,created REAL NOT NULL,updated REAL,admin INTEGER,admin_name TEXT NOT NULL DEFAULT '',response TEXT NOT NULL DEFAULT '',reason TEXT NOT NULL DEFAULT '',delivered INTEGER NOT NULL DEFAULT 0,delivery_error TEXT NOT NULL DEFAULT '',notified INTEGER NOT NULL DEFAULT 0,notify_error TEXT NOT NULL DEFAULT '');
        CREATE INDEX IF NOT EXISTS v3_tickets_guild_status ON v3_tickets(guild,status,id);
        CREATE TABLE IF NOT EXISTS v3_ticket_events(id INTEGER PRIMARY KEY AUTOINCREMENT,ticket_id INTEGER NOT NULL,guild INTEGER NOT NULL,actor INTEGER,action TEXT NOT NULL,detail TEXT NOT NULL DEFAULT '',result TEXT NOT NULL DEFAULT '',at REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS v3_ticket_events_ticket ON v3_ticket_events(ticket_id,at);
        ''')
        # Preserve legacy rewards and the existing administrators' basic adjustment rights.
        self.con.execute("INSERT OR IGNORE INTO v3_reward(guild,role,threshold) SELECT guild,role,threshold FROM rewards")
        migrated=self.con.execute("SELECT 1 FROM v3_meta WHERE key='legacy_admins_migrated'").fetchone()
        if not migrated:
            for old in self.con.execute('SELECT guild,user FROM admins').fetchall():
                for permission in ('give','delete'):
                    self.con.execute('INSERT OR IGNORE INTO v3_grants VALUES(?,?,?,?,?)',(old['guild'],old['user'],permission,None,self.clock()))
            self.con.execute("INSERT INTO v3_meta VALUES('legacy_admins_migrated','1')")
        self.con.commit()
    def config(self,guild,key,default=None):
        r=self.con.execute('SELECT value FROM v3_config WHERE guild=? AND key=?',(guild,key)).fetchone()
        return r[0] if r else default
    def set_config(self,guild,key,value,actor,channel=None):
        old=self.config(guild,key)
        with self.con:
            self.con.execute('INSERT OR REPLACE INTO v3_config VALUES(?,?,?)',(guild,key,str(value)))
            self._log(guild,None,'settings',None,old,str(value),key,actor,channel)
    def tz(self,guild): return ZoneInfo(self.config(guild,'timezone','UTC'))
    def excluded(self,guild,channel,role_ids):
        channels={s for s in self.config(guild,'excluded_channels','').split(',') if s}
        # AFK-каналы, в которых администратор полностью отключил начисление очков.
        channels|={s for s in self.config(guild,'no_points_channels','').split(',') if s}
        roles={s for s in self.config(guild,'excluded_roles','').split(',') if s}
        return str(channel) in channels or any(str(role) in roles for role in role_ids)
    def day(self,guild,now=None): return datetime.fromtimestamp(self.clock() if now is None else now,timezone.utc).astimezone(self.tz(guild)).date().isoformat()
    def _log(self,guild,user,kind,delta=None,old=None,new=None,reason='',actor=None,channel=None,now=None):
        self.con.execute('INSERT INTO v3_log(guild,user,at,kind,delta,old_value,new_value,reason,actor,channel) VALUES(?,?,?,?,?,?,?,?,?,?)',(guild,user,self.clock() if now is None else now,kind,delta,None if old is None else str(old),None if new is None else str(new),reason,actor,channel))
        if actor is not None or kind in ('freeze','unfreeze','privilege','privilege_expired','grant','reward_granted','reward_removed','reward_deleted','settings','daily_limit'):
            log.info('Действие · сервер=%s пользователь=%s тип=%s изменение=%s было=%s стало=%s источник=%s администратор=%s канал=%s',
                     guild,user,kind,delta,old,new,reason or '—',actor or 'система',channel or '—')
    def _queue(self,guild,user,kind,text):
        self.con.execute('INSERT INTO v3_notice(guild,user,kind,text,created) VALUES(?,?,?,?,?)',(guild,user,kind,text,self.clock()))
    def has(self,guild,user,permission,role_ids=None):
        if self.con.execute('SELECT 1 FROM v3_grants WHERE guild=? AND user=? AND permission=?',(guild,user,permission)).fetchone():
            return True
        roles=list(role_ids or ())
        if roles:
            marks=','.join('?'*len(roles))
            return bool(self.con.execute(f'SELECT 1 FROM v3_role_grants WHERE guild=? AND permission=? AND role IN ({marks})',
                                         (guild,permission,*roles)).fetchone())
        return False
    def grant_role(self,guild,role,permission,actor,enabled=True,channel=None):
        if permission not in PERMISSIONS: raise ValueError('Неизвестное полномочие')
        with self.con:
            if enabled: self.con.execute('INSERT OR REPLACE INTO v3_role_grants VALUES(?,?,?,?,?)',(guild,role,permission,actor,self.clock()))
            else: self.con.execute('DELETE FROM v3_role_grants WHERE guild=? AND role=? AND permission=?',(guild,role,permission))
            self._log(guild,None,'grant',None,not enabled,enabled,f'role:{role}:{permission}',actor,channel)
    def grant(self,guild,user,permission,actor,enabled=True,channel=None):
        if permission not in PERMISSIONS: raise ValueError('Неизвестное полномочие')
        with self.con:
            if enabled: self.con.execute('INSERT OR REPLACE INTO v3_grants VALUES(?,?,?,?,?)',(guild,user,permission,actor,self.clock()))
            else: self.con.execute('DELETE FROM v3_grants WHERE guild=? AND user=? AND permission=?',(guild,user,permission))
            self._log(guild,user,'grant',None,not enabled,enabled,permission,actor,channel)
    def privilege(self,guild,user,now=None):
        now=self.clock() if now is None else now
        row=self.con.execute('SELECT kind,created,expires,grantor FROM v3_privileges WHERE guild=? AND user=?',(guild,user)).fetchone()
        if row and row['expires'] is not None and row['expires']<=now:
            with self.con:
                self.con.execute('DELETE FROM v3_privileges WHERE guild=? AND user=?',(guild,user))
                self._log(guild,user,'privilege_expired',None,row['kind'],'normal')
                self._queue(guild,user,'privilege_expired',
                            f'**Срок привилегии истёк**\n> Привилегия: **{privilege_label(row["kind"])}**'
                            '\n> Начисления вернулись к базовым правилам.')
            return None
        return row
    def privileges(self,guild,now=None):
        """All active privileges of a guild, expired rows are cleaned lazily."""
        now=self.clock() if now is None else now
        result=[]
        for row in self.con.execute('SELECT kind,created,expires,grantor,user FROM v3_privileges WHERE guild=?',(guild,)).fetchall():
            if row['expires'] is not None and row['expires']<=now:
                self.privilege(guild,row['user'],now); continue
            result.append(row)
        return result
    def set_privilege(self,guild,user,kind,expires,actor,reason='',channel=None):
        if kind not in PRIVILEGES: raise ValueError('Неизвестная привилегия')
        old=self.privilege(guild,user)
        old_kind=old['kind'] if old else 'normal'
        with self.con:
            if kind=='normal': self.con.execute('DELETE FROM v3_privileges WHERE guild=? AND user=?',(guild,user))
            else: self.con.execute('INSERT OR REPLACE INTO v3_privileges VALUES(?,?,?,?,?,?)',(guild,user,kind,self.clock(),expires,actor))
            self._log(guild,user,'privilege',None,old_kind,kind,reason,actor,channel)
            if kind=='normal':
                if old_kind!='normal':
                    text=f'**Привилегия активности снята**\n> Привилегия: **{privilege_label(old_kind)}**'
                    if reason: text+=f'\n> Причина: {reason}'
                    self._queue(guild,user,'privilege',text)
            else:
                text=(f'**Привилегия активности — {privilege_label(kind)}**'
                      '\n> Выдал: Администратор сервера Nexoria')
                if expires:
                    text+=f'\n> Срок действия: до <t:{int(expires)}:f> (<t:{int(expires)}:R>)'
                else:
                    text+='\n> Срок действия: бессрочно'
                self._queue(guild,user,'privilege',text)
    def role(self,guild,user,now=None):
        p=self.privilege(guild,user,now); return p['kind'] if p else 'normal'
    def frozen(self,guild,user,now=None):
        now=self.clock() if now is None else now
        r=self.con.execute('SELECT * FROM v3_freeze WHERE guild=? AND user=?',(guild,user)).fetchone()
        if r and r['expires'] is not None and r['expires']<=now:
            with self.con:
                self.con.execute('DELETE FROM v3_freeze WHERE guild=? AND user=?',(guild,user))
                self._log(guild,user,'unfreeze',None,'frozen','active','expired')
                self._queue(guild,user,'unfreeze',
                            '**Заморозка завершена**\n> Начисления снова активны.')
            return False
        return bool(r)
    def _freeze_notice(self,result,expires):
        if not result:
            return ('**Заморозка снята**\n'
                    '> Начисление и списание репутации снова работает.')
        if expires is None:
            return ('**Активность заморожена**\n'
                    '> Срок действия: бессрочно\n'
                    '> Репутация не начисляется и не списывается.')
        return (f'**Активность заморожена**\n'
                f'> Завершится: <t:{int(expires)}:f> (<t:{int(expires)}:R>)\n'
                f'> Репутация не начисляется и не списывается.')
    def freeze(self,guild,user,seconds,actor,reason='',channel=None):
        exists=self.frozen(guild,user)
        with self.con:
            if exists and seconds is None:
                self.con.execute('DELETE FROM v3_freeze WHERE guild=? AND user=?',(guild,user)); result=False; expires=None
            else:
                now=self.clock(); expires=None if seconds is None else now+seconds
                self.con.execute('INSERT OR REPLACE INTO v3_freeze VALUES(?,?,?,?,?)',(guild,user,now,expires,actor)); result=True
            self._log(guild,user,'freeze' if result else 'unfreeze',None,exists,result,reason,actor,channel)
            self._queue(guild,user,'freeze' if result else 'unfreeze',self._freeze_notice(result,expires))
        return result
    def unfreeze(self,guild,user,actor,reason='panel',channel=None):
        if not self.frozen(guild,user): return False
        with self.con:
            self.con.execute('DELETE FROM v3_freeze WHERE guild=? AND user=?',(guild,user))
            self._log(guild,user,'unfreeze',None,'frozen','active',reason,actor,channel)
            self._queue(guild,user,'unfreeze',self._freeze_notice(False,None))
        return True
    def _change_inside(self,guild,user,delta,reason,actor=None,channel=None):
        row=self.con.execute('SELECT * FROM users WHERE guild=? AND user=?',(guild,user)).fetchone()
        old=row['rep']; maximum=int(self.config(guild,'max_rep','15000'))
        new=max(0,min(maximum,old+delta)); peak=max(row['peak'],new)
        notified=0 if new>peak/2 else row['notified']
        self.con.execute('UPDATE users SET rep=?,peak=?,notified=? WHERE guild=? AND user=?',(new,peak,notified,guild,user))
        kind={'message':'message','inactivity':'inactivity'}.get(reason,'reputation')
        self._log(guild,user,kind,new-old,old,new,reason,actor,channel)
        if new < old and new < 5000:
            # Ниже 5000 напоминаем не чаще, чем раз в 250 очков падения.
            warned=self.con.execute('SELECT last_value FROM v3_rep_warning WHERE guild=? AND user=?',(guild,user)).fetchone()
            last=warned[0] if warned else None
            if last is None or last-new>=250:
                self.con.execute('INSERT OR REPLACE INTO v3_rep_warning VALUES(?,?,?)',(guild,user,new))
                next_mark=max(0,new-250)
                current_text=f'{new:,}'.replace(',',' ')
                maximum_text=f'{maximum:,}'.replace(',',' ')
                next_text=f'{next_mark:,}'.replace(',',' ')
                self._queue(guild,user,'low_reputation',
                            '**Репутация снижается**\n'
                            f'> Текущее значение: `{current_text}` / `{maximum_text}`\n'
                            f'> Следующее напоминание: ниже `{next_text}`\n'
                            '> Повышайте активность в текстовых и голосовых каналах.')
        elif new >= 5000:
            self.con.execute('DELETE FROM v3_rep_warning WHERE guild=? AND user=?',(guild,user))
        return new-old,new
    def change(self,guild,user,delta,reason,actor=None,automatic=False,channel=None):
        self.db.user(guild,user)
        if automatic and self.frozen(guild,user): return (0,self.db.user(guild,user)['rep'])
        with self.con: return self._change_inside(guild,user,delta,reason,actor,channel)
    def message(self,guild,user,message_id,content,now=None,channel=None):
        now=self.clock() if now is None else now; day=self.day(guild,now)
        self.db.user(guild,user)
        digest=hashlib.sha256(content.strip().casefold().encode()).hexdigest() if content else None
        is_frozen=self.frozen(guild,user,now)
        role=self.role(guild,user,now)
        msg_rate=int(self.config(guild,f'message_rate_{role}',str(self.db.get(guild,'msg_points') if role=='normal' else MESSAGE_POINTS[role])))
        with self.con:
            if self.con.execute('SELECT 1 FROM v3_message WHERE guild=? AND message=?',(guild,message_id)).fetchone(): return 0
            last=self.con.execute('SELECT at FROM v3_message WHERE guild=? AND user=? AND credited=1 ORDER BY at DESC LIMIT 1',(guild,user)).fetchone()
            count=self.con.execute('SELECT COUNT(*) FROM v3_message WHERE guild=? AND user=? AND day=? AND credited=1',(guild,user,day)).fetchone()[0]
            duplicate=digest and self.con.execute('SELECT 1 FROM v3_message WHERE guild=? AND user=? AND content_hash=? AND at>? LIMIT 1',(guild,user,digest,now-86400)).fetchone()
            valid_activity=bool(content and content.strip() and not duplicate)
            eligible=bool(valid_activity and (not last or now-last[0]>=int(self.config(guild,'message_cooldown','60'))) and count<int(self.config(guild,'message_daily_cap','60')) and not is_frozen)
            self.con.execute('INSERT INTO v3_message VALUES(?,?,?,?,?,?,?)',(guild,user,message_id,now,day,int(eligible),digest))
            self.con.execute('INSERT OR IGNORE INTO v3_daily_stats(guild,user,day) VALUES(?,?,?)',(guild,user,day))
            self.con.execute('UPDATE v3_daily_stats SET messages=messages+1 WHERE guild=? AND user=? AND day=?',(guild,user,day))
            awarded=self._change_inside(guild,user,msg_rate,'message',channel=channel)[0] if eligible else 0
            if valid_activity:
                self.con.execute('UPDATE users SET last_active=?,ever_active=1 WHERE guild=? AND user=?',(now,guild,user))
                self.con.execute('INSERT OR IGNORE INTO v3_observation(guild,user) VALUES(?,?)',(guild,user))
                self.con.execute('UPDATE v3_observation SET observed_inactive=0 WHERE guild=? AND user=?',(guild,user))
        return awarded
    def observe_inactivity(self,guild,user,elapsed,active):
        if elapsed<=0 or self.frozen(guild,user): return None
        self.db.user(guild,user)
        role=self.role(guild,user)
        with self.con:
            self.con.execute('INSERT OR IGNORE INTO v3_observation(guild,user) VALUES(?,?)',(guild,user))
            if active: self.con.execute('UPDATE v3_observation SET observed_inactive=0 WHERE guild=? AND user=?',(guild,user)); return None
            row=self.con.execute('SELECT observed_inactive FROM v3_observation WHERE guild=? AND user=?',(guild,user)).fetchone()
            value=row[0]+elapsed; periods=int(value//86400)
            self.con.execute('UPDATE v3_observation SET observed_inactive=? WHERE guild=? AND user=?',(value-periods*86400,guild,user))
            return self._change_inside(guild,user,-DECAY_POINTS[role]*periods,'inactivity') if periods else None

    # ---------- Рейтинг активности /act top ----------
    def period_bounds(self,guild,period_type='week',now=None):
        """Границы периода по часовому поясу сервера (начало включительно)."""
        if period_type not in ('week','month'):
            raise ValueError('Период: week или month.')
        ts=self.clock() if now is None else now
        zone=self.tz(guild)
        local=datetime.fromtimestamp(ts,timezone.utc).astimezone(zone)
        if period_type=='week':
            first=local.date()-timedelta(days=local.date().weekday())
            start=datetime.combine(first,datetime.min.time(),zone)
            end=datetime.combine(first+timedelta(days=7),datetime.min.time(),zone)
            iso=first.isocalendar()
            period_id=f'{iso[0]}-W{iso[1]:02d}'
            label=f'{iso[1]}-я неделя {iso[0]}'
        else:
            first=local.date().replace(day=1)
            start=datetime.combine(first,datetime.min.time(),zone)
            after=(first.replace(day=28)+timedelta(days=4)).replace(day=1)
            end=datetime.combine(after,datetime.min.time(),zone)
            period_id=f'{first.year}-{first.month:02d}'
            label=f'{MONTHS[first.month]} {first.year}'
        return {'type':period_type,'id':period_id,'label':label,
                'start':start.timestamp(),'end':end.timestamp(),
                'start_date':start.date().isoformat(),
                'end_date':(end.date()-timedelta(days=1)).isoformat()}

    def previous_period(self,guild,period_type='week',now=None):
        current=self.period_bounds(guild,period_type,now)
        return self.period_bounds(guild,period_type,current['start']-1)

    def top_text(self,guild,start,end):
        return self.con.execute(
            'SELECT user,COUNT(*) AS score FROM v3_message '
            'WHERE guild=? AND credited=1 AND at>=? AND at<? '
            'GROUP BY user ORDER BY score DESC,user ASC',
            (guild,start,end)).fetchall()

    def top_voice(self,guild,start_date,end_date):
        rows=self.con.execute(
            "SELECT user,"
            "COALESCE(SUM(CASE WHEN mode='group' THEN CAST(seconds AS REAL) ELSE 0 END),0) AS group_seconds,"
            "COALESCE(SUM(CASE WHEN mode='solo' THEN CAST(seconds AS REAL) ELSE 0 END),0) AS solo_seconds,"
            "COALESCE(SUM(CASE WHEN mode='afk' THEN CAST(seconds AS REAL) ELSE 0 END),0) AS afk_seconds "
            'FROM voice_ledger WHERE guild=? AND day>=? AND day<=? '
            'GROUP BY user',
            (guild,start_date,end_date)).fetchall()
        result=[]
        for row in rows:
            score=row['group_seconds']+row['solo_seconds']*0.2
            if score<=0:
                continue
            result.append({'user':row['user'],'score':score,
                           'group_seconds':row['group_seconds'],
                           'solo_seconds':row['solo_seconds'],
                           'afk_seconds':row['afk_seconds']})
        result.sort(key=lambda item:(-item['score'],item['user']))
        return result

    def top(self,guild,period_type='week',category='all',now=None):
        period=self.period_bounds(guild,period_type,now)
        result={'period':period,'text':[],'voice':[]}
        if category in ('all','text'):
            result['text']=[{'user':row['user'],'score':row['score']} for row in self.top_text(guild,period['start'],period['end'])]
        if category in ('all','voice'):
            result['voice']=self.top_voice(guild,period['start_date'],period['end_date'])
        return result

    def _top_reason(self,period_type,category,place):
        return f"activity_top:{period_type}:{category}:{'first' if place==1 else 'second'}"

    def finalize_top(self,guild,member_ids=None,now=None):
        """Закрывает прошедшие неделю и месяц, выдавая награды ровно один раз."""
        awarded=[]
        for period_type in ('week','month'):
            period=self.previous_period(guild,period_type,now)
            for category in ('text','voice'):
                finished=self.con.execute('SELECT 1 FROM v3_top_periods WHERE guild=? AND period_type=? AND period_id=? AND category=?',
                                          (guild,period_type,period['id'],category)).fetchone()
                if finished:
                    continue
                rows=(self.top_text(guild,period['start'],period['end']) if category=='text'
                      else self.top_voice(guild,period['start_date'],period['end_date']))
                if member_ids is not None:
                    rows=[row for row in rows if row['user'] in member_ids]
                rows=[row for row in rows if not self.frozen(guild,row['user'])]
                winners=[]
                for place,row in enumerate(rows[:2],1):
                    points=TOP_AWARDS[period_type][category][place-1]
                    user=row['user']
                    if not points:
                        continue
                    with self.con:
                        inserted=self.con.execute(
                            'INSERT OR IGNORE INTO v3_top_awards(guild,user,period_type,period_id,category,place,points,created) '
                            'VALUES(?,?,?,?,?,?,?,?)',
                            (guild,user,period_type,period['id'],category,place,points,self.clock())).rowcount
                    if not inserted:
                        winners.append(f'{user}:{place}:{points}')
                        continue
                    reason=self._top_reason(period_type,category,place)
                    delta,new=self.change(guild,user,points,reason,automatic=True)
                    winners.append(f'{user}:{place}:{points}')
                    place_text='1' if place==1 else '2'
                    category_text='текстовом' if category=='text' else 'голосовом'
                    balance=f'{new:,}'.replace(',',' ')
                    self._queue(guild,user,'top_award',
                                f'**Топ активности · {PERIOD_LABELS[period_type]}**\n'
                                f'> Место: {place_text} в {category_text} рейтинге\n'
                                f'> Период: {period["label"]}\n'
                                f'> Награда: +{points} репутации\n'
                                f'> Новый баланс: {balance}')
                    awarded.append({'user':user,'place':place,'points':points,'delta':delta,
                                    'period_type':period_type,'category':category,'period_id':period['id']})
                with self.con:
                    self.con.execute('INSERT OR REPLACE INTO v3_top_periods VALUES(?,?,?,?,?,?)',
                                     (guild,period_type,period['id'],category,self.clock(),','.join(winners)))
        return awarded

    # ---------- Тикеты «Баги / Вопросы» ----------
    def _ticket_event(self,guild,ticket_id,actor,action,detail='',result='',at=None):
        self.con.execute('INSERT INTO v3_ticket_events(ticket_id,guild,actor,action,detail,result,at) VALUES(?,?,?,?,?,?,?)',
                         (ticket_id,guild,actor,action,str(detail or '')[:1000],str(result or '')[:500],
                          self.clock() if at is None else at))
    def create_ticket(self,guild,user,username,display_name,text,kind='bug',now=None):
        value=str(text or '').strip()
        if not value: raise ValueError('Текст обращения не может быть пустым.')
        if len(value)>2000: raise ValueError('Текст обращения слишком длинный.')
        ts=self.clock() if now is None else now
        with self.con:
            cur=self.con.execute('INSERT INTO v3_tickets(guild,user,username,display_name,kind,text,status,created,updated) VALUES(?,?,?,?,?,?,?,?,?)',
                                 (guild,user,str(username or ''),str(display_name or ''),str(kind or 'bug'),value,'new',ts,ts))
            ticket_id=cur.lastrowid
            self._ticket_event(guild,ticket_id,user,'created','','new',ts)
        return self.ticket(guild,ticket_id)
    def ticket(self,guild,ticket_id):
        row=self.con.execute('SELECT * FROM v3_tickets WHERE guild=? AND id=?',(guild,int(ticket_id))).fetchone()
        return dict(row) if row else None
    def ticket_events(self,ticket_id):
        return [dict(row) for row in self.con.execute('SELECT * FROM v3_ticket_events WHERE ticket_id=? ORDER BY id',(int(ticket_id),)).fetchall()]
    def list_tickets(self,guild,limit=20):
        return [dict(row) for row in self.con.execute('SELECT * FROM v3_tickets WHERE guild=? ORDER BY id DESC LIMIT ?',(guild,int(limit))).fetchall()]
    def open_ticket_ids(self):
        return [row[0] for row in self.con.execute("SELECT id FROM v3_tickets WHERE status='pending' ORDER BY id").fetchall()]
    def attach_ticket_message(self,guild,ticket_id,channel,message,now=None):
        ts=self.clock() if now is None else now
        with self.con:
            cur=self.con.execute("UPDATE v3_tickets SET channel=?,message=?,status='pending',updated=? WHERE guild=? AND id=? AND status='new'",
                                 (int(channel),int(message),ts,guild,int(ticket_id)))
            if cur.rowcount:
                self._ticket_event(guild,ticket_id,None,'sent',f'{channel}/{message}','pending',ts)
        return self.ticket(guild,ticket_id)
    def ticket_channel_failed(self,guild,ticket_id,error='',now=None):
        ts=self.clock() if now is None else now
        with self.con:
            self.con.execute('UPDATE v3_tickets SET delivery_error=?,updated=? WHERE guild=? AND id=?',(str(error or '')[:500],ts,guild,int(ticket_id)))
            self._ticket_event(guild,ticket_id,None,'channel_error','',str(error or '')[:500],ts)
        return self.ticket(guild,ticket_id)
    def set_ticket_notified(self,guild,ticket_id,ok,error='',now=None):
        ts=self.clock() if now is None else now
        with self.con:
            self.con.execute('UPDATE v3_tickets SET notified=?,notify_error=?,updated=? WHERE guild=? AND id=?',
                             (1 if ok else 0,'' if ok else str(error or '')[:500],ts,guild,int(ticket_id)))
            self._ticket_event(guild,ticket_id,None,'notify','','delivered' if ok else str(error or 'failed')[:500],ts)
        return self.ticket(guild,ticket_id)
    def complete_ticket(self,guild,ticket_id,actor,admin_name,action,text,now=None):
        """Атомарно закрывает обращение: только один администратор может ответить или отказать."""
        if action not in ('answer','reject'): raise ValueError('Неизвестное действие с тикетом.')
        value=str(text or '').strip()
        if not value: raise ValueError('Причина отказа обязательна.' if action=='reject' else 'Текст ответа не может быть пустым.')
        ts=self.clock() if now is None else now
        with self.con:
            if action=='answer':
                cur=self.con.execute("UPDATE v3_tickets SET status='answered',response=?,reason='',admin=?,admin_name=?,updated=?,delivered=0,delivery_error='' WHERE guild=? AND id=? AND status='pending'",
                                     (value,actor,str(admin_name or ''),ts,guild,int(ticket_id)))
            else:
                cur=self.con.execute("UPDATE v3_tickets SET status='rejected',reason=?,response='',admin=?,admin_name=?,updated=?,delivered=0,delivery_error='' WHERE guild=? AND id=? AND status='pending'",
                                     (value,actor,str(admin_name or ''),ts,guild,int(ticket_id)))
            if not cur.rowcount: return False
            self._ticket_event(guild,ticket_id,actor,action,value[:500],'ok',ts)
        return True
    def set_ticket_delivery(self,guild,ticket_id,delivered,error='',actor=None,now=None):
        ts=self.clock() if now is None else now
        with self.con:
            self.con.execute('UPDATE v3_tickets SET delivered=?,delivery_error=?,updated=? WHERE guild=? AND id=?',
                             (1 if delivered else 0,'' if delivered else str(error or '')[:500],ts,guild,int(ticket_id)))
            self._ticket_event(guild,ticket_id,actor,'delivery','','delivered' if delivered else str(error or 'failed')[:500],ts)
        return self.ticket(guild,ticket_id)

    def voice_interval(self,guild,user,start,end,mode):
        if end<=start: return
        zone=self.tz(guild); cur=datetime.fromtimestamp(start,timezone.utc); stop=datetime.fromtimestamp(end,timezone.utc)
        with self.con:
            self.con.execute('INSERT OR IGNORE INTO v3_voice_sessions(guild,user) VALUES(?,?)',(guild,user))
            while cur<stop:
                day=cur.astimezone(zone).date()
                boundary=datetime.combine(day+timedelta(days=1),datetime.min.time(),zone).astimezone(timezone.utc)
                finish=min(stop,boundary); seconds=(finish-cur).total_seconds()
                field={'group':'group_seconds','solo':'solo_seconds','afk':'afk_seconds'}[mode]
                self.con.execute('INSERT OR IGNORE INTO v3_daily_stats(guild,user,day) VALUES(?,?,?)',(guild,user,day.isoformat()))
                self.con.execute(f'UPDATE v3_daily_stats SET voice_seconds=voice_seconds+?,{field}={field}+? WHERE guild=? AND user=? AND day=?',(seconds,seconds,guild,user,day.isoformat()))
                self.con.execute('UPDATE v3_voice_sessions SET current_seconds=current_seconds+?,connected=1 WHERE guild=? AND user=?',(seconds,guild,user))
                cur=finish
    def voice_leave(self,guild,user):
        with self.con:
            self.con.execute('UPDATE v3_voice_sessions SET record_seconds=MAX(record_seconds,current_seconds),current_seconds=0,connected=0 WHERE guild=? AND user=?',(guild,user))
