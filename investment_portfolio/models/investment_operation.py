import logging
from contextlib import contextmanager
from datetime import date

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, LockError, UserError, ValidationError
from odoo.tools import float_compare, format_date

from ..fields import Quantity
from .investment_cost_pool import AMOUNT_FIELDS, QUANTITY_PRECISION
from .res_company import DOLLARS

_logger = logging.getLogger(__name__)

SEQUENCE_CODE = "investment.operation"
# With an exact amount, how much the price can differ from the one it implies:
# institutions round the units and the price they inform.
PRICE_TOLERANCE = 0.001
# The institution pays them: charges and taxes are taken from the amount.
INCOME_TYPES = ("sell", "dividend", "payment")
CHARGE_TYPES = ("buy", *INCOME_TYPES)
# Without price nor amount.
QUANTITY_TYPES = ("transfer", "split", "cost_change")
# They change the holding of every account of the company.
COMPANY_TYPES = ("split", "cost_change")
# Operations whose own group is not the one of the operators.
RESTRICTED_TYPES = {"opening": "accountant", "split": "accountant", "cost_change": "admin"}
# Only registered by the flow of an asset module, for every account together.
MANAGED_TYPES = {"payment"}

# What the user enters: only while the operation is a draft.
DRAFT_FIELDS = {
    "exact_amount", "new_cost_method", "new_cost_scope", "new_dollar", "reason", "record_date", "ratio_new", "ratio_old",
    "operation_type", "account_id", "dest_account_id", "instrument_id", "listing_id", "trade_date",
    "settlement_date", "quantity", "price", "currency_id", "rate", "charge_ids", "external_ref",
    "analytic_distribution", "opening_without_entry", "opening_cost", "opening_book_value", "acquisition_date",
    "income_amount", "amortization_amount", "amortization_ratio",
}
# What can still be completed while the operation waits for the close.
WAITING_FIELDS = {"price", "rate", "charge_ids", "external_ref", "settlement_date", "analytic_distribution"}
# What the flow writes. Never accepted from the user.
FLOW_FIELDS = {
    "name", "state", "profile_id", "cost_amount", "adjustment_amount", "sale_result", "fx_result", "original_result",
    "dollar_gap_result", "old_dollar", "is_price_pending", "is_rate_pending",
    "confirmed_by_id", "confirmed_date", "cancelled_by_id", "cancelled_date",
    "lot_ids", "consumption_ids", "ledger_ids", "old_cost_method", "old_cost_scope",
    "asset_account_id", "asset_move_id", "charge_move_id", "withholding_move_id",
    "result_move_id", "accrual_move_id", "accrual_amount", "lot_adjustment_ids", "move_ids",
}
FLOW_LISTS = {"lot_ids", "consumption_ids", "ledger_ids", "lot_adjustment_ids", "move_ids"}
# Calculated and stored, and calculated again on confirmation.
COMPUTED_FIELDS = {
    "company_id", "partner_id", "gross_amount", "gross_company_amount", "charges_amount", "net_amount",
    "tax_amount", "total_amount", "dollar",
}
PROTECTED_FIELDS = FLOW_FIELDS | COMPUTED_FIELDS


