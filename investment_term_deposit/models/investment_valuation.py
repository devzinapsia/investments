from odoo import _, fields, models


class InvestmentValuation(models.Model):
    _inherit = "investment.valuation"

    price_result = fields.Monetary(string="Price or interest result")

    def _is_pool_valued(self, pool):
        # The interest is accrued with any measurement method.
        return pool.instrument_id.type_id.behavior == "deposit" or super()._is_pool_valued(pool)


class InvestmentValuationLine(models.Model):
    _inherit = "investment.valuation.line"

    price_result = fields.Monetary(string="Price or interest result")

    def _is_term_deposit(self):
        return self.instrument_id.type_id.behavior == "deposit"

    def _get_result_account(self, profile, kind, amount):
        """The accrued interest is an income, not a holding gain."""
        if kind == "holding" and self._is_term_deposit():
            return profile.interest_income_account_id if amount > 0 else profile.interest_expense_account_id
        return super()._get_result_account(profile, kind, amount)

    def _get_price_result_label(self, name):
        if self._is_term_deposit():
            return _("%(name)s: accrued interest", name=name)
        return super()._get_price_result_label(name)
