from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

from .investment_operation import COMPANY_TYPES
from .res_company import DOLLARS

WAITING_TYPES = ("buy", "sell")


class InvestmentOperation(models.Model):
    """Operations whose price or rate is only known at the close of the market.

    They reserve the quantity of a sale, but have no movements nor documents:
    the holding does not change until someone reviews and confirms them.
    """

    _inherit = "investment.operation"

    is_price_pending = fields.Boolean(string="Price from the close", readonly=True, copy=False)
    is_rate_pending = fields.Boolean(string="Rate from the close", readonly=True, copy=False)

    dollar_currency_id = fields.Many2one("res.currency", string="Dollar currency", compute="_compute_dollar_result")
    result_dollar = fields.Selection(DOLLARS, string="Dollar used", compute="_compute_dollar_result")
    dollar_rate = fields.Float(string="Rate of the dollar", digits=(16, 6), compute="_compute_dollar_result")
    dollar_amount = fields.Monetary(
        string="Amount in dollars", currency_field="dollar_currency_id", compute="_compute_dollar_result")
    dollar_cost = fields.Monetary(
        string="Cost in dollars", currency_field="dollar_currency_id", compute="_compute_dollar_result",
        help="What was paid for the purchases in dollars, and the others at the dollar of their own date.")
    dollar_result = fields.Monetary(
        string="Result in dollars", currency_field="dollar_currency_id", compute="_compute_dollar_result")
    has_dollar_amount = fields.Boolean(string="Has amount in dollars", compute="_compute_dollar_result")
    has_dollar_result = fields.Boolean(string="Has result in dollars", compute="_compute_dollar_result")

    # ------------------------------------------------------------------
    # Wait and go back
    # ------------------------------------------------------------------
    def action_wait(self):
        self.check_access("write")
        for operation in self.sorted(lambda op: (op.trade_date, op.id)):
            with operation._log_rejection("wait"):
                operation.with_company(operation.company_id)._wait()

    def _wait(self):
        self.ensure_one()
        self._lock_operation(("draft",))
        self._check_company()
        if self.operation_type not in WAITING_TYPES:
            raise UserError(_("Only purchases and sales can wait for the close."))
        self._refresh_dollar()
        if self._get_fixed_amount() and not self.price:
            self.price = self._get_implied_price()
        rate, rate_date = self._get_proposed_rate()
        # A rate of a previous day was only proposed: the one of the close is
        # missing. The one entered by the user is kept.
        is_old = rate_date and rate_date != self.trade_date and self.rate == self._round_rate(rate)
        is_rate_pending = self.is_foreign and (not self.rate or is_old)
        is_price_pending = not self.price
        if not is_price_pending and not is_rate_pending:
            raise UserError(_("The price and the exchange rate are complete: there is nothing to wait for."))
        self._validate_operation(
            self.instrument_id._get_effective_parameter("profile_id", self.company_id)[0], is_waiting=True)
        pool = self._get_pools(create=True)[0]
        pool._lock()
        self._check_chronology(pool)
        if self.operation_type == "sell":
            self._check_available(pool)
        pool._touch()
        # sudo: protected fields, after every check above.
        self.sudo().write({
            "state": "waiting", "is_price_pending": is_price_pending, "is_rate_pending": is_rate_pending,
            **({"rate": 0.0} if is_rate_pending else {}),
        })
        self._take_close_values()

    def action_stop_waiting(self):
        self.check_access("write")
        for operation in self:
            with operation._log_rejection("stop waiting"):
                operation.with_company(operation.company_id)._stop_waiting()

    def _stop_waiting(self):
        self.ensure_one()
        self._lock_operation(("waiting",))
        was_rate_pending = self.is_rate_pending
        # sudo: protected fields, after the checks above.
        self.sudo().write({"state": "draft", "is_price_pending": False, "is_rate_pending": False})
        if was_rate_pending:
            self.rate = self._get_proposed_rate()[0]

    # ------------------------------------------------------------------
    # Values of the close
    # ------------------------------------------------------------------
    def _round_rate(self, rate):
        return self._fields["rate"].convert_to_cache(rate, self)

    def _update_pending(self, vals):
        """What the user enters wins over the close; emptied, it is missing again."""
        for operation in self:
            pending = {"is_price_pending": operation.is_price_pending, "is_rate_pending": operation.is_rate_pending}
            if "price" in vals:
                pending["is_price_pending"] = not operation.price
            if "rate" in vals:
                pending["is_rate_pending"] = operation.is_foreign and not operation.rate
            # sudo: protected fields. The user has just written the values.
            operation.sudo().write(pending)
        self._take_close_values()

    @api.model
    def _get_waiting_for(self, domain):
        """Operations that wait for a quote, whoever loads it."""
        # sudo: who loads a price or a rate may not have access to the operations.
        return self.env["investment.operation"].sudo().search([("state", "=", "waiting"), *domain])

    def _take_close_values(self):
        """Complete what is missing with the quotes of the trade date only: one
        of another day is not the close. Nothing is confirmed."""
        # sudo: see _get_waiting_for. Only the values of the quotes are written.
        for operation in self.sudo():
            pending = {"is_price_pending": operation.is_price_pending, "is_rate_pending": operation.is_rate_pending}
            vals = {}
            if operation.is_price_pending:
                vals["price"] = operation._get_close_price()
            if operation.is_rate_pending:
                rate, rate_date = operation._get_proposed_rate()
                vals["rate"] = operation._round_rate(rate) if rate_date == operation.trade_date else 0.0
            if any(operation[name] != value for name, value in vals.items()):
                operation.write({**vals, **pending})

    def _get_close_price(self):
        """Price of the trade date, from a listing in the currency of the
        operation. With several and none chosen, it is not guessed."""
        self.ensure_one()
        listing = self.listing_id or self.instrument_id._get_valuation_listing(self.company_id)
        if listing.currency_id != self.currency_id:
            listing = not self.listing_id and self.instrument_id.listing_ids.filtered(
                lambda item: item.currency_id == self.currency_id)
        if not listing or len(listing) > 1:
            return 0.0
        return self.env["investment.price"].search([
            ("listing_id", "=", listing.id), ("date", "=", self.trade_date)])._sort_quotes()[:1].price

    # ------------------------------------------------------------------
    # Effects on the holding
    # ------------------------------------------------------------------
    def _get_reserved_quantity(self, account=None):
        """Units of the account in other sales that wait for the close."""
        self.ensure_one()
        # sudo: only a quantity, of the company and account of the operation.
        [(quantity,)] = self.env["investment.operation"].sudo()._read_group([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id._origin.id or self.instrument_id.id),
            ("account_id", "=", (account or self.account_id)._origin.id), ("state", "=", "waiting"),
            ("operation_type", "=", "sell"), ("id", "!=", self._origin.id),
        ], aggregates=["quantity:sum"])
        return self.env["investment.cost.pool"]._round_quantity(quantity or 0.0)

    def _check_reserved(self, accounts):
        """A cancellation cannot take the units of a sale that is waiting."""
        Pool = self.env["investment.cost.pool"]
        for account in accounts:
            reserved = self._get_reserved_quantity(account)
            if reserved and Pool._compare_quantity(
                    Pool.sudo()._get_available_quantity(self.company_id, self.instrument_id, account), reserved) < 0:
                raise UserError(_(
                    "%(account)s has %(reserved)s of %(instrument)s reserved by sales waiting for the close. "
                    "Take them back to draft first.",
                    account=account.display_name, reserved=reserved, instrument=self.instrument_id.display_name,
                ))

    def _raise_waiting(self, waiting):
        raise UserError(_(
            "%(operation)s, of %(date)s. Confirm it or take it back to draft first.",
            operation=waiting.display_name, date=format_date(self.env, waiting.trade_date),
        ))

    def _validate_dividend(self):
        """The holding of the record date is not known while a sale waits."""
        super()._validate_dividend()
        waiting = self._get_waiting_for([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id),
            ("account_id", "=", self.account_id.id), ("trade_date", "<=", self.record_date or self.trade_date),
        ])[:1]
        if waiting:
            self._raise_waiting(waiting)

    def _check_waiting(self, pools):
        """An operation that waits keeps its place: a later one of the same
        holding would change its cost. What changes every account, any."""
        domain = [("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id), ("id", "!=", self.id)]
        if self.operation_type not in COMPANY_TYPES:
            domain.append(("trade_date", "<", self.trade_date))
            if pools[:1].cost_scope == "account":
                domain.append(("account_id", "in", (self.account_id | self.dest_account_id).ids))
        waiting = self._get_waiting_for(domain)[-1:]
        if waiting:
            self._raise_waiting(waiting)

    # ------------------------------------------------------------------
    # Result in dollars. Only for management: it is not in the accounting.
    # ------------------------------------------------------------------
    @api.depends("state", "operation_type", "instrument_id", "currency_id", "trade_date", "gross_amount", "gross_company_amount")
    def _compute_dollar_result(self):
        """With the dollar of the instrument. Calculated when it is read, so it
        completes by itself when the rate of the date is loaded."""
        Rate, Report = self.env["investment.fx.rate"], self.env["investment.position.report"]
        dollar = Rate._get_dollar()
        for operation in self:
            company, day = operation.company_id, operation.trade_date
            operation.dollar_currency_id = dollar
            operation.result_dollar = operation.has_dollar_amount = operation.has_dollar_result = False
            operation.dollar_rate = operation.dollar_amount = operation.dollar_cost = operation.dollar_result = 0.0
            if (operation.state not in ("confirmed", "settled") or operation.operation_type not in WAITING_TYPES
                    or company.currency_id == dollar):
                continue
            kind = operation.result_dollar = operation.instrument_id._get_dollar_type(company, day)
            if operation.currency_id == dollar:
                operation.dollar_rate, amount = operation.rate, operation.gross_amount
            else:
                if kind == "official":
                    rate = Rate._get_rates(company, kind, [day]).get(day)
                else:
                    # The one of another day would look like the final one.
                    quote = Rate._get_quote(company, kind, day)
                    rate = quote.date == day and quote.rate
                if not rate:
                    continue
                operation.dollar_rate, amount = rate, dollar.round(operation.gross_company_amount / rate)
            operation.dollar_amount, operation.has_dollar_amount = amount, True
            if operation.operation_type != "sell":
                continue
            # sudo: the user already reads the operation and its holding.
            cost = Report._replay_dollars(company, operation.instrument_id.sudo(), day, kind, is_paid=True)[1].get(operation)
            if cost is not None:
                operation.dollar_cost = dollar.round(cost)
                operation.dollar_result = amount - operation.dollar_cost
                operation.has_dollar_result = True
