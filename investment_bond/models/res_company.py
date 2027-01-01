from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


HOLIDAY_SOURCES = [
    ("bcra", "Central bank (bank holidays)"), ("interior", "Ministry of the Interior (national holidays)")]
BOND_SOURCES = [("treasury", "Secretariat of Finance")]


class ResCompany(models.Model):
    _inherit = "res.company"

    investment_bond_notice_user_id = fields.Many2one(
        "res.users", string="Notify the payments of the bonds to", ondelete="set null", tracking=True)
    investment_bond_notice_days = fields.Integer(
        string="Notice before the payments of the bonds", required=True, default=5, tracking=True)

    investment_holiday_source = fields.Selection(
        HOLIDAY_SOURCES, string="Source of the holidays", default="bcra", tracking=True)

    investment_bond_source = fields.Selection(
        BOND_SOURCES, string="Source of the bonds", default="treasury", tracking=True)

    _investment_bond_notice_days_not_negative = models.Constraint(
        "CHECK (investment_bond_notice_days >= 0)", "The days of notice cannot be negative.")

    @api.constrains("investment_bond_notice_user_id")
    def _check_investment_bond_notice_user(self):
        for company in self:
            user = company.investment_bond_notice_user_id
            if user and (company not in user.company_ids or not user.has_group("investment_portfolio.group_investment_reader")):
                raise ValidationError(_(
                    "%(user)s needs access to Investments and to %(company)s to be notified.",
                    user=user.name, company=company.name))

    def _get_investment_due_dates(self, start, end):
        items = super()._get_investment_due_dates(start, end)
        payments = self.env["investment.instrument"]._get_portfolio_bonds(self).with_company(self).payment_ids.filtered(
            lambda item: item.payment_date and start <= item.payment_date <= end and item.status != "none")
        return [*items, *(payment._prepare_due_date() for payment in payments)]
