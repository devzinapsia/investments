from odoo import api, models


class InvestmentPositionReport(models.Model):
    _inherit = "investment.position.report"
    _depends = {
        "investment.bond.payment": ["instrument_id", "payment_date", "income_amount", "amortization_amount"],
        "investment.instrument": ["issue_date", "maturity_date", "day_base", "is_schedule_complete"],
    }

    @api.model
    def _get_fixed_income_values(self, instruments, day):
        values = super()._get_fixed_income_values(instruments, day)
        bonds = instruments.filtered(lambda item: item.type_id.behavior == "bond")
        known = bonds._get_bond_values(day)
        for bond in bonds:
            item = known.get(bond, {})
            interest = item.get("interest")
            values[bond] = {
                "maturity_date": bond.maturity_date or None, "residual_value": item.get("residual"),
                "technical_value": item.get("technical"),
                # For one nominal: the position multiplies it by the quantity.
                "accrued_interest": None if interest is None else interest / 100,
            }
        return values
