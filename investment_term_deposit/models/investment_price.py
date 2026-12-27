from collections import namedtuple

from odoo import api, models

# What the valuation and the position read from a price. It has no record
# behind: it is calculated for each date.
DepositQuote = namedtuple("DepositQuote", ("id", "price", "currency_id", "date", "source", "instrument_id"))


class InvestmentPrice(models.Model):
    _inherit = "investment.price"

    @api.model
    def _get_prices(self, company, instruments, day):
        """A term deposit is worth its capital, adjusted if it is in UVA, and
        the interest accrued on the date, whatever prices were loaded."""
        deposits = instruments._get_term_deposits()
        others = instruments.filtered(lambda item: item not in deposits)
        prices = super()._get_prices(company, others, day)
        for instrument, deposit in deposits.items():
            amounts = deposit._get_amounts(day)
            if amounts is None:
                # Without the UVA of the date there is no value.
                continue
            amount = deposit.currency_id.round(deposit.capital + sum(amounts))
            prices[instrument] = DepositQuote(None, amount, deposit.currency_id, day, False, instrument)
        return prices
