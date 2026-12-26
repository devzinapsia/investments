from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .investment_cost_pool import AMOUNT_FIELDS
from .res_company import COST_METHODS, COST_SCOPES, DOLLARS


class InvestmentOperation(models.Model):
    """Change of the cost method or scope of an instrument with operations.

    It applies from its date on: every unit goes on with the same total cost
    and book value, there is no entry, and what was before does not change.
    """

    _inherit = "investment.operation"

    new_cost_method = fields.Selection(COST_METHODS, string="New cost method", tracking=True)
    new_cost_scope = fields.Selection(COST_SCOPES, string="New cost scope", tracking=True)
    old_cost_method = fields.Selection(COST_METHODS, string="Previous cost method", readonly=True, copy=False)
    old_cost_scope = fields.Selection(COST_SCOPES, string="Previous cost scope", readonly=True, copy=False)
    new_dollar = fields.Selection(DOLLARS, string="New dollar", tracking=True, help="Leave it empty to keep the current one.")
    old_dollar = fields.Selection(DOLLARS, string="Previous dollar", readonly=True, copy=False)
    reason = fields.Char(tracking=True, help="Why the cost rule changes.")

    def _validate_cost_change(self):
        if self.account_id or self.quantity or self.price:
            raise UserError(_("A change of the cost rule applies to every account: it has no account, quantity nor price."))
        if not self.new_cost_method or not self.new_cost_scope:
            raise UserError(_("Choose the new cost method and scope."))
        if self.new_dollar in ("mep", "ccl") and not self.instrument_id.type_id.allows_dollar:
            raise UserError(_(
                "%(type)s always uses the official rate: MEP and CCL are only for the instrument types that allow them.",
                type=self.instrument_id.type_id.display_name,
            ))
        if not (self.reason or "").strip():
            raise UserError(_("Write the reason of the change."))

    def _process_cost_change(self):
        pools = self._get_company_pools()
        if not pools:
            raise UserError(_(
                "%(name)s has no operations yet: change its parameters instead.", name=self.instrument_id.display_name))
        old_rule = pools[0].cost_method, pools[0].cost_scope, pools[0].dollar
        new_dollar = self.new_dollar or pools[0].dollar
        if old_rule == (self.new_cost_method, self.new_cost_scope, new_dollar):
            raise UserError(_("%(name)s already has this cost method, scope and dollar.", name=self.instrument_id.display_name))
        gap = self._get_dollar_change(pools, new_dollar)
        pieces = []
        for pool in pools:
            if pool._compare_quantity(pool.quantity, 0) > 0:
                pieces += self._get_cost_change_pieces(pool)
        # Before consuming the lots: the gap no valuation has booked, plus the one of this change.
        gaps = {piece["lot"]: self._get_changed_gap(piece["lot"], gap) for piece in pieces}
        # From here on, the pools are found and created with the new rule.
        pools.write({"cost_method": self.new_cost_method, "cost_scope": self.new_cost_scope, "dollar": new_dollar})
        targets = {}
        for piece in pieces:
            account = piece["account"]
            if account not in targets:
                targets[account] = pools._find_or_create(self.company_id, self.instrument_id, account)
            piece["target"] = targets[account]
        created = pools.union(*targets.values()) - pools
        created._lock()
        created.asset_account_id = pools.asset_account_id[:1]
        for pool in pools.filtered(lambda item: any(piece["source"] == item for piece in pieces)):
            self._consume_lots(pool._select_lots(pool.quantity))
        self._create_lots([self._prepare_cost_change_lot(piece, gaps[piece["lot"]]) for piece in pieces])
        if pieces:
            self._move_cost_change(pieces)
        else:
            self._record_cost_change(pools)
        return {"old_cost_method": old_rule[0], "old_cost_scope": old_rule[1], "old_dollar": old_rule[2], "new_dollar": new_dollar}

    def _get_dollar_change(self, pools, new_dollar):
        """New dollar minus the previous one, on the date of the change."""
        Rate = self.env["investment.fx.rate"]
        dollar = Rate._get_dollar()
        if (new_dollar == pools[0].dollar or self.company_id.currency_id == dollar
                or dollar not in pools.lot_ids.filtered("remaining_quantity").currency_id):
            return 0.0
        rates = [Rate._get_rates(self.company_id, name, [self.trade_date]).get(self.trade_date)
                 for name in (pools[0].dollar, new_dollar)]
        if not all(rates):
            raise UserError(_("Both dollars, the previous and the new one, need a rate on the date of the change."))
        return rates[1] - rates[0]

    def _get_changed_gap(self, lot, gap):
        if not gap or lot.currency_id != self.env["investment.fx.rate"]._get_dollar():
            return lot._get_pending_gap()
        # The change applies to the whole book value, valuations included, and
        # the gap of a lot is per unit of its original cost.
        pool = lot.pool_id
        ratio = 1.0
        if pool.amount_currency:
            ratio += pool.adjustment_currency / pool.amount_currency
        return lot._get_pending_gap() + gap * ratio

    def _get_cost_change_pieces(self, pool):
        """Part of each lot that corresponds to each account, by its share of
        the holding, with the book amounts it takes from the pool.

        The biggest lot and the biggest account take the rounding.
        """
        held = [(account, quantity) for account, quantity in self.env["investment.ledger"].sudo()._read_group(
            [("pool_id", "=", pool.id)], ["account_id"], ["quantity:sum"])
            if account and pool._compare_quantity(quantity, 0) > 0]
        held.sort(key=lambda item: (item[1], item[0].id))
        lots = pool.lot_ids.filtered(lambda lot: pool._compare_quantity(lot.remaining_quantity, 0) > 0).sorted(
            lambda lot: (lot.remaining_quantity, lot.id))
        is_fifo = pool.cost_method == "fifo"
        pending_pool = {name: pool[name] for name in AMOUNT_FIELDS}
        pending_account = dict(held)
        pieces = []
        for lot in lots:
            own = {
                "cost": lot.remaining_cost, "amount_currency": lot.remaining_amount_currency,
                "adjustment": lot.remaining_adjustment, "adjustment_currency": lot.remaining_adjustment_currency}
            amounts = own
            if not is_fifo:
                # With the average, every unit has the same cost.
                ratio = lot.remaining_quantity / pool.quantity
                amounts = {name: pending_pool[name] if lot == lots[-1] else self._round_amount(name, pool[name] * ratio, lot)
                           for name in AMOUNT_FIELDS}
                if not pool.currency_id:
                    amounts.update(amount_currency=own["amount_currency"], adjustment_currency=0.0)
                pending_pool = {name: pending_pool[name] - amounts[name] for name in AMOUNT_FIELDS}
            pending_quantity, pending_book, pending_own = lot.remaining_quantity, dict(amounts), dict(own)
            for account, held_quantity in held:
                is_last = account == held[-1][0]
                if lot == lots[-1]:
                    quantity = pending_account[account]
                elif is_last:
                    quantity = pending_quantity
                else:
                    quantity = lot.remaining_quantity * held_quantity / pool.quantity
                quantity = pool._round_quantity(quantity)
                share = quantity / lot.remaining_quantity
                book, trace = (
                    {name: self._round_amount(name, pending[name] if is_last else total[name] * share, lot)
                     for name in AMOUNT_FIELDS}
                    for pending, total in ((pending_book, amounts), (pending_own, own)))
                pending_quantity = pool._round_quantity(pending_quantity - quantity)
                pending_account[account] = pool._round_quantity(pending_account[account] - quantity)
                for name in AMOUNT_FIELDS:
                    pending_book[name] -= book[name]
                    pending_own[name] -= trace[name]
                if quantity > 0:
                    pieces.append({
                        "source": pool, "account": account, "lot": lot, "quantity": quantity, "book": book, "trace": trace,
                        "currency": pool.currency_id, "is_mixed": pool.is_adjustment_mixed, "was_fifo": is_fifo,
                    })
        return pieces

    @api.model
    def _round_amount(self, name, amount, lot):
        currency = lot.currency_id if name in ("amount_currency", "adjustment_currency") else lot.company_currency_id
        return currency.round(amount)

    def _prepare_cost_change_lot(self, piece, gap):
        """With FIFO the lot has the book cost. With the average it keeps the
        original one, only to trace it, and the adjustment is in the pool."""
        lot = piece["lot"]
        is_fifo = self.new_cost_method == "fifo"
        amounts = piece["book"] if is_fifo else {**piece["trace"], "adjustment": 0.0, "adjustment_currency": 0.0}
        return {
            "pool_id": piece["target"].id, "account_id": piece["account"].id, "origin_lot_id": lot.id, "date": lot.date,
            "initial_quantity": piece["quantity"], "remaining_quantity": piece["quantity"],
            "cost": amounts["cost"], "remaining_cost": amounts["cost"], "currency_id": lot.currency_id.id,
            "amount_currency": amounts["amount_currency"], "remaining_amount_currency": amounts["amount_currency"],
            "remaining_adjustment": amounts["adjustment"],
            "remaining_adjustment_currency": amounts["adjustment_currency"], "rate": lot.rate, "dollar_gap": gap,
        }

    def _move_cost_change(self, pieces):
        """Movements that take the holding of each account from its old pool
        to the new one, which can be the same."""
        moved = {}
        for piece in pieces:
            key = piece["source"], piece["target"], piece["account"]
            total = moved.setdefault(key, {"quantity": 0.0, **dict.fromkeys(AMOUNT_FIELDS, 0.0)})
            total["quantity"] += piece["quantity"]
            for name in AMOUNT_FIELDS:
                total[name] += piece["book"][name]
        lines, changes = [], {}

        def _add(pool, account, sign, total, currency, is_mixed):
            values = {name: sign * total[name] for name in ("quantity", *AMOUNT_FIELDS)}
            if not currency:
                values.update(amount_currency=0.0, adjustment_currency=0.0)
            elif is_mixed:
                values["adjustment_currency"] = 0.0
            values["quantity"] = pool._round_quantity(values["quantity"])
            lines.append({
                "pool_id": pool.id, "account_id": account.id, "currency_id": currency.id, "is_adjustment_mixed": is_mixed,
                **values})
            change = changes.setdefault((pool, sign), {
                **dict.fromkeys(("quantity", *AMOUNT_FIELDS), 0.0), "currency_id": currency.id, "is_adjustment_mixed": is_mixed})
            for name, value in values.items():
                change[name] += value

        for (source, _target, account), total in moved.items():
            _add(source, account, -1, total, source.currency_id, source.is_adjustment_mixed)
        for (_source, target, account), total in moved.items():
            own = [piece for piece in pieces if piece["target"] == target]
            currencies = {piece["currency"] for piece in own}
            currency = currencies.pop() if len(currencies) == 1 else self.env["res.currency"]
            # An average of several currencies cannot be taken back to each lot.
            is_mixed = any(piece["is_mixed"] or (not piece["was_fifo"] and not piece["currency"]) for piece in own)
            _add(target, account, 1, total, currency, is_mixed)
        self._create_ledger(lines)
        for (pool, sign), change in changes.items():
            pool._apply_movement(change, "in" if sign > 0 else "out", self)

    def _record_cost_change(self, pools):
        """Without holdings nothing moves, but an empty movement leaves the
        change in the ledger, in its order among the other operations."""
        last = self.env["investment.ledger"].sudo().search([
            ("pool_id", "in", pools.ids), ("account_id", "!=", False)], order="id desc", limit=1)
        self._create_ledger([{"pool_id": last.pool_id.id, "account_id": last.account_id.id}])
        last.pool_id._apply_movement(None, "adjust", self)

    def _undo_cost_change(self):
        self._get_company_pools().write({
            "cost_method": self.old_cost_method, "cost_scope": self.old_cost_scope, "dollar": self.old_dollar or "official"})


