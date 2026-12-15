"""Discord interactions for the V3 service."""
import asyncio, csv, io, logging, re, time
from datetime import datetime, timedelta, timezone
import discord
from discord import app_commands
from discord.ext import commands
from service import (PERMISSIONS, duration_seconds, MESSAGE_POINTS, DECAY_POINTS,
                     privilege_label, TOP_AWARDS)
from card import render, render_png
from functools import lru_cache
import topcard

log = logging.getLogger('activebot.ui')

try:  # voice rates live in the accrual engine
    from voice import RATES
except Exception:  # pragma: no cover - defensive for partial installs
    RATES = {'normal': (2, 480, 96, 24), 'vip': (3, 720, 144, 36),
             'support': (4, 960, 192, 48), 'premium': (5, 1200, 240, 60)}

@lru_cache(maxsize=32)
def cached_card(name,rep,thresholds,avatar,maximum,privilege,frozen,messages,record):
    return render(name,rep,thresholds,avatar,maximum,privilege,frozen,messages,record).getvalue()

PURPLE=0x8f51dd
WEEKDAYS=('Понедельник','Вторник','Среда','Четверг','Пятница','Суббота','Воскресенье')
PERMISSION_LABELS={'give':'начисление','delete':'списание','reset':'сброс','freeze':'заморозка',
                   'report':'просмотр чужих отчётов','weekly':'недельная статистика',
                   'privileges':'управление привилегиями','logs':'просмотр журнала',
                   'tickets':'обработка тикетов'}
KIND_LABELS={
    'reputation':'Репутация','message':'Сообщение','inactivity':'Списание за неактивность',
    'voice':'Голосовая активность','freeze':'Заморозка',
    'unfreeze':'Разморозка','privilege':'Привилегия',
    'privilege_expired':'Истечение привилегии','reward':'Награда',
    'reward_granted':'Награда выдана','reward_removed':'Награда снята',
    'reward_deleted':'Награда удалена','grant':'Полномочия',
    'settings':'Настройки','limit':'Ограничение антифарма','daily_limit':'Лимит антифарма',
    'notification':'Уведомление','reset':'Сброс','admin':'Администратор',
}
CATEGORIES=[
    ('all','Все события',None),
    ('reputation','Репутация',('reputation','inactivity')),
    ('text','Текст',('message',)),
    ('voice','Голос',('voice',)),
    ('freeze','Заморозка',('freeze','unfreeze')),
    ('privilege','Привилегии',('privilege','privilege_expired')),
    ('reward','Награды',('reward','reward_granted','reward_removed','reward_deleted')),
    ('antifarm','Антифарм',('limit','daily_limit')),
    ('admin','Администраторы',('grant','settings','admin')),
    ('notification','Уведомления',('notification',)),
]
CATEGORY_KINDS=dict((key,kinds) for key,_,kinds in CATEGORIES)
CATEGORY_LABELS=dict((key,label) for key,label,_ in CATEGORIES)
CATEGORY_COLORS={'all':PURPLE,'reputation':0x35d07f,'text':0x5bc0eb,'voice':0x4aa8ff,
                 'freeze':0x7fd8ff,'privilege':0x9b6cf0,'reward':0xe8b53c,
                 'antifarm':0xf08a2e,'admin':0x8b8f9a,'notification':0x8b8f9a}

class CommandChannelRestricted(app_commands.CheckFailure):
    """Команды ограничены настроенным каналом."""
async def command_channel_check(i):
    """Проверка канала команд; администраторы и /actadmin не блокируются."""
    if not getattr(i,'guild',None): return True
    try:
        if command_is_admin(i) or admin(i): return True
        service=i.client.service
        value=str(service.config(i.guild_id,'commands_everywhere','0')).lower()
        if value in ('1','true','yes','on','да'): return True
        channel=service.config(i.guild_id,'command_channel','0')
    except Exception:
        # Ошибка настройки не должна оставлять взаимодействие без ответа.
        log.exception('Не удалось проверить канал команд')
        return True
    if not channel or str(channel)=='0': return True
    if str(i.channel_id)==str(channel): return True
    raise CommandChannelRestricted(
        f'Команды доступны только в <#{channel}>. '
        'Включите «Команды везде» в `/actadmin`, чтобы разрешить их во всех каналах.')
def command_is_admin(i):
    """Панель управления не ограничивается каналом команд."""
    return getattr(getattr(i,'command',None),'qualified_name','')=='actadmin'
def admin(i):
    if not i.guild: return False
    user=i.user
    member=user if isinstance(user,discord.Member) else getattr(i.guild,'get_member',lambda uid:None)(user.id)
    permissions=getattr(member or user,'guild_permissions',None)
    return bool(permissions and permissions.administrator)
def allowed(i,permission):
    if admin(i): return True
    if not i.guild: return False
    member=i.user if isinstance(i.user,discord.Member) else getattr(i.guild,'get_member',lambda uid:None)(i.user.id)
    role_ids=[getattr(role,'id',role) for role in getattr(member,'roles',[]) or []]
    return bool(i.client.service.has(i.guild.id,i.user.id,permission,role_ids))
async def answer(i,text):
    """Результат команды виден только отправителю прямо в чате."""
    try:
        if i.response.is_done():
            await i.followup.send(text,ephemeral=True)
        else:
            await i.response.send_message(text,ephemeral=True)
    except discord.HTTPException:
        log.warning('Не удалось отправить ответ на команду', exc_info=True)
async def require(i,permission):
    if allowed(i,permission): return True
    await i.response.send_message('Недостаточно прав.',ephemeral=True); return False
async def give_notice(member,text):
    try: await member.send(text)
    except discord.HTTPException: pass
def embed(title,description='',colour=None): return discord.Embed(title=title,description=description,colour=PURPLE if colour is None else colour)
def user_label(guild,uid):
    member=guild.get_member(uid) if guild else None
    return member.mention if member else f'`{uid}`'
def parse_permissions(value):
    selected={p.strip().lower() for p in (value or '').split(',') if p.strip()}
    if selected-PERMISSIONS: raise ValueError('Неизвестное полномочие. Доступно: '+', '.join(sorted(PERMISSIONS))+'.')
    return selected
def format_voice(seconds):
    seconds=int(seconds or 0); hours,rest=divmod(seconds,3600); minutes,secs=divmod(rest,60)
    parts=[]
    if hours: parts.append(f'{hours} ч.')
    if minutes: parts.append(f'{minutes} мин.')
    if not parts: parts.append(f'{secs} сек.')
    return ' '.join(parts)
def format_duration(seconds):
    if seconds is None: return 'бессрочно'
    days,rest=divmod(int(seconds),86400); hours,rest=divmod(rest,3600); minutes,secs=divmod(rest,60)
    parts=[]
    if days: parts.append(f'{days} д')
    if hours: parts.append(f'{hours} ч')
    if minutes and len(parts)<2: parts.append(f'{minutes} мин')
    if not parts: parts.append(f'{secs} сек')
    return ' '.join(parts)
def msk_time(timestamp):
    from zoneinfo import ZoneInfo
    try:
        return datetime.fromtimestamp(int(timestamp),timezone.utc).astimezone(ZoneInfo('Europe/Moscow')).strftime('%d.%m.%Y %H:%M МСК')
    except Exception:
        return datetime.fromtimestamp(int(timestamp),timezone.utc).strftime('%d.%m.%Y %H:%M UTC')
def fmt_int(value): return f'{int(value):,}'.replace(',',' ')
def compact_duration(seconds):
    seconds=max(0,int(seconds or 0)); days,rest=divmod(seconds,86400); hours,rest=divmod(rest,3600); minutes,_=divmod(rest,60)
    if days: return f'{days} д {hours} ч'
    if hours: return f'{hours} ч {minutes:02d} мин'
    if minutes: return f'{minutes} мин'
    return f'{seconds} сек'
def remaining_text(seconds):
    seconds=max(0,int(seconds or 0)); days,rest=divmod(seconds,86400); hours,rest=divmod(rest,3600); minutes,_=divmod(rest,60)
    parts=[]
    if days: parts.append(f'{days} {plural(days,("день","дня","дней"))}')
    if hours: parts.append(f'{hours} {plural(hours,("час","часа","часов"))}')
    if not parts and minutes: parts.append(f'{minutes} {plural(minutes,("минута","минуты","минут"))}')
    return ' '.join(parts) or 'меньше минуты'
def plural(value, forms):
    value=abs(int(value)); form=forms[2]
    if value%10==1 and value%100!=11: form=forms[0]
    elif 2<=value%10<=4 and not 12<=value%100<=14: form=forms[1]
    return form
AVATAR_CACHE={}
async def asset_bytes(asset,size=128):
    """Скачивает аватар Discord CDN с кэшем по URL; при ошибке возвращает None."""
    if asset is None: return None
    try:
        replaced=asset.replace(size=size,static_format='png')
    except Exception:
        replaced=asset
    url=getattr(replaced,'url',None)
    if url and url in AVATAR_CACHE: return AVATAR_CACHE[url]
    if not hasattr(replaced,'read'): return None
    try: data=await replaced.read()
    except Exception:
        log.debug('Не удалось загрузить аватар %s',url,exc_info=True)
        return None
    if url:
        if len(AVATAR_CACHE)>=512: AVATAR_CACHE.pop(next(iter(AVATAR_CACHE)))
        AVATAR_CACHE[url]=data
    return data
def journal_value(value):
    if value is None: return '—'
    if isinstance(value,bool): return 'да' if value else 'нет'
    if value in ('True','False'): return 'да' if value=='True' else 'нет'
    try: return fmt_int(int(value))
    except (TypeError,ValueError): return str(value)
def config_int(service,guild,key,default):
    try: return int(service.config(guild,key,default))
    except (TypeError,ValueError): return default
def coefficients(service,guild,kind):
    rate,total,solo,afk=RATES[kind]
    return {
        'message':config_int(service,guild,f'message_rate_{kind}',MESSAGE_POINTS[kind]),
        'group':config_int(service,guild,f'voice_rate_{kind}',rate),
        'total':config_int(service,guild,f'voice_cap_{kind}',total),
        'solo':config_int(service,guild,f'solo_cap_{kind}',solo),
        'afk':config_int(service,guild,f'afk_cap_{kind}',afk),
        'decay':DECAY_POINTS[kind],
    }
def coefficients_text(service,guild,kind):
    c=coefficients(service,guild,kind)
    return (f"+{c['message']} за сообщение · +{c['group']} за минуту · "
            f"+{c['group']} за 5 мин одиночного · +{c['group']} за 20 мин AFK · "
            f"−{c['decay']} за 24 ч · лимит {c['total']}/сутки")

class InputModal(discord.ui.Modal):
    def __init__(self,title,fields,handler,owner=False,permission=None,defer=False):
        super().__init__(title=title,timeout=300); self.handler=handler; self.owner=owner; self.permission=permission; self.defer=defer; self.fields=[]
        for name,placeholder,required in fields:
            field=discord.ui.TextInput(label=name,placeholder=placeholder,required=required,max_length=150);self.fields.append(field); self.add_item(field)
    async def on_submit(self,i):
        if self.owner and not admin(i): return await i.response.send_message('Только для администратора сервера.',ephemeral=True)
        if self.permission and not allowed(i,self.permission): return await i.response.send_message('Недостаточно прав.',ephemeral=True)
        log.info('Модальное окно «%s» · %s (%s) · сервер %s',self.title,i.user,i.user.id,i.guild_id)
        if self.defer: await i.response.defer(ephemeral=True,thinking=True)
        try: result=await self.handler(i,*[str(x.value).strip() for x in self.fields])
        except Exception as ex:
            log.exception('Ошибка в модальном окне «%s»',self.title)
            result=f'Ошибка: {ex}'
        if not i.response.is_done(): await i.response.send_message(result or 'Готово.',ephemeral=True)
        elif result: await i.followup.send(result,ephemeral=True)

TICKET_TEXT_LIMIT=2000
TICKET_TYPE_LABEL='Баг / Вопрос'
TICKET_ANSWER='answer'
TICKET_REJECT='reject'
TICKET_STATUS_LABELS={'new':'Создан','pending':'Ожидает рассмотрения','in_progress':'В обработке',
                      'answered':'Отвечен','rejected':'Отклонён'}

def ticket_number(ticket_id): return f'#T-{int(ticket_id):06d}'

def interaction_guild(i):
    guild=getattr(i,'guild',None)
    if guild is None:
        getter=getattr(getattr(i,'client',None),'get_guild',None)
        if callable(getter):
            try: guild=getter(getattr(i,'guild_id',None))
            except Exception: guild=None
    return guild

def interaction_guild_id(i, guild=None):
    value=getattr(i,'guild_id',None)
    if value is not None: return value
    guild=guild if guild is not None else interaction_guild(i)
    return getattr(guild,'id',None)

