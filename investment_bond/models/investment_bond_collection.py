from odoo import _, api, fields, models
from odoo.exceptions import AccessError, LockError, UserError
from odoo.fields import Command
from odoo.tools import float_compare, format_date

from odoo.addons.investment_portfolio.fields import Quantity

SEQUENCE_CODE = "investment.bond.collection"
# What the user enters: only while the collection is a draft.
DRAFT_FIELDS = {"rate", "external_ref", "analytic_distribution", "line_ids", "charge_ids"}
# What the flow writes. Never accepted from the user.
FLOW_FIELDS = {"name", "state", "confirmed_by_id", "confirmed_date", "cancelled_by_id", "cancelled_date",
               "index_date", "index_value", "index_ratio"}


class InvestmentBondCollection(models.Model):
    """Collection of one payment of a bond, for every account of the company.

    It is confirmed and cancelled as a whole: each account has its own
    operation, with the documents of any other one.
    """

    _name = "investment.bond.collection"
    _description = "Investment bond collection"
    _inherit = ["investment.record.mixin", "analytic.mixin", "mail.thread", "mail.activity.mixin"]
    _order = "payment_date desc, id desc"
    _rec_names_search = ["name", "external_ref", "instrument_id"]
    _fixed_field = "payment_id"
    _check_company_auto = True

    name = fields.Char(string="Number", readonly=True, copy=False, index="trigram")
    state = fields.Selection(
        [("draft", "Draft"), ("confirmed", "Confirmed"), ("cancelled", "Cancelled")],
        required=True, default="draft", readonly=True, copy=False, tracking=True, index=True,
    )
    company_id = fields.Many2one(
        "res.company", required=True, readonly=True, index=True, default=lambda self: self.env.company)
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    # The row of a cancelled collection can be deleted: its values stay here.
    payment_id = fields.Many2one(
        "investment.bond.payment", string="Payment", readonly=True, copy=False, index="btree_not_null",
        ondelete="set null", check_company=True)
    instrument_id = fields.Many2one(
        "investment.instrument", string="Bond", compute="_compute_payment_values", store=True, precompute=True,
        required=True, index=True, ondelete="restrict", check_company=True)
    currency_id = fields.Many2one(
        "res.currency", compute="_compute_payment_values", store=True, precompute=True, required=True, ondelete="restrict")
    payment_date = fields.Date(
        string="Payment date", compute="_compute_payment_values", store=True, precompute=True, required=True, index=True)
    record_date = fields.Date(
        string="Record date", compute="_compute_payment_values", store=True, precompute=True, required=True,
        help="Who held the bond at the end of this day receives the payment.")
    rate = fields.Float(
        string="Exchange rate", digits=(16, 6), compute="_compute_rate", store=True, readonly=False, precompute=True,
        tracking=True, help="The same one for every account.")
    # Copied when the values are proposed: a later change of the index does
    # not change what was registered.
    index_date = fields.Date(string="Index date", readonly=True, copy=False)
    index_value = fields.Float(string="Index used", digits=(16, 6), readonly=True, copy=False, aggregator=None)
    index_ratio = fields.Float(
        string="Coefficient", digits=0, readonly=True, copy=False, aggregator=None,
        help="Index of the date over the base index of the bond. The amounts of the schedule are multiplied by it.")
    missing_holiday_years = fields.Char(string="Years without holidays", compute="_compute_missing_holiday_years")
    is_foreign = fields.Boolean(compute="_compute_is_foreign")
    external_ref = fields.Char(string="Reference", copy=False, tracking=True, help="Number of the receipt of the institution.")
    line_ids = fields.One2many("investment.bond.collection.line", "collection_id", string="Accounts")
    charge_ids = fields.One2many(
        "investment.bond.collection.charge", "collection_id", string="Withholdings and charges")
    account_ids = fields.Many2many("investment.account", string="Available accounts", compute="_compute_account_ids")
    charge_product_ids = fields.Many2many(
        "product.product", string="Available charge products", compute="_compute_charge_product_ids")
    is_changed = fields.Boolean(
        string="Holding changed", compute="_compute_is_changed",
        help="The holding at the record date, or the index, has changed since the draft was created.")

    income_amount = fields.Monetary(string="Income", compute="_compute_amounts", store=True)
    amortization_amount = fields.Monetary(string="Amortization", compute="_compute_amounts", store=True)
    charges_amount = fields.Monetary(string="Withholdings", compute="_compute_amounts", store=True)
    net_amount = fields.Monetary(
        string="Net amount", compute="_compute_amounts", store=True, help="Without the taxes of the charges.")
    # The measures of the pivot and the graph: the bonds have several currencies.
    income_company_amount = fields.Monetary(
        string="Income in company currency", compute="_compute_amounts", store=True, currency_field="company_currency_id")
    amortization_company_amount = fields.Monetary(
        string="Amortization in company currency", compute="_compute_amounts", store=True,
        currency_field="company_currency_id")
    net_company_amount = fields.Monetary(
        string="Net amount in company currency", compute="_compute_amounts", store=True,
        currency_field="company_currency_id")

    confirmed_by_id = fields.Many2one("res.users", string="Confirmed by", readonly=True, copy=False)
    confirmed_date = fields.Datetime(string="Confirmed on", readonly=True, copy=False)
    cancelled_by_id = fields.Many2one("res.users", string="Cancelled by", readonly=True, copy=False)
    cancelled_date = fields.Datetime(string="Cancelled on", readonly=True, copy=False)

    _payment_uniq = models.UniqueIndex(
        "(payment_id, company_id) WHERE state != 'cancelled' AND payment_id IS NOT NULL",
        "This payment already has a collection in the company.")

    @api.depends("name", "instrument_id", "payment_date")
    def _compute_display_name(self):
        for collection in self:
            collection.display_name = collection.name or _(
                "%(bond)s, %(date)s", bond=collection.instrument_id.display_name,
                date=format_date(self.env, collection.payment_date))

    @api.depends("payment_id")
    def _compute_payment_values(self):
        """Copied once: the row cannot change while it has a collection."""
        for collection in self:
            payment = collection.payment_id
            collection.instrument_id = payment.instrument_id or collection.instrument_id
            collection.currency_id = payment.instrument_id.currency_id or collection.currency_id
            collection.payment_date = payment.payment_date or collection.payment_date
            collection.record_date = payment._get_record_date() if payment else collection.record_date

    @api.depends("payment_id", "company_id")
    def _compute_rate(self):
        for collection in self:
            if not collection.payment_id:
                collection.rate = collection.rate
                continue
            company = collection.company_id
            operation = self.env["investment.operation"].with_company(company).new({
                "operation_type": "payment", "instrument_id": collection.instrument_id.id,
                "trade_date": collection.payment_date, "currency_id": collection.currency_id.id})
            collection.rate = operation._get_proposed_rate()[0]

    @api.depends("currency_id", "company_id")
    def _compute_is_foreign(self):
        for collection in self:
            collection.is_foreign = collection.currency_id != collection.company_id.currency_id

    @api.depends("index_date", "payment_id.index_date", "state")
    def _compute_missing_holiday_years(self):
        """Only if the date of the index is calculated with them."""
        for collection in self:
            years = []
            if collection.state == "draft" and collection.index_date and not collection.payment_id.index_date:
                years = self.env["investment.holiday"]._get_missing_years([(collection.index_date, collection.payment_date)])
            collection.missing_holiday_years = ", ".join(map(str, years))

    @api.depends("line_ids.account_id")
    def _compute_account_ids(self):
        for collection in self:
            collection.account_ids = collection.line_ids.account_id

    @api.depends("instrument_id", "company_id")
    def _compute_charge_product_ids(self):
        for collection in self:
            profile = collection.instrument_id and collection.instrument_id._get_effective_parameter(
                "profile_id", collection.company_id)[0]
            collection.charge_product_ids = profile.charge_product_ids if profile else False

    @api.depends("state", "payment_id", "line_ids.held_quantity")
    def _compute_is_changed(self):
        for collection in self:
            collection.is_changed = collection.state == "draft" and (
                collection._is_holding_changed() or collection._is_index_changed())

    @api.depends("line_ids.income_amount", "line_ids.amortization_amount", "charge_ids.amount", "rate")
    def _compute_amounts(self):
        for collection in self:
            income, amortization = (sum(collection.line_ids.mapped(name)) for name in ("income_amount", "amortization_amount"))
            charges = sum(collection.charge_ids.mapped("amount"))
            company_currency = collection.company_id.currency_id
            collection.income_amount = income
            collection.amortization_amount = amortization
            collection.charges_amount = charges
            collection.net_amount = income + amortization - charges
            collection.income_company_amount = company_currency.round(income * collection.rate)
            collection.amortization_company_amount = company_currency.round(amortization * collection.rate)
            collection.net_company_amount = company_currency.round((income + amortization - charges) * collection.rate)

    # ------------------------------------------------------------------
    # Protection of the values
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        clean_list = []
        for vals in vals_list:
            if any(vals.get(name) for name in FLOW_FIELDS - {"state"}) or vals.get("state", "draft") != "draft":
                raise AccessError(_("The state of a collection is set by its own flow."))
            if not vals.get("payment_id"):
                raise UserError(_("A collection is registered from the payment of a bond."))
            if not self.env.su and vals.get("company_id", self.env.company.id) not in self.env.companies.ids:
                # Before the insert: its unique index would tell what the other company has.
                raise AccessError(_("You have no access to that company."))
            # Explicit values, so the default_* keys of the context do not reach them.
            clean_list.append({**vals, **dict.fromkeys(FLOW_FIELDS, False), "state": "draft"})
        collections = super().create(clean_list)
        for collection in collections:
            if not collection.line_ids:
                collection._propose_lines()
        return collections

    def write(self, vals):
        if not self.env.su:
            if FLOW_FIELDS & set(vals):
                raise AccessError(_("The state of a collection is set by its own flow."))
            if "company_id" in vals and any(item.company_id.id != vals["company_id"] for item in self):
                raise UserError(_("The company of a collection cannot be changed."))
            if DRAFT_FIELDS & set(vals):
                self._check_draft()
        return super().write(vals)

    def _check_draft(self):
        if any(collection.state != "draft" for collection in self):
            raise UserError(_("Only draft collections can be changed. Cancel it and register it again."))

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if any(collection.state != "draft" for collection in self):
            raise UserError(_("Only draft collections can be deleted."))

    # ------------------------------------------------------------------
    # Proposal
    # ------------------------------------------------------------------
    def _get_held(self):
        """Nominals of each account at the record date."""
        self.ensure_one()
        return self.payment_id._get_held(self.company_id).get(self.payment_id, {})

    def _is_index_changed(self):
        self.ensure_one()
        payment = self.payment_id
        if not payment:
            return False
        ratio = payment._get_index_ratio(self.company_id)
        return ratio is None or bool(float_compare(ratio, self.index_ratio or 1.0, precision_digits=9))

    def _is_holding_changed(self):
        self.ensure_one()
        Pool = self.env["investment.cost.pool"]
        held = self._get_held()
        lines = {line.account_id.id: line.held_quantity for line in self.line_ids}
        return set(held) != set(lines) or any(Pool._compare_quantity(held[key], lines[key]) for key in held)

    def _propose_lines(self):
        self.ensure_one()
        held = self._get_held()
        if not held:
            raise UserError(_(
                "The company did not hold %(bond)s on %(date)s: there is nothing to collect.",
                bond=self.instrument_id.display_name, date=format_date(self.env, self.record_date)))
        payment, bond = self.payment_id, self.instrument_id
        index_date = payment._get_index_date()
        bond._check_index_loaded(self.company_id, index_date)
        # sudo: the index of the collection is only set here, from the bond.
        self.sudo().write({
            "index_date": index_date,
            "index_value": bond._get_index_value(self.company_id, index_date) if bond.adjustment_index else 0.0,
            "index_ratio": payment._get_index_ratio(self.company_id)})
        # sudo: the account and the holding of each line are only set here,
        # from the ledger of the company of a collection the user can write.
        self.sudo().line_ids = [Command.clear(), *(
            Command.create({
                "account_id": account, "held_quantity": quantity, "quantity": quantity, "operation_id": False})
            for account, quantity in sorted(held.items()))]
        # Their account may no longer be there.
        self.charge_ids.filtered(lambda charge: charge.account_id not in self.line_ids.account_id).unlink()

    def action_recalculate(self):
        """Propose the nominals and the amounts again."""
        self.check_access("write")
        for collection in self:
            collection._check_draft()
            collection._propose_lines()

    # ------------------------------------------------------------------
    # Confirmation
    # ------------------------------------------------------------------
    def action_confirm(self):
        self.check_access("write")
        for collection in self.sorted(lambda item: (item.payment_date, item.id)):
            collection.with_company(collection.company_id)._confirm()

    def action_cancel(self):
        self.check_access("write")
        if not self.env.user.has_group("investment_portfolio.group_investment_accountant"):
            raise AccessError(_("Only accountants can cancel collections."))
        for collection in self.sorted(lambda item: (item.payment_date, item.id), reverse=True):
            collection.with_company(collection.company_id)._cancel()

    def _lock_collection(self, state):
        """Lock it, so it cannot be confirmed or cancelled twice."""
        self.ensure_one()
        self.flush_recordset()
        try:
            self.lock_for_update(allow_referencing=True)
        except LockError as error:
            raise UserError(_("Another user is working on this collection. Try again in a moment.")) from error
        self.invalidate_recordset(["state"])
        if self.state != state:
            raise UserError(_("%(collection)s is not in the right state for this action.", collection=self.display_name))

    def _lock_pools(self):
        # sudo: users only read the pools. Of the company of the collection.
        pools = self.env["investment.cost.pool"].sudo().search([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id)], order="id")
        pools._lock()

    def _confirm(self):
        self._lock_collection("draft")
        self._check_company()
        self._lock_pools()
        self._check_payment()
        ratio = self.payment_id._get_amortization_ratio()
        # sudo: only the flow registers the payments of a security, after the
        # checks above. The context comes from the browser and is not used.
        collection = self.with_env(self.env["investment.operation"]._get_clean_env(self.company_id))
        # Always in the same order: with FIFO and unified cost, the last
        # payment takes the oldest lots first.
        for line in collection.line_ids.sorted(lambda item: item.account_id.id):
            line.operation_id = self.env["investment.operation"].with_env(collection.env).create(
                line._prepare_operation_vals(ratio))
            line.operation_id._confirm()
        collection.write({
            "name": collection._next_name(), "state": "confirmed", "confirmed_by_id": self.env.uid,
            "confirmed_date": fields.Datetime.now()})
        collection.payment_id._drop_notices(self.company_id)

    def _check_payment(self):
        payment, bond = self.payment_id, self.instrument_id
        if not payment:
            raise UserError(_("The payment is no longer in the schedule of the bond."))
        if not bond.is_schedule_complete:
            raise UserError(_(
                "The schedule of %(bond)s is not complete: the amortizations must add up to 100.", bond=bond.display_name))
        if self.payment_date > fields.Date.context_today(self):
            raise UserError(_("%(collection)s cannot be confirmed before the payment date.", collection=self.display_name))
        previous = bond._get_pending_payments(self.company_id, self.payment_date) - payment
        if previous:
            raise UserError(_(
                "The payments are registered in order. The one of %(date)s is still pending.",
                date=format_date(self.env, previous.sorted("payment_date")[0].payment_date)))
        if self._is_holding_changed():
            raise UserError(_(
                "The holding at the record date is not the one of this draft. Propose the values again and review them."))
        self.instrument_id._check_index_loaded(self.company_id, payment._get_index_date())
        if self._is_index_changed():
            raise UserError(_("The index is not the one of this draft. Propose the values again and review them."))
        self._check_transfers()
        self._check_last_payment()
        if any(charge.account_id not in self.line_ids.account_id for charge in self.charge_ids):
            raise UserError(_("Each withholding or charge needs one of the accounts of the collection."))
        if any(self.currency_id.compare_amounts(charge.amount, 0) <= 0 for charge in self.charge_ids):
            raise UserError(_("The withholdings and charges must be greater than zero."))

    def _check_last_payment(self):
        """It closes the holding of the accounts that are paid. Any other one
        would keep nominals of a matured bond."""
        if self.payment_id._get_amortization_ratio() < 1:
            return
        Pool = self.env["investment.cost.pool"]
        # sudo: only the nominals, of the company of the collection.
        for account, quantity in self.env["investment.ledger"].sudo()._read_group([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id),
            ("account_id", "not in", [False, *self.line_ids.account_id.ids]),
        ], ["account_id"], ["quantity:sum"]):
            if Pool._compare_quantity(quantity, 0) > 0:
                raise UserError(_(
                    "%(account)s has %(bond)s bought after the record date of its last payment, which is not paid for them. "
                    "Review the date of those purchases.",
                    account=account.display_name, bond=self.instrument_id.display_name))

    def _check_transfers(self):
        """The account that is paid would no longer be the one with the value."""
        # sudo: only the date and number, of the company of the collection.
        transfer = self.env["investment.operation"].sudo().search([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id),
            ("operation_type", "=", "transfer"), ("state", "in", ("confirmed", "settled")),
            ("trade_date", ">", self.record_date), ("trade_date", "<=", self.payment_date)], limit=1)
        if transfer:
            raise UserError(_(
                "%(operation)s moved %(bond)s to other account on %(date)s, between the record date and the payment. "
                "Cancel it, register the collection, and then the transfer with the payment date or a later one.",
                operation=transfer.display_name, bond=self.instrument_id.display_name,
                date=format_date(self.env, transfer.trade_date)))

    def _next_name(self):
        # sudo: users have no rights on sequences. One per company, created
        # the first time it is needed.
        Sequence = self.env["ir.sequence"].sudo().with_company(self.company_id)
        if not Sequence.search_count([("code", "=", SEQUENCE_CODE), ("company_id", "=", self.company_id.id)], limit=1):
            Sequence.create({
                "name": "Investment bond collections", "code": SEQUENCE_CODE, "company_id": self.company_id.id,
                "prefix": "COB/%(range_year)s/", "padding": 5, "use_date_range": True,
            })
        return Sequence.next_by_code(SEQUENCE_CODE, sequence_date=self.payment_date)

    # ------------------------------------------------------------------
    # Cancellation
    # ------------------------------------------------------------------
    def _cancel(self):
        self._lock_collection("confirmed")
        later = self.search([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id),
            ("state", "=", "confirmed"), ("payment_date", ">", self.payment_date)], order="payment_date desc", limit=1)
        if later:
            raise UserError(_("Cancel first the later collection %(collection)s.", collection=later.display_name))
        # sudo: see _confirm. The last operation registered, first.
        collection = self.with_env(self.env["investment.operation"]._get_clean_env(self.company_id))
        for operation in collection.line_ids.operation_id.sorted("id", reverse=True):
            operation._cancel()
        collection.write({
            "state": "cancelled", "cancelled_by_id": self.env.uid, "cancelled_date": fields.Datetime.now()})

    # ------------------------------------------------------------------
    # Screens
    # ------------------------------------------------------------------
    def action_open_operations(self):
        self.ensure_one()
        self.check_access("read")
        action = self.env["ir.actions.actions"]._for_xml_id("investment_portfolio.action_investment_operation")
        # The rights on the operations are checked when the list opens.
        action.update(domain=[("id", "in", self.line_ids.operation_id.ids)], context={"create": False})
        return action


