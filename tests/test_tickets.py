import tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock

try:
    import discord, bot, v3_ui
except ImportError:  # pragma: no cover
    discord = None


def make_permissions(**overrides):
    base = dict(view_channel=True, send_messages=True, embed_links=True, read_message_history=True,
                administrator=False, manage_messages=False, moderate_members=False,
                kick_members=False, ban_members=False, manage_roles=False, manage_guild=False,
                manage_channels=False, mention_everyone=False)
    base.update(overrides)
    return Obj(**base)


def make_response(initial_done=False):
    state = {'done': initial_done}

    async def defer(**kwargs): state['done'] = True
    async def send_message(*args, **kwargs): state['done'] = True
    response = Obj(defer=AsyncMock(side_effect=defer), send_message=AsyncMock(side_effect=send_message),
                   is_done=lambda: state['done'], edit_message=AsyncMock())
    return response, state


def forbidden():
    return discord.Forbidden(Obj(status=403, reason='Forbidden'), 'closed')


@unittest.skipUnless(discord is not None, 'discord.py not installed')
class TicketServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.oldbase = bot.BASE; bot.BASE = Path(self.tmp.name)
        self.client = bot.ActiveBot(); self.svc = self.client.service

    def tearDown(self):
        self.client.db.con.close(); bot.BASE = self.oldbase; self.tmp.cleanup()

    def test_ticket_lifecycle_is_persistent_and_history_is_saved(self):
        ticket = self.svc.create_ticket(123, 88, 'alice', 'Alice', 'Не работает команда /active')
        self.assertEqual(ticket['status'], 'new')
        self.assertEqual(v3_ui.ticket_number(ticket['id']), f'#T-{ticket["id"]:06d}')
        self.svc.attach_ticket_message(123, ticket['id'], 555, 900)
        self.assertEqual(self.svc.ticket(123, ticket['id'])['status'], 'pending')
        self.assertIsNone(self.svc.ticket(999, ticket['id']))
        self.assertTrue(self.svc.complete_ticket(123, ticket['id'], 77, 'Admin', 'answer', 'Ответ'))
        self.assertFalse(self.svc.complete_ticket(123, ticket['id'], 78, 'Other', 'reject', 'Причина'))
        self.svc.set_ticket_delivery(123, ticket['id'], True, '', 77)
        done = self.svc.ticket(123, ticket['id'])
        self.assertEqual((done['status'], done['response'], done['admin'], done['delivered']),
                         ('answered', 'Ответ', 77, 1))
        actions = [event['action'] for event in self.svc.ticket_events(ticket['id'])]
        self.assertEqual(actions, ['created', 'sent', 'answer', 'delivery'])
        self.assertEqual(self.svc.open_ticket_ids(), [])
        reopened = self.client.service.ticket(123, ticket['id'])
        self.assertEqual(reopened['response'], 'Ответ')

    def test_empty_and_too_long_text_is_rejected(self):
        with self.assertRaises(ValueError): self.svc.create_ticket(123, 88, 'a', 'A', '   ')
        with self.assertRaises(ValueError): self.svc.create_ticket(123, 88, 'a', 'A', 'x' * 2001)
        with self.assertRaises(ValueError): self.svc.complete_ticket(123, 1, 77, 'Admin', 'reject', ' ')
        self.assertEqual(self.svc.list_tickets(123), [])