def safe_inline(value,limit=100):
    """Однострочный пользовательский текст без ломающей разметку обратной кавычки."""
    text=' '.join(str(value or '').split())[:limit].replace('`','\u02cb')
    escape=getattr(getattr(discord,'utils',None),'escape_markdown',None)
    if callable(escape):
        try: text=escape(text)
        except Exception: pass
    return text

def ticket_text_block(text):
    value=str(text or '').replace('\r\n','\n').replace('\r','\n')
    value=value.replace('```','``\u200b`')
    return '```\n'+value+'\n```'

def ticket_chunks(text,limit=1000):
    value=str(text or '')
    if len(value)<=limit: return [value]
    return [value[index:index+limit] for index in range(0,len(value),limit)]

def ticket_time(service,guild,ts):
    try:
        zone=service.tz(getattr(guild,'id',guild))
        return datetime.fromtimestamp(float(ts),timezone.utc).astimezone(zone).strftime('%d.%m.%Y, %H:%M')
    except Exception:
        try: return datetime.fromtimestamp(float(ts),timezone.utc).strftime('%d.%m.%Y, %H:%M UTC')
        except Exception: return '—'

def ticket_user_line(ticket):
    display=safe_inline(ticket.get('display_name') or ticket.get('username')
                        or f'Участник {ticket.get("user","")}',80) or 'Участник'
    username=str(ticket.get('username') or '').strip().lstrip('@')
    line=f'{display} (@{safe_inline(username,50)})' if username else display
    return f'{line}\nID: `{ticket.get("user")}`'

def ticket_registered_text(ticket_id):
    return ('**Ваше обращение успешно зарегистрировано**\n'
            f'> Номер тикета: **{ticket_number(ticket_id)}**\n'
            '> Команда поддержки рассмотрит его и отправит ответ в этот личный чат.\n\n'
            'Спасибо, что помогаете нам становиться лучше!')

def ticket_answer_text(ticket):
    return ('**Администратор ответил на ваш тикет**\n'
            f'> Тикет: **{ticket_number(ticket["id"])}**\n\n'
            '**Ответ администратора:**\n'+ticket_text_block(ticket.get('response'))+'\n\n'
            'Если у вас остались вопросы, вы можете создать новое обращение.')

def ticket_reject_text(ticket):
    return ('**По вашему обращению принято решение об отказе**\n'
            f'> Тикет: **{ticket_number(ticket["id"])}**\n\n'
            '**Причина отказа:**\n'+ticket_text_block(ticket.get('reason'))+'\n\n'
            'Благодарим за обращение.')

def ticket_is_staff(i):
    """Серверная проверка права обрабатывать обращения."""
    guild=interaction_guild(i)
    if guild is None: return False
    try:
        if admin(i): return True
        if allowed(i,'tickets'): return True
    except Exception:
        log.debug('Не удалось проверить делегированные права тикетов',exc_info=True)
    user=getattr(i,'user',None); member=None
    if isinstance(user,discord.Member): member=user
    else:
        getter=getattr(guild,'get_member',None)
        if callable(getter):
            try: member=getter(getattr(user,'id',None))
            except Exception: member=None
    permissions=getattr(member or user,'guild_permissions',None)
    return bool(permissions and (getattr(permissions,'manage_messages',False)
                                 or getattr(permissions,'moderate_members',False)
                                 or getattr(permissions,'kick_members',False)
                                 or getattr(permissions,'ban_members',False)))

def ticket_card_embed(service,guild,ticket):
    status=ticket.get('status') or 'new'
    titles={'new':'✉️ НОВОЕ ОБРАЩЕНИЕ','pending':'✉️ НОВОЕ ОБРАЩЕНИЕ','in_progress':'✉️ ТИКЕТ В ОБРАБОТКЕ',
            'answered':'✅ ОТВЕЧЕНО','rejected':'⛔ ОТКЛОНЕНО'}
    colours={'new':0x8f51dd,'pending':0x8f51dd,'in_progress':0x5bc0eb,
             'answered':0x35d07f,'rejected':0xed4245}
    card=embed(titles.get(status,'✉️ НОВОЕ ОБРАЩЕНИЕ'),'',colours.get(status,PURPLE))
    card.add_field(name='Номер тикета',value=f'**{ticket_number(ticket["id"])}**',inline=True)
    card.add_field(name='Статус',value=TICKET_STATUS_LABELS.get(status,str(status)),inline=True)
    card.add_field(name='Тип обращения',value=TICKET_TYPE_LABEL,inline=True)
    card.add_field(name='Пользователь',value=ticket_user_line(ticket),inline=False)
    card.add_field(name='Дата создания',value=ticket_time(service,guild,ticket.get('created')),inline=True)
    if status in ('new','pending','in_progress'):
        if ticket.get('notify_error'): delivery='Не доставлено: личные сообщения недоступны'
        elif ticket.get('notified'): delivery='Доставлено'
        else: delivery='Ожидает отправки'
        card.add_field(name='Уведомление о регистрации',value=delivery,inline=True)
    for index,chunk in enumerate(ticket_chunks(ticket.get('text'))):
        card.add_field(name='Обращение' if index==0 else 'Обращение (продолжение)',
                       value=ticket_text_block(chunk),inline=False)
    if status=='answered':
        for index,chunk in enumerate(ticket_chunks(ticket.get('response'))):
            card.add_field(name='Ответ администратора' if index==0 else 'Ответ администратора (продолжение)',
                           value=ticket_text_block(chunk),inline=False)
    elif status=='rejected':
        for index,chunk in enumerate(ticket_chunks(ticket.get('reason'))):
            card.add_field(name='Причина отказа' if index==0 else 'Причина отказа (продолжение)',
                           value=ticket_text_block(chunk),inline=False)
    if status in ('answered','rejected'):
        admin=safe_inline(ticket.get('admin_name') or f'ID {ticket.get("admin") or "—"}',80) or '—'
        card.add_field(name='Администратор',value=admin,inline=True)
        card.add_field(name='Дата обработки',value=ticket_time(service,guild,ticket.get('updated') or ticket.get('created')),inline=True)
        if ticket.get('delivered'): delivery='Доставлено'
        else:
            delivery='Не доставлено'
            if ticket.get('delivery_error'): delivery+=': '+str(ticket['delivery_error'])
        card.add_field(name='Доставка ответа' if status=='answered' else 'Доставка решения',
                       value=str(delivery)[:1024],inline=False)
    card.set_footer(text=f'Тикет {ticket_number(ticket["id"])} · {TICKET_TYPE_LABEL}')
    return card

def parse_channel_id(value):
    raw=str(value or '').strip().strip('<>#')
    if not raw or not raw.isdigit(): return None
    cid=int(raw)
    return cid if cid>0 else None

def configured_ticket_channel_id(service,guild):
    raw=str(service.config(guild,'ticket_channel','0') or '0').strip()
    return parse_channel_id(raw)

def find_guild_channel(guild,cid):
    if guild is None or not cid: return None
    getter=getattr(guild,'get_channel',None)
    if callable(getter):
        try:
            channel=getter(cid)
            if channel is not None: return channel
        except Exception: pass
    for attr in ('text_channels','channels'):
        for channel in getattr(guild,attr,[]) or []:
            if getattr(channel,'id',None)==cid: return channel
    return None

def is_text_channel(guild,channel):
    if channel is None: return False
    ids={getattr(c,'id',None) for c in getattr(guild,'text_channels',[]) or []} if guild is not None else set()
    if ids: return getattr(channel,'id',None) in ids
    return True

def ticket_channel_problem(guild,channel):
    if channel is None: return 'канал не найден или недоступен боту'
    if not is_text_channel(guild,channel): return 'канал не является текстовым'
    me=getattr(guild,'me',None) if guild is not None else None
    check=getattr(channel,'permissions_for',None)
    if callable(check) and me is not None:
        try: perms=check(me)
        except Exception: perms=None
        if perms is not None:
            missing=[]
            for attr,label in (('view_channel','просмотр канала'),('send_messages','отправка сообщений'),
                               ('embed_links','вложение карточек')):
                if not getattr(perms,attr,False): missing.append(label)
            if missing: return 'у бота нет прав: '+', '.join(missing)
    return ''

async def ticket_modal_reply(i,text):
    try:
        if i.response.is_done(): await i.followup.send(text,ephemeral=True)
        else: await i.response.send_message(text,ephemeral=True)
    except discord.HTTPException:
        log.warning('Не удалось ответить на взаимодействие тикета',exc_info=True)

async def deliver_ticket_message(client,ticket,text,fallback_user=None):
    target=None; getter=getattr(client,'get_user',None)
    if callable(getter):
        try: target=getter(ticket['user'])
        except Exception: target=None
    target=target or fallback_user
    if target is None:
        fetcher=getattr(client,'fetch_user',None)
        if callable(fetcher):
            try: target=await fetcher(ticket['user'])
            except Exception: target=None
    if target is None: return False,'Пользователь не найден.'
    send=getattr(target,'send',None)
    if not callable(send): return False,'Личные сообщения недоступны.'
    try:
        await send(text,allowed_mentions=discord.AllowedMentions.none())
        return True,''
    except discord.Forbidden: return False,'Личные сообщения пользователя закрыты.'
    except discord.NotFound: return False,'Пользователь не найден.'
    except discord.HTTPException as error:
        log.warning('Ошибка доставки личного сообщения по тикету %s: %s',ticket.get('id'),type(error).__name__)
        return False,'Ошибка Discord API при отправке личного сообщения.'
    except Exception:
        log.exception('Не удалось доставить личное сообщение по тикету %s',ticket.get('id'))
        return False,'Не удалось отправить личное сообщение.'

async def edit_ticket_card(message,ticket,service,guild,view=None):
    if message is None: return False
    try:
        await message.edit(embed=ticket_card_embed(service,guild,ticket),view=view,
                           allowed_mentions=discord.AllowedMentions.none())
        return True
    except Exception:
        log.warning('Не удалось обновить карточку тикета %s',ticket.get('id'),exc_info=True)
        return False

async def resolve_ticket_message(client,ticket):
    channel_id=ticket.get('channel'); message_id=ticket.get('message')
    if not channel_id or not message_id: return None
    channel=None; getter=getattr(client,'get_channel',None)
    if callable(getter):
        try: channel=getter(int(channel_id))
        except Exception: channel=None
    if channel is None:
        fetcher=getattr(client,'fetch_channel',None)
        if callable(fetcher):
            try: channel=await fetcher(int(channel_id))
            except Exception: channel=None
    if channel is None: return None
    fetch_message=getattr(channel,'fetch_message',None)
    if callable(fetch_message):
        try: return await fetch_message(int(message_id))
        except Exception: pass
    partial=getattr(channel,'get_partial_message',None)
    if callable(partial):
        try: return partial(int(message_id))
        except Exception: pass
    return None

async def submit_ticket(i,text):
    value=str(text or '').strip()
    guild=interaction_guild(i); client=getattr(i,'client',None)
    service=getattr(client,'service',None)
    if service is None or guild is None:
        return await ticket_modal_reply(i,'Не удалось определить сервер. Попробуйте ещё раз.')
    gid=interaction_guild_id(i,guild)
    if not value: return await ticket_modal_reply(i,'Опишите обращение текстом.')
    if len(value)>TICKET_TEXT_LIMIT:
        return await ticket_modal_reply(i,f'Текст обращения слишком длинный: сократите его до {TICKET_TEXT_LIMIT} символов.')
    await i.response.defer(ephemeral=True,thinking=True)
    user=i.user
    username=str(getattr(user,'name',None) or '')
    display=str(getattr(user,'display_name',None) or username or f'Участник {getattr(user,"id","")}')
    try:
        ticket=service.create_ticket(gid,user.id,username,display,value)
    except Exception:
        log.exception('Не удалось зарегистрировать тикет')
        await i.followup.send('Не удалось зарегистрировать обращение. Попробуйте позже.',ephemeral=True)
        return
    channel_id=configured_ticket_channel_id(service,gid)
    channel=find_guild_channel(guild,channel_id) if channel_id else None
    if channel is None and channel_id:
        getter=getattr(client,'get_channel',None)
        if callable(getter):
            try: channel=getter(channel_id)
            except Exception: channel=None
    reason=''
    if not channel_id: reason='Канал поддержки не настроен или приём обращений отключён.'
    elif channel is None: reason='Канал поддержки недоступен боту.'
    if not reason:
        problem=ticket_channel_problem(guild,channel)
        if problem: reason='Канал поддержки недоступен: '+problem+'.'
    message=None
    if not reason:
        try:
            # В канале карточка сразу имеет статус «Ожидает рассмотрения».
            preview=dict(ticket,status='pending')
            message=await channel.send(embed=ticket_card_embed(service,guild,preview),
                                       view=TicketActionsView(ticket['id']),
                                       allowed_mentions=discord.AllowedMentions.none())
        except discord.Forbidden:
            reason='У бота нет прав на отправку сообщений в канал поддержки.'
        except discord.HTTPException as error:
            log.warning('Не удалось отправить тикет %s в канал: %s',ticket['id'],type(error).__name__)
            reason='Не удалось отправить обращение в канал поддержки.'
        except Exception:
            log.exception('Не удалось отправить тикет %s в канал',ticket['id'])
            reason='Не удалось отправить обращение в канал поддержки.'
    if reason or message is None:
        service.ticket_channel_failed(gid,ticket['id'],reason or 'Канал поддержки недоступен.')
        log.warning('Тикет %s не доставлен в канал поддержки: %s',ticket['id'],reason)
        await i.followup.send('Приём обращений временно недоступен: канал поддержки не настроен или недоступен. '
                              'Обращение не отправлено — попробуйте позже.',ephemeral=True)
        return
    ticket=service.attach_ticket_message(gid,ticket['id'],getattr(channel,'id',channel_id) or channel_id,
                                         int(getattr(message,'id',0) or 0))
    ok,error=await deliver_ticket_message(client,ticket,ticket_registered_text(ticket['id']),fallback_user=user)
    ticket=service.set_ticket_notified(gid,ticket['id'],ok,error)
    await edit_ticket_card(message,ticket,service,guild,view=TicketActionsView(ticket['id']))
    reply=f'Обращение зарегистрировано. Номер тикета: **{ticket_number(ticket["id"])}**.'
    if not ok: reply+='\nНе удалось отправить подтверждение в личные сообщения — проверьте настройки приватности.'
    await i.followup.send(reply,ephemeral=True)