class InvestmentOperation(models.Model):
    _name = "investment.operation"
    _description = "Investment operation"
    _inherit = ["investment.record.mixin", "analytic.mixin", "mail.thread", "mail.activity.mixin"]
    _order = "trade_date desc, id desc"
    _rec_names_search = ["name", "external_ref"]
    _check_company_auto = True
    _fixed_field = False  # a draft can change its account; see write()

    name = fields.Char(string="Number", readonly=True, copy=False, index="trigram")
    operation_type = fields.Selection(
        [("opening", "Opening balance"), ("buy", "Purchase"), ("sell", "Sale"), ("transfer", "Transfer of securities"),
         ("dividend", "Cash dividend"), ("payment", "Income and amortization"), ("split", "Split or stock dividend"),
         ("cost_change", "Change of the cost rule")],
        string="Operation type", required=True, default="buy", tracking=True, index=True,
    )
    state = fields.Selection(
        [("draft", "Draft"), ("waiting", "Waiting for the close"), ("confirmed", "Confirmed"), ("settled", "Settled"), ("cancelled", "Cancelled")],
        required=True, default="draft", readonly=True, copy=False, tracking=True, index=True,
    )
    account_id = fields.Many2one(
        "investment.account", index=True, ondelete="restrict", tracking=True,
        domain="[('company_id', 'in', allowed_company_ids)]",
        help="Empty in the splits and the changes of the cost rule: they apply to every account of the company.",
    )
    dest_account_id = fields.Many2one(
        "investment.account", string="Destination account", index="btree_not_null", ondelete="restrict",
        check_company=True, tracking=True,
    )
    partner_id = fields.Many2one(related="account_id.partner_id", store=True, string="Institution")
    company_id = fields.Many2one(
        "res.company", compute="_compute_company_id", store=True, index=True, precompute=True)
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    instrument_id = fields.Many2one(
        "investment.instrument", required=True, index=True, ondelete="restrict", check_company=True, tracking=True,
        domain="[('is_managed', '=', False)]",
    )
    listing_id = fields.Many2one(
        "investment.instrument.listing", ondelete="restrict", tracking=True,
        domain="[('instrument_id', '=', instrument_id)]",
    )
    profile_id = fields.Many2one(
        "investment.accounting.profile", string="Accounting profile", readonly=True, copy=False, ondelete="restrict",
        help="Accounting profile in force when the operation was confirmed.",
    )
    trade_date = fields.Date(
        string="Trade date", required=True, default=fields.Date.context_today, copy=False, tracking=True,
    )
    settlement_date = fields.Date(string="Settlement date", copy=False, tracking=True)
    quantity = Quantity(digits=QUANTITY_PRECISION, tracking=True)
    price = fields.Float(digits="Investment price", tracking=True)
    currency_id = fields.Many2one(
        "res.currency", required=True, compute="_compute_currency_id", store=True, readonly=False, precompute=True,
        tracking=True,
    )
    rate = fields.Float(
        string="Exchange rate", digits=(16, 6), compute="_compute_rate", store=True, readonly=False, precompute=True,
        tracking=True, help="Company currency per unit of the currency of the operation. The official rate is proposed.",
    )
    rate_date = fields.Date(string="Official rate date", compute="_compute_rate_date")
    is_foreign = fields.Boolean(string="In foreign currency", compute="_compute_is_foreign")
    charge_ids = fields.One2many("investment.operation.charge", "operation_id", string="Charges", copy=True)
    external_ref = fields.Char(
        string="Broker reference", copy=False, tracking=True,
        help="Number of the contract note. It cannot be repeated in the account.",
    )
    charge_product_ids = fields.Many2many(
        "product.product", string="Available charge products", compute="_compute_charge_product_ids")
    analytic_distribution = fields.Json(
        string="Analytic distribution",
        help="Applied to the charges and the results. Buying or selling the asset itself is not a cost nor an income.",
    )
    opening_without_entry = fields.Boolean(
        string="Without journal entry",
        help="Use it when the balance is already in the opening entry of the accounting.",
    )
    opening_cost = fields.Monetary(
        string="Exact total cost",
        help="Total cost of the opening balance, in its currency. If it is set, the price is calculated from it.",
    )
    opening_book_value = fields.Monetary(
        string="Book value at the cut-off date", currency_field="company_currency_id",
        help="Value of the holding in the accounting at the date of the opening balance, in company currency. What it "
             "gained before is not a result of the current period. If empty, the holding starts at its cost.",
    )
    exact_amount = fields.Monetary(
        string="Exact amount",
        help="Amount of the subscription or redemption, as the institution informs it. The price is checked against it.",
    )
    income_amount = fields.Monetary(
        string="Income", copy=False, help="Part of the payment that is income: it does not reduce the holding.")
    amortization_amount = fields.Monetary(
        string="Amortization", copy=False, help="Part of the payment that gives capital back.")
    amortization_ratio = fields.Float(
        string="Amortized part", digits=0, copy=False,
        help="Part of the outstanding capital that is paid back: 0.1 is 10%. With 1 it is the last payment, and the "
             "holding of the account ends.",
    )
    behavior = fields.Selection(related="instrument_id.type_id.behavior")
    record_date = fields.Date(
        string="Record date", copy=False, help="The dividend is paid for the holding of the account at this date.")
    ratio_new = fields.Float(
        string="New units", digits=QUANTITY_PRECISION, default=1.0, help="E.g. 2 new units for each 1, or 11 for each 10.")
    ratio_old = fields.Float(string="Old units", digits=QUANTITY_PRECISION, default=1.0)
    acquisition_date = fields.Date(
        string="Original purchase date", copy=False,
        help="Date of the lot, which sets the order of FIFO. The operation and its entry keep the trade date.",
    )

    gross_amount = fields.Monetary(string="Gross amount", compute="_compute_amounts", store=True)
    gross_company_amount = fields.Monetary(
        string="Gross amount in company currency", compute="_compute_amounts", store=True,
        currency_field="company_currency_id",
    )
    charges_amount = fields.Monetary(
        string="Total charges", compute="_compute_amounts", store=True, help="Commissions and fees, without VAT.",
    )
    net_amount = fields.Monetary(
        string="Net amount", compute="_compute_amounts", store=True, help="Gross amount plus or minus the charges, without VAT.",
    )
    tax_amount = fields.Monetary(string="VAT of the charges", compute="_compute_amounts", store=True)
    total_amount = fields.Monetary(
        string="Total", compute="_compute_amounts", store=True, help="Net amount plus or minus the VAT of the charges.",
    )

    cost_amount = fields.Monetary(
        string="Cost", currency_field="company_currency_id", readonly=True, copy=False,
        help="Cost added to the holding, or taken from it.",
    )
    adjustment_amount = fields.Monetary(
        string="Holding adjustment", currency_field="company_currency_id", readonly=True, copy=False,
        help="Holding results that the valuations had already booked for what was sold or transferred.",
    )
    sale_result = fields.Monetary(
        string="Sale result", currency_field="company_currency_id", readonly=True, copy=False,
        help="Against the book value: the original cost plus the holding results already booked.",
    )
    original_result = fields.Monetary(
        string="Gain over original cost", currency_field="company_currency_id", readonly=True, copy=False,
        help="Gross amount minus the original cost. Only informative: part of it may have been booked by the valuations.",
    )
    dollar = fields.Selection(
        DOLLARS, string="Dollar", compute="_compute_dollar", store=True, precompute=True,
        help="The one of the instrument, for the operations in dollars.")
    dollar_gap_result = fields.Monetary(
        string="Gap between dollars", currency_field="company_currency_id", readonly=True, copy=False,
        help="Part of the result that comes from buying at a rate other than the dollar of the instrument.")
    fx_result = fields.Monetary(
        string="Exchange difference", currency_field="company_currency_id", readonly=True, copy=False,
    )
    available_quantity = Quantity(
        string="Available in the account", digits=QUANTITY_PRECISION, compute="_compute_preview",
    )
    estimated_cost = fields.Monetary(
        string="Estimated cost", compute="_compute_preview", currency_field="company_currency_id",
    )
    estimated_adjustment = fields.Monetary(
        string="Estimated holding adjustment", compute="_compute_preview", currency_field="company_currency_id",
    )
    estimated_result = fields.Monetary(
        string="Estimated result", compute="_compute_preview", currency_field="company_currency_id",
    )

    lot_ids = fields.One2many("investment.lot", "operation_id", string="Lots created", readonly=True)
    lot_adjustment_ids = fields.One2many(
        "investment.lot.adjustment", "operation_id", string="Accrued interest of the lots", readonly=True)
    accrual_amount = fields.Monetary(
        string="Accrued interest", currency_field="company_currency_id", readonly=True, copy=False,
        help="Interest earned by the holding up to the operation, booked before it.")
    consumption_ids = fields.One2many(
        "investment.lot.consumption", "operation_id", string="Lots consumed", readonly=True)
    ledger_ids = fields.One2many("investment.ledger", "operation_id", string="Movements", readonly=True)

    confirmed_by_id = fields.Many2one("res.users", string="Confirmed by", readonly=True, copy=False)
    confirmed_date = fields.Datetime(string="Confirmed on", readonly=True, copy=False)
    cancelled_by_id = fields.Many2one("res.users", string="Cancelled by", readonly=True, copy=False)
    cancelled_date = fields.Datetime(string="Cancelled on", readonly=True, copy=False)

    _account_required = models.Constraint(
        "CHECK (account_id IS NOT NULL OR operation_type IN ('split', 'cost_change'))", "Choose the account of the operation.")
    _external_ref_uniq = models.UniqueIndex(
        "(account_id, external_ref) WHERE external_ref IS NOT NULL AND state != 'cancelled'",
        "There is already an operation with this broker reference in the account.",
    )
    _name_uniq = models.UniqueIndex(
        "(company_id, name) WHERE name IS NOT NULL", "Another operation has just taken this number. Try again.",
    )
    _values_not_negative = models.Constraint(
        "CHECK (quantity >= 0 AND price >= 0 AND rate >= 0)",
        "The quantity, the price and the exchange rate cannot be negative.",
    )

    # ------------------------------------------------------------------
    # Computes. Nothing is recalculated once the operation leaves draft.
    # ------------------------------------------------------------------
    @api.depends("account_id")
    def _compute_company_id(self):
        """What changes every account has none: it belongs to the active company, which
        Odoo has checked against the companies of the user."""
        for operation in self:
            operation.company_id = operation.account_id.company_id or operation.company_id or self.env.company

    @api.depends("name", "state", "instrument_id")
    def _compute_display_name(self):
        for operation in self:
            operation.display_name = operation.name or (
                _("Operation of %(instrument)s waiting for the close", instrument=operation.instrument_id.display_name)
                if operation.state == "waiting" else _("Draft operation"))

    @api.depends("instrument_id", "listing_id")
    def _compute_currency_id(self):
        for operation in self:
            if operation.state in (False, "draft"):
                operation.currency_id = (
                    operation.listing_id.currency_id or operation.instrument_id.currency_id
                    or operation.currency_id or self.env.company.currency_id
                )
            else:
                operation.currency_id = operation.currency_id

    @api.onchange("operation_type")
    def _onchange_operation_type(self):
        """Clear what the form hides for the new type: it would block the confirmation."""
        if self.operation_type != "transfer":
            self.dest_account_id = False
        else:
            self.listing_id = False
        if self.operation_type not in CHARGE_TYPES:
            self.charge_ids = False
        if self.operation_type in COMPANY_TYPES:
            self.account_id = self.listing_id = False
            self.quantity = self.price = 0.0
        if self.operation_type != "dividend":
            self.record_date = False
        if self.operation_type != "opening":
            self.opening_without_entry = self.opening_cost = self.opening_book_value = self.acquisition_date = False
        if self.operation_type not in ("buy", "sell"):
            self.exact_amount = False

    @api.onchange("operation_type", "account_id", "instrument_id", "record_date", "trade_date")
    def _onchange_dividend(self):
        if self.operation_type == "dividend" and self.account_id and self.instrument_id:
            self.quantity = self._get_record_quantity()

    def _get_record_quantity(self):
        """Holding of the account on the record date of the dividend."""
        [(quantity,)] = self.env["investment.ledger"]._read_group([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id._origin.id or self.instrument_id.id),
            ("account_id", "=", self.account_id._origin.id or self.account_id.id),
            ("date", "<=", self.record_date or self.trade_date),
        ], aggregates=["quantity:sum"])
        return self.env["investment.cost.pool"]._round_quantity(quantity or 0.0)

    @api.onchange("instrument_id")
    def _onchange_instrument_id(self):
        if self.behavior != "fund":
            self.exact_amount = False

    @api.onchange("opening_cost", "exact_amount", "quantity", "instrument_id", "currency_id")
    def _onchange_opening_cost(self):
        if self._has_opening_cost() or (self._get_fixed_amount() and not self.price):
            self.price = self._get_implied_price()

    def _has_opening_cost(self):
        return self.operation_type == "opening" and bool(self.opening_cost)

    def _get_fixed_amount(self):
        """Gross amount entered by the user instead of quantity by price."""
        self.ensure_one()
        if self.operation_type == "payment":
            return self.income_amount + self.amortization_amount
        return self.opening_cost if self.operation_type == "opening" else self.exact_amount

    def _get_implied_price(self):
        """Only informative: with its decimals it may not give the exact amount."""
        base = self.instrument_id.price_base or 1.0
        return self._get_fixed_amount() * base / self.quantity if self.quantity else 0.0

    @api.depends("instrument_id", "account_id", "currency_id")
    def _compute_dollar(self):
        """Only for the operations in dollars; the rest are official."""
        dollar = self.env["investment.fx.rate"]._get_dollar()
        for operation in self:
            if operation.state not in (False, "draft"):
                operation.dollar = operation.dollar or "official"
                continue
            company = operation.company_id or self.env.company
            is_dollar = operation.currency_id == dollar != company.currency_id
            operation.dollar = (
                operation.instrument_id._get_dollar_type(company) if is_dollar and operation.instrument_id else "official")

    def _get_proposed_rate(self):
        """Rate of the dollar of the instrument and its date. Without a MEP or
        CCL rate, the official one is never used instead."""
        self.ensure_one()
        if self.dollar not in ("mep", "ccl"):
            return self._get_official_rate()
        quote = self.env["investment.fx.rate"]._get_quote(
            self.company_id or self.env.company, self.dollar, self.trade_date or fields.Date.context_today(self))
        return quote.rate, quote.date

    def _get_dollar_gap(self):
        """What the rate of a purchase differs from the dollar of the instrument."""
        self.ensure_one()
        if self.operation_type != "buy" or self.dollar not in ("mep", "ccl"):
            return 0.0
        quote = self.env["investment.fx.rate"]._get_quote(self.company_id, self.dollar, self.trade_date)
        if not quote:
            raise UserError(_(
                "There is no %(dollar)s for %(date)s. Load it first: the official one is not used instead.",
                dollar=dict(self._fields["dollar"]._description_selection(self.env))[self.dollar],
                date=format_date(self.env, self.trade_date),
            ))
        return quote.rate - self.rate

    def _get_official_rate(self):
        """Official rate and its date, or (0, False) if there is none.

        Odoo answers 1 when a currency has no rate: that value is never used,
        so the currency of the operation needs its own rate.
        """
        self.ensure_one()
        company = self.company_id or self.env.company
        currency = self.currency_id
        date = self.trade_date or fields.Date.context_today(self)
        if not currency or currency == company.currency_id:
            return 1.0, False
        rate = self.env["res.currency.rate"].search([
            ("currency_id", "=", currency.id),
            ("company_id", "in", (False, company.root_id.id)), ("name", "<=", date),
        ], order="name desc", limit=1)
        if not rate:
            return 0.0, False
        return self.env["res.currency"]._get_conversion_rate(currency, company.currency_id, company, date), rate.name

    @api.depends("currency_id", "trade_date", "account_id", "dollar")
    def _compute_rate(self):
        for operation in self:
            if operation.state in (False, "draft"):
                operation.rate = operation._get_proposed_rate()[0]
            else:
                operation.rate = operation.rate

    @api.depends("currency_id", "trade_date", "account_id", "dollar")
    def _compute_rate_date(self):
        for operation in self:
            operation.rate_date = operation._get_proposed_rate()[1]

    @api.depends("currency_id", "account_id")
    def _compute_is_foreign(self):
        for operation in self:
            company = operation.company_id or self.env.company
            operation.is_foreign = bool(operation.currency_id) and operation.currency_id != company.currency_id

    @api.depends("operation_type", "instrument_id", "quantity", "price", "opening_cost", "exact_amount", "currency_id", "rate",
                 "income_amount", "amortization_amount", "charge_ids.amount",
                 "charge_ids.tax_ids")
    def _compute_amounts(self):
        for operation in self:
            if operation.state not in (False, "draft", "waiting"):
                for name in COMPUTED_FIELDS - {"company_id", "partner_id"}:
                    operation[name] = operation[name]
                continue
            operation._set_amounts()

    def _set_amounts(self):
        self.ensure_one()
        currency = self.currency_id or self.env.company.currency_id
        company_currency = self.company_currency_id or self.env.company.currency_id
        gross = 0.0
        if self.operation_type not in QUANTITY_TYPES:
            # The dividend is per unit, not for the price base.
            base = 1.0 if self.operation_type == "dividend" else self.instrument_id.price_base or 1.0
            gross = currency.round(self._get_fixed_amount() or self.quantity * self.price / base)
        charges = currency.round(sum(self.charge_ids.mapped("amount")))
        self.gross_amount = gross
        self.gross_company_amount = company_currency.round(gross * self.rate)
        self.charges_amount = charges
        self.net_amount = gross - charges if self.operation_type in INCOME_TYPES else gross + charges
        # sudo: only the rates of the taxes, to show the total.
        taxes = currency.round(sum(
            tax["amount"]
            for charge in self.charge_ids
            for tax in charge.sudo().tax_ids._origin.compute_all(charge.amount, currency)["taxes"]
        ))
        self.tax_amount = taxes
        self.total_amount = self.net_amount - taxes if self.operation_type in INCOME_TYPES else self.net_amount + taxes

    @api.depends("instrument_id", "account_id")
    @api.depends_context("company")
    def _compute_charge_product_ids(self):
        for operation in self:
            profile = operation.instrument_id and operation.instrument_id._get_effective_parameter(
                "profile_id", operation.company_id or self.env.company)[0]
            operation.charge_product_ids = profile.charge_product_ids if profile else False

    @api.depends("operation_type", "state", "account_id", "instrument_id", "quantity", "price", "currency_id", "rate")
    def _compute_preview(self):
        Pool = self.env["investment.cost.pool"]
        for operation in self:
            operation.available_quantity = operation.estimated_cost = operation.estimated_adjustment = 0.0
            operation.estimated_result = 0.0
            if (operation.state not in (False, "draft", "waiting") or operation.operation_type not in ("sell", "transfer")
                    or not operation.account_id or not operation.instrument_id):
                continue
            available = Pool._round_quantity(Pool._get_available_quantity(
                operation.company_id, operation.instrument_id, operation.account_id) - operation._get_reserved_quantity())
            operation.available_quantity = available
            if (operation.operation_type != "sell" or Pool._compare_quantity(operation.quantity, 0) <= 0
                    or Pool._compare_quantity(operation.quantity, available) > 0):
                continue
            pool = Pool._find(operation.company_id, operation.instrument_id, operation.account_id)
            taken = operation._get_consumed_cost(pool, pool._select_lots(operation.quantity))
            operation.estimated_cost = taken["cost"]
            operation.estimated_adjustment = taken["adjustment"]
            operation.estimated_result = operation.gross_company_amount - taken["cost"] - taken["adjustment"]

    # ------------------------------------------------------------------
    # Protection of the values
    # ------------------------------------------------------------------
    def _check_opening_access(self):
        if self.env.su:
            return
        if any(operation.operation_type in MANAGED_TYPES for operation in self):
            raise AccessError(_("The payments of a security are registered and cancelled from the security, for every account together."))
        for operation_type in set(self.mapped("operation_type")) & set(RESTRICTED_TYPES):
            role = RESTRICTED_TYPES[operation_type]
            if not self.env.user.has_group("investment_portfolio.group_investment_%s" % role):
                raise AccessError(
                    _("Only investment administrators can change the cost rule.") if role == "admin"
                    else _("Only accountants can register opening balances and splits."))

    @api.model
    def _normalize_vals(self, vals):
        if vals.get("external_ref"):
            vals["external_ref"] = vals["external_ref"].strip() or False
        elif "external_ref" in vals:
            vals["external_ref"] = False

    @api.model_create_multi
    def create(self, vals_list):
        clean_list = []
        for vals in vals_list:
            vals = dict(vals)
            if vals.pop("state", "draft") != "draft" or any(vals.get(name) for name in PROTECTED_FIELDS):
                raise AccessError(_("The state, the cost and the results are set by the operation itself."))
            # Explicit values, so default_* context keys and user defaults do
            # not reach them. The mixin takes care of the calculated ones.
            vals = {key: value for key, value in vals.items() if key not in PROTECTED_FIELDS}
            vals.update(dict.fromkeys(FLOW_FIELDS - FLOW_LISTS, False), state="draft")
            self._normalize_vals(vals)
            clean_list.append(vals)
        operations = super().create(clean_list)
        operations._check_opening_access()
        return operations

    def write(self, vals):
        vals = dict(vals)
        self._normalize_vals(vals)
        if not self.env.su and PROTECTED_FIELDS & set(vals):
            raise AccessError(_("The state, the cost and the results are set by the operation itself."))
        if DRAFT_FIELDS & set(vals):
            if any(operation.state not in ("draft", "waiting") for operation in self):
                raise UserError(_("Only draft operations can be changed. Cancel it and register it again."))
            if DRAFT_FIELDS - WAITING_FIELDS & set(vals) and any(operation.state == "waiting" for operation in self):
                raise UserError(_("While it waits for the close, only the missing values can be completed. Take it back to draft first."))
        self._check_opening_access()
        result = super().write(vals)
        self._check_opening_access()
        if not self.env.su and "account_id" in vals:
            # Record rules are checked before a write, not on its result.
            self.check_access("write")
        if "account_id" in vals:
            # The account sets the company, and Odoo only checks the fields written.
            self._check_company()
        if {"price", "rate"} & set(vals) and "is_price_pending" not in vals:
            self.filtered(lambda operation: operation.state == "waiting")._update_pending(vals)
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if any(operation.state != "draft" for operation in self):
            raise UserError(_("Only draft operations can be deleted."))

    # ------------------------------------------------------------------
    # Confirmation
    # ------------------------------------------------------------------
    def action_confirm(self):
        self.check_access("write")
        # The oldest first: the holdings only accept operations in order.
        for operation in self.sorted(lambda op: (op.trade_date, op.id)):
            with operation._log_rejection("confirm"):
                operation.with_company(operation.company_id)._confirm()

    def action_cancel(self):
        self.check_access("write")
        if not self.env.user.has_group("investment_portfolio.group_investment_accountant"):
            raise AccessError(_("Only accountants can cancel operations."))
        self._check_opening_access()
        # The last one confirmed first.
        for operation in self.sorted(lambda op: max(op.ledger_ids.ids, default=0), reverse=True):
            with operation._log_rejection("cancel"):
                operation.with_company(operation.company_id)._cancel()

    @contextmanager
    def _log_rejection(self, step):
        """Leave a trace of the rejected operations, without their data."""
        try:
            yield
        except UserError as error:
            _logger.info(
                "Investment operation %s: %s rejected, user %s (%s)", self.id, step, self.env.uid, type(error).__name__)
            raise

    def _lock_operation(self, states):
        """Lock the operation, so it cannot be confirmed or cancelled twice."""
        self.ensure_one()
        self.flush_recordset()
        try:
            self.lock_for_update(allow_referencing=True)
        except LockError as error:
            raise UserError(_("Another user is working on this operation. Try again in a moment.")) from error
        self.invalidate_recordset(["state"])
        if self.state not in states:
            raise UserError(_("%(operation)s is not in the right state for this action.", operation=self.display_name))

    def _get_pools(self, create=False):
        """Pools of the account and of the destination account; the same one
        when the cost is unified."""
        self.ensure_one()
        # sudo: users only read the pools. Same company as the operation,
        # after checking the access of the user to it.
        Pool = self.env["investment.cost.pool"].sudo()
        get = Pool._find_or_create if create else Pool._find
        pool = get(self.company_id, self.instrument_id, self.account_id)
        dest_pool = Pool
        if self.operation_type == "transfer":
            # The first pool has to exist before asking for the second one.
            dest_pool = get(self.company_id, self.instrument_id, self.dest_account_id)
        return pool, dest_pool

    def _confirm(self):
        self.ensure_one()
        self._lock_operation(("draft", "waiting"))
        self._check_company()
        self._check_opening_access()
        if self._has_opening_cost() or (self._get_fixed_amount() and not self.price):
            self.price = self._get_implied_price()
        self._refresh_dollar()
        # Never trust stored amounts: calculate them again.
        self.sudo()._set_amounts()
        profile = self.instrument_id._get_effective_parameter("profile_id", self.company_id)[0]
        self._validate_operation(profile)
        if self.operation_type == "dividend":
            # An income: the holding does not change.
            vals, asset_account = {}, self.env["account.account"]
        else:
            vals, asset_account = self._process_holding(profile)
            vals["accrual_amount"] = sum(self.ledger_ids.filtered("is_accrual").mapped("adjustment"))
        # sudo: protected fields, after every check above.
        self.sudo().write({
            **vals,
            "name": self._next_name(),
            "state": "confirmed", "is_price_pending": False, "is_rate_pending": False,
            "profile_id": profile.id,
            "asset_account_id": asset_account.id,
            "confirmed_by_id": self.env.uid,
            "confirmed_date": fields.Datetime.now(),
        })
        self._create_documents()

    def _refresh_dollar(self):
        """The parameter may have changed since the draft was created. The rate
        depends on the dollar, but the user has already reviewed it."""
        with self.env.protecting([self._fields["rate"]], self):
            # sudo: a calculated field.
            self.sudo()._compute_dollar()
            self.flush_recordset(["dollar"])

    def _process_holding(self, profile):
        """Ledger, lots and pools. Returns the results and the account of the
        investment."""
        if self.operation_type == "split":
            return self._process_split(), self.env["account.account"]
        if self.operation_type == "cost_change":
            return self._process_cost_change(), self.env["account.account"]
        pool, dest_pool = self._get_pools(create=True)
        pools = pool | dest_pool
        pools._lock()
        self._check_chronology(pools)
        self._check_waiting(pools)
        self._prepare_holding(pools)
        asset_account = pool._get_asset_account(self.company_id, self.instrument_id)
        pools.asset_account_id = asset_account
        if self.operation_type in ("opening", "buy"):
            vals = self._process_acquisition(pool, profile)
        elif self.operation_type == "sell":
            vals = self._process_sale(pool)
        elif self.operation_type == "payment":
            vals = self._process_payment(pool)
        else:
            vals = self._process_transfer(pool, dest_pool)
        return vals, asset_account

    def _prepare_holding(self, pools):
        """Extension point: the pools are locked and in order, but nothing has
        changed yet. Asset modules can reject the operation, or book before
        it what the holding has earned."""

    def _next_name(self):
        # sudo: users have no rights on sequences. One per company, created
        # the first time it is needed.
        Sequence = self.env["ir.sequence"].sudo().with_company(self.company_id)
        if not Sequence.search_count([("code", "=", SEQUENCE_CODE), ("company_id", "=", self.company_id.id)], limit=1):
            Sequence.create({
                "name": "Investment operations", "code": SEQUENCE_CODE, "company_id": self.company_id.id,
                "prefix": "OPI/%(range_year)s/", "padding": 5, "use_date_range": True,
            })
        return Sequence.next_by_code(SEQUENCE_CODE, sequence_date=self.trade_date)

    def _validate_operation(self, profile, is_waiting=False):
        """Checks before confirming. Asset modules extend it with their own.

        :param is_waiting: the price or the rate are not known yet
        """
        self.ensure_one()
        compare = self.env["investment.cost.pool"]._compare_quantity
        is_transfer = self.operation_type == "transfer"
        if not profile:
            raise UserError(_(
                "%(instrument)s has no accounting profile. Set one in the instrument, its type or the settings.",
                instrument=self.instrument_id.display_name,
            ))
        if (self.account_id and not self.account_id.active) or not self.instrument_id.active or (is_transfer and not self.dest_account_id.active):
            raise UserError(_("The account and the instrument must not be archived."))
        if self.listing_id and self.listing_id.instrument_id != self.instrument_id:
            raise UserError(_("The listing belongs to another instrument."))
        if self.operation_type == "split":
            self._validate_split()
        elif self.operation_type == "cost_change":
            self._validate_cost_change()
        elif compare(self.quantity, 0) <= 0:
            raise UserError(_("The quantity must be greater than zero."))
        if is_transfer:
            if self.dest_account_id == self.account_id:
                raise UserError(_("Choose a destination account other than the origin."))
        elif self.dest_account_id:
            raise UserError(_("Only transfers have a destination account."))
        elif self.operation_type not in QUANTITY_TYPES and not is_waiting:
            if self.rate <= 0:
                raise UserError(_("There is no exchange rate for %(currency)s on that date. Enter it.",
                                  currency=self.currency_id.name))
            if self.currency_id == self.company_currency_id and self.rate != 1:
                raise UserError(_("The exchange rate of the company currency must be 1."))
            if (self.price <= 0 and not self._get_fixed_amount()) or self.gross_amount <= 0 or self.gross_company_amount <= 0:
                raise UserError(_("The price and the amount must be greater than zero."))
        if self.charge_ids and self.operation_type not in CHARGE_TYPES:
            raise UserError(_("Only purchases, sales and dividends have charges."))
        self._validate_payment()
        if self.operation_type == "dividend":
            self._validate_dividend()
        if self.operation_type != "opening" and (self.opening_cost or self.opening_book_value or self.acquisition_date):
            raise UserError(_("Only opening balances have an exact cost, a book value and an original purchase date."))
        if self.opening_book_value < 0:
            raise UserError(_("The book value at the cut-off date cannot be negative."))
        self._validate_exact_amount()
        if self.acquisition_date and self.acquisition_date > self.trade_date:
            raise UserError(_("The original purchase date cannot be after the trade date."))
        if self.trade_date > fields.Date.context_today(self):
            raise UserError(_("The trade date cannot be in the future."))
        if self.settlement_date and self.settlement_date < self.trade_date:
            raise UserError(_("The settlement date cannot be before the trade date."))
        self._check_lock_dates(profile)

    def _validate_split(self):
        if self.account_id or self.quantity or self.price:
            raise UserError(_("A split applies to every account: it has no account, quantity nor price."))
        if self.ratio_new <= 0 or self.ratio_old <= 0 or self.ratio_new == self.ratio_old:
            raise UserError(_("Enter how many new units replace the old ones, e.g. 2 for each 1."))

    def _validate_payment(self):
        if self.operation_type != "payment":
            if self.income_amount or self.amortization_amount or self.amortization_ratio:
                raise UserError(_("Only the payments of a security have income and amortization."))
            return
        if self.income_amount < 0 or self.amortization_amount < 0:
            raise UserError(_("The income and the amortization cannot be negative."))
        if not 0 <= self.amortization_ratio <= 1 or bool(self.amortization_ratio) != bool(self.amortization_amount):
            raise UserError(_("The amortization and the part of the capital it pays back do not match."))

    def _validate_dividend(self):
        if self.record_date and self.record_date > self.trade_date:
            raise UserError(_("The record date cannot be after the trade date."))
        held = self._get_record_quantity()
        if self.env["investment.cost.pool"]._compare_quantity(self.quantity, held) > 0:
            raise UserError(_(
                "%(account)s had %(held)s of %(instrument)s on the record date: a dividend for %(quantity)s is not possible.",
                account=self.account_id.display_name, held=held, instrument=self.instrument_id.display_name,
                quantity=self.quantity,
            ))

    def _validate_exact_amount(self):
        if not self.exact_amount:
            return
        if self.operation_type not in ("buy", "sell") or self.behavior != "fund":
            raise UserError(_("Only subscriptions and redemptions of mutual funds have an exact amount."))
        implied = self._get_implied_price()
        if abs(self.price - implied) > PRICE_TOLERANCE * implied:
            raise UserError(_(
                "The price, the units and the amount do not match: for this amount and these units the price "
                "would be %(price)s.", price="%.6f" % implied,
            ))

    def _check_lock_dates(self, profile):
        # sudo: operators cannot read journals. Only to know the lock dates;
        # the exceptions are still the ones of the user.
        profile = profile.sudo()
        journals = self._get_dated_journals(profile)
        if self._get_withholdings():
            journals |= self._get_withholding_journal(profile)
        self.company_id._check_investment_lock_dates(self.trade_date, journals)

    def _get_dated_journals(self, profile):
        """Journals of what is booked on the trade date. The bill of the
        charges is not here: Odoo books it in the next open period, as any
        bill that arrives late."""
        return {
            "buy": profile.asset_journal_id, "dividend": profile.asset_journal_id,
            **dict.fromkeys(COMPANY_TYPES, profile.misc_journal_id.browse()),
            **dict.fromkeys(("sell", "payment"), profile.asset_journal_id | profile.misc_journal_id),
        }.get(self.operation_type, profile.misc_journal_id)

    def _check_chronology(self, pools):
        # An account without holding could not notice them in its pool.
        # sudo: only its date and number, of the company of the operation.
        event = self.sudo().search([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id),
            ("operation_type", "in", COMPANY_TYPES), ("state", "=", "confirmed"), ("trade_date", ">", self.trade_date),
        ], limit=1)
        if event:
            raise UserError(_(
                "%(instrument)s has a later operation that applies to every account: %(operation)s of %(date)s.",
                instrument=self.instrument_id.display_name, operation=event.display_name,
                date=format_date(self.env, event.trade_date),
            ))
        for pool in pools:
            last = pool.last_operation_id
            if last and last.trade_date > self.trade_date:
                raise UserError(_(
                    "%(holding)s already has an operation of %(date)s (%(operation)s). "
                    "Cancel the later operations to register one before them.",
                    holding=pool.display_name, date=format_date(self.env, last.trade_date), operation=last.display_name,
                ))
            valuation = pool.last_valuation_id
            if valuation and valuation.date >= self.trade_date:
                raise UserError(_(
                    "%(holding)s was valued on %(date)s (%(valuation)s). Reverse the valuation to register an "
                    "operation of that date or before.",
                    holding=pool.display_name, date=format_date(self.env, valuation.date), valuation=valuation.display_name,
                ))

    def _check_available(self, pool):
        """The quantity is controlled per account, with any cost scope."""
        reserved = self._get_reserved_quantity()
        available = pool._round_quantity(
            pool._get_available_quantity(self.company_id, self.instrument_id, self.account_id) - reserved)
        if pool._compare_quantity(self.quantity, available) > 0:
            if reserved:
                raise UserError(_(
                    "%(account)s has %(available)s of %(instrument)s, besides %(reserved)s reserved by sales waiting for "
                    "the close: %(quantity)s cannot be taken from it.",
                    account=self.account_id.display_name, available=available, reserved=reserved,
                    instrument=self.instrument_id.display_name, quantity=self.quantity,
                ))
            raise UserError(_(
                "%(account)s has %(available)s of %(instrument)s: %(quantity)s cannot be taken from it.",
                account=self.account_id.display_name, available=available,
                instrument=self.instrument_id.display_name, quantity=self.quantity,
            ))

    def _are_charges_in_cost(self, profile):
        # sudo: only the method of the holding, of the company of the operation.
        method = self.env["investment.cost.pool"].sudo()._get_measurement(self.company_id, self.instrument_id, profile)
        return (self.operation_type == "buy" and method != "fair_value"
                and self.account_id.charges_mode == "per_operation")

    def _get_charges_company_amount(self):
        """Charges in company currency, without VAT, rounded as in their bill:
        it depends on the rounding method of the company."""
        # sudo: operators cannot read every tax detail. Only a calculation.
        operation = self.sudo()
        Tax = operation.env["account.tax"]
        lines = [Tax._prepare_base_line_for_taxes_computation(
            None, price_unit=charge.amount, quantity=1.0, currency_id=operation.currency_id, rate=1.0 / operation.rate,
            tax_ids=charge.tax_ids, product_id=charge.product_id, partner_id=operation.partner_id,
        ) for charge in operation.charge_ids]
        Tax._add_tax_details_in_base_lines(lines, operation.company_id)
        Tax._round_base_lines_tax_details(lines, operation.company_id)
        return sum(
            line["tax_details"]["total_excluded"] + line["tax_details"]["delta_total_excluded"] for line in lines)

    def _get_acquisition_cost(self, profile):
        """Cost of a purchase: (company currency, currency of the operation).

        The charges are part of the cost unless it is measured at fair value.
        The ones the institution bills apart are always expenses: they are
        not known yet.
        """
        self.ensure_one()
        cost, amount_currency = self.gross_company_amount, self.gross_amount
        if self._are_charges_in_cost(profile):
            cost += self._get_charges_company_amount()
            amount_currency += self.charges_amount
        return self.company_currency_id.round(cost), self.currency_id.round(amount_currency)

    def _get_consumed_cost(self, pool, selected):
        """What the operation takes from the pool. Extension point.

        :param selected: result of ``pool._select_lots``
        :return: see ``pool._get_disposal_cost``
        """
        self.ensure_one()
        return pool._get_disposal_cost(self.quantity, selected)

    def _prepare_ledger_vals(self, movements):
        """Ledger lines of the operation. Extension point.

        :param movements: list of dicts with the pool, account, quantity and costs
        """
        self.ensure_one()
        return [{
            "date": self.trade_date,
            "operation_id": self.id,
            "company_id": self.company_id.id,
            "instrument_id": self.instrument_id.id,
            **movement,
        } for movement in movements]

    def _create_ledger(self, movements):
        # sudo: nobody writes the ledger directly, only a validated operation.
        self.env["investment.ledger"].sudo().create(self._prepare_ledger_vals(movements))

    def _create_lots(self, vals_list):
        # sudo: nobody writes the lots directly, only a validated operation.
        self.env["investment.lot"].sudo().create([{"operation_id": self.id, **vals} for vals in vals_list])

    def _consume_lots(self, selected):
        # sudo: nobody writes the lots directly, only a validated operation.
        for item in selected:
            lot = item["lot"].sudo()
            lot.write({
                "remaining_quantity": lot.pool_id._round_quantity(lot.remaining_quantity - item["quantity"]),
                "remaining_cost": lot.company_currency_id.round(lot.remaining_cost - item["cost"]),
                "remaining_amount_currency": lot.currency_id.round(
                    lot.remaining_amount_currency - item["amount_currency"]),
                "remaining_adjustment": lot.company_currency_id.round(lot.remaining_adjustment - item["adjustment"]),
                "remaining_adjustment_currency": lot.currency_id.round(
                    lot.remaining_adjustment_currency - item["adjustment_currency"]),
            })
        self.env["investment.lot.consumption"].sudo().create([{
            "lot_id": item["lot"].id, "operation_id": self.id, "quantity": item["quantity"],
            **{name: item[name] for name in AMOUNT_FIELDS},
        } for item in selected])

    def _get_opening_adjustment(self, cost):
        """What the holding had already gained at the cut-off date.

        :return: adjustment, the same in the currency of the operation, and
            whether that second amount is unknown
        """
        self.ensure_one()
        if self.operation_type != "opening" or not self.opening_book_value:
            return 0.0, 0.0, False
        adjustment = self.company_currency_id.round(self.opening_book_value - cost)
        if self.is_foreign and adjustment:
            # The price and the exchange rate behind the book value are not known.
            return adjustment, 0.0, True
        return adjustment, adjustment, False

    def _get_lot_values(self, cost, amount_currency):
        """Currency the cost is kept in. Extension point.

        :return: currency, cost in it, its exchange rate and the gap with the
            dollar of the instrument
        """
        self.ensure_one()
        return self.currency_id, amount_currency, self.rate, self._get_dollar_gap()

    def _book_accrual(self, pool, items):
        """Interest earned until the operation, so it is not mixed with its
        result. Cancelling the operation reverses it too.

        :param items: list of dicts with adjustment, adjustment_currency and,
            with FIFO, the lot they belong to
        """
        self.ensure_one()
        totals = {name: sum(item[name] for item in items) for name in ("adjustment", "adjustment_currency")}
        if not any(totals.values()):
            return
        movement = {**totals, "currency_id": pool.currency_id.id}
        self._create_ledger([{"pool_id": pool.id, "account_id": pool.account_id.id, "is_accrual": True, **movement}])
        if pool.cost_method == "fifo":
            for item in items:
                lot = item["lot"]
                lot.write({
                    "remaining_adjustment": lot.company_currency_id.round(lot.remaining_adjustment + item["adjustment"]),
                    "remaining_adjustment_currency": lot.currency_id.round(
                        lot.remaining_adjustment_currency + item["adjustment_currency"])})
            # sudo: nobody writes it directly, only a validated operation.
            self.env["investment.lot.adjustment"].sudo().create([{
                "operation_id": self.id, "lot_id": item["lot"].id, "adjustment": item["adjustment"],
                "adjustment_currency": item["adjustment_currency"]} for item in items])
        pool._apply_movement(movement, "adjust")

    def _process_acquisition(self, pool, profile):
        cost, amount_currency = self._get_acquisition_cost(profile)
        currency, amount_currency, rate, gap = self._get_lot_values(cost, amount_currency)
        adjustment, adjustment_currency, is_mixed = self._get_opening_adjustment(cost)
        self._create_lots([{
            "pool_id": pool.id, "account_id": self.account_id.id,
            "date": self.acquisition_date or self.trade_date,
            "initial_quantity": self.quantity, "remaining_quantity": self.quantity,
            "cost": cost, "remaining_cost": cost, "currency_id": currency.id,
            "amount_currency": amount_currency, "remaining_amount_currency": amount_currency, "rate": rate,
            # With the average it is only in the pool.
            "remaining_adjustment": adjustment if pool.cost_method == "fifo" else 0.0,
            "remaining_adjustment_currency": adjustment_currency if pool.cost_method == "fifo" else 0.0,
            "dollar_gap": gap,
        }])
        movement = {
            "quantity": self.quantity, "cost": cost, "currency_id": currency.id, "amount_currency": amount_currency,
            "adjustment": adjustment, "adjustment_currency": adjustment_currency, "is_adjustment_mixed": is_mixed}
        self._create_ledger([{"pool_id": pool.id, "account_id": self.account_id.id, **movement}])
        pool._apply_movement(movement, "in", self)
        return {"cost_amount": cost, "adjustment_amount": adjustment}

    def _process_sale(self, pool):
        self._check_available(pool)
        selected = pool._select_lots(self.quantity)
        taken = self._get_consumed_cost(pool, selected)
        gap = sum(item["amount_currency"] * item["lot"]._get_pending_gap() for item in selected)
        self._consume_lots(selected)
        self._take_from_pool(pool, taken, self.quantity)
        return self._get_disposal_results(taken, gap, self.gross_company_amount)

    def _get_disposal_results(self, taken, gap, amount):
        """How what was obtained for a part of the holding is explained.

        :param taken: see ``investment.cost.pool._get_disposal_cost``
        :param gap: gap between dollars not booked yet
        :param amount: what was obtained, in company currency
        """
        book_value = taken["cost"] + taken["adjustment"]
        # The exchange difference is shown apart only when the whole cost is
        # in the foreign currency of the sale, and so are its valuations.
        fx_result = gap_result = 0.0
        if self.is_foreign and taken["currency_id"] == self.currency_id.id and not taken["is_adjustment_mixed"]:
            book_currency = taken["amount_currency"] + taken["adjustment_currency"]
            gap_result = self.company_currency_id.round(gap)
            fx_result = self.company_currency_id.round(book_currency * self.rate - book_value - gap_result)
        return {
            "cost_amount": taken["cost"],
            "adjustment_amount": taken["adjustment"],
            "fx_result": fx_result,
            "dollar_gap_result": gap_result,
            "sale_result": self.company_currency_id.round(amount - book_value - fx_result - gap_result),
            "original_result": self.company_currency_id.round(amount - taken["cost"]),
        }

    def _process_payment(self, pool):
        """Income and amortization of a security. The amortization reduces the
        value of the holding and not its units, until the last payment takes
        everything the account has left. The income does not change it, unless
        ``_is_income_in_value``.

        Units sold after the record date are paid too, but there is no value
        to reduce: their amortization is a result. The ones bought after it
        are not paid, so they keep their value.
        """
        available = pool._get_available_quantity(self.company_id, self.instrument_id, self.account_id)
        kept = pool._get_kept_quantities(self.record_date, self.trade_date) if self.record_date else {}
        own = kept.get(self.account_id.id, 0.0) if self.record_date else available
        previous, quantity = self._get_previous_payments(pool), 0.0
        if float_compare(self.amortization_ratio, 1, precision_digits=9) >= 0:
            if pool._compare_quantity(available, own) > 0:
                raise UserError(_(
                    "%(account)s has %(instrument)s bought after the record date of its last payment, which is not paid for "
                    "them. Review the date of those purchases.",
                    account=self.account_id.display_name, instrument=self.instrument_id.display_name))
            quantity = available
            selected = pool._select_lots(quantity)
            taken = pool._get_disposal_cost(quantity, selected)
        else:
            selected, taken = self._get_payment_value(pool, own, previous, sum(kept.values()))
        gap = sum(item["amount_currency"] * item["lot"]._get_pending_gap() for item in selected)
        self._consume_lots(selected)
        self._take_from_pool(pool, taken, quantity)
        amount = self.company_currency_id.round(self.amortization_amount * self.rate)
        if self._is_income_in_value():
            amount += self.company_currency_id.round(self.income_amount * self.rate)
        return self._get_disposal_results(taken, gap, amount)

    def _is_income_in_value(self):
        """Extension point: whether the value of the holding already includes
        the income of a payment, so collecting it is not a result."""
        return False

    def _get_payment_value(self, pool, own, previous, total):
        """What a payment takes from the holding. Extension point.

        :param own: units of the account that are paid and still held
        :param total: the same, for every account of the pool
        :return: see ``investment.cost.pool._get_amortized_cost``
        """
        self.ensure_one()
        return pool._get_amortized_cost(
            min(self.quantity, own), self.amortization_ratio, previous, self.record_date, total, self.trade_date)

    def _get_entitlement_date(self, payment_date):
        """Day from which the units of the operation count for a payment. An
        opening balance brings units the company already had: they count from
        their original purchase, but never for a payment up to the cut-off
        date, which was collected before.
        """
        self.ensure_one()
        if self.operation_type != "opening":
            return self.trade_date
        return date.max if payment_date <= self.trade_date else self.acquisition_date or self.trade_date

    def _get_previous_payments(self, pool):
        """The same payment in the other accounts of a unified cost. Every
        account takes its part of the value the holding had before them."""
        # sudo: payments of the company of the operation, only for their cost.
        previous = self.sudo().search([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id),
            ("operation_type", "=", "payment"), ("trade_date", "=", self.trade_date), ("id", "!=", self.id),
            ("state", "in", ("confirmed", "settled")), ("ledger_ids.pool_id", "=", pool.id),
        ])
        if self.account_id in previous.account_id or (previous and pool.last_operation_id not in previous):
            raise UserError(_(
                "%(holding)s already has a payment of %(date)s.",
                holding=pool.display_name, date=format_date(self.env, self.trade_date)))
        return previous

    def _take_from_pool(self, pool, taken, quantity):
        movement = {
            **taken, "quantity": -quantity, **{name: -taken[name] for name in AMOUNT_FIELDS}}
        self._create_ledger([{"pool_id": pool.id, "account_id": self.account_id.id, **movement}])
        pool._apply_movement(movement, "out" if quantity else "adjust", self)

    def _process_transfer(self, pool, dest_pool):
        self._check_available(pool)
        if pool == dest_pool:
            # Unified cost: only the quantity of each account changes.
            self._create_ledger([
                {"pool_id": pool.id, "account_id": self.account_id.id, "quantity": -self.quantity},
                {"pool_id": pool.id, "account_id": self.dest_account_id.id, "quantity": self.quantity},
            ])
            pool._apply_movement(None, None, self)
            return {}
        selected = pool._select_lots(self.quantity)
        taken = self._get_consumed_cost(pool, selected)
        self._consume_lots(selected)
        # The lots keep their original date, cost and rate.
        self._create_lots([{
            "pool_id": dest_pool.id, "account_id": self.dest_account_id.id, "date": item["lot"].date,
            "origin_lot_id": item["lot"].id,
            "initial_quantity": item["quantity"], "remaining_quantity": item["quantity"],
            "cost": item["cost"], "remaining_cost": item["cost"], "currency_id": item["lot"].currency_id.id,
            "amount_currency": item["amount_currency"], "remaining_amount_currency": item["amount_currency"],
            "remaining_adjustment": item["adjustment"], "remaining_adjustment_currency": item["adjustment_currency"],
            "rate": item["lot"].rate, "dollar_gap": item["lot"]._get_pending_gap(),
        } for item in selected])
        self._take_from_pool(pool, taken, self.quantity)
        movement = {**taken, "quantity": self.quantity}
        self._create_ledger([{"pool_id": dest_pool.id, "account_id": self.dest_account_id.id, **movement}])
        dest_pool._apply_movement(movement, "in", self)
        return {"cost_amount": taken["cost"], "adjustment_amount": taken["adjustment"]}

    def _get_company_pools(self):
        """Pools with operations of the instrument, locked and checked."""
        # sudo: pools, lots and ledger are only written by a validated operation.
        pools = self.env["investment.cost.pool"].sudo().search([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id),
            ("last_operation_id", "!=", False),
        ], order="id")
        pools._lock()
        if self.state == "draft":
            self._check_chronology(pools)
            self._check_waiting(pools)
            self._prepare_holding(pools)
        return pools

    def _process_split(self):
        """Every account and lot gets its new units. The cost and the book
        value do not change, so there is no entry."""
        pools = self._get_company_pools()
        ratio = self.ratio_new / self.ratio_old
        pools = pools.filtered(lambda pool: pool._compare_quantity(pool.quantity, 0) > 0)
        if not pools:
            raise UserError(_("There is no holding of %(name)s.", name=self.instrument_id.display_name))
        held = self.env["investment.ledger"].sudo()._read_group(
            [("pool_id", "in", pools.ids)], ["pool_id", "account_id"], ["quantity:sum"])
        for pool in pools:
            movements = [{
                "pool_id": pool.id, "account_id": account.id, "currency_id": pool.currency_id.id,
                "is_adjustment_mixed": pool.is_adjustment_mixed,
                "quantity": pool._round_quantity(pool._round_quantity(quantity * ratio) - quantity),
            } for item, account, quantity in held if item == pool and pool._compare_quantity(quantity, 0) > 0]
            if any(pool._compare_quantity(movement["quantity"], 0) == 0 for movement in movements):
                raise UserError(_("The holding of %(name)s is too small for this ratio.", name=pool.display_name))
            change = pool._round_quantity(sum(movement["quantity"] for movement in movements))
            self._create_ledger(movements)
            self._split_lots(pool, change)
            pool._apply_movement({"quantity": change}, "adjust", self)
        return {}

    def _split_lots(self, pool, change):
        """The units added to each lot are kept as a negative consumption, so
        the cancellation gives them back. The last lot takes the rounding."""
        lots = pool.lot_ids.filtered(lambda lot: pool._compare_quantity(lot.remaining_quantity, 0) > 0).sorted("id")
        ratio, pending, vals_list = 1 + change / pool.quantity, change, []
        for lot in lots:
            added = pending
            if lot != lots[-1]:
                added = pool._round_quantity(lot.remaining_quantity * ratio - lot.remaining_quantity)
            pending = pool._round_quantity(pending - added)
            lot.remaining_quantity = pool._round_quantity(lot.remaining_quantity + added)
            vals_list.append({"lot_id": lot.id, "operation_id": self.id, "quantity": -added})
        self.env["investment.lot.consumption"].sudo().create(vals_list)

    # ------------------------------------------------------------------
    # Cancellation
    # ------------------------------------------------------------------
    def _check_no_later_movements(self):
        """What applies to every account cannot be cancelled after any later
        movement, even in an account that had no holding by then."""
        self._get_company_pools()  # locked
        # sudo: movements of the company of the operation, only to name the last one.
        later = self.env["investment.ledger"].sudo().search([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id),
            ("reversal_of_id", "=", False), ("reversal_ids", "=", False), ("id", ">", max(self.ledger_ids.ids)),
        ], order="id desc", limit=1)
        if later:
            raise UserError(_(
                "%(operation)s is not the last operation of %(holding)s. Cancel first %(last)s.",
                operation=self.display_name, holding=self.instrument_id.display_name, last=later.display_name,
            ))

    def _cancel(self):
        """Add the inverse movements, with the date of the operation, and give
        the lots back what was taken from them."""
        self.ensure_one()
        self._lock_operation(("confirmed", "settled"))
        self._check_documents_cancellable()
        self._check_lock_dates(self.profile_id)
        lines = self.ledger_ids
        if self.operation_type in COMPANY_TYPES:
            self._check_no_later_movements()
            self._check_waiting(lines.pool_id)
        # sudo: pools, lots and consumptions are only written by this flow.
        pools = lines.pool_id.sudo()
        pools._lock()
        for pool in pools:
            if pool.last_operation_id != self:
                raise UserError(_(
                    "%(operation)s is not the last operation of %(holding)s. Cancel first %(last)s.",
                    operation=self.display_name, holding=pool.display_name, last=pool.last_operation_id.display_name,
                ))
            # A valuation of the holding with this operation inside.
            valued = pool.last_valuation_id and self.env["investment.ledger"].search_count([
                ("pool_id", "=", pool.id), ("valuation_id", "=", pool.last_valuation_id.id), ("id", ">", max(lines.ids)),
            ], limit=1)
            if valued:
                raise UserError(_(
                    "%(holding)s was valued after %(operation)s. Reverse first the valuation %(valuation)s.",
                    holding=pool.display_name, operation=self.display_name,
                    valuation=pool.last_valuation_id.display_name,
                ))
        for consumption in self.consumption_ids.sudo():
            lot = consumption.lot_id
            lot.write({
                "remaining_quantity": pools._round_quantity(lot.remaining_quantity + consumption.quantity),
                "remaining_cost": lot.company_currency_id.round(lot.remaining_cost + consumption.cost),
                "remaining_amount_currency": lot.currency_id.round(
                    lot.remaining_amount_currency + consumption.amount_currency),
                "remaining_adjustment": lot.company_currency_id.round(lot.remaining_adjustment + consumption.adjustment),
                "remaining_adjustment_currency": lot.currency_id.round(
                    lot.remaining_adjustment_currency + consumption.adjustment_currency),
            })
            consumption.reversed = True
        self.lot_adjustment_ids.sudo()._undo()
        # Untouched since they were created: this is the last operation.
        self.lot_ids.sudo().write({
            "remaining_quantity": 0, "remaining_cost": 0, "remaining_amount_currency": 0,
            "remaining_adjustment": 0, "remaining_adjustment_currency": 0,
        })
        lines.sudo()._create_reversals()
        pools._rebuild_from_ledger()
        self._check_reserved(lines.account_id)
        if self.operation_type == "cost_change":
            self._undo_cost_change()
        # sudo: protected fields, after every check above.
        self.sudo().write({
            "state": "cancelled", "cancelled_by_id": self.env.uid, "cancelled_date": fields.Datetime.now(),
        })
        # The unique index of the broker reference reads the state.
        self.flush_recordset()
        self._cancel_documents()


