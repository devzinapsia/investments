from odoo import _, api, fields, models
from odoo.exceptions import LockError, UserError
from odoo.tools import float_compare, float_is_zero, float_round

from .res_company import COST_METHODS, COST_SCOPES

QUANTITY_PRECISION = "Investment quantity"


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
    last_operation_id = fields.Many2one(
        "investment.operation", string="Last operation", index="btree_not_null", ondelete="restrict",
    )
    lot_ids = fields.One2many("investment.lot", "pool_id", string="Lots")

    _pool_uniq = models.UniqueIndex(
        "(company_id, instrument_id, COALESCE(account_id, 0))",
        "Another operation is creating the same holding. Try again.",
    )
    _quantity_not_negative = models.Constraint("CHECK (quantity >= 0)", "The holding cannot be negative.")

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
        pool = self._find(company, instrument, account)
        if not pool:
            return self.create({
                "company_id": company.id, "instrument_id": instrument.id,
                "account_id": account.id if scope == "account" else False,
                "cost_method": method, "cost_scope": scope,
            })
        if not pool.last_operation_id and (pool.cost_method, pool.cost_scope) != (method, scope):
            # Every operation was cancelled: there is no history to keep.
            pool.write({"cost_method": method, "cost_scope": scope})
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

        :return: list of dicts with lot, quantity, cost and amount_currency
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
                taken, cost, amount = lot.remaining_quantity, lot.remaining_cost, lot.remaining_amount_currency
            else:
                taken = pending
                ratio = taken / lot.remaining_quantity
                cost = lot.company_currency_id.round(lot.remaining_cost * ratio)
                amount = lot.currency_id.round(lot.remaining_amount_currency * ratio)
            selected.append({"lot": lot, "quantity": taken, "cost": cost, "amount_currency": amount})
            pending = self._round_quantity(pending - taken)
        if self._compare_quantity(pending, 0) > 0:
            raise UserError(_("There is not enough holding of %(name)s.", name=self.display_name))
        return selected

    def _get_disposal_cost(self, quantity, selected):
        """Book cost of a disposal.

        :param selected: result of ``_select_lots``
        :return: tuple (cost, original currency, cost in that currency). The
            currency is empty when the cost mixes several.
        """
        self.ensure_one()
        no_currency = self.env["res.currency"]
        if self.cost_method == "fifo":
            currencies = no_currency.union(*(item["lot"].currency_id for item in selected))
            cost = self.company_currency_id.round(sum(item["cost"] for item in selected))
            if len(currencies) != 1:
                return cost, no_currency, 0.0
            return cost, currencies, currencies.round(sum(item["amount_currency"] for item in selected))
        if self._compare_quantity(quantity, self.quantity) >= 0:
            return self.cost, self.currency_id, self.amount_currency
        ratio = quantity / self.quantity
        amount = self.currency_id.round(self.amount_currency * ratio) if self.currency_id else 0.0
        return self.company_currency_id.round(self.cost * ratio), self.currency_id, amount

    def _get_next_state(self, state, quantity, cost, currency, amount_currency):
        """Values of the pool after one movement.

        The original currency is kept while every purchase uses the same one.
        Once mixed, it stays empty until the holding is sold out.
        """
        result = {
            "quantity": self._round_quantity(state["quantity"] + quantity),
            "cost": self.company_currency_id.round(state["cost"] + cost),
        }
        if self._compare_quantity(result["quantity"], 0) == 0:
            result_currency, amount = self.env["res.currency"], 0.0
        elif self._compare_quantity(state["quantity"], 0) == 0:
            result_currency, amount = currency, amount_currency
        elif state["currency_id"] and (quantity < 0 or currency.id == state["currency_id"]):
            result_currency = self.env["res.currency"].browse(state["currency_id"])
            amount = state["amount_currency"] + amount_currency
        else:
            result_currency, amount = self.env["res.currency"], 0.0
        result["currency_id"] = result_currency.id
        result["amount_currency"] = result_currency.round(amount) if result_currency else 0.0
        return result

    def _apply_movement(self, operation, quantity, cost, currency, amount_currency):
        self.ensure_one()
        state = {
            "quantity": self.quantity, "cost": self.cost,
            "currency_id": self.currency_id.id, "amount_currency": self.amount_currency,
        }
        if quantity:
            state = self._get_next_state(state, quantity, cost, currency, amount_currency)
        self.write({**state, "last_operation_id": operation.id})

    def _rebuild_from_ledger(self):
        """Recompute the pool from the movements that were not reversed."""
        for pool in self:
            state = {"quantity": 0.0, "cost": 0.0, "currency_id": False, "amount_currency": 0.0}
            last_operation = self.env["investment.operation"]
            lines = self.env["investment.ledger"].search([
                ("pool_id", "=", pool.id), ("reversal_of_id", "=", False), ("reversal_ids", "=", False),
            ], order="id")
            for operation, op_lines in lines.grouped("operation_id").items():
                last_operation = operation
                quantity = pool._round_quantity(sum(op_lines.mapped("quantity")))
                if float_is_zero(quantity, precision_digits=12):
                    continue  # a transfer inside a unified pool
                currency = op_lines.currency_id if len(op_lines.currency_id) == 1 else self.env["res.currency"]
                state = pool._get_next_state(
                    state, quantity, sum(op_lines.mapped("cost")), currency,
                    sum(op_lines.mapped("amount_currency")) if currency else 0.0,
                )
            pool.write({**state, "last_operation_id": last_operation.id})
