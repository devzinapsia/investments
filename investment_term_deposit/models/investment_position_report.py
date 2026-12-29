from odoo import fields, models
from odoo.tools import SQL

from .investment_term_deposit import CLOSED_STATES, OPEN_STATES


class InvestmentPositionReport(models.Model):
    _inherit = "investment.position.report"
    _depends = {"investment.term.deposit": [
        "instrument_id", "capital", "maturity_date", "deposit_type", "state", "start_index", "start_date", "nominal_rate",
        "day_base", "account_id"]}

    maturity_date = fields.Date(string="Maturity", readonly=True)
    accrued_interest = fields.Monetary(
        string="Accrued interest", currency_field="instrument_currency_id", readonly=True, aggregator=None,
        help="Interest of the term deposit up to the date of the position, in its currency.",
    )

    index_adjustment = fields.Monetary(
        string="UVA adjustment", currency_field="instrument_currency_id", readonly=True, aggregator=None,
        help="Change of the capital of the term deposit up to the date of the position.",
    )

    def _get_index_adjustments(self, day):
        """:return: list of (instrument id, adjustment of its deposit in UVA)"""
        # sudo: the record rules apply to the lines of the report.
        deposits = self.env["investment.term.deposit"].sudo().search([
            ("deposit_type", "=", "uva"), "|", ("state", "in", OPEN_STATES),
            "&", ("state", "in", CLOSED_STATES), ("sale_operation_id.trade_date", ">", day)])
        amounts = [(deposit.instrument_id.id, deposit._get_amounts(day)) for deposit in deposits]
        return [(instrument_id, item[0]) for instrument_id, item in amounts if item]

    @property
    def _table_query(self) -> SQL:
        # While Odoo loads, it only asks if the model has a table.
        rows = self._get_index_adjustments(self._get_position_date()) if self.env.registry.ready else []
        # The price of a deposit is its capital with what it earned.
        return SQL("""
            SELECT position.*,
                   deposit.maturity_date,
                   position.price - deposit.capital - COALESCE(uva.adjustment, 0) AS accrued_interest,
                   uva.adjustment AS index_adjustment
              FROM (%s) AS position
         LEFT JOIN investment_term_deposit deposit ON deposit.instrument_id = position.instrument_id
         LEFT JOIN %s AS uva ON uva.instrument_id = position.instrument_id
        """, super()._table_query, self._values_table(rows, {"instrument_id": "int", "adjustment": "numeric"}))
