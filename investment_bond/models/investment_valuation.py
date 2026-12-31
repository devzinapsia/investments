from odoo import _, api, fields, models

from .investment_cost_pool import AccruedQuote


class InvestmentValuation(models.Model):
    _inherit = "investment.valuation"

    price_result = fields.Monetary(string="Price or interest result")
    incomplete_bonds = fields.Char(string="Bonds with an incomplete schedule", compute="_compute_incomplete_bonds")

    missing_holiday_years = fields.Char(string="Years without holidays", compute="_compute_missing_holiday_years")

    @api.depends("state", "date", "line_ids.pool_id")
    def _compute_missing_holiday_years(self):
        """See ``investment.operation``."""
        for valuation in self:
            pools = valuation.line_ids.pool_id.filtered(lambda pool: pool._is_amortized_cost())
            valuation.missing_holiday_years = (
                valuation.state == "draft" and valuation.date
                and pools.instrument_id._get_missing_index_years(valuation.date))

    @api.depends("state", "line_ids.pool_id")
    def _compute_incomplete_bonds(self):
        """Their pending payments cannot be known, so nothing stops them."""
        for valuation in self:
            bonds = valuation.line_ids.pool_id.instrument_id.filtered(
                lambda item: item.type_id.behavior == "bond" and not item.is_schedule_complete)
            valuation.incomplete_bonds = (
                ", ".join(bonds.mapped("display_name")) if valuation.state == "draft" and bonds else False)

    def _get_pending_pools(self, pools):
        pending = pools.instrument_id._get_pending_payments(self.company_id, self.date).instrument_id
        return super()._get_pending_pools(pools) | pools.filtered(lambda pool: pool.instrument_id in pending)

    def _is_pool_valued(self, pool):
        return pool._is_amortized_cost() or super()._is_pool_valued(pool)

    def _get_own_quotes(self, pools):
        """At amortized cost the value is the one of the last date booked plus
        the interest since then. The market price is only shown in the position."""
        quotes = super()._get_own_quotes(pools)
        for pool in pools.filtered(lambda item: item._is_amortized_cost()):
            items = pool._get_accrued(self.date)
            quotes[pool] = None
            if items is None:
                continue
            amount, bond = sum(item["value"] for item in items), pool.instrument_id
            quotes[pool] = AccruedQuote(
                None, round(amount * bond.price_base / pool.quantity, 6), bond.currency_id, self.date, False, bond, amount,
                {item["lot"]: item["value"] for item in items}, pool._get_effective_rate())
        return quotes

    def _get_quote_value(self, pool, price):
        # The price of each unit is rounded: only to show it.
        return price.amount if isinstance(price, AccruedQuote) else super()._get_quote_value(pool, price)

    def _prepare_line_vals(self, pool, price, rate):
        vals = super()._prepare_line_vals(pool, price, rate)
        if pool._is_amortized_cost():
            vals["effective_rate"] = price.rate or 0.0 if price else 0.0
            if vals["issue"] == "price":
                vals["issue"] = "schedule" if pool._get_index_factor(self.date) else "index"
            elif not vals["issue"]:
                vals["index_result"] = pool._get_index_adjustment(self.date)
                if pool.instrument_id.adjustment_index:
                    vals["index_value"] = pool._get_index_value(self.date)
        return vals


class InvestmentValuationLine(models.Model):
    _inherit = "investment.valuation.line"

    price_result = fields.Monetary(string="Price or interest result")
    effective_rate = fields.Float(string="Effective annual rate (%)", digits=(16, 4), aggregator=None)
    index_value = fields.Float(string="Index used", digits=(16, 6), readonly=True, aggregator=None)
    issue = fields.Selection(
        selection_add=[("schedule", "Schedule not complete"), ("index", "CER not loaded")],
        ondelete={"schedule": "set null", "index": "set null"})

    def _get_lot_ratios(self, lots):
        """Each lot has its own effective rate."""
        items = self.pool_id._get_accrued(self.valuation_id.date) if self.pool_id._is_amortized_cost() else None
        if not items:
            return super()._get_lot_ratios(lots)
        total = sum(item["value"] for item in items)
        return {item["lot"]: item["value"] / total for item in items}

    def _get_result_account(self, profile, kind, amount):
        """The interest is an income, not a holding gain."""
        if kind == "holding" and self.pool_id._is_amortized_cost():
            return profile.interest_income_account_id if amount > 0 else profile.interest_expense_account_id
        return super()._get_result_account(profile, kind, amount)

    def _get_price_result_label(self, name):
        if self.pool_id._is_amortized_cost():
            return _("%(name)s: accrued interest", name=name)
        return super()._get_price_result_label(name)
