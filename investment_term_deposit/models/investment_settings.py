from odoo import api, fields, models


class InvestmentSettings(models.TransientModel):
    _inherit = "investment.settings"

    deposit_notice_days = fields.Integer(string="Days of notice before the maturity", required=True)

    @api.model
    def _get_company_fields(self):
        return {**super()._get_company_fields(), "deposit_notice_days": "investment_deposit_notice_days"}
