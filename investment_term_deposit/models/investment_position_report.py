from odoo import fields, models
from odoo.tools import SQL


class InvestmentPositionReport(models.Model):
    _inherit = "investment.position.report"
    _depends = {"investment.term.deposit": ["instrument_id", "capital", "maturity_date"]}

    maturity_date = fields.Date(string="Maturity", readonly=True)
    accrued_interest = fields.Monetary(
        string="Accrued interest", currency_field="instrument_currency_id", readonly=True, aggregator=None,
        help="Interest of the term deposit up to the date of the position, in its currency.",
    )

    @property
    def _table_query(self) -> SQL:
        # The price of a deposit is its capital with the accrued interest.
        return SQL("""
            SELECT position.*,
                   deposit.maturity_date,
                   position.price - deposit.capital AS accrued_interest
              FROM (%s) AS position
         LEFT JOIN investment_term_deposit deposit ON deposit.instrument_id = position.instrument_id
        """, super()._table_query)
