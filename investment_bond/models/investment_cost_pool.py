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

    With an index the rate is real: it is calculated without the adjustment,
    from the index kept with the last movement. The one of the index base may
    be corrected later: it changes the rate from then on, as the schedule.
    """

    _inherit = "investment.cost.pool"

    def _is_amortized_cost(self):
        self.ensure_one()
        return self.measurement_method == "amortized_cost" and self.instrument_id.type_id.behavior == "bond"

    def _get_booked_date(self):
        """Every operation and valuation books the interest up to its date."""
        self.ensure_one()
        return max(filter(None, (self.last_operation_id.trade_date, self.last_valuation_id.date)), default=False)

    # ------------------------------------------------------------------
    # Index
    # ------------------------------------------------------------------
    def _get_booked_index(self):
        """Index of the last date booked, as it was registered."""
        self.ensure_one()
        # sudo: only one value, of a holding the caller already has.
        line = self.env["investment.ledger"].sudo().search([
            ("pool_id", "=", self.id), ("date", "=", self._get_booked_date()), ("index_value", ">", 0),
            ("reversal_of_id", "=", False), ("reversal_ids", "=", False)], order="id desc", limit=1)
        return line.index_value

    def _get_index_value(self, day, is_payment=False):
        """Index that adjusts the holding on a date, or None. A date that is
        already booked keeps its own; a payment always uses the one that was
        collected, so nothing is left of it."""
        self.ensure_one()
        if not is_payment and day == self._get_booked_date():
            booked = self._get_booked_index()
            if booked:
                return booked
        bond = self.instrument_id
        return bond._get_index_value(self.company_id, bond._get_day_index_date(day)) or None

    def _get_index_factor(self, day, is_payment=False):
        """How much the index has changed since the last date booked.

        :return: 1 without index, or None if it is not known
        """
        self.ensure_one()
        if not self.instrument_id.adjustment_index:
            return 1.0
        if not self.instrument_id.index_base_value:
            return None
        booked, value = self._get_booked_index(), self._get_index_value(day, is_payment)
        return value / booked if value and booked else None

    def _get_index_adjustment(self, day):
        """Part of the change of the value that comes from the index, rounded."""
        self.ensure_one()
        factor = self._get_index_factor(day)
        return self.company_currency_id.round(self.book_value * (factor - 1)) if factor else 0.0

    # ------------------------------------------------------------------
    # Rate
    # ------------------------------------------------------------------
    def _get_rate_items(self):
        """What has its own rate, from the last date booked.

        :return: list of dicts with lot (empty with the average), book, the
            value in the currency of the bond, real, the same without the
            adjustment of the index, and flows, tuples of years and amount;
            or None if the rate cannot be known
        """
        self.ensure_one()
        bond, start = self.instrument_id, self._get_booked_date()
        if not start or not bond.is_schedule_complete or self.currency_id != bond.currency_id or self.is_adjustment_mixed:
            return None
        ratio = 1.0
        if bond.adjustment_index:
            ratio = bond.index_base_value and self._get_booked_index() / bond.index_base_value
            if not ratio:
                return None
        payments = bond.payment_ids.filtered(lambda item: item.payment_date > start).sorted("payment_date")
        if self.cost_method == "fifo":
            lots = self.lot_ids.filtered(
                lambda lot: self._compare_quantity(lot.remaining_quantity, 0) > 0).sorted(lambda lot: (lot.date, lot.id))
            books = {lot: lot.remaining_amount_currency + lot.remaining_adjustment_currency for lot in lots}
            return [{
                "lot": lot, "book": book, "real": book / ratio,
                "flows": [
                    payment._get_flow(start, lot.remaining_quantity) for payment in payments
                    if self._is_lot_entitled(lot, payment._get_record_date(), payment.payment_date)],
            } for lot, book in books.items()]
        flows = []
        for payment in payments:
            quantity, record_date = self.quantity, payment._get_record_date()
            if record_date < start:
                # Some units may have been bought without this payment.
                quantity = min(quantity, sum(self._get_kept_quantities(record_date, payment.payment_date).values()))
            flows.append(payment._get_flow(start, quantity))
        book = self.amount_currency + self.adjustment_currency
        return [{"lot": self.lot_ids.browse(), "book": book, "real": book / ratio, "flows": flows}]

    def _get_accrued(self, day, is_payment=False):
        """Value of the holding on a date, with the interest earned and the
        adjustment of the index.

        :return: list of dicts with lot, book and value, in the currency of
            the bond and not rounded; or None if it cannot be known
        """
        self.ensure_one()
        items, start = self._get_rate_items(), self._get_booked_date()
        factor = self._get_index_factor(day, is_payment) if items else None
        if factor is None:
            return None
        for item in items:
            rate = self._solve_rate(item["real"], item["flows"]) if day > start else 0.0
            if rate is None:
                return None
            item["value"] = item["book"] * factor * math.exp(rate * (day - start).days / 365)
            item["index"] = item["book"] * (factor - 1)
        return items

    def _get_accrued_interest(self, day, is_payment=False):
        """Interest since the last date booked, rounded: what is booked before
        an operation. The last lot takes the cents.

        :return: list of dicts with lot, adjustment and adjustment_currency, in
            both currencies, and index_adjustment, the part of the first that
            comes from the index; or None if it cannot be known
        """
        items = self._get_accrued(day, is_payment)
        if items is None:
            return None
        rate = self._get_bond_rate(day)
        if not rate:
            return None
        currency, company_currency = self.currency_id, self.company_currency_id
        pending = currency.round(sum(item["value"] - item["book"] for item in items))
        pending_company = company_currency.round(pending * rate)
        # Bonds with an index are only in company currency.
        pending_index = company_currency.round(sum(item["index"] for item in items))
        result = []
        for item in items:
            interest, company_interest, index = pending, pending_company, pending_index
            if item is not items[-1]:
                interest = currency.round(item["value"] - item["book"])
                company_interest = company_currency.round(interest * rate)
                index = company_currency.round(item["index"])
            pending = currency.round(pending - interest)
            pending_company = company_currency.round(pending_company - company_interest)
            pending_index = company_currency.round(pending_index - index)
            result.append({
                "lot": item["lot"], "adjustment": company_interest, "adjustment_currency": interest,
                "index_adjustment": index})
        return result

    def _get_bond_rate(self, day):
        """Company currency per unit of the currency of the bond, with its dollar."""
        return self.env["investment.position.report"]._get_instrument_rate(
            self.instrument_id, self.instrument_id.currency_id, self.company_id, day)

    def _get_effective_rate(self):
        """Annual rate of the whole holding, as a percentage, or None. With an
        index, the one above it."""
        self.ensure_one()
        items = self._get_rate_items()
        if not items:
            return None
        rate = self._solve_rate(
            sum(item["real"] for item in items), [flow for item in items for flow in item["flows"]])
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