async def handle_ticket_decision(i,ticket_id,action,text,message=None):
    guild=interaction_guild(i); client=getattr(i,'client',None); service=getattr(client,'service',None)
    if service is None or guild is None: return await ticket_modal_reply(i,'Не удалось определить сервер.')
    gid=interaction_guild_id(i,guild)
    if not ticket_is_staff(i): return await ticket_modal_reply(i,'Недостаточно прав для обработки обращений.')
    if action not in (TICKET_ANSWER,TICKET_REJECT): return await ticket_modal_reply(i,'Неизвестное действие с тикетом.')
    value=str(text or '').strip()
    if not value:
        return await ticket_modal_reply(i,'Причина отказа обязательна.' if action==TICKET_REJECT else 'Текст ответа не может быть пустым.')
    if len(value)>TICKET_TEXT_LIMIT:
        return await ticket_modal_reply(i,f'Текст слишком длинный: сократите его до {TICKET_TEXT_LIMIT} символов.')
    ticket=service.ticket(gid,ticket_id)
    if not ticket: return await ticket_modal_reply(i,'Тикет не найден.')
    if ticket.get('status')!='pending':
        return await ticket_modal_reply(i,f'Тикет {ticket_number(ticket_id)} уже обработан или закрыт. Повторная обработка недоступна.')
    await i.response.defer(ephemeral=True,thinking=True)
    admin_name=str(getattr(i.user,'display_name',None) or getattr(i.user,'name',None) or getattr(i.user,'id','') or 'Администратор')
    completed=service.complete_ticket(gid,ticket_id,i.user.id,admin_name,action,value)
    ticket=service.ticket(gid,ticket_id)
    if not completed:
        if ticket:
            if message is None: message=await resolve_ticket_message(client,ticket)
            await edit_ticket_card(message,ticket,service,guild,view=None)
        await i.followup.send(f'Тикет {ticket_number(ticket_id)} уже обработан другим администратором. Повторная обработка не выполнена.',ephemeral=True)
        return
    user_text=ticket_answer_text(ticket) if action==TICKET_ANSWER else ticket_reject_text(ticket)
    ok,error=await deliver_ticket_message(client,ticket,user_text)
    ticket=service.set_ticket_delivery(gid,ticket_id,ok,error,i.user.id)
    if message is None: message=await resolve_ticket_message(client,ticket)
    edited=await edit_ticket_card(message,ticket,service,guild,view=None)
    number=ticket_number(ticket_id)
    if action==TICKET_ANSWER:
        head=f'Ответ по тикету {number} сохранён.'
        reply=(head+' Пользователь получил уведомление в личные сообщения.' if ok else
               head+f' Доставка ответа пользователю не удалась: {error} Статус «Отвечен», доставка не подтверждена.')
    else:
        head=f'Отказ по тикету {number} сохранён.'
        reply=(head+' Причина отправлена пользователю в личные сообщения.' if ok else
               head+f' Доставка причины пользователю не удалась: {error} Статус «Отклонён», доставка не подтверждена.')
    if not edited: reply+='\nНе удалось обновить карточку в канале — проверьте права бота.'
    await i.followup.send(reply,ephemeral=True)

class TicketCreateModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title='Баги / Вопросы',timeout=900)
        self.text_input=discord.ui.TextInput(label='Опишите обращение',
            placeholder='Опишите обнаруженную ошибку или задайте вопрос одним сообщением…',
            style=discord.TextStyle.paragraph,required=True,min_length=1,max_length=TICKET_TEXT_LIMIT)
        self.add_item(self.text_input)
    async def on_submit(self,i):
        await submit_ticket(i,str(self.text_input.value or '').strip())

class TicketDecisionModal(discord.ui.Modal):
    def __init__(self,ticket_id,action,message=None):
        self.ticket_id=int(ticket_id); self.action=action; self.message=message
        title=(f'Ответ на тикет {ticket_number(ticket_id)}' if action==TICKET_ANSWER
               else f'Отказ по тикету {ticket_number(ticket_id)}')
        super().__init__(title=title[:45],timeout=900)
        label='Текст ответа' if action==TICKET_ANSWER else 'Причина отказа'
        placeholder=('Введите ответ, который получит пользователь' if action==TICKET_ANSWER
                     else 'Укажите причину отказа — поле обязательно')
        self.text_input=discord.ui.TextInput(label=label,placeholder=placeholder,
            style=discord.TextStyle.paragraph,required=True,min_length=1,max_length=TICKET_TEXT_LIMIT)
        self.add_item(self.text_input)
    async def on_submit(self,i):
        await handle_ticket_decision(i,self.ticket_id,self.action,
                                     str(self.text_input.value or '').strip(),message=self.message)

class TicketActionsView(discord.ui.View):
    def __init__(self,ticket_id):
        super().__init__(timeout=None); self.ticket_id=int(ticket_id)
        answer=discord.ui.Button(label='Ответить',style=discord.ButtonStyle.success,
                                 custom_id=f'ticket:answer:{self.ticket_id}',row=0)
        reject=discord.ui.Button(label='Отказать',style=discord.ButtonStyle.danger,
                                 custom_id=f'ticket:reject:{self.ticket_id}',row=0)
        answer.callback=self.answer; reject.callback=self.reject
        self.add_item(answer); self.add_item(reject)
        self.answer_button=answer; self.reject_button=reject
    async def interaction_check(self,i):
        if ticket_is_staff(i): return True
        try: await i.response.send_message('Недостаточно прав для обработки обращений.',ephemeral=True)
        except discord.HTTPException: pass
        return False
    async def _open(self,i,action):
        service=i.client.service; ticket=service.ticket(interaction_guild_id(i),self.ticket_id)
        if not ticket:
            return await i.response.send_message('Тикет не найден.',ephemeral=True)
        if ticket.get('status')!='pending':
            message=getattr(i,'message',None)
            if message is None: message=await resolve_ticket_message(i.client,ticket)
            await edit_ticket_card(message,ticket,service,interaction_guild(i),view=None)
            return await i.response.send_message(
                f'Тикет {ticket_number(self.ticket_id)} уже обработан или закрыт. Повторная обработка недоступна.',ephemeral=True)
        await i.response.send_modal(TicketDecisionModal(self.ticket_id,action,message=getattr(i,'message',None)))
    async def answer(self,i): await self._open(i,TICKET_ANSWER)
    async def reject(self,i): await self._open(i,TICKET_REJECT)

class ReportView(discord.ui.View):
    def __init__(self): super().__init__(timeout=900)
    @discord.ui.button(label='Баги / Вопросы',style=discord.ButtonStyle.secondary,row=0)
    async def ticket(self,i,button):
        guild=interaction_guild(i)
        cid=configured_ticket_channel_id(i.client.service,i.guild_id) if guild is not None else None
        if not cid:
            try:
                await i.response.send_message('Приём обращений временно недоступен: канал поддержки не настроен. Попробуйте позже.',ephemeral=True)
            except discord.HTTPException: pass
            return
        await i.response.send_modal(TicketCreateModal())

class TicketsView(discord.ui.View):
    def __init__(self,owner,guild=None):
        super().__init__(timeout=600); self.owner=owner; self.guild=guild; self.panel_message=None
        options=[]
        for channel in list(getattr(guild,'text_channels',[]) or [])[:25]:
            cid=getattr(channel,'id',None)
            if cid is None: continue
            options.append(discord.SelectOption(label=str(getattr(channel,'name','') or cid)[:100],
                                                value=str(cid),description=f'ID {cid}'[:100]))
        self.channel_select=discord.ui.Select(row=0,placeholder='Выберите канал для тикетов',
            options=options or [discord.SelectOption(label='Нет доступных текстовых каналов',value='0')],
            disabled=not options,min_values=1,max_values=1)
        self.channel_select.callback=self.channel_picked
        self.add_item(self.channel_select)
    async def interaction_check(self,i):
        if i.user.id==self.owner and admin(i): return True
        await i.response.send_message('Только для администратора сервера.',ephemeral=True); return False
    def show(self,i):
        guild=interaction_guild(i) or self.guild
        svc=i.client.service; gid=interaction_guild_id(i,guild)
        raw=str(svc.config(gid,'ticket_channel','0') or '0').strip()
        cid=parse_channel_id(raw)
        if not cid:
            channel_text='Не настроен'
            status='Приём обращений отключён. Кнопка «Баги / Вопросы» сообщает пользователям о временной недоступности.'
            colour=0x8b8f9a
        else:
            channel=find_guild_channel(guild,cid)
            if channel is None:
                channel_text=f'<#{cid}> · не найден'
                status='Канал недоступен боту. Выберите доступный текстовый канал.'
                colour=0xe8b53c
            else:
                problem=ticket_channel_problem(guild,channel)
                link=getattr(channel,'mention',None) or f'<#{cid}>'
                channel_text=f'{link} · `{cid}`'
                if problem: status=f'Канал недоступен: {problem}.'; colour=0xe8b53c
                else: status='Канал доступен: бот может отправлять обращения и кнопки.'; colour=0x35d07f
        card=embed('Tickets','Настройка канала для обращений «Баги / Вопросы».',colour)
        card.add_field(name='Канал для тикетов',value=channel_text,inline=False)
        card.add_field(name='Статус',value=status,inline=False)
        return card
    def change_channel(self,i,raw):
        guild=interaction_guild(i) or self.guild
        if guild is None: raise ValueError('Сервер недоступен.')
        cid=parse_channel_id(raw)
        if not cid: raise ValueError('Укажите числовой ID канала или выберите канал из списка.')
        channel=find_guild_channel(guild,cid)
        if channel is None: raise ValueError('Канал не найден на сервере.')
        problem=ticket_channel_problem(guild,channel)
        if problem: raise ValueError('Нельзя выбрать канал: '+problem+'.')
        i.client.service.set_config(guild.id,'ticket_channel',str(cid),i.user.id,getattr(i,'channel_id',None))
        self.guild=guild
        return channel
    def channel_label(self,channel):
        cid=getattr(channel,'id',None)
        return getattr(channel,'mention',None) or f'<#{cid}>'
    async def channel_picked(self,i):
        if not self.channel_select.values: return
        try: self.change_channel(i,self.channel_select.values[0])
        except ValueError as error:
            return await i.response.send_message(str(error),ephemeral=True)
        await i.response.edit_message(embed=self.show(i),view=self)
    @discord.ui.button(label='Изменить канал',style=discord.ButtonStyle.primary,row=1)
    async def change(self,i,button):
        self.panel_message=getattr(i,'message',None); view=self
        async def save(interaction,channel_id):
            channel=view.change_channel(interaction,channel_id)
            message=view.panel_message or getattr(interaction,'message',None)
            if message is not None:
                try: await message.edit(embed=view.show(interaction),view=view)
                except Exception: log.warning('Не удалось обновить настройки тикетов',exc_info=True)
            return f'Канал для тикетов изменён: {view.channel_label(channel)}.'
        await i.response.send_modal(InputModal('Канал для тикетов',
            [('ID канала','Например 123456789012345678 или <#123456789012345678>',True)],
            save,owner=True))
    @discord.ui.button(label='Отключить приём тикетов',style=discord.ButtonStyle.danger,row=1)
    async def disable(self,i,button):
        i.client.service.set_config(interaction_guild_id(i) or i.guild_id,'ticket_channel','0',i.user.id,getattr(i,'channel_id',None))
        await i.response.edit_message(embed=self.show(i),view=self)
    @discord.ui.button(label='Назад',style=discord.ButtonStyle.secondary,row=1)
    async def back(self,i,button): await i.response.edit_message(embed=panel_embed(i.user),view=AdminPanel())