class InvestmentCostChange(models.TransientModel):
    """Changes the cost rule of several instruments at once."""

    _name = "investment.cost.change"
    _description = "Investment cost rule change"

    company_id = fields.Many2one("res.company", compute="_compute_company_id")
    instrument_ids = fields.Many2many("investment.instrument", string="Instruments", required=True)
    available_instrument_ids = fields.Many2many(
        "investment.instrument", string="Available instruments", compute="_compute_company_id")
    date = fields.Date(
        string="Effective date", required=True, default=fields.Date.context_today,
        help="The previous operations keep their cost and their results.",
    )
    cost_method = fields.Selection(COST_METHODS, string="New cost method", help="Leave it empty to keep the current one.")
    cost_scope = fields.Selection(COST_SCOPES, string="New cost scope", help="Leave it empty to keep the current one.")
    dollar = fields.Selection(DOLLARS, string="New dollar", help="Leave it empty to keep the current one.")
    reason = fields.Char(required=True)

    @api.depends_context("company")
    def _compute_company_id(self):
        pools = self.env["investment.cost.pool"].search([
            ("company_id", "=", self.env.company.id), ("last_operation_id", "!=", False)])
        self.company_id = self.env.company
        self.available_instrument_ids = pools.instrument_id.filtered(lambda item: not item.is_managed)

    def action_change(self):
        self.ensure_one()
        self.check_access("write")
        if not self.env.user.has_group("investment_portfolio.group_investment_admin"):
            raise AccessError(_("Only investment administrators can change the cost rule."))
        if not self.instrument_ids:
            raise UserError(_("Choose at least one instrument."))
        Pool, vals_list = self.env["investment.cost.pool"], []
        for instrument in self.instrument_ids:
            method, scope = Pool._get_rule(self.env.company, instrument)
            vals_list.append({
                "operation_type": "cost_change", "instrument_id": instrument.id, "trade_date": self.date,
                "new_cost_method": self.cost_method or method, "new_cost_scope": self.cost_scope or scope,
                "new_dollar": self.dollar, "reason": self.reason,
            })
        operations = self.env["investment.operation"].create(vals_list)
        operations.action_confirm()
        return {
            "type": "ir.actions.act_window", "name": _("Changes of the cost rule"), "res_model": "investment.operation",
            "view_mode": "list,form", "domain": [("id", "in", operations.ids)], "context": {"create": False},
        }
