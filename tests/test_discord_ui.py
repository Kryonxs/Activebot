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
  self.assertEqual(len(panel.children),7)
  self.assertEqual(panel.children[6].label,'Tickets')
  self.assertEqual(panel.children[0].label,'ADMINS')
  self.assertEqual(panel.children[0].style,discord.ButtonStyle.danger)
  self.assertEqual(panel.children[1].label,'ACTIVE COMMANDS')
  self.assertEqual(panel.children[1].style,discord.ButtonStyle.secondary)
  commands={c.name for c in self.bot.tree.get_command('act').commands}
  self.assertTrue({'give','delete','freeze','reset','vip','premium','support','previnfo','info','list','top'}<=commands)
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
 def top_interaction(self,guild,user_id=77):
  from types import SimpleNamespace as Obj
  from unittest.mock import AsyncMock
  state={'done':False}
  async def deferred(**kwargs): state['done']=True
  response=Obj(defer=AsyncMock(side_effect=deferred),send_message=AsyncMock(),is_done=lambda:state['done'])
  user=Obj(id=user_id,display_name='Viewer',bot=False)
  interaction=Obj(guild=guild,guild_id=123,user=user,client=self.bot,response=response,
                  followup=Obj(send=AsyncMock()),channel_id=55)
  return interaction
 async def test_top_command_reports_empty_period(self):
  from types import SimpleNamespace as Obj
  guild=Obj(id=123,name='Nexoria',members=[],icon=None)
  interaction=self.top_interaction(guild)
  group=v3_ui.Act();await group.top.callback(group,interaction)
  interaction.response.defer.assert_awaited_once()
  kwargs=interaction.followup.send.await_args.kwargs
  self.assertEqual(kwargs['embed'].colour.value,0x5EE7F0)
  self.assertEqual(kwargs['embed'].image.url,'attachment://top.png')
  self.assertEqual(kwargs['file'].filename,'top.png')
  data=kwargs['file'].fp.read()
  self.assertTrue(data.startswith(b'\x89PNG'))
  from PIL import Image
  import io
  self.assertEqual(Image.open(io.BytesIO(data)).size,(1200,890))
  view=kwargs['view']; self.assertIsInstance(view,v3_ui.TopView)
  self.assertEqual(len(view.children),8)
  self.assertEqual((view.period,view.category,view.limit),('week','voice',10))
  self.assertEqual(next(c for c in view.children if c.label=='🎙 Голос').style,discord.ButtonStyle.primary)
  self.assertEqual(next(c for c in view.children if c.label=='ТОП-10').style,discord.ButtonStyle.primary)
  self.assertTrue(kwargs['ephemeral'])
  self.assertIsInstance(kwargs['allowed_mentions'],discord.AllowedMentions)
  self.assertIs(view.message,interaction.followup.send.return_value)
  interaction.response.send_message.assert_not_awaited()
 async def test_top_command_voice_data_and_controls(self):
  from types import SimpleNamespace as Obj
  from unittest.mock import AsyncMock
  from datetime import datetime, timezone
  import io
  from PIL import Image
  day=datetime.now(timezone.utc).date().isoformat()
  self.bot.db.con.execute('INSERT INTO voice_ledger VALUES(?,?,?,?,?,?,?)',
                          ('test',123,88,day,'group','9000','0'))
  self.bot.db.con.commit()
  guild=Obj(id=123,name='Nexoria',members=[Obj(id=88,bot=False,display_name='Alice')],icon=None)
  interaction=self.top_interaction(guild,user_id=88)
  group=v3_ui.Act();await group.top.callback(group,interaction,'week','voice',10)
  kwargs=interaction.followup.send.await_args.kwargs
  view=kwargs['view']
  self.assertEqual(Image.open(io.BytesIO(kwargs['file'].fp.read())).width,1200)
  # Переключение категории, периода и лимита редактирует исходное сообщение.
  click=Obj(user=Obj(id=88,display_name='Alice'),guild=None,guild_id=123,client=self.bot,
            response=Obj(defer=AsyncMock(),send_message=AsyncMock()),channel_id=55,
            edit_original_response=AsyncMock())
  text_button=next(c for c in view.children if c.label=='💬 Текст')
  await text_button.callback(click)
  self.assertEqual(view.category,'text')
  self.assertEqual(text_button.style,discord.ButtonStyle.primary)
  edited=click.edit_original_response.await_args.kwargs
  self.assertEqual(edited['embed'].colour.value,0xB57CFF)
  self.assertEqual(edited['attachments'][0].filename,'top.png')
  self.assertIs(edited['view'],view)
  click.response.defer.reset_mock(); click.edit_original_response.reset_mock()
  await next(c for c in view.children if c.label=='Месяц').callback(click)
  self.assertEqual(view.period,'month')
  await next(c for c in view.children if c.label=='ТОП-25').callback(click)
  self.assertEqual(view.limit,25)
  click.edit_original_response.assert_awaited()
  # Чужая панель не управляется.
  foreign=Obj(id=99)
  denied=Obj(user=foreign,response=Obj(send_message=AsyncMock()))
  self.assertFalse(await view.interaction_check(denied))
  denied.response.send_message.assert_awaited_once()
 async def test_command_channel_restriction(self):
  from types import SimpleNamespace as Obj
  self.bot.service.set_config(123,'command_channel','55',77)
  interaction=Obj(guild=Obj(id=123),guild_id=123,channel_id=66,
                  user=Obj(id=88,guild_permissions=Obj(administrator=False)),
                  client=self.bot,command=None)
  with self.assertRaises(v3_ui.CommandChannelRestricted):
   await v3_ui.command_channel_check(interaction)
  interaction.channel_id=55
  self.assertTrue(await v3_ui.command_channel_check(interaction))
  self.bot.service.set_config(123,'commands_everywhere','1',77)
  interaction.channel_id=66
  self.assertTrue(await v3_ui.command_channel_check(interaction))
 def test_role_admins_reject_dangerous_roles(self):
  from types import SimpleNamespace as Obj
  safe=Obj(id=555,name='Moderator',managed=False,is_default=lambda:False,
           permissions=Obj(administrator=False,manage_roles=False),mention='<@&555>')
  admin_role=Obj(id=556,name='Admin',managed=False,is_default=lambda:False,
                 permissions=Obj(administrator=True,manage_roles=False),mention='<@&556>')
  roles={555:safe,556:admin_role}
  guild=Obj(id=123,roles=[safe,admin_role],get_role=roles.get)
  view=v3_ui.RoleAdminsView(77,guild,self.bot)
  self.assertEqual(view.safe_role(555).id,555)
  with self.assertRaises(ValueError): view.safe_role(556)
  with self.assertRaises(ValueError): view.safe_role(999)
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
