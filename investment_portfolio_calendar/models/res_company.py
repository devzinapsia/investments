import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

# What is read back, to correct what was collected or cancelled late, and ahead.
DAYS_BACK = 365
DAYS_AHEAD = 365


class ResCompany(models.Model):
    _inherit = "res.company"

    investment_calendar_user_ids = fields.Many2many(
        "res.users", "investment_calendar_company_user_rel", "company_id", "user_id",
        string="People with the investment due dates in their calendar", tracking=True)
    investment_calendar_alarm_id = fields.Many2one(
        "calendar.alarm", string="Reminder of the investment due dates", ondelete="set null", tracking=True,
        default=lambda self: self.env.ref("calendar.alarm_notif_5", raise_if_not_found=False))

    @api.constrains("investment_calendar_user_ids")
    def _check_investment_calendar_users(self):
        for company in self:
            for user in company.investment_calendar_user_ids:
                if not company._can_have_investment_calendar(user):
                    raise ValidationError(_(
                        "%(user)s needs access to Investments and to %(company)s to have the due dates in the calendar.",
                        user=user.name, company=company.name))

    def _can_have_investment_calendar(self, user):
        self.ensure_one()
        return (user.active and not user.share and self in user.company_ids
                and user.has_group("investment_portfolio.group_investment_reader"))

    @api.model
    def _cron_sync_investment_calendar(self):
        """Running it again changes nothing."""
        # sudo: for every company. It is not public: only the scheduled action
        # calls it, and only the chosen people of each company get the events.
        Entry = self.env["investment.calendar.entry"].sudo()
        used = Entry.search([]).company_id
        for company in used | self.sudo().search([("investment_calendar_user_ids", "!=", False)]):
            try:
                with self.env.cr.savepoint():
                    company._sync_investment_calendar()
            except UserError as error:
                _logger.warning("Investment calendar of company %s: not updated (%s)", company.id, type(error).__name__)

    def _sync_investment_calendar(self):
        """Leave the events of the chosen people as the due dates are now.

        :return: number of due dates in the calendars
        """
        self.ensure_one()
        # sudo: investment administrators and the scheduled action. It reads
        # the due dates of this company and writes only its own events.
        company = self.sudo()
        # One at a time: the same event would be created twice.
        company.lock_for_update(allow_referencing=True)
        today = fields.Date.context_today(self)
        start, end = today - timedelta(days=DAYS_BACK), today + timedelta(days=DAYS_AHEAD)
        users = company.investment_calendar_user_ids.filtered(company._can_have_investment_calendar)
        entries = self.env["investment.calendar.entry"].sudo().search([("company_id", "=", company.id)])
        removed = entries.filtered(lambda entry: entry.user_id not in users)
        removed._drop()
        entries -= removed
        for user in users:
            own = entries.filtered(lambda entry, user=user: entry.user_id == user)
            try:
                with self.env.cr.savepoint():
                    company._sync_investment_calendar_user(user, own, today, start, end)
            except UserError as error:
                # One person must not stop the others.
                _logger.warning(
                    "Investment calendar of user %s: not updated (%s)", user.id, type(error).__name__)
        return entries.search_count([("company_id", "=", company.id), ("date", ">=", today), ("event_id", "!=", False)])

    def _sync_investment_calendar_user(self, user, entries, today, start, end):
        # A context of our own: the one of the browser must not reach the events.
        context = {"lang": user.lang, "tz": user.tz, "allowed_company_ids": self.ids}
        company, entries = self.with_context(context), entries.with_context(context)
        by_key = {entry.key: entry for entry in entries}
        items = {item["key"]: item for item in company._get_investment_due_dates(start, end)}
        # The ones before the period stay as they are.
        entries.filtered(lambda entry: entry.date >= start and entry.key not in items)._drop()
        for key, item in items.items():
            entry = by_key.get(key)
            if not entry:
                if item["date"] < today or item["is_done"]:
                    continue
                entry = entries.create({
                    "company_id": company.id, "user_id": user.id, "key": key, "date": item["date"]})
            entry._update(item, company.investment_calendar_alarm_id)
