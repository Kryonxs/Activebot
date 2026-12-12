"""Хранилище бота (SQLite): игроки, админы бота, роли-награды, настройки."""
import sqlite3
import time
from pathlib import Path

MAX_REP = 15000
START_REP = 10000

DEFAULTS = {
    "msg_points": 5,         # репутация за сообщение
    "msg_cooldown": 60,      # не чаще раза в N секунд (защита от спама)
    "voice_points": 2,       # репутация за минуту в голосовом
    "inactive_hours": 24,    # через сколько часов тишины начинается понижение
    "decay_points": 200,     # сколько снимать за каждый такой период
    "notify_channel": 0,     # запасной канал, если личка закрыта
}


class DB:
    def __init__(self, path="reputation.db"):
        if str(path) != ":memory:":
            Path(path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(path)
        self.con.row_factory = sqlite3.Row
        self.con.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            guild INTEGER, user INTEGER, rep INTEGER, peak INTEGER,
            last_active REAL, last_decay REAL, last_msg REAL DEFAULT 0,
            notified INTEGER DEFAULT 0, ever_active INTEGER DEFAULT 0,
            PRIMARY KEY(guild, user));
        CREATE TABLE IF NOT EXISTS admins(guild INTEGER, user INTEGER, PRIMARY KEY(guild, user));
        CREATE TABLE IF NOT EXISTS rewards(guild INTEGER, role INTEGER, threshold INTEGER, PRIMARY KEY(guild, role));
        CREATE TABLE IF NOT EXISTS settings(guild INTEGER, key TEXT, value INTEGER, PRIMARY KEY(guild, key));
        """)

    def _exec(self, sql, *args):
        with self.con:
            return self.con.execute(sql, args)

    # --- настройки ---
    def get(self, guild, key):
        row = self._exec("SELECT value FROM settings WHERE guild=? AND key=?", guild, key).fetchone()
        return row["value"] if row else DEFAULTS[key]

    def set(self, guild, key, value):
        self._exec("INSERT OR REPLACE INTO settings VALUES(?,?,?)", guild, key, value)

    # --- игроки ---
    def user(self, guild, user):
        now = time.time()
        has_config=self.con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='v3_config'").fetchone()
        configured=self.con.execute("SELECT value FROM v3_config WHERE guild=? AND key='start_rep'",(guild,)).fetchone() if has_config else None
        start=int(configured[0]) if configured else START_REP
        self._exec("INSERT OR IGNORE INTO users(guild,user,rep,peak,last_active,last_decay) VALUES(?,?,?,?,?,?)",
                   guild, user, start, start, now, now)
        return self._exec("SELECT * FROM users WHERE guild=? AND user=?", guild, user).fetchone()

    def change(self, guild, user, delta):
        """Меняет репутацию в пределах 0..MAX_REP и возвращает новое значение."""
        u = self.user(guild, user)
        rep = max(0, min(MAX_REP, u["rep"] + delta))
        peak = max(u["peak"], rep)
        # поднялся выше половины максимума своей репутации — уведомление снова возможно
        notified = 0 if rep > peak // 2 else u["notified"]
        self._exec("UPDATE users SET rep=?, peak=?, notified=? WHERE guild=? AND user=?",
                   rep, peak, notified, guild, user)
        return rep

    def touch(self, guild, user):
        self.user(guild, user)
        self._exec("UPDATE users SET last_active=?, ever_active=1 WHERE guild=? AND user=?",
                   time.time(), guild, user)

    def message(self, guild, user):
        """Начисление за сообщение. Возвращает True, если репутация начислена."""
        u = self.user(guild, user)
        self.touch(guild, user)
        now = time.time()
        if now - u["last_msg"] < self.get(guild, "msg_cooldown"):
            return False
        self._exec("UPDATE users SET last_msg=? WHERE guild=? AND user=?", now, guild, user)
        self.change(guild, user, self.get(guild, "msg_points"))
        return True

    def decay(self, guild, now=None):
        """Снимает репутацию с неактивных. Возвращает [(user, rep, нужно_уведомить)]."""
        now = now or time.time()
        period = self.get(guild, "inactive_hours") * 3600
        points = self.get(guild, "decay_points")
        result = []
        for u in self._exec("SELECT * FROM users WHERE guild=?", guild).fetchall():
            if u["rep"] <= 0 or now - max(u["last_active"], u["last_decay"]) < period:
                continue
            rep = self.change(guild, u["user"], -points)
            u2 = self.user(guild, u["user"])
            # пишем только тем, кто хоть раз был активен, и только один раз
            notify = bool(u["ever_active"]) and not u2["notified"] and rep <= u2["peak"] // 2
            self._exec("UPDATE users SET last_decay=?, notified=? WHERE guild=? AND user=?",
                       now, 1 if notify else u2["notified"], guild, u["user"])
            result.append((u["user"], rep, notify))
        return result

    def top(self, guild, limit=10):
        return self._exec("SELECT user, rep FROM users WHERE guild=? ORDER BY rep DESC LIMIT ?",
                          guild, limit).fetchall()

    # --- админы бота ---
    def add_admin(self, guild, user):
        self._exec("INSERT OR IGNORE INTO admins VALUES(?,?)", guild, user)

    def remove_admin(self, guild, user):
        self._exec("DELETE FROM admins WHERE guild=? AND user=?", guild, user)

    def admins(self, guild):
        return [r["user"] for r in self._exec("SELECT user FROM admins WHERE guild=?", guild)]

    # --- роли-награды ---
    def add_reward(self, guild, role, threshold):
        self._exec("INSERT OR REPLACE INTO rewards VALUES(?,?,?)", guild, role, threshold)

    def remove_reward(self, guild, role):
        self._exec("DELETE FROM rewards WHERE guild=? AND role=?", guild, role)

    def rewards(self, guild):
        return [(r["role"], r["threshold"]) for r in
                self._exec("SELECT role, threshold FROM rewards WHERE guild=? ORDER BY threshold", guild)]