class InvestmentOperationCharge(models.Model):
    """Commission or fee of an operation, without VAT."""

    _name = "investment.operation.charge"
    _description = "Investment operation charge"
    _inherit = ["investment.record.mixin"]
    _fixed_field = "operation_id"
    _order = "id"
    _check_company_auto = True

    operation_id = fields.Many2one("investment.operation", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one(related="operation_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="operation_id.currency_id")
    product_id = fields.Many2one(
        "product.product", string="Product", ondelete="restrict", check_company=True,
        help="One of the charge products of the accounting profile. It sets the expense account.",
    )
    name = fields.Char(
        string="Description", required=True, compute="_compute_name", store=True, readonly=False, precompute=True,
    )
    amount = fields.Monetary(help="Amount without VAT.")
    tax_ids = fields.Many2many(
        "account.tax", string="Taxes", compute="_compute_tax_ids", store=True, readonly=False,
        check_company=True, domain="[('type_tax_use', '=', 'purchase')]",
    )

    _amount_positive = models.Constraint("CHECK (amount >= 0)", "The amount of a charge cannot be negative.")

    @api.depends("product_id")
    def _compute_name(self):
        for charge in self:
            charge.name = charge.product_id.name or charge.name

    @api.depends("product_id")
    def _compute_tax_ids(self):
        for charge in self:
            if charge.product_id.is_investment_withholding:
                charge.tax_ids = False
                continue
            company = charge.operation_id.company_id or self.env.company
            # sudo: the product can have taxes of companies the user cannot read.
            taxes = charge.product_id.sudo().supplier_taxes_id._filter_taxes_by_company(company)
            charge.tax_ids = taxes.ids

    @api.constrains("tax_ids")
    def _check_taxes(self):
        for tax in self.sudo().tax_ids:
            if tax.type_tax_use != "purchase" or tax.price_include:
                raise ValidationError(_(
                    "The tax %(tax)s cannot be used: the charges need purchase taxes not included in the price.",
                    tax=tax.name,
                ))

    def _check_draft(self):
        if any(charge.operation_id.state not in ("draft", "waiting") for charge in self):
            raise UserError(_("Only the charges of draft operations can be changed."))

    @api.model_create_multi
    def create(self, vals_list):
        charges = super().create(vals_list)
        charges._check_draft()
        return charges

    def write(self, vals):
        self._check_draft()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        self._check_draft()
