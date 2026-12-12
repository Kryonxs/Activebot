import unittest, tempfile
from pathlib import Path
try:
 import discord, bot, v3_ui
except ImportError:
 discord=None
@unittest.skipUnless(discord is not None,'discord.py not installed')
class DiscordInterfaceTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.folder=tempfile.TemporaryDirectory();self.oldbase=bot.BASE;bot.BASE=Path(self.folder.name)
  self.bot=bot.ActiveBot(); self.cog=v3_ui.V3Cog(self.bot); await self.bot.add_cog(self.cog)
 async def asyncTearDown(self):
  self.bot.db.con.close();bot.BASE=self.oldbase;self.folder.cleanup()
 async def test_admin_and_command_tree(self):
  panel=v3_ui.AdminPanel()
  self.assertEqual(len(panel.children),6)
  self.assertEqual(panel.children[0].label,'⛊ ADMINS')
  self.assertEqual(panel.children[0].style,discord.ButtonStyle.danger)
  self.assertEqual(panel.children[1].label,'ACTIVE COMMANDS')
  self.assertEqual(panel.children[1].style,discord.ButtonStyle.secondary)
  commands={c.name for c in self.bot.tree.get_command('act').commands}
  self.assertTrue({'give','delete','freeze','reset','vip','premium','support','previnfo','info','list'}<=commands)
 async def test_report_rename_and_failed_sync_rollback(self):
  guild=discord.Object(id=54321)
  async def good(*,guild=None): return []
  self.bot.tree.sync=good
  await self.bot.install_report_command(guild,'active')
  async def bad(*,guild=None): raise RuntimeError('sync failed')
  self.bot.tree.sync=bad
  with self.assertRaises(RuntimeError): await self.bot.install_report_command(guild,'report','active')
  self.assertIsNotNone(self.bot.tree.get_command('active',guild=guild))
  self.assertIsNone(self.bot.tree.get_command('report',guild=guild))
 async def test_panel_command_responds_ephemerally(self):
  from types import SimpleNamespace
  from unittest.mock import AsyncMock
  actor=SimpleNamespace(id=77,guild_permissions=SimpleNamespace(administrator=True))
  response=SimpleNamespace(send_message=AsyncMock(),is_done=lambda:False)
  interaction=SimpleNamespace(guild=SimpleNamespace(id=123),guild_id=123,user=actor,client=self.bot,response=response)
  await v3_ui.V3Cog.panel.callback(self.cog,interaction)
  response.send_message.assert_awaited_once()
  self.assertTrue(response.send_message.await_args.kwargs['ephemeral'])

@unittest.skipUnless(discord is not None,'discord.py not installed')
class CommandTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  from types import SimpleNamespace
  from unittest.mock import AsyncMock
  self.tmp=tempfile.TemporaryDirectory();self.oldbase=bot.BASE;bot.BASE=Path(self.tmp.name);self.bot=bot.ActiveBot()
  self.bot.service.grant(123,77,'give',1)
  self.response=SimpleNamespace(send_message=AsyncMock(),is_done=lambda:False)
  self.actor=SimpleNamespace(id=77,send=AsyncMock())
  self.interaction=SimpleNamespace(guild=SimpleNamespace(id=123),guild_id=123,user=self.actor,client=self.bot,response=self.response)
  self.target=SimpleNamespace(id=88,bot=False,mention='<@88>')
 async def asyncTearDown(self):
  self.bot.db.con.close();bot.BASE=self.oldbase;self.tmp.cleanup()
 async def test_delegated_give_is_audited(self):
  group=v3_ui.Act();await group.give.callback(group,self.interaction,self.target,300)
  self.assertEqual(self.bot.db.user(123,88)['rep'],10300)
  r=self.bot.db.con.execute("SELECT * FROM v3_log WHERE kind='reputation'").fetchone()
  self.assertEqual((r['delta'],r['actor']),(300,77))
  self.response.send_message.assert_awaited_once()
  self.assertTrue(self.response.send_message.await_args.kwargs['ephemeral'])
  self.actor.send.assert_not_awaited()
 async def test_closed_dm_uses_private_response(self):
  from types import SimpleNamespace as Obj
  self.actor.send.side_effect=discord.HTTPException(Obj(status=403,reason='Forbidden'), 'closed')
  group=v3_ui.Act();await group.give.callback(group,self.interaction,self.target,100)
  self.response.send_message.assert_awaited_once()
  self.assertTrue(self.response.send_message.await_args.kwargs['ephemeral'])
 async def test_without_permission_does_not_change_rep(self):
  group=v3_ui.Act();await group.delete.callback(group,self.interaction,self.target,100)
  self.assertEqual(self.bot.db.con.execute('SELECT COUNT(*) FROM users').fetchone()[0],0)
  self.response.send_message.assert_awaited_once()
 def test_journal_row_has_identity_values_and_actor(self):
  view=v3_ui.LogsView(77)
  row={'kind':'reputation','user':88,'at':0,'delta':300,'old_value':'9500','new_value':'9800','reason':'/act give','actor':77,'channel':55}
  line=view.format_row(row,None)
  self.assertIn('ID 88',line); self.assertIn('+300',line)
  self.assertIn('9 500 → 9 800',line); self.assertIn('<@77>',line); self.assertIn('<#55>',line)

@unittest.skipUnless(discord is not None,'discord.py not installed')
class ExpiryBoundaryTests(unittest.TestCase):
 def test_privilege_expires_at_exact_voice_time(self):
  from types import SimpleNamespace as Obj
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as d:
   old=bot.BASE;bot.BASE=Path(d)
   try:
    client=bot.ActiveBot();client.service.set_privilege(1,10,'vip',300,99)
    m1=Obj(id=10,bot=False,roles=[]);m2=Obj(id=20,bot=False,roles=[])
    channel=Obj(id=55,members=[m1,m2]);members={10:m1,20:m2}
    guild=Obj(id=1,voice_channels=[channel],stage_channels=[],afk_channel=None,get_member=members.get)
    with patch('bot.time.time',return_value=0): client.capture(guild)
    with patch('bot.time.time',return_value=600): client.capture(guild)
    points=sum((__import__('decimal').Decimal(row[0]) for row in client.db.con.execute('SELECT points FROM voice_ledger WHERE user=10')),__import__('decimal').Decimal(0))
    self.assertEqual(points,25)
    client.db.con.close()
   finally: bot.BASE=old
 def test_freeze_expires_at_exact_voice_time(self):
  from types import SimpleNamespace as Obj
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as d:
   old=bot.BASE;bot.BASE=Path(d)
   try:
    client=bot.ActiveBot()
    with client.db.con: client.db.con.execute('INSERT INTO v3_freeze VALUES(?,?,?,?,?)',(1,10,0,300,99))
    m1=Obj(id=10,bot=False,roles=[]);m2=Obj(id=20,bot=False,roles=[])
    channel=Obj(id=55,members=[m1,m2]);guild=Obj(id=1,voice_channels=[channel],stage_channels=[],afk_channel=None,get_member={10:m1,20:m2}.get)
    with patch('bot.time.time',return_value=0): client.capture(guild)
    with patch('bot.time.time',return_value=600): client.capture(guild)
    from decimal import Decimal
    points=sum((Decimal(row[0]) for row in client.db.con.execute('SELECT points FROM voice_ledger WHERE user=10')),Decimal(0))
    self.assertEqual(points,10)
    client.db.con.close()
   finally: bot.BASE=old
