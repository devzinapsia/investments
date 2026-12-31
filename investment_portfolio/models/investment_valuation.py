from odoo import _, api, fields, models
from odoo.exceptions import AccessError, LockError, UserError
from odoo.fields import Command
from odoo.tools import format_date

from ..fields import Quantity
from .investment_cost_pool import QUANTITY_PRECISION
from .investment_quote_mixin import QUOTE_SOURCES

SEQUENCE_CODE = "investment.valuation"
# What the flow writes. Never accepted from the user.
FLOW_FIELDS = {
    "name", "state", "is_calculated", "line_ids", "move_ids", "confirmed_by_id", "confirmed_date", "reversed_by_id",
    "reversed_date", "price_result", "fx_result", "dollar_gap_result", "result", "missing_count", "issue_count",
}
# What must be the same in the draft and on confirmation.
COMPARED_FIELDS = (
    "pool_id", "quantity", "price_id", "price", "price_date", "rate", "previous_value", "new_value", "price_result",
    "fx_result", "dollar_gap_result", "index_result",
)


class InvestmentValuation(models.Model):
    """Holding result of the investments at fair value on a date.

    A draft touches neither the ledger nor the accounting. On confirmation,
    the change since the last book value goes to the pools, the lots, the
    ledger and one entry per result journal.
    """

    _name = "investment.valuation"
    _description = "Investment valuation"
    _inherit = ["investment.record.mixin", "mail.thread", "mail.activity.mixin"]
    _order = "date desc, id desc"

    name = fields.Char(string="Number", readonly=True, copy=False, index="trigram")
    company_id = fields.Many2one(
        "res.company", required=True, index=True, default=lambda self: self.env.company, ondelete="restrict")
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    date = fields.Date(required=True, default=fields.Date.context_today, copy=False, index=True, tracking=True)
    state = fields.Selection(
        [("draft", "Draft"), ("confirmed", "Confirmed"), ("reversed", "Reversed")],
        required=True, default="draft", readonly=True, copy=False, index=True, tracking=True,
    )
    is_calculated = fields.Boolean(string="Calculated", readonly=True, copy=False)
    line_ids = fields.One2many("investment.valuation.line", "valuation_id", string="Lines", copy=False)
    price_result = fields.Monetary(
        string="Price result", currency_field="company_currency_id", compute="_compute_totals", store=True)
    has_waiting = fields.Boolean(string="Has operations waiting for the close", compute="_compute_has_waiting")
    dollar_gap_result = fields.Monetary(
        string="Gap between dollars", currency_field="company_currency_id", compute="_compute_totals", store=True)
    fx_result = fields.Monetary(
        string="Exchange difference", currency_field="company_currency_id", compute="_compute_totals", store=True)
    result = fields.Monetary(
        string="Holding result", currency_field="company_currency_id", compute="_compute_totals", store=True)
    missing_count = fields.Integer(string="Holdings without value", compute="_compute_totals", store=True)
    issue_count = fields.Integer(string="Holdings with problems", compute="_compute_totals", store=True)
    move_ids = fields.One2many(
        "account.move", "investment_valuation_id", string="Entries", readonly=True,
        groups="account.group_account_readonly,account.group_account_invoice",
    )
    move_count = fields.Integer(string="Entry count", compute="_compute_move_count", compute_sudo=True)
    confirmed_by_id = fields.Many2one("res.users", string="Confirmed by", readonly=True, copy=False)
    confirmed_date = fields.Datetime(string="Confirmed on", readonly=True, copy=False)
    reversed_by_id = fields.Many2one("res.users", string="Reversed by", readonly=True, copy=False)
    reversed_date = fields.Datetime(string="Reversed on", readonly=True, copy=False)

    _confirmed_uniq = models.UniqueIndex(
        "(company_id, date) WHERE state = 'confirmed'", "There is already a confirmed valuation of this date.",
    )

    @api.depends("name", "date")
    def _compute_display_name(self):
        for valuation in self:
            valuation.display_name = valuation.name or _("Draft valuation")

    @api.depends("line_ids.price_result", "line_ids.fx_result", "line_ids.dollar_gap_result", "line_ids.issue", "line_ids.is_excluded")
    def _compute_totals(self):
        for valuation in self:
            lines = valuation.line_ids
            valuation.price_result = sum(lines.mapped("price_result"))
            valuation.fx_result = sum(lines.mapped("fx_result"))
            valuation.dollar_gap_result = sum(lines.mapped("dollar_gap_result"))
            valuation.result = valuation.price_result + valuation.fx_result + valuation.dollar_gap_result
            valuation.issue_count = len(lines.filtered("issue"))
            valuation.missing_count = len(lines.filtered(lambda line: line.issue and not line.is_excluded))

    @api.depends("move_ids")
    def _compute_move_count(self):
        for valuation in self:
            valuation.move_count = len(valuation.move_ids)

    # ------------------------------------------------------------------
    # Protection of the values
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        clean_list = []
        for vals in vals_list:
            if not self.env.su and any(
                    vals.get(name) for name in FLOW_FIELDS if (name, vals.get(name)) != ("state", "draft")):
                raise AccessError(_("The lines, the state and the results are set by the valuation itself."))
            # Explicit values, so default_* context keys and user defaults do not reach them.
            vals = {key: value for key, value in vals.items() if key not in FLOW_FIELDS}
            clean_list.append({
                **vals, "state": "draft", "is_calculated": False,
                **dict.fromkeys(("name", "confirmed_by_id", "confirmed_date", "reversed_by_id", "reversed_date"), False),
            })
        return super().create(clean_list)

    def write(self, vals):
        if not self.env.su:
            if (FLOW_FIELDS - {"line_ids"}) & set(vals):
                raise AccessError(_("The lines, the state and the results are set by the valuation itself."))
            # The rights and the values of each line are checked in the line.
            if any(command[0] != Command.UPDATE for command in vals.get("line_ids") or []):
                raise AccessError(_("The lines, the state and the results are set by the valuation itself."))
        if "date" in vals and any(valuation.state != "draft" for valuation in self):
            raise UserError(_("Only draft valuations can be changed."))
        changed = self.filtered(lambda item: "date" in vals and item.date != fields.Date.to_date(vals["date"]))
        result = super().write(vals)
        # sudo: the lines are only written by this flow. Those of other date are useless.
        if changed:
            changed.sudo().line_ids.unlink()
            changed.sudo().write({"is_calculated": False})
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if any(valuation.state != "draft" for valuation in self):
            raise UserError(_("Only draft valuations can be deleted."))

    def _check_accountant(self):
        self.check_access("write")
        if not self.env.su and not self.env.user.has_group("investment_portfolio.group_investment_accountant"):
            raise AccessError(_("Only accountants can value the investments."))

    def _lock_valuation(self, state):
        """Lock it, so it cannot be confirmed or reversed twice."""
        self.ensure_one()
        self.flush_recordset()
        try:
            self.lock_for_update(allow_referencing=True)
        except LockError as error:
            raise UserError(_("Another user is working on this valuation. Try again in a moment.")) from error
        self.invalidate_recordset(["state"])
        if self.state != state:
            raise UserError(_("%(valuation)s is not in the right state for this action.", valuation=self.display_name))

    # ------------------------------------------------------------------
    # Calculation
    # ------------------------------------------------------------------
    def action_calculate(self):
        self.ensure_one()
        self._check_accountant()
        valuation = self.with_company(self.company_id)
        valuation._lock_valuation("draft")
        valuation._check_date()
        lines = self.sudo().line_ids
        reasons = {line.pool_id: line.exclusion_reason for line in lines if line.is_excluded}
        lines.unlink()
        vals_list = valuation._prepare_lines()
        for vals in vals_list:
            reason = reasons.get(self.env["investment.cost.pool"].browse(vals["pool_id"]))
            if vals["issue"] and reason:
                vals.update(is_excluded=True, exclusion_reason=reason)
        # sudo: protected fields, after the checks above.
        self.sudo().write({"line_ids": [Command.create(vals) for vals in vals_list], "is_calculated": True})
        if self.company_id.sudo().investment_valuation_mode == "auto" and vals_list and not self.missing_count and not self.has_waiting:
            self.action_confirm()

    def _get_pools(self):
        """Holdings to value on the date."""
        self.ensure_one()
        # sudo: the user only reads the pools. Same company as the valuation,
        # after checking the access of the user to it.
        held = self.env["investment.ledger"].sudo()._read_group([
            ("company_id", "=", self.company_id.id), ("date", "<=", self.date),
        ], ["pool_id"], ["quantity:sum"])
        pools = self.env["investment.cost.pool"].sudo().union(
            *(pool for pool, quantity in held if pool._compare_quantity(quantity, 0) > 0))
        return pools.filtered(self._is_pool_valued).sorted("id")

    def _is_pool_valued(self, pool):
        """Extension point: other modules can value holdings that are not
        measured at fair value, e.g. with their accrued interest."""
        return pool.measurement_method == "fair_value"

    def _get_own_quotes(self, pools):
        """Extension point: holdings whose book value does not come from the
        market price, which the position still shows.

        :return: dict {pool: quote with the fields of a price, or None if it
            cannot be calculated}
        """
        return {}

    def _get_quote_value(self, pool, price):
        """Value of the holding in the currency of the price. Extension point,
        for the values that are not a price for each unit."""
        return pool.quantity * price.price / pool.instrument_id.price_base

    def _get_pending_pools(self, pools):
        """Extension point: holdings that cannot be valued because a payment
        already due was not registered."""
        return pools.browse()

    def _get_profile(self, pool):
        profile = pool.instrument_id._get_effective_parameter("profile_id", self.company_id)[0]
        if not profile:
            raise UserError(_(
                "%(instrument)s has no accounting profile. Set one in the instrument, its type or the settings.",
                instrument=pool.instrument_id.display_name,
            ))
        return profile

    def _check_date(self):
        if self.date > fields.Date.context_today(self):
            raise UserError(_("The date cannot be in the future."))
        last = self.search([
            ("company_id", "=", self.company_id.id), ("state", "=", "confirmed"), ("date", ">=", self.date)], limit=1)
        if last:
            raise UserError(_(
                "There is a confirmed valuation of %(date)s (%(valuation)s): the new one must be after it.",
                date=format_date(self.env, last.date), valuation=last.display_name,
            ))

    def _check_later_operations(self, pools):
        """The results of a sale depend on the book value: a valuation
        cannot be put before operations already confirmed."""
        for pool in pools:
            last = pool.last_operation_id
            if last.trade_date > self.date:
                raise UserError(_(
                    "%(holding)s has an operation after the valuation date: %(operation)s of %(date)s. Value the "
                    "investments before registering the operations of the next period.",
                    holding=pool.display_name, operation=last.display_name, date=format_date(self.env, last.trade_date),
                ))

    def _get_waiting_operations(self):
        return self.env["investment.operation"]._get_waiting_for([
            ("company_id", "=", self.company_id.id), ("trade_date", "<=", self.date)])

    def _get_waiting_pools(self, pools):
        """Holdings with operations up to the date that wait for the close."""
        operations = self._get_waiting_operations()
        return pools.filtered(lambda pool: any(
            operation.instrument_id == pool.instrument_id and pool.account_id in (operation.account_id, pool.account_id.browse())
            for operation in operations))

    @api.depends("state", "date", "company_id")
    def _compute_has_waiting(self):
        for valuation in self:
            valuation.has_waiting = bool(
                valuation.state == "draft" and valuation.date and valuation._get_waiting_operations())

    def _prepare_lines(self):
        """Values of the lines, in the order of the pools."""
        self.ensure_one()
        pools = self._get_pools()
        self._check_later_operations(pools)
        issues = {
            **dict.fromkeys(self._get_pending_pools(pools), "payment"),
            **dict.fromkeys(self._get_waiting_pools(pools), "waiting"),
        }
        quotes = self._get_own_quotes(pools)
        prices = self.env["investment.price"]._get_prices(self.company_id, pools.instrument_id, self.date)
        rates = {}
        vals_list = []
        for pool in pools:
            if pool in issues:
                vals_list.append({**self._prepare_line_vals(pool, None, None), "issue": issues[pool]})
                continue
            price = quotes[pool] if pool in quotes else prices.get(pool.instrument_id)
            key = price and (price.currency_id, pool.dollar)
            if price and key not in rates:
                rates[key] = self.env["investment.position.report"]._get_price_rate(
                    price, self.company_id, self.date)
            vals_list.append(self._prepare_line_vals(pool, price, price and rates[key]))
        return vals_list

    def _prepare_line_vals(self, pool, price, rate):
        """New value of one holding and how its change is explained (design,
        section 5). The accountant has to validate this split."""
        vals = {
            "pool_id": pool.id, "quantity": pool.quantity, "previous_value": pool.book_value,
            "issue": False, "new_value": 0.0, "price_result": 0.0, "fx_result": 0.0, "dollar_gap_result": 0.0,
            "is_split": False, "index_result": 0.0,
            "adjustment_currency": 0.0, "price_id": False, "price": 0.0, "price_date": False, "rate": 0.0,
        }
        if price:
            vals.update({
                "price_id": price.id, "price": price.price, "price_currency_id": price.currency_id.id,
                "price_date": price.date, "price_source": price.source, "price_base": pool.instrument_id.price_base,
                "rate": rate or 0.0,
            })
        if not price or not rate:
            vals["issue"] = "rate" if price else "price"
            return vals
        company_currency = self.company_currency_id
        value_currency = price.currency_id.round(self._get_quote_value(pool, price))
        new_value = company_currency.round(value_currency * rate)
        change = company_currency.round(new_value - pool.book_value)
        fx_result = gap_result = 0.0
        # Without the cost in the currency of the price there is no way to
        # tell the exchange difference: everything is price result.
        is_split = pool.currency_id == price.currency_id and not pool.is_adjustment_mixed
        if is_split:
            book_currency = pool.amount_currency + pool.adjustment_currency
            if price.currency_id != company_currency:
                gap_result = company_currency.round(
                    sum(lot.remaining_amount_currency * lot._get_pending_gap() for lot in pool.lot_ids))
                fx_result = company_currency.round(book_currency * rate - pool.book_value - gap_result)
            vals["adjustment_currency"] = price.currency_id.round(value_currency - book_currency)
        vals.update({
            "new_value": new_value, "is_split": is_split, "fx_result": fx_result,
            "dollar_gap_result": gap_result,
            # The rest, so both always add up to the change.
            "price_result": company_currency.round(change - fx_result - gap_result),
        })
        return vals

    # ------------------------------------------------------------------
    # Confirmation
    # ------------------------------------------------------------------
    def action_confirm(self):
        self.ensure_one()
        self._check_accountant()
        self.with_company(self.company_id)._confirm()

    def _confirm(self):
        self._lock_valuation("draft")
        self._check_date()
        # sudo: pools, lots and ledger are only written by the flows.
        valuation = self.sudo()
        lines = valuation.line_ids
        if not self.is_calculated or not lines:
            raise UserError(_("Calculate the valuation first: there is nothing to confirm."))
        pools = lines.pool_id
        pools._lock()
        self._check_unchanged()
        missing = lines.filtered(lambda line: line.issue and not line.is_excluded)
        if missing:
            raise UserError(_(
                "There is no valid price or rate, an operation waits for the close or a payment was not registered, in: "
                "%(names)s. Complete them, or exclude the holding with a reason.",
                names=", ".join(missing.pool_id.mapped("display_name")),
            ))
        valued = lines.filtered(lambda line: not line.is_excluded)
        profiles = {line: self._get_profile(line.pool_id).sudo() for line in valued}
        self.company_id._check_investment_lock_dates(
            self.date, self.env["account.journal"].sudo().union(*(item.misc_journal_id for item in profiles.values())))
        for line in valued:
            line._apply()
        valuation.write({
            "name": self._next_name(), "state": "confirmed", "confirmed_by_id": self.env.uid,
            "confirmed_date": fields.Datetime.now(),
        })
        self._create_entries(profiles)
        excluded = lines - valued
        if excluded:
            # sudo: a note of the flow, with the user who confirmed.
            self._message_log(body=_(
                "Holdings left out: %(names)s",
                names="; ".join("%s (%s)" % (line.pool_id.display_name, line.exclusion_reason) for line in excluded)))

    def _check_unchanged(self):
        """The draft may be old: confirm exactly what the user has reviewed."""
        def _key(vals):
            return tuple(
                round(vals[name], 6) if isinstance(vals[name], float) else vals[name] or False for name in COMPARED_FIELDS)

        current = {_key(vals) for vals in self._prepare_lines()}
        reviewed = {
            _key({name: line[name].id if isinstance(line[name], models.BaseModel) else line[name]
                  for name in COMPARED_FIELDS})
            for line in self.sudo().line_ids
        }
        if current != reviewed:
            raise UserError(_("The holdings, the prices or the rates have changed. Calculate the valuation again."))

    def _next_name(self):
        # sudo: users have no rights on sequences. One per company, created
        # the first time it is needed.
        Sequence = self.env["ir.sequence"].sudo().with_company(self.company_id)
        if not Sequence.search_count([("code", "=", SEQUENCE_CODE), ("company_id", "=", self.company_id.id)], limit=1):
            Sequence.create({
                "name": "Investment valuations", "code": SEQUENCE_CODE, "company_id": self.company_id.id,
                "prefix": "VAL/%(range_year)s/", "padding": 5, "use_date_range": True,
            })
        return Sequence.next_by_code(SEQUENCE_CODE, sequence_date=self.date)

    # ------------------------------------------------------------------
    # Entries
    # ------------------------------------------------------------------
    def _prepare_move_vals(self, journal, profiles):
        """Entry of the lines whose profile uses the journal, or None."""
        lines = []
        for line, profile in profiles.items():
            if profile.misc_journal_id == journal:
                lines += line._prepare_entry_lines(profile)
        if not lines:
            return None
        return {
            "move_type": "entry", "journal_id": journal.id, "company_id": self.company_id.id, "date": self.date,
            "ref": self.name, "investment_valuation_id": self.id, "investment_role": "valuation",
            "line_ids": [Command.create(vals) for vals in lines],
        }

    def _create_entries(self, profiles):
        env = self.env["investment.operation"]._get_clean_env(self.company_id)
        valuation = self.with_env(env)
        journals = env["account.journal"].union(*(profile.misc_journal_id for profile in profiles.values()))
        vals_list = [valuation._prepare_move_vals(journal, profiles) for journal in journals]
        moves = env["account.move"].create([vals for vals in vals_list if vals])
        valuation._check_entries(moves)
        if valuation.company_id.investment_posting_mode == "auto":
            moves._post(soft=False)
            valuation._check_entries(moves)

    def _check_entries(self, moves):
        """The entries must say the same as the ledger, to the cent."""
        for account, lines in self.line_ids.filtered(
                lambda line: not line.is_excluded).grouped(lambda line: line.pool_id.asset_account_id).items():
            balance = sum(moves.line_ids.filtered(lambda line: line.account_id == account).mapped("balance"))
            if (self.company_currency_id.compare_amounts(balance, sum(lines.mapped("result")))
                    or any(move.date != self.date for move in moves)):
                raise UserError(_(
                    "The entry of %(valuation)s does not match its lines. Nothing was saved.",
                    valuation=self.display_name,
                ))

    # ------------------------------------------------------------------
    # Reversal
    # ------------------------------------------------------------------
    def action_reverse(self):
        self.ensure_one()
        self._check_accountant()
        self.with_company(self.company_id)._reverse()

    def _reverse(self):
        self._lock_valuation("confirmed")
        later = self.search([
            ("company_id", "=", self.company_id.id), ("state", "=", "confirmed"), ("date", ">", self.date),
        ], order="date desc", limit=1)
        if later:
            raise UserError(_("Reverse first the last valuation: %(valuation)s.", valuation=later.display_name))
        # sudo: pools, lots and ledger are only written by the flows.
        valuation = self.sudo()
        lines = valuation.line_ids.filtered(lambda line: not line.is_excluded)
        pools = lines.pool_id
        pools._lock()
        ledger = self.env["investment.ledger"].sudo()
        movements = ledger.search([("valuation_id", "=", self.id), ("reversal_of_id", "=", False)])
        for movement in movements:
            after = ledger.search([
                ("pool_id", "=", movement.pool_id.id), ("id", ">", movement.id), ("reversal_of_id", "=", False),
                ("reversal_ids", "=", False), ("operation_id", "!=", False),
            ], order="id desc", limit=1).operation_id
            if after:
                raise UserError(_(
                    "%(holding)s has operations after the valuation. Cancel first %(operation)s.",
                    holding=movement.pool_id.display_name, operation=after.display_name,
                ))
        env = self.env["investment.operation"]._get_clean_env(self.company_id)
        moves = self.with_env(env).move_ids
        self.company_id._check_investment_lock_dates(self.date, moves.journal_id)
        lines.lot_adjustment_ids._undo()
        movements._create_reversals()
        pools._rebuild_from_ledger()
        valuation.write({
            "state": "reversed", "reversed_by_id": self.env.uid, "reversed_date": fields.Datetime.now()})
        moves.filtered(lambda move: move.state == "draft").button_cancel()
        posted = moves.filtered(lambda move: move.state == "posted")
        if posted:
            posted._reverse_moves([{
                "date": move.date, "journal_id": move.journal_id.id,
                "ref": _("Reversal of %(valuation)s", valuation=self.display_name),
                "investment_valuation_id": self.id, "investment_role": "valuation",
            } for move in posted], cancel=True)

    def action_open_documents(self):
        self.ensure_one()
        self.check_access("read")
        # The rights on account.move are checked when the list opens.
        return {
            "type": "ir.actions.act_window", "name": _("Entries of %(valuation)s", valuation=self.display_name),
            "res_model": "account.move", "view_mode": "list,form",
            "domain": [("investment_valuation_id", "=", self.id)], "context": {"create": False},
        }


