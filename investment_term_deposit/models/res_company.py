from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    investment_deposit_notice_days = fields.Integer(
        string="Notice before the maturity of the term deposits", required=True, default=3, tracking=True)

    _investment_deposit_notice_days_not_negative = models.Constraint(
        "CHECK (investment_deposit_notice_days >= 0)", "The days of notice cannot be negative.")
