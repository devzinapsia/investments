from odoo import api, fields, models


class InvestmentPositionReport(models.Model):
    _inherit = "investment.position.report"
    _depends = {
        "investment.bond.payment": ["instrument_id", "payment_date", "income_amount", "amortization_amount"],
        "investment.index": ["company_id", "index_type", "date", "value"],
        "investment.holiday": ["date"],
        "investment.instrument": ["issue_date", "maturity_date", "day_base", "is_schedule_complete", "adjustment_index",
                                  "index_base_value", "index_lag_days"],
    }

    effective_rate = fields.Float(
        string="Effective annual rate (%)", digits=(16, 4), compute="_compute_effective_rate",
        help="Of the bonds at amortized cost, from their current book value. With an index, the real one. Only in the "
             "current position.")
    has_effective_rate = fields.Boolean(string="Has effective rate", compute="_compute_effective_rate")

    @api.depends("pool_id")
    @api.depends_context("investment_position_date")
    def _compute_effective_rate(self):
        # sudo: pools the user can already see in the lines of the report.
        rates = {pool: pool._get_effective_rate() for pool in self.sudo().pool_id if pool._is_amortized_cost()}
        for line in self:
            pool = line.sudo().pool_id
            rate = rates.get(pool)
            if rate is not None and line.position_date < pool._get_booked_date():
                rate = None
            line.update({"effective_rate": rate or 0.0, "has_effective_rate": rate is not None})

    @api.model
    def _get_fixed_income_values(self, instruments, day):
        values = super()._get_fixed_income_values(instruments, day)
        bonds = instruments.filtered(lambda item: item.type_id.behavior == "bond")
        known = bonds._get_bond_values(day)
        for bond in bonds:
            item = known.get(bond, {})
            interest, ratio = item.get("interest"), item.get("ratio")
            values[bond] = {
                "maturity_date": bond.maturity_date or None, "residual_value": item.get("residual"),
                "technical_value": item.get("technical"),
                # For one nominal: the position multiplies it by the quantity.
                "accrued_interest": None if interest is None else interest / 100,
                "index_adjustment": item["residual"] * (ratio - 1) / 100 if bond.adjustment_index and ratio else None,
            }
        return values
