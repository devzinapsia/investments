from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

from odoo.addons.investment_portfolio.models.investment_cost_pool import AMOUNT_FIELDS


class InvestmentOperation(models.Model):
    _inherit = "investment.operation"

    bond_collection_id = fields.Many2one(
        "investment.bond.collection", string="Bond collection", compute="_compute_bond_collection_id")

    is_original_cost = fields.Boolean(
        string="It is the original cost",
        help="The exact total cost is what the bond was bought for. The part of the capital paid back since then is taken "
             "from it, with the schedule of the bond. If not set, it is what is left of the cost at the cut-off date.",
    )
    opening_residual_value = fields.Float(
        string="Residual value at the cut-off date", digits=(16, 6), compute="_compute_opening_bond")
    remaining_cost = fields.Monetary(string="Remaining cost", compute="_compute_opening_bond")
    effective_rate = fields.Float(
        string="Effective annual rate (%)", digits=(16, 4), compute="_compute_effective_rate",
        help="At amortized cost, the one that makes the payments of the schedule equal to what was paid, with the purchase "
             "charges, over 365 days. With an index, it is the real one: without the adjustment.")
    has_effective_rate = fields.Boolean(string="Has effective rate", compute="_compute_effective_rate")
    missed_payment_date = fields.Date(
        string="Payment in progress", compute="_compute_opening_bond")
    is_book_value_missing = fields.Boolean(
        string="Book value missing", compute="_compute_is_book_value_missing")

    missing_holiday_years = fields.Char(string="Years without holidays", compute="_compute_missing_holiday_years")

    @api.depends("state", "trade_date", "instrument_id.adjustment_index", "instrument_id.index_lag_days", "company_id", "profile_id")
    def _compute_missing_holiday_years(self):
        """A missing holiday gives the index of other day, without an error."""
        for operation in self:
            bond = operation.instrument_id
            operation.missing_holiday_years = (
                operation.state in (False, "draft", "waiting") and operation.trade_date and bond.adjustment_index
                and operation._is_amortized_cost() and bond._get_missing_index_years(operation.trade_date))

    # ------------------------------------------------------------------
    # Opening balance of a bond that has already paid
    # ------------------------------------------------------------------
    @api.depends("operation_type", "instrument_id", "trade_date", "acquisition_date", "opening_cost", "is_original_cost",
                 "gross_amount", "state")
    def _compute_opening_bond(self):
        for operation in self:
            residual, missed = 0.0, False
            bond, day = operation.instrument_id, operation.trade_date
            if operation.operation_type == "opening" and operation.behavior == "bond" and day:
                payments = bond.payment_ids.filtered("payment_date").sorted("payment_date")
                residual = 100 - sum(payments.filtered(lambda item: item.payment_date <= day).mapped("amortization_amount"))
                if not operation.acquisition_date:
                    # In progress: the cut-off is after its record date.
                    missed = payments.filtered(
                        lambda item: item._get_record_date() < day < item.payment_date)[:1].payment_date
            operation.update({
                "opening_residual_value": residual, "missed_payment_date": missed,
                "remaining_cost": operation._get_fixed_amount()
                if operation.state in (False, "draft") and operation.is_original_cost else operation.gross_amount})

    @api.depends("state", "operation_type", "opening_book_value", "instrument_id.adjustment_index", "company_id", "profile_id")
    def _compute_is_book_value_missing(self):
        """The cost of the purchase is not adjusted: as a book value, the past
        adjustment would become interest until the maturity."""
        for operation in self:
            operation.is_book_value_missing = bool(
                operation.state in (False, "draft") and operation.operation_type == "opening"
                and operation.instrument_id.adjustment_index and not operation.opening_book_value
                and operation._is_amortized_cost())

    @api.onchange("operation_type", "instrument_id")
    def _onchange_original_cost(self):
        if self.operation_type != "opening" or self.behavior != "bond":
            self.is_original_cost = False

    @api.onchange("is_original_cost", "acquisition_date", "trade_date")
    def _onchange_remaining_cost(self):
        if self._has_opening_cost():
            self.price = self._get_implied_price()

    @api.depends("is_original_cost", "acquisition_date", "trade_date")
    def _compute_amounts(self):
        return super()._compute_amounts()

    def _get_fixed_amount(self):
        """What the user entered is kept: everything else uses what is left."""
        amount = super()._get_fixed_amount()
        if self.operation_type != "opening" or not self.is_original_cost or not self.acquisition_date or not self.trade_date:
            return amount
        currency = self.currency_id or self.env.company.currency_id
        return currency.round(amount * self.instrument_id._get_remaining_capital(self.acquisition_date, self.trade_date))

    def _validate_opening_bond(self):
        is_opening = self.operation_type == "opening" and self.behavior == "bond"
        if self.is_original_cost and not is_opening:
            raise UserError(_("Only the opening balances of bonds have an original cost."))
        if not is_opening:
            return
        bond = self.instrument_id
        if bond._is_matured(self.trade_date):
            raise UserError(_(
                "%(bond)s matured on %(date)s: there is nothing left to load at the cut-off date.",
                bond=bond.display_name, date=format_date(self.env, bond.maturity_date)))
        if not self.is_original_cost:
            return
        if not self.opening_cost or not self.acquisition_date:
            raise UserError(_("To calculate what is left of the original cost, enter the exact total cost and the original "
                              "purchase date."))
        if not bond.is_schedule_complete:
            raise UserError(_(
                "The schedule of %(bond)s is not complete: what is left of the original cost cannot be calculated. Complete "
                "it, or enter the remaining cost.", bond=bond.display_name))

    def write(self, vals):
        if "is_original_cost" in vals and any(operation.state != "draft" for operation in self):
            raise UserError(_("Only draft operations can be changed. Cancel it and register it again."))
        return super().write(vals)

    # ------------------------------------------------------------------
    # Collections
    # ------------------------------------------------------------------
    def _compute_bond_collection_id(self):
        lines = self.env["investment.bond.collection.line"].search([("operation_id", "in", self._origin.ids)])
        collections = {line.operation_id: line.collection_id for line in lines}
        for operation in self:
            operation.bond_collection_id = collections.get(operation._origin, False)

    def action_open_bond_collection(self):
        self.ensure_one()
        self.check_access("read")
        # The rights on the collection are checked when its form opens.
        return {
            "type": "ir.actions.act_window", "res_model": "investment.bond.collection", "view_mode": "form",
            "views": [(False, "form")], "res_id": self.bond_collection_id.id,
        }

    def _prepare_holding(self, pools):
        """What is bought, sold or moved from the payment date on would take
        part of a value that the payment has already returned."""
        super()._prepare_holding(pools)
        if self.instrument_id.type_id.behavior != "bond":
            return
        if self.operation_type != "payment":
            self._check_payments_in_order()
        self._book_interest(pools)

    def _book_interest(self, pools):
        """At amortized cost, what was earned until today is not part of the
        result of the operation. The exchange difference is not booked here:
        the valuation, the sale and the collection already tell it apart."""
        is_payment = self.operation_type == "payment"
        for pool in pools:
            if not pool._is_amortized_cost() or pool._compare_quantity(pool.quantity, 0) <= 0:
                continue
            booked = pool._get_booked_date()
            # A payment may use other index than what was booked on its date.
            if booked > self.trade_date or (booked == self.trade_date and not (
                    is_payment and self.instrument_id.adjustment_index)):
                continue
            items = pool._get_accrued_interest(self.trade_date, is_payment)
            if items is None:
                raise UserError(_(
                    "The interest of %(bond)s until %(date)s cannot be calculated. Review its schedule of payments and the "
                    "exchange rate of that date.",
                    bond=self.instrument_id.display_name, date=format_date(self.env, self.trade_date)))
            self._book_accrual(pool, items)

    def _check_payments_in_order(self):
        pending = self.instrument_id._get_pending_payments(self.company_id, self.trade_date).sorted("payment_date")
        if pending:
            raise UserError(_(
                "%(bond)s has a payment of %(date)s that was not registered. Register its collection before the operations "
                "of that date or later.",
                bond=self.instrument_id.display_name, date=format_date(self.env, pending[0].payment_date)))
        # sudo: only the date and number, of the company of the operation.
        later = self.env["investment.bond.collection"].sudo().search([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id),
            ("state", "=", "confirmed"), ("payment_date", ">", self.trade_date)], order="payment_date", limit=1)
        if later:
            raise UserError(_(
                "%(bond)s already has the collection %(collection)s of %(date)s. Cancel it to register an operation before it.",
                bond=self.instrument_id.display_name, collection=later.display_name,
                date=format_date(self.env, later.payment_date)))

    def _validate_operation(self, profile, is_waiting=False):
        self._validate_opening_bond()
        super()._validate_operation(profile, is_waiting)
        if self.behavior != "bond":
            return
        if self.operation_type in ("split", "dividend"):
            raise UserError(_("Bonds have no splits nor dividends."))
        # sudo: as the rest of the confirmation. Only the method of the holding is read.
        method = self.env["investment.cost.pool"].sudo()._get_measurement(self.company_id, self.instrument_id, profile)
        if method == "cost":
            raise UserError(_("Bonds are not measured at cost. Use an accounting profile at fair value or at amortized cost."))
        if method == "amortized_cost":
            self._validate_amortized_cost(is_waiting)

    # ------------------------------------------------------------------
    # Amortized cost
    # ------------------------------------------------------------------
    def _is_amortized_cost(self):
        self.ensure_one()
        if self.behavior != "bond" or not self.company_id:
            return False
        # sudo: only the method of the holding, of the company of the operation.
        return self.env["investment.cost.pool"].sudo()._get_measurement(
            self.company_id, self.instrument_id, self.profile_id.sudo()) == "amortized_cost"

    def _get_bond_currency_rate(self):
        """Company currency per unit of the currency of the bond on the trade
        date, with the dollar of the bond, or None."""
        bond = self.instrument_id
        return self.env["investment.position.report"]._get_instrument_rate(
            bond, bond.currency_id, self.company_id, self.trade_date)

    def _check_bond_currency_rate(self):
        rate = self._get_bond_currency_rate()
        if not rate:
            raise UserError(_(
                "There is no %(currency)s rate of %(date)s with the dollar of %(bond)s. Load it first: its value is kept in "
                "that currency.", currency=self.instrument_id.currency_id.name, date=format_date(self.env, self.trade_date),
                bond=self.instrument_id.display_name))
        return rate

    def _get_entitled_payments(self):
        """Payments that what is bought or loaded will receive."""
        self.ensure_one()
        start = self.acquisition_date if self.operation_type == "opening" and self.acquisition_date else self.trade_date
        return self.instrument_id.payment_ids.filtered(
            lambda item: item.payment_date and item.payment_date > self.trade_date and item._get_record_date() >= start)

    def _validate_amortized_cost(self, is_waiting):
        bond = self.instrument_id
        if not bond.is_schedule_complete:
            raise UserError(_(
                "The schedule of %(bond)s is not complete: the amortized cost needs every payment until the maturity.",
                bond=bond.display_name))
        if bond.adjustment_index and not is_waiting:
            bond._check_index_loaded(self.company_id, bond._get_day_index_date(self.trade_date))
        if self.operation_type not in ("buy", "opening"):
            return
        if not self._get_entitled_payments():
            raise UserError(_("%(bond)s has no payments left for what is bought or loaded on that date.", bond=bond.display_name))
        if self.operation_type == "opening" and self.currency_id != bond.currency_id:
            raise UserError(_(
                "The opening balance of a bond at amortized cost is loaded in its currency, %(currency)s.",
                currency=bond.currency_id.name))
        if not is_waiting:
            self._check_bond_currency_rate()

    def _get_lot_values(self, cost, amount_currency):
        """The effective rate is in the currency of the bond: what was paid in
        other one is converted with the dollar of the bond."""
        bond = self.instrument_id
        if self.currency_id == bond.currency_id or not self._is_amortized_cost():
            return super()._get_lot_values(cost, amount_currency)
        rate = self._check_bond_currency_rate()
        return bond.currency_id, bond.currency_id.round(cost / rate), rate, 0.0

    def _get_opening_adjustment(self, cost):
        """The book value is the amortized cost at the rate of the cut-off
        date, so its amount in the currency of the bond is known."""
        adjustment, adjustment_currency, is_mixed = super()._get_opening_adjustment(cost)
        if (self.operation_type != "opening" or not self.is_foreign or not self.opening_book_value
                or not self._is_amortized_cost()):
            return adjustment, adjustment_currency, is_mixed
        value = self.currency_id.round(self.opening_book_value / self._check_bond_currency_rate())
        return adjustment, self.currency_id.round(value - self.gross_amount), False

    def _is_income_in_value(self):
        return self._is_amortized_cost() or super()._is_income_in_value()

    def _get_payment_value(self, pool, own, previous, total):
        """At amortized cost the value goes down by the payment of the
        schedule, whatever was collected. The cost goes down with the capital,
        and the rest is interest that was already booked."""
        if not self._is_amortized_cost():
            return super()._get_payment_value(pool, own, previous, total)
        payment = self.instrument_id.payment_ids.filtered(lambda item: item.payment_date == self.trade_date)
        selected, taken = pool._get_amortized_cost(
            own, payment._get_amortization_ratio(), previous, self.record_date, total, self.trade_date)
        currency, company_currency = pool.currency_id, pool.company_currency_id
        # The collection has checked that the index is loaded.
        ratio = payment._get_index_ratio(self.company_id)
        amount = sum(currency.round(own * value * ratio / 100) for value in (payment.income_amount, payment.amortization_amount))

        def _set_value(item, value, holding, names):
            """:param holding: pool or lot, whose value in both currencies gives the rate of the part"""
            cost, amount_currency, adjustment, adjustment_currency = (holding[name] for name in names)
            company_value = company_currency.round(
                value * (cost + adjustment) / ((amount_currency + adjustment_currency) or 1.0))
            item.update(
                adjustment=company_currency.round(company_value - item["cost"]),
                adjustment_currency=currency.round(value - item["amount_currency"]))

        if pool.cost_method != "fifo":
            _set_value(taken, amount, pool, AMOUNT_FIELDS)
            return selected, taken
        # Each lot, the part of its units. A sale may have taken the lots of
        # other account: what they no longer have is a result.
        held = sum(item["lot"].remaining_quantity for item in selected)
        whole = max(held, total)
        pending = currency.round(amount * held / whole) if pool._compare_quantity(whole, 0) > 0 else 0.0
        for item in selected:
            value = pending
            if item is not selected[-1]:
                value = currency.round(amount * item["lot"].remaining_quantity / whole)
            pending = currency.round(pending - value)
            _set_value(item, value, item["lot"], ["remaining_%s" % name for name in AMOUNT_FIELDS])
        return selected, pool._get_disposal_cost(0.0, selected)

    def _get_sale_result_accounts(self, profile):
        if self.operation_type == "payment" and self._is_amortized_cost():
            return profile.interest_income_account_id, profile.interest_expense_account_id, _("Interest difference")
        return super()._get_sale_result_accounts(profile)

    def _get_dated_journals(self, profile):
        journals = super()._get_dated_journals(profile)
        return journals | profile.misc_journal_id if self._is_amortized_cost() else journals

    def _compute_preview(self):
        """The estimated result does not include the interest until the sale."""
        super()._compute_preview()
        for operation in self:
            if operation.operation_type != "sell" or not operation.estimated_cost or not operation._is_amortized_cost():
                continue
            pool = self.env["investment.cost.pool"]._find(
                operation.company_id, operation.instrument_id, operation.account_id)
            items = operation.trade_date and operation.trade_date > pool._get_booked_date() and pool._get_accrued_interest(
                operation.trade_date)
            if not items:
                continue
            if pool.cost_method == "fifo":
                interest = {item["lot"]: item["adjustment"] for item in items}
                amount = sum(
                    interest.get(item["lot"], 0.0) * item["quantity"] / item["lot"].remaining_quantity
                    for item in pool._select_lots(operation.quantity))
            else:
                amount = items[0]["adjustment"] * operation.quantity / pool.quantity
            amount = operation.company_currency_id.round(amount)
            operation.estimated_adjustment += amount
            operation.estimated_result -= amount

    @api.depends("operation_type", "instrument_id.payment_ids", "instrument_id.adjustment_index", "instrument_id.index_base_value",
                 "account_id", "quantity", "gross_amount", "charges_amount", "rate",
                 "trade_date", "acquisition_date", "opening_book_value", "state", "currency_id")
    def _compute_effective_rate(self):
        """Of what is bought or loaded, on its own."""
        Pool = self.env["investment.cost.pool"]
        for operation in self:
            operation.effective_rate = operation.has_effective_rate = False
            bond = operation.instrument_id
            if (operation.operation_type not in ("buy", "opening") or not operation.trade_date or operation.quantity <= 0
                    or not bond.is_schedule_complete or not operation._is_amortized_cost()):
                continue
            value, rate = operation.gross_amount, operation._get_bond_currency_rate()
            if operation.operation_type == "opening" and operation.opening_book_value:
                value = operation.opening_book_value / rate if rate else 0.0
            else:
                profile = operation.profile_id or bond._get_effective_parameter("profile_id", operation.company_id)[0]
                if operation._are_charges_in_cost(profile):
                    value += operation.charges_amount
                if operation.currency_id != bond.currency_id:
                    value = value * operation.rate / rate if rate else 0.0
            ratio = bond._get_index_ratio(operation.company_id, bond._get_day_index_date(operation.trade_date))
            value = value / ratio if ratio else 0.0
            percent = Pool._get_annual_percent(Pool._solve_rate(value, [
                payment._get_flow(operation.trade_date, operation.quantity)
                for payment in operation._get_entitled_payments()]))
            operation.update({"effective_rate": percent or 0.0, "has_effective_rate": percent is not None})
