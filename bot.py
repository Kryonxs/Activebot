"""ActiveBot V3. Never put the token in source code or logs."""
import asyncio, logging, os, time
from pathlib import Path
import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv
from db import DB
from service import Service
from voice import VoiceEngine, State
from legacy_voice import ExistingDBLedger
from backup import backup_database
from v3_ui import V3Cog, send_report, command_channel_check, CommandChannelRestricted, TicketActionsView

BASE=Path(__file__).resolve().parent
load_dotenv(BASE/'.env')
logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
log=logging.getLogger('activebot')

class ActiveBot(commands.Bot):
    def __init__(self):
        intents=discord.Intents.default(); intents.members=True; intents.voice_states=True; intents.message_content=True
        super().__init__(command_prefix=commands.when_mentioned,intents=intents)
        database=Path(os.getenv('DATABASE_PATH', str(BASE/'reputation.db'))).expanduser()
        backup_dir=Path(os.getenv('BACKUP_DIR', str(BASE/'backups'))).expanduser()
        database.parent.mkdir(parents=True, exist_ok=True)
        backup_dir.mkdir(parents=True, exist_ok=True)
        self.database_path=database
        self.backup_dir=backup_dir
        if database.exists(): backup_database(database,backup_dir)
        self.db=DB(str(database)); self.service=Service(self.db)
        self.voice_engine=VoiceEngine(ExistingDBLedger(self.db,service=self.service)); self.last_observation=None; self.voice_observations={}; self.last_top_check=0
        # Session continuity through an unknown outage cannot be inferred.
        with self.db.con: self.db.con.execute("UPDATE v3_voice_sessions SET record_seconds=MAX(record_seconds,current_seconds),current_seconds=0,connected=0 WHERE connected=1")
    async def setup_hook(self):
        await self.add_cog(V3Cog(self))
        # Кнопки уже отправленных карточек тикетов продолжают работать после перезапуска.
        for ticket_id in self.service.open_ticket_ids():
            try: self.add_view(TicketActionsView(ticket_id))
            except Exception: log.exception('Не удалось восстановить кнопки тикета %s',ticket_id)
        self.tree.on_error=self.on_app_command_error
        self.tree.interaction_check=command_channel_check
        try:
            synced=await self.tree.sync()
            log.info('Глобальные команды синхронизированы: %s', ', '.join(c.name for c in synced) or 'нет')
        except Exception:
            log.exception('Не удалось синхронизировать глобальные команды')
        self.maintenance.start(); self.daily_backup.start()
    async def install_report_command(self,guild,name,old=None):
        async def report(interaction:discord.Interaction, member:discord.Member=None): await send_report(interaction,member or interaction.user)
        old_command=self.tree.get_command(old,type=discord.AppCommandType.chat_input,guild=guild) if old else None
        current=self.tree.get_command(name,type=discord.AppCommandType.chat_input,guild=guild)
        if current and name!=old: raise ValueError('Имя уже используется в этом сервере.')
        self.tree.copy_global_to(guild=guild)
        if old_command: self.tree.remove_command(old,guild=guild)
        command=app_commands.Command(name=name,description='Личный отчёт об активности',callback=report)
        self.tree.add_command(command,guild=guild,override=True)
        try:
            synced=await self.tree.sync(guild=guild)
            log.info('Команды сервера %s синхронизированы: %s', guild.id, ', '.join(c.name for c in synced) or 'нет')
        except Exception:
            self.tree.remove_command(name,guild=guild)
            if old_command: self.tree.add_command(old_command,guild=guild,override=True)
            raise
    async def on_ready(self):
        self.last_observation=None
        for guild in self.guilds:
            for member in guild.members:
                if not member.bot: self.db.user(guild.id,member.id)
            name=self.service.config(guild.id,'report_command','active')
            try: await self.install_report_command(guild,name,old=name)
            except Exception: log.exception('Не удалось синхронизировать команду отчёта в %s',guild.id)
            self.capture(guild)
        log.info('Запущен как %s',self.user)
    async def on_app_command_completion(self, interaction, command):
        log.info('Команда /%s · %s (%s) · сервер %s · канал %s',
                 command.qualified_name, interaction.user, interaction.user.id,
                 interaction.guild_id, interaction.channel_id)
    async def on_app_command_error(self, interaction, error):
        command=getattr(interaction.command,'qualified_name','неизвестная')
        log.error('Ошибка команды /%s · %s (%s) · сервер %s: %s',command,interaction.user,
                  interaction.user.id,interaction.guild_id,error,
                  exc_info=(type(error),error,error.__traceback__))
        text='Не удалось выполнить команду. Попробуйте ещё раз.'
        if isinstance(error,CommandChannelRestricted):
            text=str(error)
        elif isinstance(error,app_commands.CommandOnCooldown):
            text=f'Подождите {error.retry_after:.1f} с. и повторите команду.'
        try:
            if interaction.response.is_done():
                await interaction.followup.send(text,ephemeral=True)
            else:
                await interaction.response.send_message(text,ephemeral=True)
        except discord.HTTPException:
            log.warning('Не удалось сообщить об ошибке команды /%s пользователю %s',command,interaction.user.id)
    async def on_guild_join(self,guild):
        await self.install_report_command(guild,self.service.config(guild.id,'report_command','active'))
    async def on_disconnect(self):
        self.last_observation=None
        for guild, items in self.voice_observations.items():
            for user in items: self.service.voice_leave(guild,user)
        self.voice_observations.clear()
        self.voice_engine.disconnect()
    async def on_member_join(self,member):
        if not member.bot:
            self.db.user(member.guild.id,member.id)
            with self.db.con: self.db.con.execute('UPDATE users SET last_active=?, last_decay=? WHERE guild=? AND user=?',(time.time(),time.time(),member.guild.id,member.id))
    async def on_message(self,message):
        if not message.guild or message.author.bot or not isinstance(message.author,discord.Member): return
        if message.type != discord.MessageType.default: return
        self.capture(message.guild)
        content='' if (message.mention_everyone or len(message.mentions)>=5 or len(message.role_mentions)>=3 or self.service.excluded(message.guild.id,message.channel.id,[role.id for role in message.author.roles])) else message.content
        self.service.message(message.guild.id,message.author.id,message.id,content,channel=message.channel.id)
    def capture(self,guild):
        now=time.time()
        prior=self.voice_engine.guilds.get(guild.id,{})
        if prior:
            earliest=min(item['last'] for item in prior.values())
            changes=self.db.con.execute("SELECT user,expires FROM v3_privileges WHERE guild=? AND expires>? AND expires<=? UNION SELECT user,expires FROM v3_freeze WHERE guild=? AND expires>? AND expires<=? ORDER BY expires",(guild.id,earliest,now,guild.id,earliest,now)).fetchall()
            for point in sorted(set(row['expires'] for row in changes)):
                current={user:State(item['state'].channel,item['state'].afk,item['state'].eligible,item['state'].role) for user,item in prior.items()}
                self.voice_engine.observe(guild.id,point,current)
                for row in changes:
                    if row['expires']!=point or row['user'] not in current: continue
                    member=guild.get_member(row['user']); st=current[row['user']]
                    st.role=self.service.role(guild.id,row['user'],point)
                    excluded=self.service.excluded(guild.id,st.channel,[role.id for role in member.roles]) if member else True
                    st.eligible=not self.service.frozen(guild.id,row['user'],point) and not excluded
                self.voice_engine.observe(guild.id,point,current)
        states={}
        for channel in guild.voice_channels + guild.stage_channels:
            for member in channel.members:
                if member.bot: continue
                afk=channel == guild.afk_channel
                role=self.service.role(guild.id,member.id,now)
                frozen=self.service.frozen(guild.id,member.id,now)
                excluded=self.service.excluded(guild.id,channel.id,[r.id for r in member.roles])
                states[member.id]=State(channel.id,afk=afk,eligible=not frozen and not excluded,role=role)
        previous=self.voice_observations.get(guild.id,{})
        for user,(stamp,mode) in previous.items():
            self.service.voice_interval(guild.id,user,stamp,now,mode)
            if user not in states: self.service.voice_leave(guild.id,user)
        observations={}
        for user,state in states.items():
            count=sum(1 for candidate in states.values() if candidate.channel==state.channel)
            mode='afk' if state.afk else ('group' if count>=2 else 'solo')
            observations[user]=(now,mode)
        self.voice_observations[guild.id]=observations
        self.voice_engine.observe(guild.id,now,states)
        return states
    async def on_voice_state_update(self,member,before,after):
        if not member.bot: self.capture(member.guild)
    @tasks.loop(seconds=30)
    async def maintenance(self):
        if not self.is_ready(): self.last_observation=None; return
        now=time.monotonic(); delta=0 if self.last_observation is None else max(0,min(60,now-self.last_observation)); self.last_observation=now
        check_top=time.time()-self.last_top_check>=300
        with self.db.con: self.db.con.execute('UPDATE v3_message SET content_hash=NULL WHERE content_hash IS NOT NULL AND at<?',(time.time()-86400,))
        for guild in self.guilds:
            states=self.capture(guild)
            current=time.time()
            for row in self.db.con.execute('SELECT user FROM v3_privileges WHERE guild=? AND expires IS NOT NULL AND expires<=?',(guild.id,current)).fetchall(): self.service.privilege(guild.id,row['user'],current)
            for row in self.db.con.execute('SELECT user FROM v3_freeze WHERE guild=? AND expires IS NOT NULL AND expires<=?',(guild.id,current)).fetchall(): self.service.frozen(guild.id,row['user'],current)
            for member in guild.members:
                if member.bot: continue
                state=states.get(member.id); active=bool(state and not state.afk and state.eligible)
                self.service.observe_inactivity(guild.id,member.id,delta,active)
            await self.sync_reward_roles(guild)
            await self.sync_privilege_roles(guild)
            if check_top:
                try:
                    members={member.id for member in guild.members if not member.bot}
                    self.service.finalize_top(guild.id,members or None)
                except Exception:
                    log.exception('Не удалось завершить периоды рейтинга в %s',guild.id)
            await self.deliver_notifications(guild)
        if check_top: self.last_top_check=time.time()
    @maintenance.before_loop
    async def ready_for_maintenance(self): await self.wait_until_ready()
    @tasks.loop(hours=24)
    async def daily_backup(self):
        try: await asyncio.to_thread(backup_database,self.database_path,self.backup_dir)
        except Exception: log.exception('Ошибка резервного копирования')
    async def deliver_notifications(self,guild):
        rows=self.db.con.execute("SELECT * FROM v3_notice WHERE guild=? AND status='pending' ORDER BY id LIMIT 50",(guild.id,)).fetchall()
        for row in rows:
            member=guild.get_member(row['user']); status='недоступен'
            if member:
                try: await member.send(row['text']); status='отправлено'
                except discord.Forbidden: status='ЛС недоступны'
                except discord.HTTPException: status='ошибка'
            with self.db.con:
                self.db.con.execute('UPDATE v3_notice SET status=? WHERE id=?',(status,row['id']))
                self.service._log(guild.id,row['user'],'notification',reason=f"{row['kind']}: {status}")
    async def sync_privilege_roles(self,guild):
        dangerous=discord.Permissions(administrator=True,manage_guild=True,manage_roles=True,manage_channels=True,manage_webhooks=True,manage_messages=True,kick_members=True,ban_members=True,moderate_members=True,mention_everyone=True)
        mappings={kind:guild.get_role(int(self.service.config(guild.id,f'privilege_role_{kind}','0'))) for kind in ('vip','support','premium')}
        valid={kind:role for kind,role in mappings.items() if role and guild.me and role<guild.me.top_role and not role.permissions.value & dangerous.value}
        if len({role.id for role in valid.values()}) != len(valid):
            log.warning('Одинаковая Discord-роль привязана к нескольким привилегиям, синхронизация отменена'); return
        for member in guild.members:
            if member.bot: continue
            active=self.service.role(guild.id,member.id)
            for kind,role in valid.items():
                try:
                    if kind==active and role not in member.roles: await member.add_roles(role,reason='Привилегия активности')
                    elif kind!=active and role in member.roles: await member.remove_roles(role,reason='Привилегия активности изменена')
                except discord.HTTPException: log.warning('Не удалось синхронизировать роль привилегии %s для %s',role.id,member.id)
    async def sync_reward_roles(self,guild):
        rows=self.db.con.execute('SELECT * FROM v3_reward WHERE guild=?',(guild.id,)).fetchall()
        dangerous=discord.Permissions(administrator=True,manage_guild=True,manage_roles=True,manage_channels=True,manage_webhooks=True,manage_messages=True,kick_members=True,ban_members=True,moderate_members=True,mention_everyone=True)
        now=time.time()
        for r in rows:
            role=guild.get_role(r['role'])
            if not role or not guild.me or role>=guild.me.top_role or role.permissions.value & dangerous.value: continue
            for member in guild.members:
                if member.bot: continue
                reputation=self.db.user(guild.id,member.id)['rep']; has=role in member.roles
                self.db.con.execute('INSERT OR IGNORE INTO v3_reward_state(guild,user,role,eligible) VALUES(?,?,?,1)',(guild.id,member.id,role.id))
                state=self.db.con.execute('SELECT eligible FROM v3_reward_state WHERE guild=? AND user=? AND role=?',(guild.id,member.id,role.id)).fetchone()[0]
                history=self.db.con.execute('SELECT * FROM v3_reward_history WHERE guild=? AND user=? AND role=? AND removed IS NULL ORDER BY created DESC LIMIT 1',(guild.id,member.id,role.id)).fetchone()
                expired=bool(history and history['expires'] is not None and history['expires']<=now)
                try:
                    if history and (expired or (reputation<r['threshold'] and r['remove_below'])):
                        if has: await member.remove_roles(role,reason='Награда истекла или репутация ниже порога')
                        with self.db.con:
                            self.db.con.execute('UPDATE v3_reward_history SET removed=? WHERE guild=? AND user=? AND role=? AND created=?',(now,guild.id,member.id,role.id,history['created']))
                            self.service._log(guild.id,member.id,'reward_removed',reason=str(role.id))
                            self.service._queue(guild.id,member.id,'reward_removed',f'Награда {role.name} снята.')
                    if reputation<r['threshold']:
                        with self.db.con: self.db.con.execute('UPDATE v3_reward_state SET eligible=1 WHERE guild=? AND user=? AND role=?',(guild.id,member.id,role.id))
                    elif state and not has:
                        await member.add_roles(role,reason='Награда за репутацию')
                        with self.db.con:
                            self.db.con.execute('UPDATE v3_reward_state SET eligible=0 WHERE guild=? AND user=? AND role=?',(guild.id,member.id,role.id))
                            self.db.con.execute('INSERT INTO v3_reward_history VALUES(?,?,?,?,?,NULL)',(guild.id,member.id,role.id,now,now+r['duration'] if r['duration'] else None))
                            self.service._log(guild.id,member.id,'reward_granted',reason=str(role.id))
                            self.service._queue(guild.id,member.id,'reward_granted',f'Вам выдана награда {role.name} за репутацию.')
                except discord.HTTPException: log.warning('Не удалось изменить роль %s для %s',role.id,member.id)
        self.db.con.commit()
    async def close(self):
        self.maintenance.cancel(); self.daily_backup.cancel(); self.db.con.commit(); self.db.con.close(); await super().close()

if __name__=='__main__':
    token=os.getenv('DISCORD_TOKEN')
    if not token or token=='your_token_here': raise SystemExit('Укажите DISCORD_TOKEN в .env')
    ActiveBot().run(token,log_handler=None)
