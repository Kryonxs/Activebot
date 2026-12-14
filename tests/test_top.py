import unittest
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

from db import DB
from service import Service


def ts(text, zone='Europe/Moscow'):
    return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(zone)).timestamp()


class TopPeriodTests(unittest.TestCase):
    def setUp(self):
        self.db = DB(':memory:')
        self.now = ts('2026-12-13T12:00:00')
        self.s = Service(self.db, lambda: self.now)
        self.s.set_config(1, 'timezone', 'Europe/Moscow', 9)

    def test_week_bounds_and_id(self):
        period = self.s.period_bounds(1, 'week')
        self.assertEqual(period['id'], '2026-W50')
        self.assertEqual(period['start'], ts('2026-12-07T00:00:00'))
        self.assertEqual(period['end'], ts('2026-12-14T00:00:00'))
        self.assertEqual(period['start_date'], '2026-12-07')
        self.assertEqual(period['end_date'], '2026-12-13')
        self.assertEqual(self.s.previous_period(1, 'week')['id'], '2026-W49')

    def test_month_bounds_and_id(self):
        period = self.s.period_bounds(1, 'month')
        self.assertEqual(period['id'], '2026-12')
        self.assertEqual(period['start'], ts('2026-12-01T00:00:00'))
        self.assertEqual(period['end'], ts('2027-01-01T00:00:00'))
        self.assertEqual(self.s.previous_period(1, 'month')['id'], '2026-11')

    def test_timezone_shifts_period_boundary(self):
        self.s.set_config(1, 'timezone', 'UTC', 9)
        period = self.s.period_bounds(1, 'week')
        self.assertEqual(period['start'], datetime(2026, 12, 7, tzinfo=timezone.utc).timestamp())


class TopRankingTests(unittest.TestCase):
    def setUp(self):
        self.db = DB(':memory:')
        self.now = ts('2026-12-13T12:00:00')
        self.s = Service(self.db, lambda: self.now)
        self.s.set_config(1, 'timezone', 'Europe/Moscow', 9)
        self.period = self.s.period_bounds(1, 'week')

    def message(self, user, when, credited=1):
        self.db.con.execute('INSERT INTO v3_message(guild,user,message,at,day,credited,content_hash) VALUES(?,?,?,?,?,?,NULL)',
                            (1, user, user * 100000 + int(when), when, '2026-12-08', credited))

    def voice(self, user, day, mode, seconds):
        self.db.con.execute('INSERT INTO voice_ledger VALUES(?,?,?,?,?,?,?)',
                            (f'{user}:{day}:{mode}', 1, user, day, mode, str(seconds), '0'))
        self.db.con.commit()

    def test_text_counts_only_credited_messages_in_period(self):
        self.message(2, ts('2026-12-08T10:00:00'))
        self.message(2, ts('2026-12-08T11:00:00'))
        self.message(3, ts('2026-12-08T11:00:00'))
        self.message(2, ts('2026-12-14T00:00:00'))          # следующий период
        self.message(2, ts('2026-12-08T12:00:00'), 0)       # не зачтено
        rows = self.s.top_text(1, self.period['start'], self.period['end'])
        self.assertEqual([(row['user'], row['score']) for row in rows], [(2, 2), (3, 1)])

    def test_ties_use_smaller_discord_id(self):
        for user in (9, 4, 7):
            self.message(user, ts('2026-12-08T10:00:00'))
        rows = self.s.top_text(1, self.period['start'], self.period['end'])
        self.assertEqual([row['user'] for row in rows], [4, 7, 9])

    def test_voice_coefficients_and_afk(self):
        self.voice(2, '2026-12-08', 'group', 3600)
        self.voice(2, '2026-12-08', 'solo', 3600)
        self.voice(2, '2026-12-08', 'afk', 3600)
        self.voice(3, '2026-12-09', 'solo', 7200)
        rows = self.s.top_voice(1, self.period['start_date'], self.period['end_date'])
        scores = {row['user']: row['score'] for row in rows}
        self.assertEqual(scores[2], 3600 + 720)
        self.assertEqual(scores[3], 1440)
        self.assertEqual(rows[0]['user'], 2)


