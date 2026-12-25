import logging
from contextlib import contextmanager

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, LockError, UserError, ValidationError
from odoo.tools import format_date

from .investment_cost_pool import QUANTITY_PRECISION

_logger = logging.getLogger(__name__)

SEQUENCE_CODE = "investment.operation"

# What the user enters: only while the operation is a draft.
DRAFT_FIELDS = {
    "operation_type", "account_id", "dest_account_id", "instrument_id", "listing_id", "trade_date",
    "settlement_date", "quantity", "price", "currency_id", "rate", "charge_ids", "external_ref",
    "analytic_distribution", "opening_without_entry", "opening_cost", "acquisition_date",
}
# What the flow writes. Never accepted from the user.
FLOW_FIELDS = {
    "name", "state", "profile_id", "cost_amount", "sale_result", "fx_result",
    "confirmed_by_id", "confirmed_date", "cancelled_by_id", "cancelled_date",
    "lot_ids", "consumption_ids", "ledger_ids",
    "asset_account_id", "asset_move_id", "charge_move_id", "result_move_id", "move_ids",
}
FLOW_LISTS = {"lot_ids", "consumption_ids", "ledger_ids", "move_ids"}
# Calculated and stored, and calculated again on confirmation.
COMPUTED_FIELDS = {
    "company_id", "partner_id", "gross_amount", "gross_company_amount", "charges_amount", "net_amount",
    "tax_amount", "total_amount",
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
        [("opening", "Opening balance"), ("buy", "Purchase"), ("sell", "Sale"), ("transfer", "Transfer of securities")],
        string="Operation type", required=True, default="buy", tracking=True, index=True,
    )
    state = fields.Selection(
        [("draft", "Draft"), ("confirmed", "Confirmed"), ("settled", "Settled"), ("cancelled", "Cancelled")],
        required=True, default="draft", readonly=True, copy=False, tracking=True, index=True,
    )
    account_id = fields.Many2one(
        "investment.account", required=True, index=True, ondelete="restrict", tracking=True,
        domain="[('company_id', 'in', allowed_company_ids)]",
    )
    dest_account_id = fields.Many2one(
        "investment.account", string="Destination account", index="btree_not_null", ondelete="restrict",
        check_company=True, tracking=True,
    )
    partner_id = fields.Many2one(related="account_id.partner_id", store=True, string="Institution")
    company_id = fields.Many2one(related="account_id.company_id", store=True, index=True, precompute=True)
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    instrument_id = fields.Many2one(
        "investment.instrument", required=True, index=True, ondelete="restrict", check_company=True, tracking=True,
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
    quantity = fields.Float(digits=QUANTITY_PRECISION, tracking=True)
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
    sale_result = fields.Monetary(
        string="Sale result", currency_field="company_currency_id", readonly=True, copy=False,
    )
    fx_result = fields.Monetary(
        string="Exchange difference", currency_field="company_currency_id", readonly=True, copy=False,
    )
    available_quantity = fields.Float(
        string="Available in the account", digits=QUANTITY_PRECISION, compute="_compute_preview",
    )
    estimated_cost = fields.Monetary(
        string="Estimated cost", compute="_compute_preview", currency_field="company_currency_id",
    )
    estimated_result = fields.Monetary(
        string="Estimated result", compute="_compute_preview", currency_field="company_currency_id",
    )

    lot_ids = fields.One2many("investment.lot", "operation_id", string="Lots created", readonly=True)
    consumption_ids = fields.One2many(
        "investment.lot.consumption", "operation_id", string="Lots consumed", readonly=True)
    ledger_ids = fields.One2many("investment.ledger", "operation_id", string="Movements", readonly=True)

    confirmed_by_id = fields.Many2one("res.users", string="Confirmed by", readonly=True, copy=False)
    confirmed_date = fields.Datetime(string="Confirmed on", readonly=True, copy=False)
    cancelled_by_id = fields.Many2one("res.users", string="Cancelled by", readonly=True, copy=False)
    cancelled_date = fields.Datetime(string="Cancelled on", readonly=True, copy=False)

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
    @api.depends("name")
    def _compute_display_name(self):
        for operation in self:
            operation.display_name = operation.name or _("Draft operation")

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
        if self.operation_type not in ("buy", "sell"):
            self.charge_ids = False
        if self.operation_type != "opening":
            self.opening_without_entry = self.opening_cost = self.acquisition_date = False

    @api.onchange("opening_cost", "quantity", "instrument_id", "currency_id")
    def _onchange_opening_cost(self):
        if self._has_opening_cost():
            self.price = self._get_opening_price()

    def _has_opening_cost(self):
        return self.operation_type == "opening" and bool(self.opening_cost)

    def _get_opening_price(self):
        """Only informative: with its decimals it may not give the exact cost."""
        return self.opening_cost * (self.instrument_id.price_base or 1.0) / self.quantity if self.quantity else 0.0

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

    @api.depends("currency_id", "trade_date", "account_id")
    def _compute_rate(self):
        for operation in self:
            if operation.state in (False, "draft"):
                operation.rate = operation._get_official_rate()[0]
            else:
                operation.rate = operation.rate

    @api.depends("currency_id", "trade_date", "account_id")
    def _compute_rate_date(self):
        for operation in self:
            operation.rate_date = operation._get_official_rate()[1]

    @api.depends("currency_id", "account_id")
    def _compute_is_foreign(self):
        for operation in self:
            company = operation.company_id or self.env.company
            operation.is_foreign = bool(operation.currency_id) and operation.currency_id != company.currency_id

    @api.depends("operation_type", "instrument_id", "quantity", "price", "opening_cost", "currency_id", "rate", "charge_ids.amount",
                 "charge_ids.tax_ids")
    def _compute_amounts(self):
        for operation in self:
            if operation.state not in (False, "draft"):
                for name in COMPUTED_FIELDS - {"company_id", "partner_id"}:
                    operation[name] = operation[name]
                continue
            operation._set_amounts()

    def _set_amounts(self):
        self.ensure_one()
        currency = self.currency_id or self.env.company.currency_id
        company_currency = self.company_currency_id or self.env.company.currency_id
        gross = 0.0
        if self.operation_type != "transfer":
            gross = currency.round(
                self.opening_cost if self._has_opening_cost()
                else self.quantity * self.price / (self.instrument_id.price_base or 1.0))
        charges = currency.round(sum(self.charge_ids.mapped("amount")))
        self.gross_amount = gross
        self.gross_company_amount = company_currency.round(gross * self.rate)
        self.charges_amount = charges
        self.net_amount = gross - charges if self.operation_type == "sell" else gross + charges
        # sudo: only the rates of the taxes, to show the total.
        taxes = currency.round(sum(
            tax["amount"]
            for charge in self.charge_ids
            for tax in charge.sudo().tax_ids._origin.compute_all(charge.amount, currency)["taxes"]
        ))
        self.tax_amount = taxes
        self.total_amount = self.net_amount - taxes if self.operation_type == "sell" else self.net_amount + taxes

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
            operation.available_quantity = operation.estimated_cost = operation.estimated_result = 0.0
            if (operation.state not in (False, "draft") or operation.operation_type not in ("sell", "transfer")
                    or not operation.account_id or not operation.instrument_id):
                continue
            available = Pool._get_available_quantity(
                operation.company_id, operation.instrument_id, operation.account_id)
            operation.available_quantity = available
            if (operation.operation_type != "sell" or Pool._compare_quantity(operation.quantity, 0) <= 0
                    or Pool._compare_quantity(operation.quantity, available) > 0):
                continue
            pool = Pool._find(operation.company_id, operation.instrument_id, operation.account_id)
            cost = operation._get_consumed_cost(pool, pool._select_lots(operation.quantity))[0]
            operation.estimated_cost = cost
            operation.estimated_result = operation.gross_company_amount - cost

    # ------------------------------------------------------------------
    # Protection of the values
    # ------------------------------------------------------------------
    def _check_opening_access(self):
        if (not self.env.su and "opening" in self.mapped("operation_type")
                and not self.env.user.has_group("investment_portfolio.group_investment_accountant")):
            raise AccessError(_("Only accountants can register opening balances."))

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
        if DRAFT_FIELDS & set(vals) and any(operation.state != "draft" for operation in self):
            raise UserError(_("Only draft operations can be changed. Cancel it and register it again."))
        self._check_opening_access()
        result = super().write(vals)
        self._check_opening_access()
        if not self.env.su and "account_id" in vals:
            # Record rules are checked before a write, not on its result.
            self.check_access("write")
        if "account_id" in vals:
            # The account sets the company, and Odoo only checks the fields written.
            self._check_company()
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
        self._lock_operation(("draft",))
        self._check_company()
        self._check_opening_access()
        if self._has_opening_cost():
            self.price = self._get_opening_price()
        # Never trust stored amounts: calculate them again.
        self.sudo()._set_amounts()
        profile = self.instrument_id._get_effective_parameter("profile_id", self.company_id)[0]
        self._validate_operation(profile)
        pool, dest_pool = self._get_pools(create=True)
        pools = pool | dest_pool
        pools._lock()
        self._check_chronology(pools)
        asset_account = pool._get_asset_account(self.company_id, self.instrument_id)
        pools.asset_account_id = asset_account
        if self.operation_type in ("opening", "buy"):
            vals = self._process_acquisition(pool, profile)
        elif self.operation_type == "sell":
            vals = self._process_sale(pool)
        else:
            vals = self._process_transfer(pool, dest_pool)
        # sudo: protected fields, after every check above.
        self.sudo().write({
            **vals,
            "name": self._next_name(),
            "state": "confirmed",
            "profile_id": profile.id,
            "asset_account_id": asset_account.id,
            "confirmed_by_id": self.env.uid,
            "confirmed_date": fields.Datetime.now(),
        })
        self._create_documents()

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

    def _validate_operation(self, profile):
        """Checks before confirming. Asset modules extend it with their own."""
        self.ensure_one()
        compare = self.env["investment.cost.pool"]._compare_quantity
        is_transfer = self.operation_type == "transfer"
        if not profile:
            raise UserError(_(
                "%(instrument)s has no accounting profile. Set one in the instrument, its type or the settings.",
                instrument=self.instrument_id.display_name,
            ))
        if not self.account_id.active or not self.instrument_id.active or (is_transfer and not self.dest_account_id.active):
            raise UserError(_("The account and the instrument must not be archived."))
        if self.listing_id and self.listing_id.instrument_id != self.instrument_id:
            raise UserError(_("The listing belongs to another instrument."))
        if compare(self.quantity, 0) <= 0:
            raise UserError(_("The quantity must be greater than zero."))
        if is_transfer:
            if self.dest_account_id == self.account_id:
                raise UserError(_("Choose a destination account other than the origin."))
        elif self.dest_account_id:
            raise UserError(_("Only transfers have a destination account."))
        else:
            if self.rate <= 0:
                raise UserError(_("There is no exchange rate for %(currency)s on that date. Enter it.",
                                  currency=self.currency_id.name))
            if self.currency_id == self.company_currency_id and self.rate != 1:
                raise UserError(_("The exchange rate of the company currency must be 1."))
            if (self.price <= 0 and not self._has_opening_cost()) or self.gross_amount <= 0 or self.gross_company_amount <= 0:
                raise UserError(_("The price and the amount must be greater than zero."))
        if self.charge_ids and self.operation_type not in ("buy", "sell"):
            raise UserError(_("Only purchases and sales have charges."))
        if self.operation_type != "opening" and (self.opening_cost or self.acquisition_date):
            raise UserError(_("Only opening balances have an exact cost and an original purchase date."))
        if self.acquisition_date and self.acquisition_date > self.trade_date:
            raise UserError(_("The original purchase date cannot be after the trade date."))
        if self.trade_date > fields.Date.context_today(self):
            raise UserError(_("The trade date cannot be in the future."))
        if self.settlement_date and self.settlement_date < self.trade_date:
            raise UserError(_("The settlement date cannot be before the trade date."))
        self._check_lock_dates(profile)

    def _check_lock_dates(self, profile):
        # sudo: operators cannot read journals. Only to know the lock dates;
        # the exceptions are still the ones of the user.
        profile = profile.sudo()
        # The bill of the charges is not here: Odoo books it in the next open
        # period, as any bill that arrives late.
        journals = {
            "buy": profile.asset_journal_id, "sell": profile.asset_journal_id | profile.misc_journal_id,
        }.get(self.operation_type, profile.misc_journal_id)
        company = self.company_id.sudo()
        for journal in journals:
            violated = company._get_violated_lock_dates(self.trade_date, False, journal)
            if violated:
                raise UserError(_(
                    "The date %(date)s is in a locked period: %(locks)s.",
                    date=format_date(self.env, self.trade_date), locks=company._format_lock_dates(violated),
                ))

    def _check_chronology(self, pools):
        for pool in pools:
            last = pool.last_operation_id
            if last and last.trade_date > self.trade_date:
                raise UserError(_(
                    "%(holding)s already has an operation of %(date)s (%(operation)s). "
                    "Cancel the later operations to register one before them.",
                    holding=pool.display_name, date=format_date(self.env, last.trade_date), operation=last.display_name,
                ))

    def _check_available(self, pool):
        """The quantity is controlled per account, with any cost scope."""
        available = pool._get_available_quantity(self.company_id, self.instrument_id, self.account_id)
        if pool._compare_quantity(self.quantity, available) > 0:
            raise UserError(_(
                "%(account)s has %(available)s of %(instrument)s: %(quantity)s cannot be taken from it.",
                account=self.account_id.display_name, available=available,
                instrument=self.instrument_id.display_name, quantity=self.quantity,
            ))

    def _are_charges_in_cost(self, profile):
        return (self.operation_type == "buy" and profile.measurement_method != "fair_value"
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
        """Cost of what the operation takes from the pool. Extension point.

        :param selected: result of ``pool._select_lots``
        :return: tuple (cost, original currency or empty, cost in it)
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
            })
        self.env["investment.lot.consumption"].sudo().create([{
            "lot_id": item["lot"].id, "operation_id": self.id, "quantity": item["quantity"],
            "cost": item["cost"], "amount_currency": item["amount_currency"],
        } for item in selected])

    def _process_acquisition(self, pool, profile):
        cost, amount_currency = self._get_acquisition_cost(profile)
        self._create_lots([{
            "pool_id": pool.id, "account_id": self.account_id.id,
            "date": self.acquisition_date or self.trade_date,
            "initial_quantity": self.quantity, "remaining_quantity": self.quantity,
            "cost": cost, "remaining_cost": cost, "currency_id": self.currency_id.id,
            "amount_currency": amount_currency, "remaining_amount_currency": amount_currency, "rate": self.rate,
        }])
        self._create_ledger([{
            "pool_id": pool.id, "account_id": self.account_id.id, "quantity": self.quantity, "cost": cost,
            "currency_id": self.currency_id.id, "amount_currency": amount_currency,
        }])
        pool._apply_movement(self, self.quantity, cost, self.currency_id, amount_currency)
        return {"cost_amount": cost}

    def _process_sale(self, pool):
        self._check_available(pool)
        selected = pool._select_lots(self.quantity)
        cost, currency, amount_currency = self._get_consumed_cost(pool, selected)
        self._consume_lots(selected)
        self._create_ledger([{
            "pool_id": pool.id, "account_id": self.account_id.id, "quantity": -self.quantity, "cost": -cost,
            "currency_id": currency.id, "amount_currency": -amount_currency,
        }])
        pool._apply_movement(self, -self.quantity, -cost, currency, -amount_currency)
        # The exchange difference is shown apart only when the whole cost is
        # in the foreign currency of the sale.
        fx_result = 0.0
        if self.is_foreign and currency == self.currency_id:
            fx_result = self.company_currency_id.round(amount_currency * self.rate - cost)
        return {
            "cost_amount": cost,
            "fx_result": fx_result,
            "sale_result": self.company_currency_id.round(self.gross_company_amount - cost - fx_result),
        }

    def _process_transfer(self, pool, dest_pool):
        self._check_available(pool)
        if pool == dest_pool:
            # Unified cost: only the quantity of each account changes.
            self._create_ledger([
                {"pool_id": pool.id, "account_id": self.account_id.id, "quantity": -self.quantity},
                {"pool_id": pool.id, "account_id": self.dest_account_id.id, "quantity": self.quantity},
            ])
            pool._apply_movement(self, 0.0, 0.0, self.env["res.currency"], 0.0)
            return {}
        selected = pool._select_lots(self.quantity)
        cost, currency, amount_currency = self._get_consumed_cost(pool, selected)
        self._consume_lots(selected)
        # The lots keep their original date, cost and rate.
        self._create_lots([{
            "pool_id": dest_pool.id, "account_id": self.dest_account_id.id, "date": item["lot"].date,
            "origin_lot_id": item["lot"].id,
            "initial_quantity": item["quantity"], "remaining_quantity": item["quantity"],
            "cost": item["cost"], "remaining_cost": item["cost"], "currency_id": item["lot"].currency_id.id,
            "amount_currency": item["amount_currency"], "remaining_amount_currency": item["amount_currency"],
            "rate": item["lot"].rate,
        } for item in selected])
        self._create_ledger([
            {"pool_id": pool.id, "account_id": self.account_id.id, "quantity": -self.quantity, "cost": -cost,
             "currency_id": currency.id, "amount_currency": -amount_currency},
            {"pool_id": dest_pool.id, "account_id": self.dest_account_id.id, "quantity": self.quantity, "cost": cost,
             "currency_id": currency.id, "amount_currency": amount_currency},
        ])
        pool._apply_movement(self, -self.quantity, -cost, currency, -amount_currency)
        dest_pool._apply_movement(self, self.quantity, cost, currency, amount_currency)
        return {"cost_amount": cost}

    # ------------------------------------------------------------------
    # Cancellation
    # ------------------------------------------------------------------
    def _cancel(self):
        """Add the inverse movements, with the date of the operation, and give
        the lots back what was taken from them."""
        self.ensure_one()
        self._lock_operation(("confirmed", "settled"))
        self._check_documents_cancellable()
        self._check_lock_dates(self.profile_id)
        lines = self.ledger_ids
        # sudo: pools, lots and consumptions are only written by this flow.
        pools = lines.pool_id.sudo()
        pools._lock()
        for pool in pools:
            if pool.last_operation_id != self:
                raise UserError(_(
                    "%(operation)s is not the last operation of %(holding)s. Cancel first %(last)s.",
                    operation=self.display_name, holding=pool.display_name, last=pool.last_operation_id.display_name,
                ))
        for consumption in self.consumption_ids.sudo():
            lot = consumption.lot_id
            lot.write({
                "remaining_quantity": pools._round_quantity(lot.remaining_quantity + consumption.quantity),
                "remaining_cost": lot.company_currency_id.round(lot.remaining_cost + consumption.cost),
                "remaining_amount_currency": lot.currency_id.round(
                    lot.remaining_amount_currency + consumption.amount_currency),
            })
            consumption.reversed = True
        # Untouched since they were created: this is the last operation.
        self.lot_ids.sudo().write({"remaining_quantity": 0, "remaining_cost": 0, "remaining_amount_currency": 0})
        self.env["investment.ledger"].sudo().create([{
            "date": line.date, "operation_id": self.id, "pool_id": line.pool_id.id, "company_id": line.company_id.id,
            "account_id": line.account_id.id, "instrument_id": line.instrument_id.id,
            "quantity": -line.quantity, "cost": -line.cost, "currency_id": line.currency_id.id,
            "amount_currency": -line.amount_currency, "reversal_of_id": line.id,
        } for line in lines])
        pools._rebuild_from_ledger()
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
        if any(charge.operation_id.state != "draft" for charge in self):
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