class LogsView(discord.ui.View):
    def __init__(self,owner):
        super().__init__(timeout=600); self.owner=owner; self.page=0; self.user_filter=None; self.actor_filter=None; self.channel_filter=None; self.since=None; self.kind=None; self.category='all'
        self.category_select=discord.ui.Select(row=0,placeholder='Категория журнала',options=[discord.SelectOption(label=label,value=key,default=key=='all') for key,label,_ in CATEGORIES])
        self.category_select.callback=self.category_changed
        self.add_item(self.category_select)
    async def interaction_check(self,i):
        if i.user.id==self.owner and allowed(i,'logs'): return True
        await i.response.send_message('Недостаточно прав.',ephemeral=True); return False
    async def category_changed(self,i):
        self.category=self.category_select.values[0]; self.page=0
        await i.response.edit_message(embed=self.show(i),view=self)
    def data(self,i,all_rows=False):
        sql='SELECT * FROM v3_log WHERE guild=?'; params=[i.guild_id]
        if self.user_filter is not None: sql+=' AND user=?'; params.append(self.user_filter)
        if self.actor_filter is not None: sql+=' AND actor=?'; params.append(self.actor_filter)
        if self.channel_filter is not None: sql+=' AND channel=?'; params.append(self.channel_filter)
        if self.since is not None: sql+=' AND at>=?'; params.append(self.since)
        if self.kind: sql+=' AND kind=?'; params.append(self.kind)
        kinds=CATEGORY_KINDS.get(self.category)
        if kinds:
            sql+=' AND kind IN ('+','.join('?'*len(kinds))+')'; params.extend(kinds)
        sql+=' ORDER BY id DESC'
        if not all_rows: sql+=' LIMIT 10 OFFSET ?'; params.append(self.page*10)
        return i.client.db.con.execute(sql,params).fetchall()
    def format_row(self,r,guild=None):
        label=KIND_LABELS.get(r['kind'],r['kind'])
        who=f"{user_label(guild,r['user'])} · ID {r['user']}" if r['user'] else 'система'
        old,new=r['old_value'],r['new_value']
        if r['kind']=='grant':
            change='выдано' if str(new)=='1' else 'снято'
        elif r['delta'] is not None:
            change=f"{r['delta']:+}"
            if old is not None and new is not None: change+=f" · {journal_value(old)} → {journal_value(new)}"
        elif old is not None or new is not None:
            change=f"{journal_value(old)} → {journal_value(new)}"
        else:
            change=''
        parts=[f"<t:{int(r['at'])}:f>",label,who]
        if change: parts.append(change)
        if r['reason']: parts.append(str(r['reason']))
        if r['actor']: parts.append(f"<@{r['actor']}>")
        if r['channel']: parts.append(f"<#{r['channel']}>")
        return ' · '.join(parts)
    def show(self,i):
        rows=self.data(i); lines=[self.format_row(r,i.guild) for r in rows]
        title=f"Журнал активности · {CATEGORY_LABELS.get(self.category,'Все события')} · страница {self.page+1}"
        return embed(title,('\n'.join(lines) or 'Записей нет.')[:3900],
                     CATEGORY_COLORS.get(self.category,PURPLE))
    @discord.ui.button(label='Раньше',style=discord.ButtonStyle.secondary,row=1)
    async def previous(self,i,button):
        self.page=max(0,self.page-1); await i.response.edit_message(embed=self.show(i),view=self)
    @discord.ui.button(label='Дальше',style=discord.ButtonStyle.secondary,row=1)
    async def next(self,i,button):
        self.page+=1
        if not self.data(i): self.page-=1
        await i.response.edit_message(embed=self.show(i),view=self)
    @discord.ui.button(label='Обновить',style=discord.ButtonStyle.secondary,row=1)
    async def refresh(self,i,button): await i.response.edit_message(embed=self.show(i),view=self)
    @discord.ui.button(label='Фильтр',style=discord.ButtonStyle.primary,row=1)
    async def filter(self,i,button):
        async def save(interaction,user,actor,channel,period):
            self.user_filter=int(user) if user else None; self.actor_filter=int(actor) if actor else None; self.channel_filter=int(channel) if channel else None
            periods={'24h':86400,'7d':604800,'30d':2592000,'all':None,'':None}
            if period not in periods: raise ValueError('Период: 24h, 7d, 30d или all.')
            self.since=time.time()-periods[period] if periods[period] else None; self.page=0
            await interaction.response.edit_message(embed=self.show(interaction),view=self)
            return None
        await i.response.send_modal(InputModal('Фильтры журнала',[('ID пользователя','Пусто — все',False),('ID администратора','Пусто — все',False),('ID канала','Пусто — все',False),('Период','24h, 7d, 30d или all',False)],save,permission='logs'))
    @discord.ui.button(label='CSV',style=discord.ButtonStyle.primary,row=1)
    async def export(self,i,button):
        rows=self.data(i,True); output=io.StringIO(newline=''); writer=csv.writer(output)
        if rows:
            writer.writerow(rows[0].keys())
            for row in rows:
                writer.writerow([("'"+v if isinstance(v,str) and (v.startswith(('\t','\r','\n')) or v.lstrip().startswith(('=','+','-','@'))) else v) for v in row])
        result=io.BytesIO(output.getvalue().encode('utf-8-sig'))
        await i.response.send_message(file=discord.File(result,'activity-log.csv'),ephemeral=True)
    @discord.ui.button(label='Статистика',style=discord.ButtonStyle.primary,row=2)
    async def stats(self,i,button):
        con=i.client.db.con; gid=i.guild_id
        registered=con.execute('SELECT COUNT(*),COALESCE(AVG(rep),0) FROM users WHERE guild=?',(gid,)).fetchone()
        reports=con.execute('SELECT COUNT(DISTINCT user),COUNT(*) FROM v3_report_calls WHERE guild=? AND user=subject',(gid,)).fetchone()
        other=con.execute('SELECT COUNT(*) FROM v3_report_calls WHERE guild=? AND user<>subject',(gid,)).fetchone()[0]
        frozen=con.execute('SELECT COUNT(*) FROM v3_freeze WHERE guild=?',(gid,)).fetchone()[0]
        limits=con.execute('SELECT COUNT(*) FROM v3_limit_events WHERE guild=?',(gid,)).fetchone()[0]
        active=con.execute('SELECT COUNT(*) FROM users WHERE guild=? AND last_active>=?',(gid,time.time()-7*86400)).fetchone()[0]
        roles=con.execute('SELECT kind,COUNT(*) FROM v3_privileges WHERE guild=? GROUP BY kind',(gid,)).fetchall()
        delta=con.execute("SELECT COALESCE(SUM(CASE WHEN delta>0 THEN delta ELSE 0 END),0),COALESCE(SUM(CASE WHEN delta<0 THEN delta ELSE 0 END),0) FROM v3_log WHERE guild=? AND delta IS NOT NULL",(gid,)).fetchone()
        text=(f"Участников {i.guild.member_count} · зарегистрировано {registered[0]} · активных {active} · неактивных {registered[0]-active} · средняя репутация {registered[1]:.1f}\n"
              f"Вызывали команду {reports[0]} · вызовов {reports[1]} · чужих отчётов {other}\n"
              f"Заморожено {frozen} · ограничений антифарма {limits} · привилегии "+(', '.join(f'{privilege_label(r[0])}: {r[1]}' for r in roles) or 'нет')+
              f"\nНачислено {delta[0]} · списано {-delta[1]}\nОбновлено <t:{int(time.time())}:f>.")
        await i.response.send_message(embed=embed('Общая статистика',text),ephemeral=True)
    @discord.ui.button(label='Замороженные',style=discord.ButtonStyle.primary,row=2)
    async def frozen_list(self,i,button):
        view=FrozenView(i.user.id,i.guild,i.client)
        await i.response.edit_message(embed=view.embed(),view=view)
    @discord.ui.button(label='Назад',style=discord.ButtonStyle.secondary,row=2)
    async def back(self,i,button):
        if not admin(i): return await i.response.edit_message(embed=embed('Журнал закрыт','Вернитесь в панель через /actadmin.'),view=None)
        await i.response.edit_message(embed=panel_embed(i.user),view=AdminPanel())

class ConfirmUnfreeze(discord.ui.View):
    def __init__(self,owner,target):
        super().__init__(timeout=120); self.owner=owner; self.target=target
    async def interaction_check(self,i):
        if i.user.id==self.owner and allowed(i,'freeze'): return True
        await i.response.send_message('Недостаточно прав.',ephemeral=True); return False
    @discord.ui.button(label='Подтвердить',style=discord.ButtonStyle.danger)
    async def confirm(self,i,button):
        i.client.capture(i.guild)
        result=i.client.service.unfreeze(i.guild_id,self.target,i.user.id,'panel',getattr(i,'channel_id',None))
        i.client.capture(i.guild)
        await i.response.edit_message(content=(f'{user_label(i.guild,self.target)} разморожен.' if result else 'Заморозка уже не активна.'),view=None)
    @discord.ui.button(label='Отмена',style=discord.ButtonStyle.secondary)
    async def cancel(self,i,button): await i.response.edit_message(content='Отменено.',view=None)

class FrozenView(discord.ui.View):
    def __init__(self,owner,guild,client):
        super().__init__(timeout=600); self.owner=owner; self.guild=guild; self.client=client
        rows=guild and client.db.con.execute('SELECT * FROM v3_freeze WHERE guild=? ORDER BY created',(guild.id,)).fetchall()
        rows=rows or []
        options=[]
        for r in rows[:25]:
            member=guild.get_member(r['user'])
            label=(member.display_name if member else f'ID {r["user"]}')[:100]
            remaining='бессрочно' if r['expires'] is None else f'до <t:{int(r["expires"])}:f>'
            options.append(discord.SelectOption(label=label,value=str(r['user']),description=remaining[:100]))
        self.select=discord.ui.Select(row=0,placeholder='Выберите замороженного',options=options or [discord.SelectOption(label='Нет замороженных',value='0')],disabled=not options)
        self.select.callback=self.choose
        self.add_item(self.select)
    async def interaction_check(self,i):
        if i.user.id==self.owner and allowed(i,'logs'): return True
        await i.response.send_message('Недостаточно прав.',ephemeral=True); return False
    async def choose(self,i): await i.response.defer()
    def embed(self):
        rows=self.client.db.con.execute('SELECT * FROM v3_freeze WHERE guild=? ORDER BY created',(self.guild.id,)).fetchall()
        if not rows: return embed('Замороженные аккаунты','Замороженных участников нет.')
        lines=[]
        for r in rows:
            member=self.guild.get_member(r['user'])
            who=member.mention if member else f'`{r["user"]}`'
            rep=self.client.db.con.execute('SELECT rep FROM users WHERE guild=? AND user=?',(self.guild.id,r['user'])).fetchone()
            left='бессрочно' if r['expires'] is None else f'осталось <t:{int(r["expires"])}:R>'
            grantor=f"<@{r['grantor']}>" if r['grantor'] else '—'
            lines.append(f"{who} · ID `{r['user']}` · репутация {rep[0] if rep else '—'} · {left} · выдал {grantor}")
        return embed('Замороженные аккаунты','\n'.join(lines)[:3900])
    @discord.ui.button(label='Снять заморозку',style=discord.ButtonStyle.danger,row=1)
    async def unfreeze(self,i,button):
        if not allowed(i,'freeze'): return await i.response.send_message('Нужно полномочие «заморозка».',ephemeral=True)
        values=getattr(self.select,'values',[])
        if not values or values[0]=='0': return await i.response.send_message('Сначала выберите участника.',ephemeral=True)
        target=int(values[0])
        await i.response.send_message(f'Подтвердите разморозку {user_label(i.guild,target)}.',view=ConfirmUnfreeze(self.owner,target),ephemeral=True)
    @discord.ui.button(label='Назад',style=discord.ButtonStyle.secondary,row=1)
    async def back(self,i,button):
        view=LogsView(self.owner); await i.response.edit_message(embed=view.show(i),view=view)