class TopAwardTests(unittest.TestCase):
    def setUp(self):
        self.db = DB(':memory:')
        self.now = ts('2026-12-14T00:00:01')   # понедельник, прошлая неделя завершена
        self.s = Service(self.db, lambda: self.now)
        self.s.set_config(1, 'timezone', 'Europe/Moscow', 9)
        for user in (2, 3, 4):
            self.db.user(1, user)
        self.counter = 0

    def message(self, user, text):
        self.counter += 1
        self.db.con.execute('INSERT INTO v3_message(guild,user,message,at,day,credited,content_hash) VALUES(?,?,?,?,?,?,NULL)',
                            (1, user, user * 1000 + self.counter, ts('2026-12-08T10:00:00'), '2026-12-08', 1))
        self.db.con.commit()

    def test_awards_are_granted_once(self):
        for index in range(3):
            self.message(2, f'x{index}')
        for index in range(2):
            self.message(3, f'y{index}')
        self.message(4, 'z')
        first = self.s.finalize_top(1, {2, 3, 4})
        self.assertEqual([(item['user'], item['place'], item['points']) for item in first],
                         [(2, 1, 40), (3, 2, 20)])
        self.assertEqual(self.db.user(1, 2)['rep'], 10040)
        self.assertEqual(self.db.user(1, 3)['rep'], 10020)
        rows = self.db.con.execute("SELECT reason FROM v3_log WHERE kind='reputation' ORDER BY user").fetchall()
        self.assertEqual([row['reason'] for row in rows],
                         ['activity_top:week:text:first', 'activity_top:week:text:second'])
        second = self.s.finalize_top(1, {2, 3, 4})
        self.assertEqual(second, [])
        self.assertEqual(self.db.con.execute('SELECT COUNT(*) FROM v3_top_awards').fetchone()[0], 2)
        self.assertEqual(self.db.user(1, 2)['rep'], 10040)

    def test_award_respects_rep_cap(self):
        self.message(2, 'x')
        self.db.con.execute('UPDATE users SET rep=14990 WHERE guild=1 AND user=2')
        self.db.con.commit()
        self.s.finalize_top(1, {2})
        self.assertEqual(self.db.user(1, 2)['rep'], 15000)

    def test_frozen_user_is_skipped(self):
        self.message(2, 'x')
        self.message(3, 'y')
        self.s.freeze(1, 2, None, 9)
        awarded = self.s.finalize_top(1, {2, 3})
        self.assertEqual([(item['user'], item['place']) for item in awarded], [(3, 1)])
        self.assertEqual(self.db.user(1, 2)['rep'], 10000)
        self.assertEqual(self.db.con.execute('SELECT COUNT(*) FROM v3_top_awards WHERE user=2').fetchone()[0], 0)

    def test_people_who_left_are_not_awarded(self):
        self.message(2, 'x')
        self.message(3, 'y')
        awarded = self.s.finalize_top(1, {3})
        self.assertEqual([item['user'] for item in awarded], [3])
        self.assertEqual(self.db.con.execute('SELECT COUNT(*) FROM v3_top_awards WHERE user=2').fetchone()[0], 0)


class WarningAndRoleGrantTests(unittest.TestCase):
    def test_warning_every_250_points_below_5000(self):
        db = DB(':memory:')
        svc = Service(db)
        svc.change(1, 2, -5100, 'inactivity', automatic=True)
        self.assertEqual(db.con.execute('SELECT COUNT(*) FROM v3_notice').fetchone()[0], 1)
        svc.change(1, 2, -200, 'inactivity', automatic=True)
        self.assertEqual(db.con.execute('SELECT COUNT(*) FROM v3_notice').fetchone()[0], 1)
        svc.change(1, 2, -50, 'inactivity', automatic=True)
        self.assertEqual(db.con.execute('SELECT COUNT(*) FROM v3_notice').fetchone()[0], 2)
        notice = db.con.execute('SELECT text FROM v3_notice ORDER BY id DESC').fetchone()[0]
        self.assertIn('**Репутация снижается**', notice)
        self.assertIn('> Текущее значение:', notice)

    def test_role_grants_are_checked_with_member_roles(self):
        db = DB(':memory:')
        svc = Service(db)
        svc.grant_role(1, 555, 'give', 9)
        self.assertTrue(svc.has(1, 2, 'give', [555]))
        self.assertFalse(svc.has(1, 2, 'give', [556]))
        self.assertFalse(svc.has(1, 2, 'give'))
        svc.grant_role(1, 555, 'give', 9, False)
        self.assertFalse(svc.has(1, 2, 'give', [555]))

    def test_allowed_uses_discord_role_grants(self):
        from types import SimpleNamespace
        import v3_ui
        db = DB(':memory:')
        svc = Service(db)
        svc.grant_role(1, 555, 'give', 9)
        member = SimpleNamespace(id=2, guild_permissions=SimpleNamespace(administrator=False),
                                 roles=[SimpleNamespace(id=555)])
        guild = SimpleNamespace(id=1, get_member=lambda uid: member)
        interaction = SimpleNamespace(guild=guild, user=member, client=SimpleNamespace(service=svc))
        self.assertTrue(v3_ui.allowed(interaction, 'give'))
        self.assertFalse(v3_ui.allowed(interaction, 'delete'))
