from datetime import datetime, timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo import SUPERUSER_ID, fields
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import CalendarCommon

LOGGER = "odoo.addons.investment_portfolio_calendar.models.res_company"


@tagged("post_install", "-at_install")
class TestCalendar(CalendarCommon):

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------
    def test_event(self):
        self._item()
        mails = self.env["mail.mail"].search_count([])
        activities = self.env["mail.activity"].search_count([])
        self.assertEqual(self._sync(), 1)
        event = self._events()
        self.assertRecordValues(event, [{
            "name": "Payment, $ 100", "allday": True, "privacy": "private", "show_as": "free",
            "start_date": self.today + timedelta(days=10), "stop_date": self.today + timedelta(days=10),
            "user_id": self.reader.id, "partner_ids": self.reader.partner_id.ids, "alarm_ids": self.alarm.ids,
            "res_model": "investment.instrument", "res_id": self.instrument.id}])
        # The texts are never read as HTML.
        self.assertIn("&lt;b&gt;Institution", event.description)
        self.assertFalse(event.videocall_location)
        self.assertEqual(event.with_user(self.reader).action_open_calendar_event()["res_id"], self.instrument.id)
        # Neither invitations, nor a meeting activity, nor the amount in the chatter.
        self.assertEqual(self.env["mail.mail"].search_count([]), mails)
        self.assertEqual(self.env["mail.activity"].search_count([]), activities)
        self.assertFalse(event.message_ids.filtered(lambda message: message.body or message.tracking_value_ids))

    def test_sync_twice_changes_nothing(self):
        self._item()
        self._item("two", 20)
        self.company_a.investment_calendar_user_ids = self.reader | self.operator
        self.assertEqual(self._sync(), 4)
        events = self._events()
        self.assertEqual(len(events), 4)
        with patch.object(self.env.registry["calendar.event"], "write") as write, \
                patch.object(self.env.registry["calendar.event"], "create") as create:
            self._sync()
        write.assert_not_called()
        create.assert_not_called()
        self.assertEqual(self._events(), events)

    def test_changes_reach_the_event(self):
        item = self._item()
        self._sync()
        event = self._events()
        mails = self.env["mail.mail"].search_count([])
        item.update(title="Payment, $ 60", date=self.today + timedelta(days=12))
        self._sync()
        self.assertEqual((event.name, event.start_date, event.stop_date), ("Payment, $ 60", *[item["date"]] * 2))
        self.assertEqual(event.start.date(), item["date"])
        item.update(title="Collected, $ 58", is_done=True)
        self._sync()
        self.assertEqual((self._events(), event.name), (event, "Collected, $ 58"))
        self.assertEqual(self.env["mail.mail"].search_count([]), mails)
        self.items.clear()
        self._sync()
        self.assertFalse(event.exists())
        self.assertFalse(self._entries())

    def test_what_is_created(self):
        """Not the past, nor what is already collected, nor beyond a year."""
        for key, days, is_done in (("past", -1, False), ("done", 5, True), ("far", 366, False), ("today", 0, False), ("year", 365, False)):
            self._item(key, days, is_done=is_done)
        self._sync()
        self.assertEqual(self._entries().mapped("key"), ["today", "year"])

    def test_old_events_are_kept(self):
        item = self._item()
        self._sync()
        event = self._events()
        with freeze_time(datetime.combine(item["date"] + timedelta(days=30), datetime.min.time())):
            item.update(title="Collected late", is_done=True)
            self._sync()
            self.assertEqual(event.name, "Collected late")
        with freeze_time(datetime.combine(item["date"] + timedelta(days=400), datetime.min.time())):
            self._sync()
            self.assertTrue(event.exists())

    # ------------------------------------------------------------------
    # What the person does
    # ------------------------------------------------------------------
    def test_deleted_by_the_person(self):
        for index, action in enumerate(("unlink", "action_archive")):
            item = self._item("key%s" % index)
            self._sync()
            entry = self._entries().sudo().filtered(lambda line, key=item["key"]: line.key == key)
            getattr(entry.event_id.with_user(self.reader), action)()
            item["title"] = "Changed"
            self._sync()
            self.assertFalse(entry.event_id.filtered("active"))
            self.assertFalse(self.env["calendar.event"].search([("name", "=", "Changed")]))

    def test_own_alarm(self):
        other, third = self.env.ref("calendar.alarm_notif_1"), self.env.ref("calendar.alarm_mail_1")
        self._item()
        self._item("two", 20)
        self._sync()
        first, second = self._events().sorted("start")
        first.with_user(self.reader).alarm_ids = other
        self.company_a.investment_calendar_alarm_id = third
        self._sync()
        self.assertEqual((first.alarm_ids, second.alarm_ids), (other, third))
        self.company_a.investment_calendar_alarm_id = False
        self._sync()
        self.assertEqual((first.alarm_ids, len(second.alarm_ids)), (other, 0))

    def test_time_of_the_reminder(self):
        """One day before starts at 5:00 in Argentina (UTC-3). It is offered
        until 15:00, or until 12:00 if the database server is in that zone."""
        item = self._item()
        self._sync()
        event = self._events()
        self.assertEqual(event.start, datetime.combine(item["date"], datetime.min.time()) + timedelta(hours=8))
        before = datetime.combine(item["date"] - timedelta(days=1), datetime.min.time())
        for hours, is_offered in ((7, False), (9, True), (14, True), (19, False)):
            with freeze_time(before + timedelta(hours=hours)):
                found = [alert for alert in self.env["calendar.alarm_manager"].with_user(self.reader).get_next_notif()
                         if alert["event_id"] == event.id]
                self.assertEqual(bool(found), is_offered, hours)
                if found:
                    self.assertEqual(found[0]["notify_at"], fields.Datetime.to_string(before + timedelta(hours=8)))

    def test_email_reminder(self):
        """Odoo sends it, and only to the owner of the event."""
        self.company_a.write({
            "investment_calendar_user_ids": [Command.set((self.reader | self.operator).ids)],
            "investment_calendar_alarm_id": self.env.ref("calendar.alarm_mail_1").id})
        (self.reader | self.operator).mapped("partner_id").write({"email": "someone@example.com"})
        item = self._item()
        self._sync()
        self._events(self.operator).unlink()
        self.env.flush_all()
        self.env.invalidate_all()
        event, alarm = self._events(self.reader), self.env.ref("calendar.alarm_mail_1")
        self.assertEqual((event.alarm_ids, event.attendee_ids.partner_id), (alarm, self.reader.partner_id))
        messages = event.message_ids
        last = event.start - timedelta(minutes=alarm.duration_minutes + 5)
        with freeze_time(last + timedelta(minutes=10)):
            # As the scheduled action of Odoo does.
            self.env["calendar.alarm_manager"].with_user(SUPERUSER_ID).with_context(lastcall=last)._send_reminder()
        message = self.env["mail.message"].sudo().search([("model", "=", "calendar.event"), ("res_id", "=", event.id)]) - messages
        self.assertEqual(message.partner_ids, self.reader.partner_id)
        self.assertEqual(message.notification_ids.res_partner_id, self.reader.partner_id)
        self.assertIn(item["title"], message.subject)

    # ------------------------------------------------------------------
    # People and companies
    # ------------------------------------------------------------------
    def test_person_removed(self):
        self._item()
        self.company_a.investment_calendar_user_ids = self.reader | self.operator
        self._sync()
        removed, kept = self._events(self.reader), self._events(self.operator)
        self.company_a.investment_calendar_user_ids = self.operator
        self._sync()
        self.assertFalse(removed.exists())
        self.assertTrue(kept.exists())

    def test_person_without_access(self):
        self._item()
        for vals in ({"group_ids": [Command.set(self.env.ref("base.group_user").ids)]}, {"active": False}):
            with self.env.cr.savepoint() as savepoint:
                self._sync()
                event = self._events()
                self.reader.write(vals)
                self.env["res.company"]._cron_sync_investment_calendar()
                self.assertFalse(event.exists())
                savepoint.rollback()

    def test_who_can_be_chosen(self):
        other = self.env["res.users"].create({
            "name": "Other company", "login": "calendar_other", "company_id": self.company_b.id,
            "company_ids": [Command.set(self.company_b.ids)],
            "group_ids": [Command.link(self.env.ref("investment_portfolio.group_investment_reader").id)]})
        for user in (self.plain_user, other):
            with self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.company_a.investment_calendar_user_ids = self.reader | user

    def test_companies(self):
        self.reader.company_ids |= self.company_b
        self.company_b.investment_calendar_user_ids = self.reader
        self._item()
        self._item(company=self.company_b, title="Payment B")
        self.env["res.company"]._cron_sync_investment_calendar()
        entries = self._entries(self.reader)
        self.assertEqual(entries.company_id, self.company_a | self.company_b)
        for entry in entries.sudo():
            self.assertIn("Company: %s" % entry.company_id.name, entry.event_id.description)
        self.company_b.investment_calendar_user_ids = False
        self.env["res.company"]._cron_sync_investment_calendar()
        self.assertEqual(self._entries(self.reader).company_id, self.company_a)

    def test_one_error_does_not_stop_the_others(self):
        self._item()
        self.company_a.investment_calendar_user_ids = self.reader | self.operator
        Company = self.env.registry["res.company"]
        original = Company._sync_investment_calendar_user

        def _sync_user(company, user, *args):
            if user == self.reader:
                raise UserError("Broken")
            return original(company, user, *args)

        with patch.object(Company, "_sync_investment_calendar_user", _sync_user), mute_logger(LOGGER):
            self._sync()
        self.assertEqual(self._entries().user_id, self.operator)

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    def _settings(self, **vals):
        return self.env["investment.settings"].with_user(self.users["admin"]).create(vals)

    def test_settings(self):
        self._item()
        for users in (self.reader | self.operator, self.operator, self.env["res.users"]):
            settings = self._settings(calendar_user_ids=[Command.set(users.ids)], calendar_alarm_id=self.alarm.id)
            settings.execute()
            self.assertEqual(self.company_a.investment_calendar_user_ids, users)
            self.assertEqual(self._entries().user_id, users)
            self.assertEqual(self._settings().calendar_user_ids, users)
        with self.assertRaisesRegex(UserError, "Choose the people"):
            self._settings().action_sync_calendar()

    def test_update_now(self):
        self._item()
        action = self._settings().action_sync_calendar()
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(len(self._events()), 1)

    # ------------------------------------------------------------------
    # With the asset modules
    # ------------------------------------------------------------------
    def test_with_the_asset_modules(self):
        if not {"investment.term.deposit", "investment.bond.collection"} <= set(self.env.registry):
            self.skipTest("The asset modules are not installed")
        self._setup_operations()
        for xmlid in ("investment_term_deposit.instrument_type_term_deposit", "investment_bond.instrument_type_sovereign"):
            self.env.ref(xmlid).with_company(self.company_a).product_id = self.asset_products[self.company_a]
        day = self.today
        deposit = self.env["investment.term.deposit"].create({
            "account_id": self.broker_account.id, "currency_id": self.company_a.currency_id.id, "capital": 1000000,
            "nominal_rate": 36.5, "start_date": day - timedelta(days=5), "term_days": 30})
        deposit.action_constitute()
        bond = self.env["investment.instrument"].create({
            "name": "Bond", "ticker": "CAL1", "type_id": self.env.ref("investment_bond.instrument_type_sovereign").id,
            "currency_id": self.company_a.currency_id.id, "payment_ids": [
                Command.create({"payment_date": day + timedelta(days=days), "income_amount": 2, "amortization_amount": 50})
                for days in (40, 200)]})
        self._operation("buy", 100000, 62, instrument_id=bond.id, trade_date=day - timedelta(days=5))
        activities = self.env["mail.activity"].search_count([])
        self.use_items = False
        self._sync()
        events = self._events().sorted("start")
        self.assertEqual([(event.start_date - day).days for event in events], [25, 40, 200])
        self.assertEqual(events.mapped("res_model"), ["investment.term.deposit", *["investment.instrument"] * 2])
        self.assertEqual(self.env["mail.activity"].search_count([]), activities)
        # Another payment date is another due date: its event is a new one.
        bond.payment_ids.sorted("payment_date")[1].payment_date = day + timedelta(days=210)
        self._sync()
        self.assertFalse(events[2].exists())
        self.assertEqual([(event.start_date - day).days for event in self._events().sorted("start")], [25, 40, 210])
        events = self._events().sorted("start")
        # Half of the nominals: the amounts are corrected. All: the events go.
        self._operation("sell", 50000, 62, instrument_id=bond.id, trade_date=day)
        self._sync()
        self.assertIn("26,000", events[1].name.replace(".", ",").replace("\N{NO-BREAK SPACE}", ","))
        self._operation("sell", 50000, 62, instrument_id=bond.id, trade_date=day)
        self._sync()
        self.assertEqual(events.exists(), events[0])