class AdminsView(discord.ui.View):
    def __init__(self,owner): super().__init__(timeout=600); self.owner=owner
    async def interaction_check(self,i):
        if i.user.id==self.owner and admin(i): return True
        await i.response.send_message('Только для администратора сервера.',ephemeral=True); return False
    @discord.ui.button(label='Добавить',style=discord.ButtonStyle.success,row=0)
    async def add(self,i,button):
        async def save(i,user,perms):
            uid=int(user); member=i.guild.get_member(uid)
            if not member or member.bot: raise ValueError('Участник сервера не найден.')
            selected=parse_permissions(perms)
            if not selected: raise ValueError('Укажите полномочия: '+', '.join(sorted(PERMISSIONS)))
            for permission in sorted(selected): i.client.service.grant(i.guild_id,uid,permission,i.user.id,True,getattr(i,'channel_id',None))
            return f"{member.mention} — выданы полномочия: {', '.join(PERMISSION_LABELS[p] for p in sorted(selected))}."
        await i.response.send_modal(InputModal('Выдать полномочия',[('Discord ID','ID участника',True),('Полномочия через запятую','give, delete, reset, freeze, report, weekly, privileges, logs, tickets',True)],save,owner=True))
    @discord.ui.button(label='Снять',style=discord.ButtonStyle.danger,row=0)
    async def remove(self,i,button):
        async def save(i,user,perms):
            uid=int(user); member=i.guild.get_member(uid)
            if not member: raise ValueError('Участник сервера не найден.')
            current={r['permission'] for r in i.client.db.con.execute('SELECT permission FROM v3_grants WHERE guild=? AND user=?',(i.guild_id,uid)).fetchall()}
            if not current: return f'У {member.mention} нет делегированных полномочий.'
            selected=parse_permissions(perms) if perms else current
            if not selected<=current: raise ValueError('У участника нет части указанных полномочий.')
            for permission in sorted(selected): i.client.service.grant(i.guild_id,uid,permission,i.user.id,False,getattr(i,'channel_id',None))
            return f"У {member.mention} сняты полномочия: {', '.join(PERMISSION_LABELS[p] for p in sorted(selected))}."
        await i.response.send_modal(InputModal('Снять полномочия',[('Discord ID','ID участника',True),('Полномочия через запятую','Пусто — снять все',False)],save,owner=True))
    @discord.ui.button(label='Список',style=discord.ButtonStyle.primary,row=0)
    async def listing(self,i,button):
        rows=i.client.db.con.execute('SELECT * FROM v3_grants WHERE guild=? ORDER BY user,permission',(i.guild_id,)).fetchall()
        if not rows: return await i.response.edit_message(embed=embed('Администраторы','Делегированных полномочий нет.'),view=self)
        grouped={}
        for r in rows: grouped.setdefault(r['user'],[]).append(r)
        lines=[]
        for uid,items in grouped.items():
            who=user_label(i.guild,uid)
            perms=', '.join(PERMISSION_LABELS.get(r['permission'],r['permission']) for r in items)
            first=min(items,key=lambda r:r['created'] or 0)
            grantor=f"<@{first['grantor']}>" if first['grantor'] else 'перенесено из старой версии'
            created=f"<t:{int(first['created'])}:d>" if first['created'] else '—'
            lines.append(f"{who} · ID `{uid}`\n   {perms}\n   выдан {created} · {grantor}")
        await i.response.edit_message(embed=embed('Администраторы','\n'.join(lines)[:3900]),view=self)
    @discord.ui.button(label='Назад',style=discord.ButtonStyle.secondary,row=0)
    async def back(self,i,button): await i.response.edit_message(embed=panel_embed(i.user),view=AdminPanel())

class GrantsView(AdminsView):
    """Backward-compatible alias for older imports."""
    pass

