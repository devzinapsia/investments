from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

CALENDAR_FIELDS = ("investment_calendar_user_ids", "investment_calendar_alarm_id")


class InvestmentSettings(models.TransientModel):
    _inherit = "investment.settings"

    calendar_user_ids = fields.Many2many(
        "res.users", string="People", domain="[('share', '=', False), ('company_ids', 'in', company_id)]")
    calendar_alarm_id = fields.Many2one("calendar.alarm", string="Reminder", ondelete="cascade")

    @api.model
    def _get_company_fields(self):
        return {
            **super()._get_company_fields(), "calendar_user_ids": "investment_calendar_user_ids",
            "calendar_alarm_id": "investment_calendar_alarm_id"}

    def execute(self):
        """Who is taken out must not keep the events until the next day."""
        company = self.env.company
        old = [company[name] for name in CALENDAR_FIELDS]
        action = super().execute()
        if old != [company[name] for name in CALENDAR_FIELDS]:
            company._sync_investment_calendar()
        return action

    def action_sync_calendar(self):
        self.ensure_one()
        self.check_access("write")
        if not self.env.user.has_group("investment_portfolio.group_investment_admin"):
            raise AccessError(_("Only investment administrators can change these settings."))
        # The record comes from the browser: only the active company, which
        # Odoo has checked against the companies of the user.
        company = self.env.company
        if self.company_id != company:
            raise UserError(_("The active company has changed. Open the settings again."))
        if not company.investment_calendar_user_ids:
            raise UserError(_("Choose the people and save the settings first."))
        count = company._sync_investment_calendar()
        return {
            "type": "ir.actions.client", "tag": "display_notification",
            "params": {
                "type": "success", "message": _("Calendars updated. Next events: %(count)s.", count=count)},
        }
