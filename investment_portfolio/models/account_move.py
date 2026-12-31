from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

DOCUMENT_ROLES = [("asset", "Asset"), ("charges", "Charges"), ("result", "Result"), ("opening", "Opening balance"),
                  ("valuation", "Valuation"), ("dividend", "Dividend"),
                  ("withholding", "Withholdings"), ("accrual", "Accrued interest")]
LINK_FIELDS = {"investment_operation_id", "investment_valuation_id", "investment_role"}
# What sets the amounts, the accounts and the period of a document. The number,
# the document type and the due date can still be completed.
PROTECTED_MOVE_FIELDS = {
    "journal_id", "move_type", "partner_id", "currency_id", "invoice_currency_rate", "company_id",
    "fiscal_position_id", "invoice_cash_rounding_id", "invoice_payment_term_id", "reversed_entry_id",
}
PROTECTED_LINE_FIELDS = {
    "move_id", "account_id", "partner_id", "product_id", "currency_id", "display_type",
    "quantity", "price_unit", "discount", "tax_ids", "tax_line_id", "deductible_amount",
    "balance", "amount_currency", "debit", "credit",
}


class AccountMove(models.Model):
    _inherit = "account.move"

    investment_operation_id = fields.Many2one(
        "investment.operation", string="Investment operation", index="btree_not_null", ondelete="restrict",
        readonly=True, copy=False,
    )
    investment_valuation_id = fields.Many2one(
        "investment.valuation", string="Investment valuation", index="btree_not_null", ondelete="restrict",
        readonly=True, copy=False,
    )
    investment_role = fields.Selection(
        DOCUMENT_ROLES, string="Investment document", readonly=True, copy=False,
    )

    # ------------------------------------------------------------------
    # Values fixed by the operation
    # ------------------------------------------------------------------
    def _compute_invoice_currency_rate(self):
        super()._compute_invoice_currency_rate()
        for move in self:
            # sudo: accounting users may have no access to the operations.
            operation = move.sudo().investment_operation_id
            if operation.rate and move.is_invoice(include_receipts=True):
                move.invoice_currency_rate = 1.0 / operation.rate

    def _compute_date(self):
        # Odoo moves the bills of a past date to today or to the end of the
        # month: the documents must have the date of the ledger.
        linked = self.filtered("investment_operation_id")
        super(AccountMove, self - linked)._compute_date()
        for move in linked:
            # sudo: as above.
            move.date = move.sudo().investment_operation_id.trade_date

    # ------------------------------------------------------------------
    # Protection. The flow of the operations works with sudo; the context
    # is never used to skip it, since it comes from the browser.
    # ------------------------------------------------------------------
    def _filter_investment_documents(self):
        return self.filtered(lambda move: move.investment_operation_id or move.investment_valuation_id)

    def _raise_investment_document(self):
        raise UserError(_(
            "%(document)s belongs to an investment operation or valuation. Its amounts and its status can only be "
            "changed from there.",
            document=self[:1].display_name,
        ))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(vals.get(name) for vals in vals_list for name in LINK_FIELDS):
            raise AccessError(_("The documents of an investment operation are created by the operation."))
        # Explicit values, so default_* context keys do not reach them.
        return super().create([{**dict.fromkeys(LINK_FIELDS, False), **vals} for vals in vals_list])

    def write(self, vals):
        if not self.env.su:
            if LINK_FIELDS & set(vals):
                raise AccessError(_("The documents of an investment operation are created by the operation."))
            for move in self._filter_investment_documents():
                protected = set(PROTECTED_MOVE_FIELDS)
                if move.investment_role != "charges":
                    protected |= {"date", "invoice_date"}
                if any(self._field_will_change(move, vals, name) for name in protected & set(vals)):
                    move._raise_investment_document()
                # Accounting can post a draft, and nothing else.
                if vals.get("state", move.state) != move.state and (move.state, vals["state"]) != ("draft", "posted"):
                    move._raise_investment_document()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_investment_document(self):
        linked = self._filter_investment_documents()
        if linked:
            linked._raise_investment_document()

    def _reverse_moves(self, default_values_list=None, cancel=False):
        if not self.env.su:
            linked = self._filter_investment_documents()
            # The institution can credit its charges. Any other document
            # reversed on its own would leave the holding without its entry.
            forbidden = linked.filtered(lambda move: move.investment_role != "charges")
            if forbidden:
                forbidden._raise_investment_document()
            if linked:
                default_values_list = default_values_list or [{} for _move in self]
                for move, default_values in zip(self, default_values_list):
                    if move in linked:
                        default_values.setdefault("invoice_currency_rate", move.invoice_currency_rate)
        return super()._reverse_moves(default_values_list, cancel=cancel)

    # ------------------------------------------------------------------
    # Posting
    # ------------------------------------------------------------------
    def _post(self, soft=True):
        for move in self._filter_investment_documents().filtered(lambda move: move.investment_role != "charges"):
            # Odoo would move the date to the next open period.
            locks = move._get_violated_lock_dates(move.date, False)
            if locks:
                raise UserError(_(
                    "%(document)s cannot be posted: its date is in a locked period: %(locks)s.",
                    document=move.display_name, locks=self.env["res.company"]._format_lock_dates(locks),
                ))
        posted = super()._post(soft)
        # sudo: as above. The state only follows the documents.
        posted.sudo().investment_operation_id._update_settled()
        return posted


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    def _compute_account_id(self):
        super()._compute_account_id()
        for line in self:
            if line.display_type == "payment_term" and line.move_id.investment_operation_id:
                # sudo: accounting users may have no access to the operations.
                line.account_id = line.move_id.sudo().investment_operation_id.profile_id.payable_account_id

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            moves = self.env["account.move"].browse({vals["move_id"] for vals in vals_list if vals.get("move_id")})
            linked = moves._filter_investment_documents()
            if linked:
                linked._raise_investment_document()
        return super().create(vals_list)

    def write(self, vals):
        protected = PROTECTED_LINE_FIELDS & set(vals)
        if protected and not self.env.su:
            Move = self.env["account.move"]
            for line in self.filtered(lambda line: line.move_id._filter_investment_documents()):
                if any(Move._field_will_change(line, vals, name) for name in protected):
                    line.move_id._raise_investment_document()
            target = Move.browse(vals.get("move_id") or [])
            if target._filter_investment_documents() and any(line.move_id != target for line in self):
                target._raise_investment_document()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_investment_document(self):
        moves = self.move_id._filter_investment_documents()
        if moves and not self.env.su:
            moves._raise_investment_document()

    def _validate_analytic_distribution(self):
        # Buying an asset is not a cost: its account never has a distribution.
        # sudo: accounting users may have no access to the operations.
        assets = self.filtered(
            lambda line: line.move_id.investment_operation_id
            and line.account_id == line.move_id.sudo().investment_operation_id.asset_account_id)
        return super(AccountMoveLine, self - assets)._validate_analytic_distribution()


class AccountPartialReconcile(models.Model):
    _inherit = "account.partial.reconcile"

    def _get_investment_operations(self):
        # sudo: whoever reconciles may have no access to the operations.
        return (self.debit_move_id | self.credit_move_id).move_id.sudo().investment_operation_id

    @api.model_create_multi
    def create(self, vals_list):
        partials = super().create(vals_list)
        partials._get_investment_operations()._update_settled()
        return partials

    def unlink(self):
        operations = self._get_investment_operations()
        result = super().unlink()
        operations._update_settled()
        return result