@unittest.skipUnless(discord is not None, 'discord.py not installed')
class TicketFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.oldbase = bot.BASE; bot.BASE = Path(self.tmp.name)
        self.client = bot.ActiveBot(); self.svc = self.client.service
        self.message = Obj(id=900, edit=AsyncMock())
        self.perm = make_permissions()
        self.channel = self.make_channel(555, 'support', '<#555>')
        self.channel.send = AsyncMock(return_value=self.message)
        self.guild = self.make_guild([self.channel])
        self.user = Obj(id=88, name='alice', display_name='Alice', bot=False,
                        guild_permissions=make_permissions(), send=AsyncMock())
        self.svc.set_config(123, 'ticket_channel', '555', 999)

    async def asyncTearDown(self):
        self.client.db.con.close(); bot.BASE = self.oldbase; self.tmp.cleanup()

    def make_channel(self, cid, name, mention, permissions=None):
        channel = Obj(id=cid, name=name, mention=mention, send=AsyncMock(),
                      fetch_message=AsyncMock())
        channel.perm = permissions or self.perm
        channel.permissions_for = lambda member: channel.perm
        return channel

    def make_guild(self, channels, me=None):
        lookup = {channel.id: channel for channel in channels}
        guild = Obj(id=123, name='Nexoria', text_channels=channels, get_channel=lookup.get,
                    get_member=lambda uid: None, me=me or Obj(id=999, bot=True))
        return guild

    def make_interaction(self, user=None, guild=None, client=None):
        response, state = make_response()
        user = user or self.user
        guild = guild or self.guild
        return Obj(user=user, guild=guild, guild_id=123, client=client or self.client, response=response,
                   followup=Obj(send=AsyncMock()), channel_id=55,
                   message=Obj(edit=AsyncMock()))

    def make_admin(self, administrator=True, **permission_overrides):
        perms = make_permissions(administrator=administrator, **permission_overrides)
        return Obj(id=77, name='admin', display_name='Admin', bot=False, guild_permissions=perms,
                   send=AsyncMock())

    async def test_report_view_has_ticket_button_and_does_not_touch_report(self):
        view = v3_ui.ReportView()
        self.assertEqual([child.label for child in view.children], ['Баги / Вопросы'])
        button = view.children[0]
        # Канал не настроен — понятный отказ, модальное окно не открывается.
        self.svc.set_config(123, 'ticket_channel', '0', 999)
        denied = self.make_interaction()
        denied.response.send_modal = AsyncMock()
        await button.callback(denied)
        self.assertIn('временно недоступен', denied.response.send_message.await_args.args[0])
        self.assertTrue(denied.response.send_message.await_args.kwargs['ephemeral'])
        denied.response.send_modal.assert_not_awaited()
        denied.message.edit.assert_not_awaited()
        # Канал настроен — открывается форма создания, сообщение отчёта не меняется.
        self.svc.set_config(123, 'ticket_channel', '555', 999)
        allowed = self.make_interaction()
        allowed.response.send_modal = AsyncMock()
        await button.callback(allowed)
        modal = allowed.response.send_modal.await_args.args[0]
        self.assertIsInstance(modal, v3_ui.TicketCreateModal)
        self.assertEqual(modal.title, 'Баги / Вопросы')
        allowed.message.edit.assert_not_awaited()

    async def test_submit_creates_card_sends_dm_and_saves_delivery(self):
        interaction = self.make_interaction()
        await v3_ui.submit_ticket(interaction, 'Ошибка в отчёте: не считается голос')
        ticket = self.svc.list_tickets(123)[0]
        self.assertEqual((ticket['status'], ticket['channel'], ticket['message']), ('pending', 555, 900))
        self.assertEqual((ticket['notified'], ticket['user'], ticket['username']), (1, 88, 'alice'))
        interaction.response.defer.assert_awaited_once()
        # Карточка в канале поддержки.
        sent = self.channel.send.await_args.kwargs
        embed = sent['embed']; view = sent['view']
        self.assertIn('НОВОЕ ОБРАЩЕНИЕ', embed.title)
        fields = {field.name: field.value for field in embed.fields}
        self.assertEqual(fields['Номер тикета'], f'**#T-{ticket["id"]:06d}**')
        self.assertEqual(fields['Статус'], 'Ожидает рассмотрения')
        self.assertEqual(fields['Тип обращения'], 'Баг / Вопрос')
        self.assertIn('Alice (@alice)', fields['Пользователь']); self.assertIn('ID: `88`', fields['Пользователь'])
        self.assertIn('Ошибка в отчёте: не считается голос', fields['Обращение'])
        self.assertIn('```', fields['Обращение'])
        self.assertRegex(fields['Дата создания'], r'^\d\d\.\d\d\.\d{4}, \d\d:\d\d$')
        self.assertIsInstance(view, v3_ui.TicketActionsView)
        self.assertEqual([(c.label, c.style) for c in view.children],
                         [('Ответить', discord.ButtonStyle.success), ('Отказать', discord.ButtonStyle.danger)])
        self.assertTrue(all(c.custom_id.startswith('ticket:') for c in view.children))
        # Личное подтверждение пользователю.
        dm = self.user.send.await_args.args[0]
        self.assertIn('Ваше обращение успешно зарегистрировано', dm)
        self.assertIn(f'#T-{ticket["id"]:06d}', dm)
        self.assertIsInstance(self.user.send.await_args.kwargs['allowed_mentions'], discord.AllowedMentions)
        # Карточка обновлена статусом уведомления, пользователь получил эфемерный ответ.
        edited = self.message.edit.await_args.kwargs
        self.assertEqual({f.name: f.value for f in edited['embed'].fields}['Уведомление о регистрации'], 'Доставлено')
        reply = interaction.followup.send.await_args
        self.assertIn(f'#T-{ticket["id"]:06d}', reply.args[0]); self.assertTrue(reply.kwargs['ephemeral'])

    async def test_closed_dm_is_reported_and_ticket_still_saved(self):
        self.user.send.side_effect = forbidden()
        interaction = self.make_interaction()
        await v3_ui.submit_ticket(interaction, 'Вопрос по привилегиям')
        ticket = self.svc.list_tickets(123)[0]
        self.assertEqual((ticket['status'], ticket['notified']), ('pending', 0))
        self.assertIn('закрыты', ticket['notify_error'])
        fields = {f.name: f.value for f in self.message.edit.await_args.kwargs['embed'].fields}
        self.assertIn('Не доставлено', fields['Уведомление о регистрации'])
        reply = interaction.followup.send.await_args.args[0]
        self.assertIn('Не удалось отправить подтверждение', reply)
        self.assertNotIn('Ваше обращение успешно зарегистрировано', reply)

    async def test_missing_or_broken_channel_does_not_confirm_success(self):
        self.svc.set_config(123, 'ticket_channel', '0', 999)
        interaction = self.make_interaction()
        await v3_ui.submit_ticket(interaction, 'Баг без канала')
        ticket = self.svc.list_tickets(123)[0]
        self.assertEqual((ticket['status'], ticket['notified']), ('new', 0))
        self.assertIn('не настроен', ticket['delivery_error'])
        self.channel.send.assert_not_awaited(); self.user.send.assert_not_awaited()
        reply = interaction.followup.send.await_args.args[0]
        self.assertIn('временно недоступен', reply)
        self.assertNotIn('зарегистрировано', reply.lower())
        # Канал есть, но бот не может писать.
        self.channel.perm = make_permissions(send_messages=False)
        self.svc.set_config(123, 'ticket_channel', '555', 999)
        second = self.make_interaction()
        await v3_ui.submit_ticket(second, 'Баг без прав')
        ticket = self.svc.list_tickets(123)[0]
        self.assertEqual(ticket['status'], 'new'); self.assertIn('нет прав', ticket['delivery_error'])
        self.channel.send.assert_not_awaited(); self.user.send.assert_not_awaited()
        self.assertIn('временно недоступен', second.followup.send.await_args.args[0])

    async def create_pending_ticket(self, text='Текст обращения'):
        ticket = self.svc.create_ticket(123, 88, 'alice', 'Alice', text)
        self.svc.attach_ticket_message(123, ticket['id'], 555, 900)
        return self.svc.set_ticket_notified(123, ticket['id'], True, '')

    async def test_admin_answer_sends_dm_updates_card_and_blocks_repeat(self):
        ticket = await self.create_pending_ticket('Проблема с /act top')
        self.user.send.reset_mock()
        self.client.get_user = lambda uid: self.user if uid == 88 else None
        admin = self.make_admin()
        interaction = self.make_interaction(user=admin)
        await v3_ui.handle_ticket_decision(interaction, ticket['id'], v3_ui.TICKET_ANSWER,
                                           'Исправлено, проверьте ещё раз', message=interaction.message)
        done = self.svc.ticket(123, ticket['id'])
        self.assertEqual((done['status'], done['response'], done['delivered'], done['admin']),
                         ('answered', 'Исправлено, проверьте ещё раз', 1, 77))
        dm = self.user.send.await_args.args[0]
        self.assertIn('Администратор ответил на ваш тикет', dm)
        self.assertIn('Исправлено, проверьте ещё раз', dm)
        edited = interaction.message.edit.await_args.kwargs
        fields = {f.name: f.value for f in edited['embed'].fields}
        self.assertEqual(fields['Статус'], 'Отвечен')
        self.assertEqual(fields['Ответ администратора'], '```\nИсправлено, проверьте ещё раз\n```')
        self.assertEqual(fields['Доставка ответа'], 'Доставлено')
        self.assertIsNone(edited['view'])
        self.assertTrue(interaction.followup.send.await_args.kwargs['ephemeral'])
        self.assertIn('личные сообщения', interaction.followup.send.await_args.args[0])
        # Повторная попытка обработки не отправляет второе сообщение и не меняет тикет.
        second = self.make_interaction(user=admin)
        calls = self.user.send.await_count
        await v3_ui.handle_ticket_decision(second, ticket['id'], v3_ui.TICKET_REJECT,
                                           'Другая причина', message=second.message)
        self.assertEqual(self.user.send.await_count, calls)
        self.assertEqual(self.svc.ticket(123, ticket['id'])['status'], 'answered')
        self.assertIn('уже обработан', second.response.send_message.await_args.args[0])

    async def test_admin_reject_requires_reason_and_reports_failed_dm(self):
        ticket = await self.create_pending_ticket()
        self.client.get_user = lambda uid: self.user
        admin = self.make_admin()
        bad = self.make_interaction(user=admin)
        await v3_ui.handle_ticket_decision(bad, ticket['id'], v3_ui.TICKET_REJECT, '   ',
                                           message=bad.message)
        self.assertEqual(self.svc.ticket(123, ticket['id'])['status'], 'pending')
        self.assertIn('Причина отказа обязательна', bad.response.send_message.await_args.args[0])
        self.user.send.assert_not_awaited()
        self.message.edit.assert_not_awaited()
        # Причина введена, но личные сообщения пользователя закрыты.
        self.user.send.side_effect = forbidden()
        good = self.make_interaction(user=admin)
        await v3_ui.handle_ticket_decision(good, ticket['id'], v3_ui.TICKET_REJECT,
                                           'Это не является ошибкой', message=good.message)
        done = self.svc.ticket(123, ticket['id'])
        self.assertEqual((done['status'], done['reason'], done['delivered']), ('rejected', 'Это не является ошибкой', 0))
        dm = self.user.send.await_args.args[0]
        self.assertIn('принято решение об отказе', dm); self.assertIn('Это не является ошибкой', dm)
        fields = {f.name: f.value for f in good.message.edit.await_args.kwargs['embed'].fields}
        self.assertEqual(fields['Статус'], 'Отклонён')
        self.assertIn('Не доставлено', fields['Доставка решения'])
        self.assertNotIn('Доставлено:', fields['Доставка решения'])
        reply = good.followup.send.await_args.args[0]
        self.assertIn('не удалась', reply)
        self.assertNotIn('Причина отправлена пользователю', reply)

    async def test_regular_user_cannot_process_ticket_even_bypassing_buttons(self):
        ticket = await self.create_pending_ticket()
        self.client.get_user = lambda uid: self.user
        regular = Obj(id=88, name='alice', display_name='Alice', bot=False,
                      guild_permissions=make_permissions(), send=AsyncMock())
        interaction = self.make_interaction(user=regular)
        await v3_ui.handle_ticket_decision(interaction, ticket['id'], v3_ui.TICKET_ANSWER,
                                           'Попытка', message=interaction.message)
        self.assertEqual(self.svc.ticket(123, ticket['id'])['status'], 'pending')
        self.user.send.assert_not_awaited(); interaction.message.edit.assert_not_awaited()
        self.assertIn('Недостаточно прав', interaction.response.send_message.await_args.args[0])
        view = v3_ui.TicketActionsView(ticket['id'])
        denied = self.make_interaction(user=regular)
        self.assertFalse(await view.interaction_check(denied))
        self.assertTrue(denied.response.send_message.await_args.kwargs['ephemeral'])
        # Делегированное право tickets открывает доступ, как и права модератора.
        self.svc.grant(123, 88, 'tickets', 77)
        self.assertTrue(await view.interaction_check(self.make_interaction(user=regular)))
        self.svc.grant(123, 88, 'tickets', 77, False)
        moderator = Obj(id=89, name='mod', display_name='Mod', bot=False,
                        guild_permissions=make_permissions(manage_messages=True))
        self.assertTrue(await view.interaction_check(self.make_interaction(user=moderator)))

    async def test_ticket_view_buttons_open_modals_only_for_pending_ticket(self):
        ticket = await self.create_pending_ticket()
        admin = self.make_admin()
        view = v3_ui.TicketActionsView(ticket['id'])
        self.assertTrue(await view.interaction_check(self.make_interaction(user=admin)))
        interaction = self.make_interaction(user=admin)
        interaction.response.send_modal = AsyncMock()
        await view.answer_button.callback(interaction)
        modal = interaction.response.send_modal.await_args.args[0]
        self.assertIsInstance(modal, v3_ui.TicketDecisionModal)
        self.assertEqual(modal.action, v3_ui.TICKET_ANSWER)
        self.assertIs(modal.message, interaction.message)
        # Модальное окно передаёт введённый текст в обработку.
        self.client.get_user = lambda uid: self.user
        modal.text_input._value = 'Ответ через форму'
        submit = self.make_interaction(user=admin)
        submit.response = Obj(defer=AsyncMock(), send_message=AsyncMock(), is_done=lambda: False)
        await modal.on_submit(submit)
        self.assertEqual(self.svc.ticket(123, ticket['id'])['response'], 'Ответ через форму')
        # После закрытия кнопка не открывает форму повторно.
        late = self.make_interaction(user=admin)
        late.response.send_modal = AsyncMock()
        await view.answer_button.callback(late)
        late.response.send_modal.assert_not_awaited()
        self.assertIn('уже обработан', late.response.send_message.await_args.args[0])
        interaction.message.edit.assert_awaited()
        late.message.edit.assert_awaited()

    async def test_race_between_admins_does_not_duplicate_answer(self):
        ticket = await self.create_pending_ticket()
        self.client.get_user = lambda uid: self.user
        admin = self.make_admin()
        interaction = self.make_interaction(user=admin)
        original = self.svc.complete_ticket
        def racing(*args, **kwargs):
            original(*args, **kwargs)  # другой администратор успел завершить тикет
            return False
        self.svc.complete_ticket = racing
        await v3_ui.handle_ticket_decision(interaction, ticket['id'], v3_ui.TICKET_ANSWER,
                                           'Запоздалый ответ', message=interaction.message)
        self.assertIn('уже обработан другим администратором', interaction.followup.send.await_args.args[0])
        self.assertIn('Повторная обработка не выполнена', interaction.followup.send.await_args.args[0])
        self.assertEqual(self.svc.ticket(123, ticket['id'])['status'], 'answered')
        self.user.send.assert_not_awaited()
        late = self.make_interaction(user=admin)
        await v3_ui.handle_ticket_decision(late, ticket['id'], v3_ui.TICKET_REJECT,
                                           'Запоздалый отказ', message=late.message)
        self.assertEqual(self.svc.ticket(123, ticket['id'])['response'], 'Запоздалый ответ')
        self.assertIn('уже обработан', late.response.send_message.await_args.args[0])
        self.user.send.assert_not_awaited()

    async def test_ticket_text_is_safe_and_long_text_is_split(self):
        raw = ('```python\nprint(1)\n```\n@everyone **жирный** ' + 'а' * 1500)
        embed = v3_ui.ticket_card_embed(self.svc, self.guild, {
            'id': 7, 'guild': 123, 'user': 88, 'username': 'evil', 'display_name': 'Name',
            'text': raw, 'status': 'pending', 'created': 0, 'notified': 1, 'notify_error': ''})
        chunks = [f for f in embed.fields if f.name.startswith('Обращение')]
        self.assertEqual(len(chunks), 2)
        self.assertTrue(all(len(f.value) <= 1024 for f in embed.fields))
        combined = ''.join(f.value for f in chunks)
        self.assertIn('print(1)', combined); self.assertIn('@everyone **жирный**', combined)
        self.assertNotIn('```python', combined)
        self.assertLessEqual(len(embed), 6000)

    async def test_tickets_settings_tab_saves_valid_channel_and_validates_rights(self):
        second = self.make_channel(556, 'other', '<#556>')
        guild = self.make_guild([self.channel, second])
        admin = self.make_admin()
        interaction = self.make_interaction(user=admin, guild=guild)
        view = v3_ui.TicketsView(77, guild)
        self.assertEqual([child.label for child in view.children if hasattr(child, 'label')],
                         ['Изменить канал', 'Отключить приём тикетов', 'Назад'])
        self.assertIn('Настройка канала', view.show(interaction).description)
        # Выбор канала из списка сохраняет настройку и обновляет панель.
        import importlib
        select_module = importlib.import_module('discord.ui.select')
        token = select_module.selected_values.set({view.channel_select.custom_id: ['556']})
        try:
            await view.channel_select.callback(interaction)
        finally:
            select_module.selected_values.reset(token)
        self.assertEqual(self.svc.config(123, 'ticket_channel', '0'), '556')
        self.assertIn('<#556>', view.show(interaction).fields[0].value)
        interaction.response.edit_message.assert_awaited()
        # Канал без прав бота выбрать нельзя.
        bad_channel = self.make_channel(557, 'closed', '<#557>', make_permissions(send_messages=False))
        bad_guild = self.make_guild([bad_channel])
        with self.assertRaises(ValueError):
            view.change_channel(self.make_interaction(user=admin, guild=bad_guild), '557')
        self.assertEqual(self.svc.config(123, 'ticket_channel', '0'), '556')
        # Отключение приёма тикетов.
        disable = next(child for child in view.children if getattr(child, 'label', '') == 'Отключить приём тикетов')
        off = self.make_interaction(user=admin, guild=guild)
        await disable.callback(off)
        self.assertEqual(self.svc.config(123, 'ticket_channel', '0'), '0')
        self.assertIn('Не настроен', view.show(off).fields[0].value)
        # Чужая панель недоступна.
        foreign = self.make_interaction(user=Obj(id=5, guild_permissions=make_permissions()), guild=guild)
        self.assertFalse(await view.interaction_check(foreign))
        # Вкладка Tickets присутствует в /actadmin и открывает настройки.
        panel = v3_ui.AdminPanel()
        self.assertEqual(len(panel.children), 7)
        ticket_button = next(child for child in panel.children if child.label == 'Tickets')
        self.assertEqual(ticket_button.style, discord.ButtonStyle.primary)
        panel_interaction = self.make_interaction(user=admin, guild=guild)
        await ticket_button.callback(panel_interaction)
        opened = panel_interaction.response.edit_message.await_args.kwargs
        self.assertIsInstance(opened['view'], v3_ui.TicketsView)