class InvestmentBondCollectionLine(models.Model):
    """What one account collects."""

    _name = "investment.bond.collection.line"
    _description = "Investment bond collection line"
    _inherit = ["investment.record.mixin"]
    _fixed_field = "collection_id"
    _order = "account_id, id"
    _check_company_auto = True

    collection_id = fields.Many2one("investment.bond.collection", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one(related="collection_id.company_id", store=True, index=True, precompute=True)
    currency_id = fields.Many2one(related="collection_id.currency_id")
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    account_id = fields.Many2one(
        "investment.account", required=True, readonly=True, index=True, ondelete="restrict", check_company=True)
    held_quantity = Quantity(
        string="Nominals at the record date", digits=(16, 6), readonly=True, help="When the values were proposed.")
    quantity = Quantity(string="Nominals paid", digits=(16, 6), required=True)
    income_amount = fields.Monetary(
        string="Income", compute="_compute_amounts", store=True, readonly=False, precompute=True,
        help="It can be changed to match what the institution paid.")
    amortization_amount = fields.Monetary(
        string="Amortization", compute="_compute_amounts", store=True, readonly=False, precompute=True,
        help="It can be changed to match what the institution paid.")
    operation_id = fields.Many2one(
        "investment.operation", string="Operation", readonly=True, copy=False, index="btree_not_null", ondelete="restrict")
    sale_result = fields.Monetary(
        related="operation_id.sale_result", string="Amortization result", currency_field="company_currency_id")

    _account_uniq = models.Constraint("UNIQUE (collection_id, account_id)", "The account is already in the collection.")

    @api.depends("quantity")
    def _compute_amounts(self):
        for line in self:
            payment = line.collection_id.payment_id
            if not payment:
                line.income_amount, line.amortization_amount = line.income_amount, line.amortization_amount
                continue
            # The one the collection has, not the current one.
            part = line.quantity * (line.collection_id.index_ratio or 1.0) / 100
            line.income_amount = line.currency_id.round(part * payment.income_amount)
            line.amortization_amount = line.currency_id.round(part * payment.amortization_amount)

    def _check_flow(self, vals):
        if not self.env.su and {"account_id", "held_quantity", "operation_id"} & set(vals):
            raise AccessError(_("The accounts of a collection come from the holding at the record date."))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            # Also without those values: the default_* keys of the context could set them.
            raise AccessError(_("The accounts of a collection come from the holding at the record date."))
        lines = super().create(vals_list)
        lines.collection_id._check_draft()
        return lines

    def write(self, vals):
        self._check_flow(vals)
        if not self.env.su:
            self.collection_id._check_draft()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        self.collection_id._check_draft()

    def _prepare_operation_vals(self, ratio):
        self.ensure_one()
        collection = self.collection_id
        if self.env["investment.cost.pool"]._compare_quantity(self.quantity, self.held_quantity) > 0:
            raise UserError(_(
                "%(account)s had %(held)s nominals at the record date: it cannot collect for %(quantity)s.",
                account=self.account_id.display_name, held=self.held_quantity, quantity=self.quantity))
        return {
            "operation_type": "payment", "account_id": self.account_id.id, "instrument_id": collection.instrument_id.id,
            "trade_date": collection.payment_date, "record_date": collection.record_date, "quantity": self.quantity,
            "income_amount": self.income_amount, "amortization_amount": self.amortization_amount,
            "amortization_ratio": ratio, "currency_id": collection.currency_id.id, "rate": collection.rate,
            "external_ref": collection.external_ref, "analytic_distribution": collection.analytic_distribution,
            "charge_ids": [
                Command.create({"product_id": charge.product_id.id, "amount": charge.amount})
                for charge in collection.charge_ids if charge.account_id == self.account_id],
        }


class InvestmentBondCollectionCharge(models.Model):
    """Withholding or charge of one account, without VAT."""

    _name = "investment.bond.collection.charge"
    _description = "Investment bond collection charge"
    _inherit = ["investment.record.mixin"]
    _fixed_field = "collection_id"
    _order = "id"
    _check_company_auto = True

    collection_id = fields.Many2one("investment.bond.collection", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one(related="collection_id.company_id", store=True, index=True, precompute=True)
    currency_id = fields.Many2one(related="collection_id.currency_id")
    account_id = fields.Many2one(
        "investment.account", required=True, ondelete="restrict", check_company=True, compute="_compute_account_id",
        store=True, readonly=False, precompute=True)
    product_id = fields.Many2one(
        "product.product", string="Product", required=True, ondelete="restrict", check_company=True,
        help="One of the charge products of the accounting profile. It sets the expense account.")
    amount = fields.Monetary(required=True, help="Amount without VAT.")

    @api.depends("collection_id")
    def _compute_account_id(self):
        for charge in self:
            accounts = charge.collection_id.line_ids.account_id
            charge.account_id = charge.account_id or (accounts if len(accounts) == 1 else False)

    @api.model_create_multi
    def create(self, vals_list):
        charges = super().create(vals_list)
        charges.collection_id._check_draft()
        return charges

    def write(self, vals):
        self.collection_id._check_draft()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        self.collection_id._check_draft()
