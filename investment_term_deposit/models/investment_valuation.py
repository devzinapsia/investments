from odoo import _, fields, models


class InvestmentValuation(models.Model):
    _inherit = "investment.valuation"

    price_result = fields.Monetary(string="Price or interest result")

    def _is_pool_valued(self, pool):
        # The interest is accrued with any measurement method.
        return pool.instrument_id.type_id.behavior == "deposit" or super()._is_pool_valued(pool)

    def _prepare_line_vals(self, pool, price, rate):
        vals = super()._prepare_line_vals(pool, price, rate)
        deposit = pool.instrument_id._get_term_deposits().get(pool.instrument_id)
        vals["index_result"] = 0.0
        if deposit and deposit.deposit_type == "uva" and not vals["issue"]:
            vals["index_result"] = self.company_currency_id.round(
                deposit._get_amounts(self.date)[0] - deposit._get_booked_adjustment())
        return vals


class InvestmentValuationLine(models.Model):
    _inherit = "investment.valuation.line"

    price_result = fields.Monetary(string="Price or interest result")

    index_result = fields.Monetary(
        string="UVA adjustment", currency_field="company_currency_id",
        help="Part of the price or interest result that comes from the adjustment of the capital.")

    def _is_term_deposit(self):
        return self.instrument_id.type_id.behavior == "deposit"

    def _get_result_account(self, profile, kind, amount):
        """The accrued interest is an income, not a holding gain."""
        if kind == "holding" and self._is_term_deposit():
            return profile.interest_income_account_id if amount > 0 else profile.interest_expense_account_id
        return super()._get_result_account(profile, kind, amount)

    def _get_price_result_parts(self, profile, name):
        parts = super()._get_price_result_parts(profile, name)
        if not self.index_result:
            return parts
        interest = self.company_currency_id.round(self.price_result - self.index_result)
        account = profile.index_adjustment_account_id or self._get_result_account(profile, "holding", self.index_result)
        return [
            (account, self.index_result, _("%(name)s: UVA adjustment", name=name)),
            (self._get_result_account(profile, "holding", interest), interest, self._get_price_result_label(name)),
        ]

    def _get_price_result_label(self, name):
        if self._is_term_deposit():
            return _("%(name)s: accrued interest", name=name)
        return super()._get_price_result_label(name)
