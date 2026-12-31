from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.fields import Command

from odoo.addons.investment_portfolio.tests.common import InvestmentCommon


class CalendarCommon(InvestmentCommon):
    """The due dates are invented: each asset module tests its own."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.context_today(cls.env.user)
        cls.reader, cls.operator = cls.users["reader"], cls.users["operator"]
        cls.alarm = cls.env.ref("calendar.alarm_notif_5")
        cls.items = {}
        (cls.company_a | cls.company_b).write({
            "investment_calendar_user_ids": [Command.clear()], "investment_calendar_alarm_id": cls.alarm.id})
        cls.company_a.investment_calendar_user_ids = cls.reader

    def setUp(self):
        super().setUp()
        items = self.items = {}
        self.use_items = True
        original = self.env.registry["res.company"]._get_investment_due_dates

        def _get_due_dates(company, start, end):
            if not self.use_items:
                return original(company, start, end)
            return [item for item in items.get(company.id, []) if start <= item["date"] <= end]

        patcher = patch.object(self.env.registry["res.company"], "_get_investment_due_dates", _get_due_dates)
        self.startPatcher(patcher)

    def _item(self, key="one", days=10, title="Payment, $ 100", company=None, **vals):
        item = {
            "key": key, "record": self.instrument, "date": self.today + timedelta(days=days), "title": title,
            "lines": ["Nominals: 1", "<b>Institution</b>"], "is_done": False, **vals}
        self.items.setdefault((company or self.company_a).id, []).append(item)
        return item

    def _sync(self, company=None):
        count = (company or self.company_a)._sync_investment_calendar()
        self.env.flush_all()
        self.env.invalidate_all()
        return count

    def _entries(self, user=None):
        return self.env["investment.calendar.entry"].search(
            [("user_id", "=", user.id)] if user else [("company_id", "in", (self.company_a | self.company_b).ids)], order="key")

    def _events(self, user=None):
        # sudo: Odoo hides the private events also from the user of the tests.
        return self._entries(user).sudo().event_id
