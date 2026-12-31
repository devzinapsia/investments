from odoo import api, models


class InvestmentPositionReport(models.Model):
    _inherit = "investment.position.report"
    _depends = {"investment.term.deposit": [
        "instrument_id", "capital", "maturity_date", "deposit_type", "state", "start_index", "start_date", "nominal_rate",
        "day_base", "account_id"]}

    @api.model
    def _get_fixed_income_values(self, instruments, day):
        values = super()._get_fixed_income_values(instruments, day)
        for instrument, deposit in instruments._get_term_deposits().items():
            values[instrument] = {"maturity_date": deposit.maturity_date}
            amounts = deposit._get_amounts(day)
            if amounts is not None:
                # Each deposit is one unit.
                adjustment, interest = amounts
                values[instrument].update(
                    accrued_interest=interest, index_adjustment=adjustment if deposit.deposit_type == "uva" else None)
        return values