class RoleAdminsView(discord.ui.View):
    """Делегирование полномочий роли: выбор роли и кнопки-переключатели."""
    BUTTONS=[('give','Начисление'),('delete','Списание'),('reset','Сброс'),('freeze','Заморозка'),
             ('report','Отчёты'),('weekly','Неделя'),('privileges','Привилегии'),('logs','Журнал'),
             ('tickets','Тикеты')]
    HELP={'give':'`/act give` — начислять репутацию',
          'delete':'`/act delete` — списывать репутацию',
          'reset':'`/act reset` — возвращать базовые очки',
          'freeze':'`/act freeze` — замораживать начисления',
          'report':'`/actived` — смотреть чужие отчёты',
          'weekly':'`/act info` — недельная статистика',
          'privileges':'`/act vip/premium/support` — управлять привилегиями',
          'logs':'`/act logs` — просматривать журнал',
          'tickets':'`Tickets` — обрабатывать обращения «Баги / Вопросы»'}
    def __init__(self,owner,guild,client):
        super().__init__(timeout=600); self.owner=owner; self.guild=guild; self.client=client; self.role_id=None
        options=[]
        for role in (guild.roles if guild else []):
            if role.is_default() or role.managed or role.permissions.administrator or role.permissions.manage_roles:
                continue
            options.append(discord.SelectOption(label=role.name[:100],value=str(role.id),
                                                description=f'ID {role.id}'[:100]))
        self.select=discord.ui.Select(row=0,placeholder='Выберите роль для управления правами',
                                      options=options[:25] or [discord.SelectOption(label='Нет доступных ролей',value='0')],
                                      disabled=not options)
        self.select.callback=self.choose
        self.add_item(self.select)
        for index,(permission,label) in enumerate(self.BUTTONS):
            button=discord.ui.Button(label=label,style=discord.ButtonStyle.secondary,row=1+index//5)
            button.permission=permission
            button.callback=self.make_toggle(permission)
            self.add_item(button)
        self.sync_styles()
    def make_toggle(self,permission):
        async def toggle(i): await self.toggle(i,permission)
        return toggle
    async def interaction_check(self,i):
        if i.user.id==self.owner and admin(i): return True
        await i.response.send_message('Только для администратора сервера.',ephemeral=True); return False
    def role(self):
        return self.guild.get_role(self.role_id) if self.guild and self.role_id else None
    def safe_role(self,role_id):
        role=self.guild.get_role(int(role_id)) if self.guild else None
        if not role or role.is_default() or role.managed:
            raise ValueError('Роль не найдена или недоступна.')
        if role.permissions.administrator or role.permissions.manage_roles:
            raise ValueError('Нельзя выдавать полномочия административной роли.')
        return role
    def granted(self,permission):
        if not self.role_id: return False
        return bool(self.client.db.con.execute(
            'SELECT 1 FROM v3_role_grants WHERE guild=? AND role=? AND permission=?',
            (self.guild.id,self.role_id,permission)).fetchone())
    def sync_styles(self):
        for child in self.children:
            permission=getattr(child,'permission',None)
            if permission:
                child.style=discord.ButtonStyle.success if self.granted(permission) else discord.ButtonStyle.secondary
    async def choose(self,i):
        self.role_id=int(self.select.values[0]) if self.select.values and self.select.values[0]!='0' else None
        self.sync_styles(); await i.response.edit_message(embed=self.show(i),view=self)
    async def toggle(self,i,permission):
        if not self.role_id: return await i.response.send_message('Сначала выберите роль.',ephemeral=True)
        try: self.safe_role(self.role_id)
        except ValueError as error: return await i.response.send_message(str(error),ephemeral=True)
        current=self.granted(permission)
        i.client.service.grant_role(i.guild_id,self.role_id,permission,i.user.id,not current,getattr(i,'channel_id',None))
        self.sync_styles(); await i.response.edit_message(embed=self.show(i),view=self)
    def show(self,i):
        role=self.role()
        listed=[f"`{PERMISSION_LABELS[p]}` — {'выдано' if self.granted(p) else 'нет'} · {self.HELP[p]}" for p,_ in self.BUTTONS]
        title='Администраторы по ролям'
        head=(f"**Роль:** {role.mention if role else 'не выбрана'}\n"
              '> Выберите роль списком или введите её ID, затем нажмите кнопки полномочий.')
        return embed(title,head+'\n\n**Полномочия**\n'+'\n'.join('> '+line for line in listed)[:3600])
    @discord.ui.button(label='Роль по ID',style=discord.ButtonStyle.secondary,row=3)
    async def pick_id(self,i,button):
        async def save(interaction,role_id):
            value=(role_id or '').strip().strip('<@&>')
            if not value.isdigit(): raise ValueError('Введите числовой ID роли.')
            role=self.safe_role(int(value))
            self.role_id=role.id; self.sync_styles()
            try:
                if getattr(interaction,'message',None):
                    await interaction.message.edit(embed=self.show(interaction),view=self)
            except discord.HTTPException:
                log.warning('Не удалось обновить панель ролей',exc_info=True)
            return f'Выбрана роль {role.mention}.'
        await i.response.send_modal(InputModal('Роль по ID',[('ID роли','ID роли Discord',True)],save,owner=True))
    @discord.ui.button(label='Кто с правами',style=discord.ButtonStyle.primary,row=3)
    async def listing(self,i,button):
        rows=i.client.db.con.execute('SELECT * FROM v3_role_grants WHERE guild=? ORDER BY role,permission',(i.guild_id,)).fetchall()
        if not rows:
            return await i.response.edit_message(embed=embed('Права ролей','Права ролям ещё не выданы.'),view=self)
        grouped={}
        for row in rows: grouped.setdefault(row['role'],[]).append(row['permission'])
        lines=[]
        for role_id,permissions in grouped.items():
            role=i.guild.get_role(role_id)
            who=role.mention if role else f'`{role_id}`'
            lines.append(f"{who} · {', '.join(PERMISSION_LABELS.get(p,p) for p in permissions)}")
        await i.response.edit_message(embed=embed('Права ролей','\n'.join(lines)[:3900]),view=self)
    @discord.ui.button(label='Назад',style=discord.ButtonStyle.secondary,row=3)
    async def back(self,i,button): await i.response.edit_message(embed=panel_embed(i.user),view=AdminPanel())

class ConfirmReset(discord.ui.View):
    def __init__(self,owner): super().__init__(timeout=120); self.owner=owner
    async def interaction_check(self,i):
        if i.user.id==self.owner and admin(i): return True
        await i.response.send_message('Только для администратора сервера.',ephemeral=True); return False
    @discord.ui.button(label='Сбросить',style=discord.ButtonStyle.danger)
    async def confirm(self,i,button):
        con=i.client.db.con
        rows=con.execute("SELECT key FROM v3_config WHERE guild=? AND (key LIKE 'privilege_role_%' OR key LIKE 'voice_rate_%' OR key LIKE 'voice_cap_%' OR key LIKE 'solo_cap_%' OR key LIKE 'afk_cap_%' OR key LIKE 'message_rate_%')",(i.guild_id,)).fetchall()
        with con:
            for row in rows:
                con.execute('DELETE FROM v3_config WHERE guild=? AND key=?',(i.guild_id,row['key']))
                i.client.service._log(i.guild_id,None,'settings',None,row['key'],'','reset',i.user.id,getattr(i,'channel_id',None))
        await i.response.edit_message(content=f'Сброшено настроек: {len(rows)}. Значения снова стандартные.',view=None)
    @discord.ui.button(label='Отмена',style=discord.ButtonStyle.secondary)
    async def cancel(self,i,button): await i.response.edit_message(content='Отменено.',view=None)

class PrivilegesView(discord.ui.View):
    def __init__(self,owner): super().__init__(timeout=600); self.owner=owner
    async def interaction_check(self,i):
        if i.user.id==self.owner and allowed(i,'privileges'): return True
        await i.response.send_message('Недостаточно прав.',ephemeral=True); return False
    @discord.ui.button(label='Выдать',style=discord.ButtonStyle.primary,row=0)
    async def grant(self,i,button):
        async def save(i,user,kind,duration):
            member=i.guild.get_member(int(user))
            if not member or member.bot: raise ValueError('Участник сервера не найден.')
            kind=kind.lower()
            if kind not in ('vip','support','premium'): raise ValueError('Привилегия: vip, support или premium.')
            seconds=duration_seconds(duration or None)
            i.client.capture(i.guild)
            i.client.service.set_privilege(i.guild_id,member.id,kind,None if seconds is None else time.time()+seconds,i.user.id,'panel',getattr(i,'channel_id',None))
            i.client.capture(i.guild)
            return f'{member.mention} — выдана привилегия активности {privilege_label(kind)}.'
        await i.response.send_modal(InputModal('Выдать привилегию',[('Discord ID','ID участника',True),('Привилегия','vip, support или premium',True),('Срок','например 30d; пусто — бессрочно',False)],save,owner=True,defer=True))
    @discord.ui.button(label='Снять',style=discord.ButtonStyle.danger,row=0)
    async def revoke(self,i,button):
        async def save(i,user,reason):
            member=i.guild.get_member(int(user))
            if not member or member.bot: raise ValueError('Участник сервера не найден.')
            current=i.client.service.role(i.guild_id,member.id)
            if current=='normal': return f'У {member.mention} нет привилегий, которые можно было снять.'
            i.client.capture(i.guild)
            i.client.service.set_privilege(i.guild_id,member.id,'normal',None,i.user.id,reason,getattr(i,'channel_id',None))
            i.client.capture(i.guild)
            return f'У {member.mention} привилегия активности {privilege_label(current)} снята.'
        await i.response.send_modal(InputModal('Снять привилегию',[('Discord ID','ID участника',True),('Причина','Пусто — без причины',False)],save,owner=True,defer=True))
    @discord.ui.button(label='Список',style=discord.ButtonStyle.secondary,row=0)
    async def listing(self,i,button):
        rows=i.client.service.privileges(i.guild_id)
        if not rows: return await i.response.edit_message(embed=embed('Обладатели привилегий','Активных привилегий нет.'),view=self)
        lines=[]
        for r in rows:
            expires=f"до <t:{int(r['expires'])}:f> (<t:{int(r['expires'])}:R>)" if r['expires'] else 'бессрочно'
            grantor=f"<@{r['grantor']}>" if r['grantor'] else '—'
            lines.append(f"{user_label(i.guild,r['user'])} · {privilege_label(r['kind'])} · {expires} · выдал {grantor}")
        await i.response.edit_message(embed=embed('Обладатели привилегий','\n'.join(lines)[:3900]),view=self)
    @discord.ui.button(label='Коэффициенты',style=discord.ButtonStyle.secondary,row=0)
    async def rates(self,i,button):
        lines=[f"{privilege_label(kind)}\n{coefficients_text(i.client.service,i.guild_id,kind)}" for kind in ('normal','vip','support','premium')]
        await i.response.edit_message(embed=embed('Коэффициенты активности','\n\n'.join(lines)[:3900]),view=self)
    @discord.ui.button(label='Сброс настроек',style=discord.ButtonStyle.danger,row=1)
    async def reset(self,i,button):
        await i.response.edit_message(embed=embed('Сброс настроек','Вернуть стандартные роли и коэффициенты привилегий?'),view=ConfirmReset(i.user.id))
    @discord.ui.button(label='Назад',style=discord.ButtonStyle.secondary,row=0)
    async def back(self,i,button): await i.response.edit_message(embed=panel_embed(i.user),view=AdminPanel())

class RewardsView(discord.ui.View):
    def __init__(self,owner): super().__init__(timeout=600); self.owner=owner
    async def interaction_check(self,i):
        if i.user.id==self.owner and admin(i): return True
        await i.response.send_message('Только для администратора сервера.',ephemeral=True); return False
    @discord.ui.button(label='Добавить / изменить',style=discord.ButtonStyle.primary,row=0)
    async def change(self,i,button):
        async def save(i,role,threshold,name,duration,remove):
            r=i.guild.get_role(int(role)); value=int(threshold)
            if not r or r.managed or r>=i.guild.me.top_role or r.permissions.administrator or r.permissions.manage_roles: raise ValueError('Роль недоступна или имеет опасные права.')
            if value<0: raise ValueError('Порог должен быть неотрицательным.')
            seconds=duration_seconds(duration or None)
            if remove.lower() not in ('да','нет'): raise ValueError('Снятие: да или нет.')
            with i.client.db.con:
                old=i.client.db.con.execute('SELECT threshold FROM v3_reward WHERE guild=? AND role=?',(i.guild_id,r.id)).fetchone()
                i.client.db.con.execute('INSERT OR REPLACE INTO v3_reward(guild,role,threshold,name,duration,remove_below) VALUES(?,?,?,?,?,?)',(i.guild_id,r.id,value,name,seconds,int(remove.lower()=='да')))
                i.client.service._log(i.guild_id,None,'reward',None,old['threshold'] if old else None,value,f'{name} · роль {r.id}',i.user.id,getattr(i,'channel_id',None))
            return f'Награда {r.name} сохранена.'
        await i.response.send_modal(InputModal('Награда за репутацию',[('ID роли','ID роли Discord',True),('Порог','11000',True),('Название','Название награды',True),('Срок','30d или пусто — постоянно',False),('Снимать ниже порога','да или нет',True)],save,owner=True))
    @discord.ui.button(label='Список',style=discord.ButtonStyle.secondary,row=0)
    async def listing(self,i,button):
        rows=i.client.db.con.execute('SELECT * FROM v3_reward WHERE guild=? ORDER BY threshold',(i.guild_id,)).fetchall()
        text='\n'.join(f"{r['name'] or 'Награда'} · <@&{r['role']}> · от {r['threshold']} · срок {r['duration'] or '∞'} сек." for r in rows)
        await i.response.edit_message(embed=embed('Награды',text[:3900] or 'Награды не настроены.'),view=self)
    @discord.ui.button(label='Удалить',style=discord.ButtonStyle.danger,row=0)
    async def delete(self,i,button):
        async def save(i,role_id):
            role_id=int(role_id)
            with i.client.db.con:
                old=i.client.db.con.execute('SELECT name,threshold FROM v3_reward WHERE guild=? AND role=?',(i.guild_id,role_id)).fetchone()
                if not old: raise ValueError('Награда не найдена.')
                i.client.db.con.execute('DELETE FROM v3_reward WHERE guild=? AND role=?',(i.guild_id,role_id))
                i.client.db.con.execute('DELETE FROM rewards WHERE guild=? AND role=?',(i.guild_id,role_id))
                i.client.service._log(i.guild_id,None,'reward_deleted',None,old['threshold'],None,f"роль {role_id} · {old['name'] or 'без названия'}",i.user.id,getattr(i,'channel_id',None))
            return 'Настройка награды удалена. Роли пользователей сохранены.'
        await i.response.send_modal(InputModal('Удалить награду',[('ID роли','ID роли Discord',True)],save,owner=True))
    @discord.ui.button(label='Назад',style=discord.ButtonStyle.secondary,row=0)
    async def back(self,i,button): await i.response.edit_message(embed=panel_embed(i.user),view=AdminPanel())

class SettingsView(discord.ui.View):
    def __init__(self,owner): super().__init__(timeout=600); self.owner=owner
    async def interaction_check(self,i):
        if i.user.id==self.owner and admin(i): return True
        await i.response.send_message('Только для администратора сервера.',ephemeral=True); return False
    @discord.ui.button(label='Общие',style=discord.ButtonStyle.primary)
    async def general(self,i,button):
        async def save(i,timezone_name,maximum,start):
            from zoneinfo import ZoneInfo,ZoneInfoNotFoundError
            try: ZoneInfo(timezone_name)
            except ZoneInfoNotFoundError: raise ValueError('Неизвестный часовой пояс IANA.')
            maximum=int(maximum); start=int(start)
            if not 350<maximum<=1000000 or not 0<=start<=maximum: raise ValueError('Недопустимый максимум или начальная репутация.')
            for key,value in [('timezone',timezone_name),('max_rep',maximum),('start_rep',start)]: i.client.service.set_config(i.guild_id,key,value,i.user.id,getattr(i,'channel_id',None))
            return 'Общие настройки сохранены.'
        await i.response.send_modal(InputModal('Общие настройки',[('Часовой пояс','Europe/Moscow',True),('Максимум','15000',True),('Начальные очки','10000',True)],save,owner=True))
    @discord.ui.button(label='Голос и лимиты',style=discord.ButtonStyle.primary)
    async def voice(self,i,button):
        async def save(i,role,rate,total,solo,afk):
            role=role.lower()
            if role not in ('normal','vip','support','premium'): raise ValueError('Роль: normal, vip, support или premium.')
            values=[int(rate),int(total),int(solo),int(afk)]
            if any(v<0 or v>1000000 for v in values): raise ValueError('Значения должны быть от 0 до 1000000.')
            i.client.capture(i.guild)
            for prefix,value in zip(('voice_rate','voice_cap','solo_cap','afk_cap'),values): i.client.service.set_config(i.guild_id,f'{prefix}_{role}',value,i.user.id,getattr(i,'channel_id',None))
            return 'Ставка и лимиты роли обновлены. Коэффициенты 100% / 20% / 5% сохраняются.'
        await i.response.send_modal(InputModal('Голос: ставка и лимиты',[('Роль','normal / vip / support / premium',True),('Очков за минуту группы','2',True),('Общий лимит очков','480',True),('Лимит одиночки','96',True),('Лимит системного AFK','24',True)],save,owner=True))
    @discord.ui.button(label='Сообщения',style=discord.ButtonStyle.primary)
    async def messages(self,i,button):
        async def save(i,role,rate,cooldown,cap):
            role=role.lower()
            if role not in ('normal','vip','support','premium'): raise ValueError('Роль: normal, vip, support или premium.')
            rate=int(rate); cooldown=int(cooldown);cap=int(cap)
            if not (0<=rate<=1000000 and 1<=cooldown<=86400 and 0<=cap<=1000000): raise ValueError('Недопустимые значения.')
            for key,value in [(f'message_rate_{role}',rate),('message_cooldown',cooldown),('message_daily_cap',cap)]: i.client.service.set_config(i.guild_id,key,value,i.user.id,getattr(i,'channel_id',None))
            return 'Настройки сообщений сохранены.'
        await i.response.send_modal(InputModal('Текстовая активность',[('Роль','normal / vip / support / premium',True),('Очков за сообщение','5',True),('Интервал в секундах','60',True),('Суточный лимит сообщений','60',True)],save,owner=True))
    @discord.ui.button(label='Исключения',style=discord.ButtonStyle.secondary)
    async def exclusions(self,i,button):
        async def save(i,channels,roles):
            def parse(value):
                parts=[x.strip() for x in value.split(',') if x.strip()]
                if any(not x.isdigit() for x in parts): raise ValueError('Введите ID через запятую.')
                return ','.join(dict.fromkeys(parts))
            channels=parse(channels);roles=parse(roles);i.client.capture(i.guild)
            i.client.service.set_config(i.guild_id,'excluded_channels',channels,i.user.id,getattr(i,'channel_id',None))
            i.client.service.set_config(i.guild_id,'excluded_roles',roles,i.user.id,getattr(i,'channel_id',None))
            i.client.capture(i.guild)
            return 'Исключения обновлены.'
        await i.response.send_modal(InputModal('Исключения',[('ID каналов через запятую','Пусто — нет исключений',False),('ID ролей через запятую','Пусто — нет исключений',False)],save,owner=True))
    @discord.ui.button(label='AFK-канал',style=discord.ButtonStyle.secondary)
    async def afk_channel(self,i,button):
        async def save(i,channels):
            def parse(value):
                parts=[x.strip().strip('<#>') for x in value.split(',') if x.strip()]
                if any(not x.isdigit() for x in parts): raise ValueError('Введите ID каналов через запятую.')
                return ','.join(dict.fromkeys(parts))
            value=parse(channels)
            i.client.capture(i.guild)
            i.client.service.set_config(i.guild_id,'no_points_channels',value,i.user.id,getattr(i,'channel_id',None))
            i.client.capture(i.guild)
            return 'AFK-каналы без начисления сохранены.' if value else 'AFK-каналы без начисления отключены.'
        await i.response.send_modal(InputModal('AFK-канал без начисления',[('ID каналов через запятую','Пусто — начислять как обычно',False)],save,owner=True))
    @discord.ui.button(label='Роли привилегий',style=discord.ButtonStyle.secondary)
    async def privilege_roles(self,i,button):
        async def save(i,kind,role_id):
            kind=kind.lower()
            if kind not in ('vip','support','premium'): raise ValueError('Привилегия: vip, support или premium.')
            role=i.guild.get_role(int(role_id)) if role_id else None
            if role_id and (not role or role.managed or role>=i.guild.me.top_role or role.permissions.administrator or role.permissions.manage_roles): raise ValueError('Роль недоступна или имеет опасные права.')
            i.client.service.set_config(i.guild_id,f'privilege_role_{kind}',role.id if role else 0,i.user.id,getattr(i,'channel_id',None))
            return 'Привязка роли сохранена.'
        await i.response.send_modal(InputModal('Роли привилегий',[('Привилегия','vip / support / premium',True),('ID роли','Пусто — отключить привязку',False)],save,owner=True))
    @discord.ui.button(label='Канал команд',style=discord.ButtonStyle.secondary)
    async def command_channel(self,i,button):
        async def save(i,channel):
            value=(channel or '').strip().strip('<#>')
            if value:
                if not value.isdigit(): raise ValueError('Введите ID канала или оставьте поле пустым.')
                target=i.guild.get_channel(int(value))
                if target is None: raise ValueError('Канал не найден на сервере.')
                value=str(target.id)
            else:
                value='0'
            i.client.service.set_config(i.guild_id,'command_channel',value,i.user.id,getattr(i,'channel_id',None))
            return ('Команды разрешены только в <#%s>.'%value) if value!='0' else 'Ограничение канала снято.'
        await i.response.send_modal(InputModal('Канал для команд',
            [('ID канала','Пусто — разрешить во всех каналах',False)],save,owner=True))
    @discord.ui.button(label='Команды везде',style=discord.ButtonStyle.success)
    async def commands_everywhere(self,i,button):
        current=str(i.client.service.config(i.guild_id,'commands_everywhere','0')).lower() in ('1','true','yes','on','да')
        i.client.service.set_config(i.guild_id,'commands_everywhere','0' if current else '1',i.user.id,getattr(i,'channel_id',None))
        state='выключены' if current else 'включены'
        await i.response.edit_message(embed=embed('Настройки активности',
            f'**Команды везде**\n> Статус: **{state}**\n> Канал команд: '+(
                f'<#{i.client.service.config(i.guild_id,"command_channel","0")}>'
                if str(i.client.service.config(i.guild_id,'command_channel','0'))!='0' else 'не ограничен')),
            view=self)
    @discord.ui.button(label='Админы по ролям',style=discord.ButtonStyle.primary)
    async def role_admins(self,i,button):
        view=RoleAdminsView(i.user.id,i.guild,i.client)
        await i.response.edit_message(embed=view.show(i),view=view)
    @discord.ui.button(label='Назад',style=discord.ButtonStyle.secondary)
    async def back(self,i,button): await i.response.edit_message(embed=panel_embed(i.user),view=AdminPanel())

def panel_embed(user):
    return embed('Панель управления - активностями',
                 'Вход в панель активностями, разработка и настройка активностей.')

class AdminPanel(discord.ui.View):
    def __init__(self): super().__init__(timeout=900)
    async def interaction_check(self,i):
        if admin(i): return True
        await i.response.send_message('Только для администратора сервера.',ephemeral=True); return False
    @discord.ui.button(label='ADMINS',style=discord.ButtonStyle.danger,row=0)
    async def grants(self,i,button):
        await i.response.edit_message(embed=embed('Управление администраторами','Делегирование полномочий, список и даты выдачи.'),view=AdminsView(i.user.id))
    @discord.ui.button(label='ACTIVE COMMANDS',style=discord.ButtonStyle.secondary,row=0)
    async def report_name(self,i,button):
        async def save(i,name):
            if not re.fullmatch(r'[a-z0-9_-]{1,32}',name): raise ValueError('Имя: 1–32 символа, a–z, цифры, _ или -.')
            if name in {'act','actadmin','actived'}: raise ValueError('Это имя занято.')
            old=i.client.service.config(i.guild_id,'report_command','active')
            if name==old: return f'Команда отчёта уже называется /{name}.'
            await i.client.install_report_command(i.guild,name,old)
            i.client.service.set_config(i.guild_id,'report_command',name,i.user.id,getattr(i,'channel_id',None))
            return f'Команда отчёта изменена: /{name}.'
        await i.response.send_modal(InputModal('ACTIVE COMMANDS',
            [('Команда отчёта','Какую команду поставить для отчёта об активности обычных игроков?',True)],
            save,owner=True,defer=True))
    @discord.ui.button(label='Журнал активности',style=discord.ButtonStyle.secondary,row=0)
    async def logs(self,i,button):
        view=LogsView(i.user.id)
        await i.response.edit_message(embed=view.show(i),view=view)
    @discord.ui.button(label='Привилегии',style=discord.ButtonStyle.primary,row=1)
    async def privilege(self,i,button):
        await i.response.edit_message(embed=embed('Управление привилегиями','Выдача, снятие, список обладателей и коэффициенты.'),view=PrivilegesView(i.user.id))
    @discord.ui.button(label='Награды',style=discord.ButtonStyle.primary,row=1)
    async def rewards(self,i,button):
        await i.response.edit_message(embed=embed('Управление наградами','Награды за репутацию, пороги и сроки.'),view=RewardsView(i.user.id))
    @discord.ui.button(label='Настройки',style=discord.ButtonStyle.secondary,row=1)
    async def settings(self,i,button):
        await i.response.edit_message(embed=embed('Настройки активности','Параметры репутации, голоса и антифарма.'),view=SettingsView(i.user.id))
    @discord.ui.button(label='Tickets',style=discord.ButtonStyle.primary,row=2)
    async def tickets(self,i,button):
        view=TicketsView(i.user.id,getattr(i,'guild',None))
        await i.response.edit_message(embed=view.show(i),view=view)

class TopView(discord.ui.View):
    """Живые кнопки панели /act top; состояние своё у каждого вызова."""
    def __init__(self,owner_id,guild,period='week',category='voice',limit=10):
        super().__init__(timeout=900)
        self.owner_id=owner_id; self.guild=guild
        self.period=period; self.category=category; self.limit=limit
        self.message=None
        self._build(); self.sync()
    def _build(self):
        def button(label,row,callback,style=discord.ButtonStyle.secondary):
            item=discord.ui.Button(label=label,style=style,row=row)
            item.callback=callback; self.add_item(item); return item
        self.voice=button('🎙 Голос',0,self._voice)
        self.text=button('💬 Текст',0,self._text)
        self.week=button('Неделя',1,self._week)
        self.month=button('Месяц',1,self._month)
        self.top10=button('ТОП-10',2,self._top10)
        self.top25=button('ТОП-25',2,self._top25)
        self.top50=button('ТОП-50',2,self._top50)
        self.refresh=button('Обновить',3,self._refresh,style=discord.ButtonStyle.success)
    def sync(self):
        primary,secondary=discord.ButtonStyle.primary,discord.ButtonStyle.secondary
        self.voice.style=primary if self.category=='voice' else secondary
        self.text.style=primary if self.category=='text' else secondary
        self.week.style=primary if self.period=='week' else secondary
        self.month.style=primary if self.period=='month' else secondary
        self.top10.style=primary if self.limit==10 else secondary
        self.top25.style=primary if self.limit==25 else secondary
        self.top50.style=primary if self.limit==50 else secondary
        self.refresh.style=discord.ButtonStyle.success
    async def interaction_check(self,it):
        if it.user.id==self.owner_id: return True
        try:
            await it.response.send_message('Эта панель открыта другим участником. Вызовите `/act top` заново.',ephemeral=True)
        except discord.HTTPException: pass
        return False
    async def on_timeout(self):
        for child in self.children: child.disabled=True
        if self.message is not None:
            try: await self.message.edit(view=self)
            except Exception: pass
    async def _apply(self,it,period=None,category=None,limit=None):
        if period is not None: self.period=period
        if category is not None: self.category=category
        if limit is not None: self.limit=limit
        self.sync()
        try:
            await it.response.defer()
        except discord.HTTPException:
            pass
        embed,file=await build_top_panel(it,self)
        await it.edit_original_response(embed=embed,view=self,attachments=[file])
    async def _voice(self,it): await self._apply(it,category='voice')
    async def _text(self,it): await self._apply(it,category='text')
    async def _week(self,it): await self._apply(it,period='week')
    async def _month(self,it): await self._apply(it,period='month')
    async def _top10(self,it): await self._apply(it,limit=10)
    async def _top25(self,it): await self._apply(it,limit=25)
    async def _top50(self,it): await self._apply(it,limit=50)
    async def _refresh(self,it): await self._apply(it)


async def build_top_panel(i,view):
    """Собирает PNG-карточку и embed для текущего состояния панели."""
    svc=i.client.service; guild=view.guild or getattr(i,'guild',None)
    data=svc.top(i.guild_id,view.period,view.category)
    raw=list(data.get(view.category,[]))
    def member_of(uid):
        if guild is None: return None
        getter=getattr(guild,'get_member',None)
        if callable(getter):
            try: return getter(uid)
            except Exception: return None
        for member in getattr(guild,'members',[]) or []:
            if getattr(member,'id',None)==uid: return member
        return None
    entries=[]; known_members=getattr(guild,'members',None) if guild is not None else None
    for row in raw:
        member=member_of(row['user'])
        if member is not None and getattr(member,'bot',False): continue
        if member is not None:
            name=(getattr(member,'display_name',None) or getattr(member,'name',None)
                  or f'Участник {row["user"]}')
        elif known_members:
            name='Пользователь покинул сервер'
        else:
            name=f'Участник {row["user"]}'
        entries.append({'user':row['user'],'name':name,'score':row['score'],'member':member})
    for place,entry in enumerate(entries,1): entry['place']=place

    viewer_entry=next((entry for entry in entries if entry['user']==i.user.id),None)
    viewer=None
    if viewer_entry is not None:
        viewer={'place':viewer_entry['place'],
                'name':(getattr(i.user,'display_name',None) or viewer_entry['name']),
                'score_text':topcard.score_text(view.category,viewer_entry['score'])}
    top_entries=entries[:view.limit]
    extra=[viewer_entry] if viewer_entry is not None and viewer_entry['place']>view.limit else []
    async def avatar_for(entry):
        member=entry['member']
        if member is None and entry['user']==i.user.id: member=i.user
        asset=getattr(member,'display_avatar',None) if member is not None else None
        return await asset_bytes(asset,128)
    icon_asset=getattr(guild,'icon',None) if guild is not None else None
    fetched=await asyncio.gather(asset_bytes(icon_asset,128),*[avatar_for(entry) for entry in top_entries+extra],
                                 return_exceptions=True)
    clean=lambda value: None if isinstance(value,BaseException) else value
    guild_icon=clean(fetched[0]); avatar_list=[clean(value) for value in fetched[1:]]
    row_avatars={entry['user']:avatar for entry,avatar in zip(top_entries+extra,avatar_list)}
    rows=[{'user':entry['user'],'name':entry['name'],'score':entry['score'],
           'score_text':topcard.score_text(view.category,entry['score']),
           'avatar':row_avatars.get(entry['user'])} for entry in top_entries]
    info=data['period']; zone=svc.tz(i.guild_id)
    start=datetime.fromtimestamp(info['start'],timezone.utc).astimezone(zone)
    end=(datetime.fromtimestamp(info['end'],timezone.utc).astimezone(zone)-timedelta(days=1))
    updated=datetime.now(timezone.utc).astimezone(zone)
    awards=TOP_AWARDS[view.period][view.category]
    content=await asyncio.to_thread(topcard.render_top_card,
        guild_name=getattr(guild,'name','') or 'Discord',guild_icon=guild_icon,
        category=view.category,period_type=view.period,period_label=info['label'],
        start=start,end=end,zone=str(zone),rows=rows,viewer=viewer,limit=view.limit,
        awards=awards,updated=updated,participants=len(entries))
    card=discord.Embed(colour=0x5EE7F0 if view.category=='voice' else 0xB57CFF)
    card.set_image(url='attachment://top.png')
    return card,discord.File(io.BytesIO(content),'top.png')


class Act(app_commands.Group):
    def __init__(self): super().__init__(name='act',description='Управление активностью',guild_only=True)
    @app_commands.command(name='give',description='Начислить репутацию')
    async def give(self,i:discord.Interaction,member:discord.Member,amount:app_commands.Range[int,1,1000000]):
        if not await require(i,'give'): return
        if member.bot: return await i.response.send_message('У ботов нет репутации.',ephemeral=True)
        delta,new=i.client.service.change(i.guild_id,member.id,amount,'/act give',i.user.id,channel=getattr(i,'channel_id',None))
        await answer(i,f'Игроку {member.mention} выдано {fmt_int(delta)} очков репутации · итог {fmt_int(new)}.')
    @app_commands.command(name='delete',description='Списать репутацию')
    async def delete(self,i:discord.Interaction,member:discord.Member,amount:app_commands.Range[int,1,1000000]):
        if not await require(i,'delete'): return
        if member.bot: return await i.response.send_message('У ботов нет репутации.',ephemeral=True)
        delta,new=i.client.service.change(i.guild_id,member.id,-amount,'/act delete',i.user.id,channel=getattr(i,'channel_id',None))
        await answer(i,f'У игрока {member.mention} списано {fmt_int(-delta)} очков репутации · итог {fmt_int(new)}.')
    @app_commands.command(name='reset',description='Вернуть базовую репутацию')
    async def reset(self,i:discord.Interaction,member:discord.Member):
        if not await require(i,'reset'): return
        if member.bot: return await i.response.send_message('У ботов нет репутации.',ephemeral=True)
        current=i.client.db.user(i.guild_id,member.id)['rep']; target=int(i.client.service.config(i.guild_id,'start_rep','10000'))
        delta,new=i.client.service.change(i.guild_id,member.id,target-current,'/act reset',i.user.id,channel=getattr(i,'channel_id',None))
        await answer(i,f'Обнуление {member.mention} выполнено · базовые очки {fmt_int(new)} · изменение {delta:+}.')
        if member.id!=i.user.id:
            await give_notice(member,
                              f'**Репутация обнулена**\n'
                              f'> Участник: {member.mention}\n'
                              f'> Стандартные очки: `{fmt_int(new)}`')
    @app_commands.command(name='freeze',description='Заморозить или разморозить репутацию')
    async def freeze(self,i:discord.Interaction,member:discord.Member,duration:str=None):
        if not await require(i,'freeze'): return
        if member.bot: return await i.response.send_message('У ботов нет репутации.',ephemeral=True)
        try: seconds=duration_seconds(duration)
        except ValueError as e: return await i.response.send_message(str(e),ephemeral=True)
        i.client.capture(i.guild)
        result=i.client.service.freeze(i.guild_id,member.id,seconds,i.user.id,'/act freeze',getattr(i,'channel_id',None))
        i.client.capture(i.guild)
        if result:
            row=i.client.db.con.execute('SELECT expires FROM v3_freeze WHERE guild=? AND user=?',(i.guild_id,member.id)).fetchone()
            expires=row['expires'] if row else None
            if expires is None:
                text=f'{member.mention} — активность заморожена бессрочно.'
            else:
                text=(f'{member.mention} — активность заморожена на {format_duration(seconds)}.\n'
                      f'До {msk_time(expires)} · <t:{int(expires)}:R>.')
            await answer(i,text)
        else:
            await answer(i,f'{member.mention} — активность разморожена.')
    @app_commands.command(name='vip',description='Выдать VIP')
    async def vip(self,i:discord.Interaction,member:discord.Member,duration:str=None): await self._priv(i,member,'vip',duration)
    @app_commands.command(name='premium',description='Выдать Premium')
    async def premium(self,i:discord.Interaction,member:discord.Member,duration:str=None): await self._priv(i,member,'premium',duration)
    @app_commands.command(name='support',description='Выдать Support')
    async def support(self,i:discord.Interaction,member:discord.Member,duration:str=None): await self._priv(i,member,'support',duration)
    @app_commands.command(name='unprev',description='Снять привилегию')
    async def unprev(self,i:discord.Interaction,member:discord.Member,reason:str=None): await self._priv(i,member,'normal',None,reason)
    async def _priv(self,i,member,kind,duration,reason=None):
        if not await require(i,'privileges'): return
        if member.bot: return await i.response.send_message('У ботов нет репутации.',ephemeral=True)
        try: seconds=duration_seconds(duration)
        except ValueError as e: return await i.response.send_message(str(e),ephemeral=True)
        previous=i.client.service.role(i.guild_id,member.id)
        if kind=='normal' and previous=='normal':
            return await answer(i,f'У {member.mention} нет привилегий, которые можно было снять.')
        # Подтверждаем взаимодействие сразу: выдача роли и запись в БД не должны упираться в лимит Discord.
        await i.response.defer(ephemeral=True)
        i.client.capture(i.guild)
        i.client.service.set_privilege(i.guild_id,member.id,kind,None if seconds is None else time.time()+seconds,i.user.id,reason or ('/act unprev' if kind=='normal' else f'/act {kind}'),getattr(i,'channel_id',None))
        i.client.capture(i.guild)
        if kind=='normal':
            await answer(i,f'У {member.mention} снята привилегия активности {privilege_label(previous)}.')
        else:
            p=i.client.service.privilege(i.guild_id,member.id)
            expires=p['expires'] if p else None
            text=f'{member.mention} — выдана привилегия активности {privilege_label(kind)}.'
            if expires:
                text+=f'\nДо {msk_time(expires)} · <t:{int(expires)}:R>.'
            else:
                text+='\nСрок: бессрочно.'
            await answer(i,text)
    @app_commands.command(name='previnfo',description='Информация о привилегии')
    async def previnfo(self,i:discord.Interaction,member:discord.Member):
        if not await require(i,'privileges'): return
        i.client.capture(i.guild)
        p=i.client.service.privilege(i.guild_id,member.id)
        if not p: return await answer(i,f'{member.mention} — активных привилегий нет.')
        expires=(f"{msk_time(p['expires'])} · <t:{int(p['expires'])}:R>" if p['expires'] else 'бессрочно')
        grantor=f"<@{p['grantor']}>" if p['grantor'] else '—'
        text=(f'Привилегия {privilege_label(p["kind"])} · {member.mention}\n'
              f'Выдана {msk_time(p["created"])} · выдал {grantor}\n'
              f'Срок: {expires}\n'
              f'Коэффициенты: {coefficients_text(i.client.service,i.guild_id,p["kind"])}')
        await answer(i,text)
    @app_commands.command(name='top',description='Рейтинг активности: голосовой и письменный чат')
    @app_commands.describe(period='Период рейтинга',category='Категория активности',limit='Сколько участников показать')
    @app_commands.choices(
        period=[app_commands.Choice(name='Неделя',value='week'),
                app_commands.Choice(name='Месяц',value='month')],
        category=[app_commands.Choice(name='Голосовой чат',value='voice'),
                  app_commands.Choice(name='Письменный чат',value='text')],
        limit=[app_commands.Choice(name='ТОП-10',value=10),
               app_commands.Choice(name='ТОП-25',value=25),
               app_commands.Choice(name='ТОП-50',value=50)])
    async def top(self,i:discord.Interaction,period:str='week',category:str='voice',limit:int=10):
        period=(period or 'week').strip().lower(); category=(category or 'voice').strip().lower()
        if period not in ('week','month'): return await answer(i,'Период: `week` или `month`.')
        if category not in ('text','voice'): return await answer(i,'Категория: `voice` или `text`.')
        if limit not in (10,25,50): return await answer(i,'Лимит: `10`, `25` или `50`.')
        # На больших базах подсчёт рейтинга может занять больше трёх секунд.
        await i.response.defer(ephemeral=True)
        view=TopView(i.user.id,getattr(i,'guild',None),period,category,limit)
        card,file=await build_top_panel(i,view)
        view.message=await i.followup.send(embed=card,file=file,view=view,ephemeral=True,
                                           allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name='info',description='Недельная статистика')
    async def info(self,i:discord.Interaction,member:discord.Member):
        if not await require(i,'weekly'): return
        svc=i.client.service; zone=svc.tz(i.guild_id); today=datetime.now(timezone.utc).astimezone(zone).date(); monday=today-timedelta(days=today.weekday())
        rows=i.client.db.con.execute('SELECT * FROM v3_daily_stats WHERE guild=? AND user=? AND day>=? AND day<? ORDER BY day',(i.guild_id,member.id,monday.isoformat(),(monday+timedelta(days=7)).isoformat())).fetchall()
        by_day={r['day']:r for r in rows}; lines=[]; total_voice=total_group=total_solo=total_afk=0
        for offset in range(7):
            daydate=monday+timedelta(days=offset); day=daydate.isoformat(); r=by_day.get(day)
            voice=r['voice_seconds'] if r else 0; messages=r['messages'] if r else 0
            lines.append(f"{WEEKDAYS[offset]}, {daydate.day:02d}.{daydate.month:02d} · {messages} сообщений · {format_voice(voice)}")
            if r:
                total_voice+=r['voice_seconds'];total_group+=r['group_seconds'];total_solo+=r['solo_seconds'];total_afk+=r['afk_seconds']
        start=datetime.combine(monday,datetime.min.time(),zone).timestamp(); finish=datetime.combine(monday+timedelta(days=7),datetime.min.time(),zone).timestamp()
        amounts=i.client.db.con.execute("SELECT COALESCE(SUM(CASE WHEN delta>0 THEN delta ELSE 0 END),0),COALESCE(SUM(CASE WHEN delta<0 THEN delta ELSE 0 END),0) FROM v3_log WHERE guild=? AND user=? AND at>=? AND at<? AND delta IS NOT NULL",(i.guild_id,member.id,start,finish)).fetchone()
        details=(f'Итого за неделю · {format_voice(total_voice)}\n'
                 f'Группа {format_voice(total_group)} · одиночный {format_voice(total_solo)} · AFK {format_voice(total_afk)}\n'
                 f'Начислено {fmt_int(amounts[0])} · списано {fmt_int(-amounts[1])} · изменение {amounts[0]+amounts[1]:+}')
        await answer(i,f'Недельная статистика · {member.mention} · {zone}\n'+'─'*20+'\n'+'\n'.join(lines)+'\n'+'─'*20+'\n'+details+'\nДанные за время простоя бота неполные.')

    @app_commands.command(name='logs',description='Приватный журнал активности')
    async def logs(self,i:discord.Interaction):
        if not await require(i,'logs'): return
        view=LogsView(i.user.id)
        await i.response.send_message(embed=view.show(i),view=view,ephemeral=True)
    @app_commands.command(name='list',description='Доступные команды')
    async def listing(self,i:discord.Interaction):
        name=i.client.service.config(i.guild_id,'report_command','active')
        groups=[
            ('РЕПУТАЦИЯ',[('give','`/act give @пользователь N` — начислить очки'),('delete','`/act delete @пользователь N` — списать очки'),('reset','`/act reset @пользователь` — вернуть базовые очки')]),
            ('СТАТИСТИКА',[('weekly','`/act info @пользователь` — недельная статистика'),('report','`/actived @пользователь` — чужой отчёт'),(None,'`/act top [week/month] [voice/text] [10/25/50]` — рейтинг активности')]),
            ('ПРИВИЛЕГИИ',[('privileges','`/act vip @пользователь [срок]` — выдать VIP'),('privileges','`/act premium @пользователь [срок]` — выдать Premium'),('privileges','`/act support @пользователь [срок]` — выдать Support'),('privileges','`/act unprev @пользователь [причина]` — снять привилегию'),('privileges','`/act previnfo @пользователь` — информация о привилегии')]),
            ('УПРАВЛЕНИЕ',[('freeze','`/act freeze @пользователь [30m/2h/7d]` — заморозка'),('logs','`/act logs` — журнал активности')]),
        ]
        lines=[f'Activity Nexoria · команды\nЛичный отчёт — `/{name}`']
        for title,items in groups:
            visible=[text for permission,text in items if permission is None or allowed(i,permission)]
            if visible: lines.append(f'\n• {title}\n'+'\n'.join(visible))
        if admin(i): lines.append('\n• Панель управления — `/actadmin`')
        await answer(i,'\n'.join(lines))

async def send_report(i,member):
    if member.id != i.user.id and not allowed(i,'report'):
        return await i.response.send_message('Недостаточно прав.',ephemeral=True)
    if member.bot: return await i.response.send_message('У ботов нет репутации.',ephemeral=True)
    log.info('Отчёт · %s (%s) → %s (%s) · сервер %s',i.user,i.user.id,member,member.id,i.guild_id)
    await i.response.defer(ephemeral=True)
    i.client.capture(i.guild)
    svc=i.client.service; db=i.client.db; row=db.user(i.guild_id,member.id)
    with db.con: db.con.execute('INSERT INTO v3_report_calls VALUES(?,?,?,?)',(i.guild_id,i.user.id,member.id,time.time()))
    try:
        avatar=await member.display_avatar.replace(size=128,static_format='png').read()
        thresholds=[r[0] for r in db.con.execute('SELECT threshold FROM v3_reward WHERE guild=?',(i.guild_id,)).fetchall()]
        privilege=svc.role(i.guild_id,member.id)
        frozen=svc.frozen(i.guild_id,member.id)
        messages=db.con.execute('SELECT COALESCE(SUM(messages),0) FROM v3_daily_stats WHERE guild=? AND user=?',(i.guild_id,member.id)).fetchone()[0]
        maximum=int(svc.config(i.guild_id,'max_rep','15000'))
        stats=db.con.execute('SELECT record_seconds FROM v3_voice_sessions WHERE guild=? AND user=?',(i.guild_id,member.id)).fetchone()
        record=stats[0] if stats else 0
        privilege=None if privilege=='normal' else privilege
        try:
            content=await asyncio.to_thread(cached_card,member.display_name,row['rep'],tuple(thresholds),avatar,maximum,privilege,frozen,messages,record)
            file=discord.File(io.BytesIO(content),'activity.gif')
        except Exception:
            image=await asyncio.to_thread(render_png,member.display_name,row['rep'],thresholds,avatar,maximum,privilege,frozen,messages,record)
            file=discord.File(image,'activity.png')
        if member.id!=i.user.id:
            await i.followup.send(content=f'Личная статистика · {member.mention}',file=file,
                                  view=ReportView(),ephemeral=True)
        else:
            await i.followup.send(file=file,view=ReportView(),ephemeral=True)
    except (discord.HTTPException, OSError) as e:
        log.exception('Не удалось отправить отчёт для %s',member.id)
        await i.followup.send(f"Репутация: {row['rep']}. Ошибка генерации отчёта: {e}",ephemeral=True)

class V3Cog(commands.Cog):
    def __init__(self,bot): self.bot=bot; bot.tree.add_command(Act())
    @app_commands.command(name='actadmin',description='Вход в панель активностями, разработка и настройка активностей.')
    @app_commands.guild_only()
    async def panel(self,i:discord.Interaction):
        if not admin(i): return await i.response.send_message('Только для администратора сервера.',ephemeral=True)
        log.info('Панель /actadmin · %s (%s) · сервер %s',i.user,i.user.id,i.guild_id)
        await i.response.send_message(embed=panel_embed(i.user),view=AdminPanel(),ephemeral=True)
    @app_commands.command(name='actived',description='Отчёт участника для администратора')
    @app_commands.guild_only()
    async def actived(self,i:discord.Interaction,member:discord.Member): await send_report(i,member)