class InvestmentValuationLine(models.Model):
    """One holding of the valuation, with a copy of the price that was used."""

    _name = "investment.valuation.line"
    _description = "Investment valuation line"
    _order = "id"
    _rec_name = "pool_id"

    valuation_id = fields.Many2one("investment.valuation", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one(related="valuation_id.company_id", store=True, index=True, precompute=True)
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    pool_id = fields.Many2one("investment.cost.pool", string="Holding", required=True, index=True, ondelete="restrict")
    instrument_id = fields.Many2one(related="pool_id.instrument_id", store=True, string="Instrument")
    account_id = fields.Many2one(related="pool_id.account_id", store=True, string="Account")
    quantity = Quantity(digits=QUANTITY_PRECISION)
    price_id = fields.Many2one("investment.price", string="Price used", index="btree_not_null", ondelete="set null")
    price = fields.Float(digits="Investment price", aggregator="avg")
    price_base = fields.Float(string="Price base", digits=QUANTITY_PRECISION, aggregator=None)
    price_currency_id = fields.Many2one("res.currency", string="Price currency")
    price_date = fields.Date(string="Price date")
    price_source = fields.Selection(QUOTE_SOURCES, string="Price source")
    rate = fields.Float(string="Exchange rate", digits=(16, 6), aggregator="avg")
    previous_value = fields.Monetary(string="Previous book value", currency_field="company_currency_id")
    new_value = fields.Monetary(string="New book value", currency_field="company_currency_id")
    price_result = fields.Monetary(string="Price result", currency_field="company_currency_id")
    fx_result = fields.Monetary(string="Exchange difference", currency_field="company_currency_id")
    index_result = fields.Monetary(
        string="Index adjustment", currency_field="company_currency_id",
        help="Part of the price or interest result that comes from the adjustment of the capital by its index.")
    dollar_gap_result = fields.Monetary(
        string="Gap between dollars", currency_field="company_currency_id",
        help="Part of the result that comes from buying at a rate other than the dollar of the instrument.")
    result = fields.Monetary(
        string="Holding result", currency_field="company_currency_id", compute="_compute_result", store=True)
    is_split = fields.Boolean(
        string="Price and exchange separated", help="Only if the cost and the price are in the same currency.")
    adjustment_currency = fields.Monetary(string="Adjustment in original currency", currency_field="price_currency_id")
    issue = fields.Selection(
        [("price", "Without a valid price"), ("rate", "Without a valid exchange rate"),
         ("waiting", "Waiting for the close"), ("payment", "Payment not registered")], string="Problem")
    is_excluded = fields.Boolean(string="Leave out")
    exclusion_reason = fields.Char(string="Reason")
    lot_adjustment_ids = fields.One2many("investment.lot.adjustment", "line_id", string="Lots")

    @api.depends("price_result", "fx_result", "dollar_gap_result")
    def _compute_result(self):
        for line in self:
            line.result = line.price_result + line.fx_result + line.dollar_gap_result

    @api.model_create_multi
    def create(self, vals_list):
        self._check_flow()
        return super().create(vals_list)

    def unlink(self):
        # Deleting a draft valuation deletes its lines in the database.
        self._check_flow()
        return super().unlink()

    def _check_flow(self):
        if not self.env.su:
            raise AccessError(_("The lines, the state and the results are set by the valuation itself."))

    def write(self, vals):
        if not self.env.su:
            if set(vals) - {"is_excluded", "exclusion_reason"}:
                self._check_flow()
            if any(line.valuation_id.state != "draft" for line in self):
                raise UserError(_("Only draft valuations can be changed."))
        if vals.get("exclusion_reason"):
            vals = {**vals, "exclusion_reason": vals["exclusion_reason"].strip()}
        result = super().write(vals)
        for line in self:
            if line.is_excluded and not line.issue:
                raise UserError(_("Only the holdings without a valid price or rate can be left out."))
            if line.is_excluded and not line.exclusion_reason:
                raise UserError(_("Write the reason to leave out %(holding)s.", holding=line.pool_id.display_name))
        return result

    # ------------------------------------------------------------------
    # Confirmation. Called with sudo after the checks of the valuation.
    # ------------------------------------------------------------------
    def _apply(self):
        """Take the change to the ledger, the pool and, with FIFO, the lots."""
        self.ensure_one()
        pool, valuation = self.pool_id, self.valuation_id
        movement = {
            "adjustment": self.result, "adjustment_currency": self.adjustment_currency,
            "currency_id": pool.currency_id.id, "is_adjustment_mixed": not self.is_split,
        }
        self.env["investment.ledger"].create([{
            "date": valuation.date, "valuation_id": valuation.id, "pool_id": pool.id, "company_id": pool.company_id.id,
            "account_id": pool.account_id.id, "instrument_id": pool.instrument_id.id, **movement,
        }])
        if pool.cost_method == "fifo":
            self._apply_to_lots()
        pool._apply_movement(movement, "adjust")
        pool.last_valuation_id = valuation

    def _get_lot_ratios(self, lots):
        """Part of the new value of each lot. Every unit is worth the same.
        Extension point."""
        return {lot: lot.remaining_quantity / self.pool_id.quantity for lot in lots}

    def _apply_to_lots(self):
        """Each lot gets what it needs to reach its part of the new value. The
        last one takes the cents."""
        pool = self.pool_id
        lots = pool.lot_ids.filtered(
            lambda lot: pool._compare_quantity(lot.remaining_quantity, 0) > 0).sorted(lambda lot: (lot.date, lot.id))
        company_currency, currency = self.company_currency_id, self.price_currency_id
        pending, pending_currency = self.result, self.adjustment_currency
        new_currency = pool.amount_currency + pool.adjustment_currency + self.adjustment_currency
        vals_list, ratios = [], self._get_lot_ratios(lots)
        for lot in lots:
            ratio = ratios[lot]
            adjustment, adjustment_currency = pending, pending_currency
            if lot != lots[-1]:
                adjustment = company_currency.round(
                    self.new_value * ratio - lot.remaining_cost - lot.remaining_adjustment)
                adjustment_currency = currency.round(
                    new_currency * ratio - lot.remaining_amount_currency - lot.remaining_adjustment_currency
                ) if self.is_split else 0.0
            pending = company_currency.round(pending - adjustment)
            pending_currency = currency.round(pending_currency - adjustment_currency)
            vals_list.append({
                "line_id": self.id, "lot_id": lot.id, "adjustment": adjustment, "adjustment_currency": adjustment_currency})
            lot.write({
                "remaining_adjustment": company_currency.round(lot.remaining_adjustment + adjustment),
                "remaining_adjustment_currency": currency.round(lot.remaining_adjustment_currency + adjustment_currency),
            })
        self.env["investment.lot.adjustment"].create(vals_list)

    def _prepare_entry_lines(self, profile):
        """Lines of the entry. Decision D-08: the accounts and the split
        are only decided here."""
        self.ensure_one()
        currency = self.company_currency_id
        name = _("Valuation of %(instrument)s", instrument=self.instrument_id.display_name)
        lines = []
        for account, balance, label in (
            (self.pool_id.asset_account_id, self.result, name),
            *((account, -amount, label) for account, amount, label in self._get_price_result_parts(profile, name)),
            (self._get_result_account(profile, "exchange", self.fx_result), -self.fx_result,
             _("%(name)s: exchange difference", name=name)),
            (profile.dollar_gap_account_id or self._get_result_account(profile, "exchange", self.dollar_gap_result),
             -self.dollar_gap_result, _("%(name)s: gap between dollars", name=name)),
        ):
            if not currency.is_zero(balance):
                lines.append({
                    "account_id": account.id, "partner_id": self.account_id.partner_id.id, "name": label,
                    "balance": balance, "tax_ids": [Command.clear()], "analytic_distribution": False,
                })
        return lines

    def _get_price_result_parts(self, profile, name):
        """Account, amount and label of what makes up the price result.
        Extension point: it always adds up to it."""
        rest = self.company_currency_id.round(self.price_result - self.index_result)
        account = profile.index_adjustment_account_id or self._get_result_account(profile, "holding", self.index_result)
        return [
            (account, self.index_result, self._get_index_result_label(name)),
            (self._get_result_account(profile, "holding", rest), rest, self._get_price_result_label(name)),
        ]

    def _get_index_result_label(self, name):
        return _("%(name)s: index adjustment", name=name)

    def _get_price_result_label(self, name):
        return _("%(name)s: price", name=name)

    def _get_result_account(self, profile, kind, amount):
        if amount > 0:
            return profile["%s_gain_account_id" % kind] or profile.interest_income_account_id
        return profile["%s_loss_account_id" % kind] or profile.interest_expense_account_id
