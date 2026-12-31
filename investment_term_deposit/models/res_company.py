from odoo import _, fields, models
from odoo.tools import formatLang


class ResCompany(models.Model):
    _inherit = "res.company"

    investment_deposit_notice_days = fields.Integer(
        string="Notice before the maturity of the term deposits", required=True, default=3, tracking=True)

    _investment_deposit_notice_days_not_negative = models.Constraint(
        "CHECK (investment_deposit_notice_days >= 0)", "The days of notice cannot be negative.")

    def _get_investment_due_dates(self, start, end):
        """The ones cancelled before their maturity have nothing left to collect."""
        items = super()._get_investment_due_dates(start, end)
        deposits = self.env["investment.term.deposit"].search([
            ("company_id", "=", self.id), ("state", "in", ("active", "matured", "collected", "renewed")),
            ("is_early", "=", False), ("maturity_date", ">=", start), ("maturity_date", "<=", end)])
        return [*items, *(deposit._prepare_due_date() for deposit in deposits)]
