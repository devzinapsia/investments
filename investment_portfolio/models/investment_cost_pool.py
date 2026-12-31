from odoo import _, api, fields, models
from odoo.exceptions import LockError, UserError
from odoo.tools import SQL, float_compare, float_is_zero, float_round

from .investment_accounting_profile import MEASUREMENT_METHODS
from .res_company import COST_METHODS, COST_SCOPES, DOLLARS

QUANTITY_PRECISION = "Investment quantity"
# What a movement carries besides the quantity, and what a pool accumulates.
AMOUNT_FIELDS = ("cost", "amount_currency", "adjustment", "adjustment_currency")


class InvestmentCostPool(models.Model):
    """Remaining quantity and cost of an instrument, per account or per company.

    Written only by the operation flow, with sudo after its checks. The
    amounts are the sum of the ledger lines of the pool.
    """

    _name = "investment.cost.pool"
    _description = "Investment cost pool"
    _order = "instrument_id, account_id, id"

    company_id = fields.Many2one("res.company", required=True, index=True, ondelete="restrict")
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    instrument_id = fields.Many2one("investment.instrument", required=True, index=True, ondelete="restrict")
    account_id = fields.Many2one(
        "investment.account", index=True, ondelete="restrict", help="Empty when the cost is unified per company.",
    )
    cost_method = fields.Selection(COST_METHODS, string="Cost method", required=True)
    cost_scope = fields.Selection(COST_SCOPES, string="Cost scope", required=True)
    dollar = fields.Selection(DOLLARS, string="Dollar", required=True, default="official")
    measurement_method = fields.Selection(
        MEASUREMENT_METHODS, string="Measurement method", required=True, default="fair_value",
        help="Fixed for the company and the instrument by the first operation.",
    )
    asset_account_id = fields.Many2one(
        "account.account", string="Investments account", ondelete="restrict",
        help="Fixed for the company and the instrument by the first operation.",
    )
    quantity = fields.Float(digits=QUANTITY_PRECISION)
    cost = fields.Monetary(currency_field="company_currency_id")
    currency_id = fields.Many2one(
        "res.currency", string="Original currency",
        help="Currency the holding was bought in. Empty if it mixes several, until the holding is sold out.",
    )
    amount_currency = fields.Monetary(string="Cost in original currency")
    adjustment = fields.Monetary(
        string="Holding adjustment", currency_field="company_currency_id",
        help="Holding results already booked by the valuations. The book value is the cost plus this amount.",
    )
    adjustment_currency = fields.Monetary(string="Adjustment in original currency")
    is_adjustment_mixed = fields.Boolean(
        string="Mixed adjustment",
        help="It was valued with a price in other currency than its cost: price and exchange results are not "
             "separated until the holding is sold out.",
    )
    book_value = fields.Monetary(
        string="Book value", currency_field="company_currency_id", compute="_compute_book_value")
    last_valuation_id = fields.Many2one(
        "investment.valuation", string="Last valuation", index="btree_not_null", ondelete="restrict",
    )
    last_operation_id = fields.Many2one(
        "investment.operation", string="Last operation", index="btree_not_null", ondelete="restrict",
    )
    lot_ids = fields.One2many("investment.lot", "pool_id", string="Lots")

    _pool_uniq = models.UniqueIndex(
        "(company_id, instrument_id, COALESCE(account_id, 0))",
        "Another operation is creating the same holding. Try again.",
    )
    _quantity_not_negative = models.Constraint("CHECK (quantity >= 0)", "The holding cannot be negative.")

    @api.depends("cost", "adjustment")
    def _compute_book_value(self):
        for pool in self:
            pool.book_value = pool.cost + pool.adjustment

    @api.depends("instrument_id", "account_id")
    def _compute_display_name(self):
        for pool in self:
            pool.display_name = " - ".join(filter(None, (pool.instrument_id.display_name, pool.account_id.name)))

    @api.model
    def _get_used_pool(self, company, instrument):
        """Any pool with operations: they all share the method and the scope."""
        return self.search([
            ("company_id", "=", company.id), ("instrument_id", "=", instrument.id), ("last_operation_id", "!=", False),
        ], limit=1)

    @api.model
    def _get_rule(self, company, instrument):
        """Cost method and scope: fixed for the company and the instrument by
        the first operation; until then, the parameters in force."""
        used = self._get_used_pool(company, instrument)
        if used:
            return used.cost_method, used.cost_scope
        return (instrument._get_effective_parameter("cost_method", company)[0],
                instrument._get_effective_parameter("cost_scope", company)[0])

    @api.model
    def _get_measurement(self, company, instrument, profile=None):
        """Measurement method: like the cost method, fixed by the first
        operation, so one holding never mixes two of them."""
        used = self._get_used_pool(company, instrument)
        if used:
            return used.measurement_method
        profile = profile or instrument._get_effective_parameter("profile_id", company)[0]
        return profile.measurement_method if profile else "fair_value"

    @api.model
    def _get_asset_account(self, company, instrument):
        """Investments account: like the cost method, fixed by the first
        operation, so a sale never credits other account than the purchase."""
        used = self.search([
            ("company_id", "=", company.id), ("instrument_id", "=", instrument.id),
            ("last_operation_id", "!=", False), ("asset_account_id", "!=", False),
        ], limit=1)
        if used:
            return used.asset_account_id
        product = instrument._get_effective_parameter("product_id", company)[0]
        if not product:
            raise UserError(_(
                "%(instrument)s has no product. Set one in the instrument or its type: it defines the account of "
                "the investment.",
                instrument=instrument.display_name,
            ))
        return product._get_investment_account(company)

    @api.model
    def _find(self, company, instrument, account):
        scope = self._get_rule(company, instrument)[1]
        return self.search([
            ("company_id", "=", company.id), ("instrument_id", "=", instrument.id),
            ("account_id", "=", account.id if scope == "account" else False),
        ], limit=1)

    @api.model
    def _find_or_create(self, company, instrument, account):
        method, scope = self._get_rule(company, instrument)
        dollar = instrument._get_dollar_type(company)
        measurement = self._get_measurement(company, instrument)
        pool = self._find(company, instrument, account)
        if not pool:
            return self.create({
                "company_id": company.id, "instrument_id": instrument.id,
                "account_id": account.id if scope == "account" else False,
                "cost_method": method, "cost_scope": scope, "dollar": dollar, "measurement_method": measurement,
            })
        rule = {"cost_method": method, "cost_scope": scope, "dollar": dollar, "measurement_method": measurement}
        if not pool.last_operation_id and any(pool[name] != value for name, value in rule.items()):
            # Every operation was cancelled: there is no history to keep.
            pool.write(rule)
        return pool

    def _lock(self):
        """Lock the pools before reading them, so two sales cannot use the same
        holding. A pool changed by a transaction already committed raises a
        serialization error, and Odoo runs the request again."""
        self.flush_recordset()
        try:
            self.lock_for_update(allow_referencing=True)
        except LockError as error:
            raise UserError(_("Another operation is using this holding. Try again in a moment.")) from error
        self.invalidate_recordset()

    def _touch(self):
        """A new version of the row, without changes: a transaction that began
        before finds it when it locks the pool, and Odoo runs it again."""
        self.flush_recordset()
        self.env.cr.execute(SQL("UPDATE investment_cost_pool SET id = id WHERE id IN %s", tuple(self.ids)))

    def _round_quantity(self, quantity):
        return float_round(quantity, precision_digits=self.env["decimal.precision"].precision_get(QUANTITY_PRECISION))

    def _compare_quantity(self, quantity, other):
        return float_compare(
            quantity, other, precision_digits=self.env["decimal.precision"].precision_get(QUANTITY_PRECISION))

    @api.model
    def _get_available_quantity(self, company, instrument, account):
        """Holding in one account, whatever the cost scope is."""
        [(quantity,)] = self.env["investment.ledger"]._read_group([
            ("company_id", "=", company.id), ("instrument_id", "=", instrument.id), ("account_id", "=", account.id),
        ], aggregates=["quantity:sum"])
        return self._round_quantity(quantity or 0.0)

    def _select_lots(self, quantity):
        """Lots that a disposal consumes, oldest first, without writing them.

        :return: list of dicts with lot, quantity and the AMOUNT_FIELDS
        """
        self.ensure_one()
        selected = []
        pending = quantity
        for lot in self.lot_ids.filtered(
            lambda lot: self._compare_quantity(lot.remaining_quantity, 0) > 0
        ).sorted(lambda lot: (lot.date, lot.id)):
            if self._compare_quantity(pending, 0) <= 0:
                break
            if self._compare_quantity(pending, lot.remaining_quantity) >= 0:
                # The whole lot, so no cents are left behind.
                taken, ratio = lot.remaining_quantity, 1.0
            else:
                taken, ratio = pending, pending / lot.remaining_quantity
            selected.append({
                "lot": lot, "quantity": taken,
                "cost": lot.company_currency_id.round(lot.remaining_cost * ratio),
                "amount_currency": lot.currency_id.round(lot.remaining_amount_currency * ratio),
                "adjustment": lot.company_currency_id.round(lot.remaining_adjustment * ratio),
                "adjustment_currency": lot.currency_id.round(lot.remaining_adjustment_currency * ratio),
            })
            pending = self._round_quantity(pending - taken)
        if self._compare_quantity(pending, 0) > 0:
            raise UserError(_("There is not enough holding of %(name)s.", name=self.display_name))
        return selected

    def _get_disposal_cost(self, quantity, selected):
        """Cost and accumulated adjustment of a disposal.

        :param selected: result of ``_select_lots``
        :return: dict with the AMOUNT_FIELDS, currency_id and is_adjustment_mixed.
            The currency is empty when the cost mixes several.
        """
        self.ensure_one()
        currency = self.currency_id
        if self.cost_method == "fifo":
            currency = currency.union(*(item["lot"].currency_id for item in selected))
            if len(currency) != 1:
                currency = currency.browse()
            amounts = {name: sum(item[name] for item in selected) for name in AMOUNT_FIELDS}
        else:
            is_all = self._compare_quantity(quantity, self.quantity) >= 0
            ratio = 1.0 if is_all else quantity / self.quantity
            amounts = {name: self[name] * ratio for name in AMOUNT_FIELDS}
        is_mixed = self.is_adjustment_mixed
        return {
            "cost": self.company_currency_id.round(amounts["cost"]),
            "adjustment": self.company_currency_id.round(amounts["adjustment"]),
            "currency_id": currency.id,
            "amount_currency": currency.round(amounts["amount_currency"]) if currency else 0.0,
            "adjustment_currency": currency.round(amounts["adjustment_currency"]) if currency and not is_mixed else 0.0,
            "is_adjustment_mixed": is_mixed,
        }

    def _get_amortized_cost(self, quantity, ratio, previous, record_date=None, total=0.0, payment_date=None):
        """Cost and accumulated adjustment that an amortization takes. Every
        unit has the same outstanding capital, so every lot gives its part.

        :param quantity: units of the account whose value is reduced
        :param ratio: part of the outstanding capital that is paid back
        :param previous: the same payment in other accounts of this pool. The
            parts are over the value before them, so their order is the same.
        :param record_date: with FIFO, only the lots bought up to this date
            give their part. The average does not tell them apart.
        :param total: the same as ``quantity``, for every account of the pool
        :param payment_date: an opening balance of this day or later was
            loaded without the capital of this payment
        :return: selected and taken, as ``_select_lots`` and ``_get_disposal_cost``
        """
        self.ensure_one()
        lots = self.lot_ids.filtered(lambda lot: self._compare_quantity(lot.remaining_quantity, 0) > 0)
        whole = self.quantity
        if self.cost_method == "fifo" and record_date:
            lots = lots.filtered(lambda lot: self._is_lot_entitled(lot, record_date, payment_date))
            # With unified cost a sale takes the oldest lots, even if its
            # account had bought them later: there may be less left than what
            # the accounts still have, and never gives more than its value.
            whole = max(sum(lots.mapped("remaining_quantity")), total)
        share = ratio * quantity / whole if self._compare_quantity(whole, 0) > 0 else 0.0
        consumptions = previous.consumption_ids.filtered(lambda item: not item.reversed)
        # The interest booked before them was already in the value they shared.
        lines = previous.ledger_ids.filtered(lambda line: line.pool_id == self and not line.is_accrual)
        selected = []
        for lot in lots:
            own = consumptions.filtered(lambda item, lot=lot: item.lot_id == lot)
            amounts = {}
            for name in AMOUNT_FIELDS:
                currency = lot.currency_id if name.endswith("_currency") else lot.company_currency_id
                amounts[name] = currency.round((lot["remaining_%s" % name] + sum(own.mapped(name))) * share)
            selected.append({"lot": lot, "quantity": 0.0, **amounts})
        if self.cost_method == "fifo":
            taken = self._get_disposal_cost(0.0, selected)
        else:
            # The ledger has what they took with the opposite sign.
            before = {name: self[name] - sum(lines.mapped(name)) for name in AMOUNT_FIELDS}
            currency = self.currency_id
            is_mixed = self.is_adjustment_mixed
            taken = {
                "cost": self.company_currency_id.round(before["cost"] * share),
                "adjustment": self.company_currency_id.round(before["adjustment"] * share),
                "currency_id": currency.id,
                "amount_currency": currency.round(before["amount_currency"] * share) if currency else 0.0,
                "adjustment_currency":
                    currency.round(before["adjustment_currency"] * share) if currency and not is_mixed else 0.0,
                "is_adjustment_mixed": is_mixed,
            }
        return selected, taken

    def _get_kept_quantities(self, record_date, payment_date):
        """Units of the record date still held, by account of the pool: the
        lowest balance since then. What is bought again later is new.

        :return: dict {account id: units}
        """
        self.ensure_one()
        domain = [
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id),
            ("account_id", "!=", False), ("operation_id", "!=", False),
            ("reversal_of_id", "=", False), ("reversal_ids", "=", False)]
        if self.cost_scope == "account":
            domain.append(("account_id", "=", self.account_id.id))
        # sudo: movements of the company of the pool, only their units.
        # By operation: a change of the cost takes and gives back the holding.
        movements = self.env["investment.ledger"].sudo()._read_group(
            domain, ["account_id", "operation_id"], ["quantity:sum", "id:min"])
        movements = [
            (operation._get_entitlement_date(payment_date), number, account, quantity)
            for account, operation, quantity, number in movements]
        balances, kept = {}, {}
        for day, _number, account, quantity in sorted(movements, key=lambda item: item[:2]):
            balance = balances[account.id] = self._round_quantity(balances.get(account.id, 0.0) + quantity)
            if day <= record_date:
                kept[account.id] = balance
            elif account.id in kept:
                kept[account.id] = min(kept[account.id], balance)
        return {account: max(quantity, 0.0) for account, quantity in kept.items()}

    def _is_lot_entitled(self, lot, record_date, payment_date):
        """Whether the units of a lot receive a payment. An opening balance of
        that day or later was loaded without its capital."""
        return lot.date <= record_date and not (
            payment_date and lot.operation_id.operation_type == "opening" and lot.operation_id.trade_date >= payment_date)

    @api.model
    def _get_empty_state(self):
        return {
            "quantity": 0.0, **dict.fromkeys(AMOUNT_FIELDS, 0.0), "currency_id": False, "is_adjustment_mixed": False}

    def _get_next_state(self, state, movement, kind):
        """Values of the pool after one movement.

        The original currency is kept while every purchase uses the same one.
        Once mixed, it stays empty until the holding is sold out.

        :param movement: dict with the quantity, the AMOUNT_FIELDS and the
            currency. The missing ones are zero.
        :param kind: "in" or "out" for what enters or leaves the holding,
            "adjust" for what changes its value or its units
        """
        movement = {**self._get_empty_state(), **movement}
        result = {"quantity": self._round_quantity(state["quantity"] + movement["quantity"])}
        for name in ("cost", "adjustment"):
            result[name] = self.company_currency_id.round(state[name] + movement[name])
        is_empty = self._compare_quantity(state["quantity"], 0) == 0
        currency_id = state["currency_id"]
        is_mixed = state["is_adjustment_mixed"] or movement["is_adjustment_mixed"]
        if self._compare_quantity(result["quantity"], 0) == 0:
            currency_id = False
        elif kind == "in" and is_empty:
            currency_id = movement["currency_id"]
        elif kind == "in" and movement["currency_id"] != currency_id:
            currency_id = False
        currency = self.env["res.currency"].browse(currency_id or [])
        result["currency_id"] = currency.id
        result["is_adjustment_mixed"] = bool(result["quantity"]) and is_mixed
        result["amount_currency"] = (
            currency.round(state["amount_currency"] + movement["amount_currency"]) if currency else 0.0)
        result["adjustment_currency"] = (
            currency.round(state["adjustment_currency"] + movement["adjustment_currency"])
            if currency and not is_mixed else 0.0)
        return result

    def _apply_movement(self, movement, kind, operation=None):
        """:param movement: see ``_get_next_state``, or None if only the
        operation has to be recorded"""
        self.ensure_one()
        vals = {}
        if movement is not None:
            state = {name: self[name] for name in self._get_empty_state()}
            vals = self._get_next_state({**state, "currency_id": self.currency_id.id}, movement, kind)
        if operation:
            vals["last_operation_id"] = operation.id
        self.write(vals)

    def _rebuild_from_ledger(self):
        """Recompute the pool from the movements that were not reversed."""
        for pool in self:
            state = self._get_empty_state()
            last_operation, last_valuation = self.env["investment.operation"], self.env["investment.valuation"]
            lines = self.env["investment.ledger"].search([
                ("pool_id", "=", pool.id), ("reversal_of_id", "=", False), ("reversal_ids", "=", False),
            ], order="id")
            for (operation, valuation, _accrual), group in lines.grouped(
                    lambda line: (line.operation_id, line.valuation_id, line.is_accrual)).items():
                last_operation, last_valuation = operation or last_operation, valuation or last_valuation
                quantity = pool._round_quantity(sum(group.mapped("quantity")))
                kind = group._get_kind()
                if kind != "adjust" and float_is_zero(quantity, precision_digits=12):
                    # A transfer inside a unified pool, or a change of the cost method.
                    if state["quantity"] and any(group.mapped("is_adjustment_mixed")):
                        state.update(is_adjustment_mixed=True, adjustment_currency=0.0)
                    continue
                state = pool._get_next_state(state, {
                    "quantity": quantity,
                    **{name: sum(group.mapped(name)) for name in AMOUNT_FIELDS},
                    "currency_id": group.currency_id.id if len(group.currency_id) == 1 else False,
                    "is_adjustment_mixed": any(group.mapped("is_adjustment_mixed")),
                }, kind)
            pool.write({**state, "last_operation_id": last_operation.id, "last_valuation_id": last_valuation.id})
