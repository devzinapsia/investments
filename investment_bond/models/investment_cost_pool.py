import math
from collections import namedtuple

from odoo import models

# What the valuation reads from a price. It has no record behind: it is
# calculated for each date, for the whole holding.
AccruedQuote = namedtuple(
    "AccruedQuote", ("id", "price", "currency_id", "date", "source", "instrument_id", "amount", "lots", "rate"))


class InvestmentCostPool(models.Model):
    """Bonds at amortized cost (design, section 6).

    The effective rate is not stored: it is the one that makes the payments
    still to come equal to the book value at the last date booked. Accruing
    with that rate and calculating it again gives the same one, so purchases,
    transfers, cancellations and changes of the schedule need nothing else.
    With the average there is one for the holding; with FIFO, one for each lot.
    """

    _inherit = "investment.cost.pool"

    def _is_amortized_cost(self):
        self.ensure_one()
        return self.measurement_method == "amortized_cost" and self.instrument_id.type_id.behavior == "bond"

    def _get_booked_date(self):
        """Every operation and valuation books the interest up to its date."""
        self.ensure_one()
        return max(filter(None, (self.last_operation_id.trade_date, self.last_valuation_id.date)), default=False)

    def _get_rate_items(self):
        """What has its own rate, from the last date booked.

        :return: list of dicts with lot (empty with the average), book, the
            value in the currency of the bond, and flows, tuples of years and
            amount; or None if the rate cannot be known
        """
        self.ensure_one()
        bond, start = self.instrument_id, self._get_booked_date()
        if not start or not bond.is_schedule_complete or self.currency_id != bond.currency_id or self.is_adjustment_mixed:
            return None
        payments = bond.payment_ids.filtered(lambda item: item.payment_date > start).sorted("payment_date")
        if self.cost_method == "fifo":
            lots = self.lot_ids.filtered(
                lambda lot: self._compare_quantity(lot.remaining_quantity, 0) > 0).sorted(lambda lot: (lot.date, lot.id))
            return [{
                "lot": lot, "book": lot.remaining_amount_currency + lot.remaining_adjustment_currency,
                "flows": [
                    payment._get_flow(start, lot.remaining_quantity) for payment in payments
                    if self._is_lot_entitled(lot, payment._get_record_date(), payment.payment_date)],
            } for lot in lots]
        flows = []
        for payment in payments:
            quantity, record_date = self.quantity, payment._get_record_date()
            if record_date < start:
                # Some units may have been bought without this payment.
                quantity = min(quantity, sum(self._get_kept_quantities(record_date, payment.payment_date).values()))
            flows.append(payment._get_flow(start, quantity))
        return [{
            "lot": self.lot_ids.browse(), "book": self.amount_currency + self.adjustment_currency, "flows": flows}]

    def _get_accrued(self, day):
        """Value of the holding on a date, with the interest earned.

        :return: list of dicts with lot, book and value, in the currency of
            the bond and not rounded; or None if it cannot be known
        """
        self.ensure_one()
        items, start = self._get_rate_items(), self._get_booked_date()
        if not items:
            return None
        for item in items:
            rate = self._solve_rate(item["book"], item["flows"]) if day > start else 0.0
            if rate is None:
                return None
            item["value"] = item["book"] * math.exp(rate * (day - start).days / 365)
        return items

    def _get_accrued_interest(self, day):
        """Interest since the last date booked, rounded: what is booked before
        an operation. The last lot takes the cents.

        :return: list of dicts with lot, adjustment and adjustment_currency, in
            both currencies; or None if it cannot be known
        """
        items = self._get_accrued(day)
        if items is None:
            return None
        rate = self._get_bond_rate(day)
        if not rate:
            return None
        currency, company_currency = self.currency_id, self.company_currency_id
        pending = currency.round(sum(item["value"] - item["book"] for item in items))
        pending_company = company_currency.round(pending * rate)
        result = []
        for item in items:
            interest, company_interest = pending, pending_company
            if item is not items[-1]:
                interest = currency.round(item["value"] - item["book"])
                company_interest = company_currency.round(interest * rate)
            pending = currency.round(pending - interest)
            pending_company = company_currency.round(pending_company - company_interest)
            result.append({"lot": item["lot"], "adjustment": company_interest, "adjustment_currency": interest})
        return result

    def _get_bond_rate(self, day):
        """Company currency per unit of the currency of the bond, with its dollar."""
        return self.env["investment.position.report"]._get_instrument_rate(
            self.instrument_id, self.instrument_id.currency_id, self.company_id, day)

    def _get_effective_rate(self):
        """Annual rate of the whole holding, as a percentage, or None."""
        self.ensure_one()
        items = self._get_rate_items()
        if not items:
            return None
        rate = self._solve_rate(
            sum(item["book"] for item in items), [flow for item in items for flow in item["flows"]])
        return self._get_annual_percent(rate)

    def _get_annual_percent(self, rate):
        # A bill bought days before its maturity can have a huge one.
        return None if rate is None or rate > 20 else 100 * math.expm1(rate)

    def _solve_rate(self, value, flows):
        """Continuous rate that makes the flows equal to a value: the annual
        one is ``exp(rate) - 1``. Negative if they add up to less.

        :param flows: tuples of years and amount
        :return: the rate, or None if there is none
        """
        flows = [(years, amount) for years, amount in flows if amount > 0]
        if value <= 0 or not flows:
            return None

        def _excess(rate):
            # The present value always goes down with the rate.
            return sum(amount * math.exp(-rate * years) for years, amount in flows) - value

        low, high = -1.0, 1.0
        # The shortest flow is one day away: its exponent stays far from the
        # limit of a float in any realistic holding.
        try:
            while _excess(low) < 0:
                low *= 2
            while _excess(high) > 0:
                high *= 2
        except OverflowError:
            return None
        while True:
            middle = (low + high) / 2
            if middle in (low, high):
                return middle
            if _excess(middle) > 0:
                low = middle
            else:
                high = middle
