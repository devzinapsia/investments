from odoo import api, fields, models

from .res_company import BOND_SOURCES, HOLIDAY_SOURCES


class InvestmentSettings(models.TransientModel):
    _inherit = "investment.settings"

    bond_notice_user_id = fields.Many2one(
        "res.users", string="Notify the payments to", ondelete="cascade",
        domain="[('share', '=', False), ('company_ids', 'in', company_id)]")
    bond_notice_days = fields.Integer(string="Days of notice before the payment", required=True)

    holiday_source = fields.Selection(HOLIDAY_SOURCES, string="Source of the holidays")
    bond_source = fields.Selection(BOND_SOURCES, string="Source of the bonds")

    @api.model
    def _get_company_fields(self):
        return {
            **super()._get_company_fields(), "bond_notice_user_id": "investment_bond_notice_user_id",
            "bond_notice_days": "investment_bond_notice_days",
            "holiday_source": "investment_holiday_source", "bond_source": "investment_bond_source"}
