from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.fields import Command
from odoo.tools import float_compare

from .investment_operation import CHARGE_TYPES, INCOME_TYPES


class InvestmentOperation(models.Model):
    """Accounting documents of the operations (design, section 5).

    They are created with sudo, after checking the rights of the user on the
    operation: operators have no accounting rights.
    """

    _inherit = "investment.operation"

    asset_account_id = fields.Many2one(
        "account.account", string="Investments account", readonly=True, copy=False, ondelete="restrict",
    )
    asset_move_id = fields.Many2one(
        "account.move", string="Asset document", readonly=True, copy=False, ondelete="restrict",
        index="btree_not_null",
    )
    charge_move_id = fields.Many2one(
        "account.move", string="Charges bill", readonly=True, copy=False, ondelete="restrict",
        index="btree_not_null",
    )
    withholding_move_id = fields.Many2one(
        "account.move", string="Withholdings document", readonly=True, copy=False, ondelete="restrict",
        index="btree_not_null",
    )
    result_move_id = fields.Many2one(
        "account.move", string="Result or opening entry", readonly=True, copy=False, ondelete="restrict",
        index="btree_not_null",
    )
    accrual_move_id = fields.Many2one(
        "account.move", string="Accrued interest entry", readonly=True, copy=False, ondelete="restrict",
        index="btree_not_null",
    )
    move_ids = fields.One2many(
        "account.move", "investment_operation_id", string="Documents", readonly=True,
        groups="account.group_account_readonly,account.group_account_invoice",
    )
    document_count = fields.Integer(string="Document count", compute="_compute_documents", compute_sudo=True)
    has_draft_documents = fields.Boolean(
        string="Has draft documents", compute="_compute_documents", compute_sudo=True)
    is_charge_number_pending = fields.Boolean(
        string="Charges document pending", compute="_compute_documents", compute_sudo=True)
    can_register_payment = fields.Boolean(
        string="Can register payment", compute="_compute_documents", compute_sudo=True)

    @api.depends(
        "state", "move_ids.state", "move_ids.amount_residual", "charge_move_id.state",
        "move_ids.matched_payment_ids.state", "move_ids.matched_payment_ids.move_id")
    def _compute_documents(self):
        for operation in self:
            moves = operation._get_current_moves()
            drafts = moves.filtered(lambda move: move.state == "draft")
            pending = drafts & operation.charge_move_id
            operation.document_count = len(operation.move_ids)
            operation.is_charge_number_pending = bool(pending) and self._uses_fiscal_documents(pending.journal_id)
            operation.has_draft_documents = bool(
                drafts - pending if operation.is_charge_number_pending else drafts)
            operation.can_register_payment = operation.state == "confirmed" and bool(
                operation._get_payable_moves()) and not operation._get_unreconciled_payments()

    def _get_current_moves(self):
        """The documents in force, without the reversals."""
        return (self.asset_move_id | self.charge_move_id | self.withholding_move_id | self.result_move_id
                | self.accrual_move_id)

    def _get_payable_moves(self):
        return (self.asset_move_id | self.charge_move_id | self.withholding_move_id).filtered(
            lambda move: move.state == "posted" and not move.currency_id.is_zero(move.amount_residual))

    def _get_unreconciled_payments(self):
        """Payments that wait for the bank statement. Without an outstanding
        account in the bank journal they have no entry, so the residual of the
        documents does not know about them."""
        # sudo: whoever sees the operation may have no access to the payments.
        moves = self.sudo()._get_payable_moves()
        return moves.matched_payment_ids.filtered(
            lambda payment: not payment.move_id and payment.state in ("in_process", "paid"))

    @api.model
    def _uses_fiscal_documents(self, journal):
        # The field belongs to l10n_latam_invoice_document, which is not a dependency.
        return "l10n_latam_use_documents" in journal._fields and bool(journal.l10n_latam_use_documents)

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------
    def _get_billed_charges(self):
        """Charges that get a bill with the operation. The withholdings have
        their own document."""
        self.ensure_one()
        if self.operation_type not in CHARGE_TYPES or self.account_id.charges_mode != "per_operation":
            return self.charge_ids.browse()
        return self.charge_ids.filtered(
            lambda charge: not self.currency_id.is_zero(charge.amount)) - self._get_withholdings()

    def _get_withholdings(self):
        """What the institution takes from the payment as a tax. It is known
        with the operation, also if its commissions are billed apart."""
        self.ensure_one()
        return self.charge_ids.filtered(
            lambda charge: charge.product_id.is_investment_withholding and not self.currency_id.is_zero(charge.amount))

    def _get_charges_journal(self, profile):
        """Each institution issues its own kind of document."""
        # sudo: operators cannot read the journals.
        operation = self.sudo()
        return (operation.account_id.charges_journal_id or profile.sudo().charges_journal_id
                or operation.company_id.investment_charges_journal_id)

    def _get_withholding_journal(self, profile):
        # sudo: as above. The one of the assets never has fiscal documents.
        return self.sudo().company_id.investment_withholding_journal_id or profile.sudo().asset_journal_id

    def _get_opening_account(self, profile):
        # sudo: operators cannot read every account.
        return profile.sudo().opening_account_id or self.sudo().company_id.investment_opening_account_id

    def _validate_operation(self, profile, is_waiting=False):
        super()._validate_operation(profile, is_waiting)
        # sudo: operators cannot read the journals. Only to validate them.
        profile = profile.sudo()
        if self.operation_type in CHARGE_TYPES and self._uses_fiscal_documents(profile.asset_journal_id):
            raise UserError(_(
                "The journal %(journal)s uses fiscal documents. The assets need a purchase journal without them.",
                journal=profile.asset_journal_id.display_name,
            ))
        if self.operation_type == "opening" and not self.opening_without_entry and not self._get_opening_account(profile):
            raise UserError(_(
                "There is no counterpart for the opening balances. Set it in the accounting profile %(profile)s or in the settings.",
                profile=profile.display_name,
            ))
        charges = self._get_billed_charges()
        if charges and not self._get_charges_journal(profile):
            raise UserError(_(
                "There is no journal for the charges. Set it in the account at the institution, in the accounting profile "
                "%(profile)s or in the settings.", profile=profile.display_name))
        withholdings = self._get_withholdings()
        if withholdings:
            self._validate_withholdings(withholdings, profile)
        for charge in charges | withholdings:
            if not charge.product_id or charge.product_id not in profile.charge_product_ids:
                raise UserError(_(
                    "Choose for the charge %(charge)s one of the products of the accounting profile.",
                    charge=charge.name,
                ))
        self._validate_analytic(profile, charges | withholdings)

    def _validate_withholdings(self, withholdings, profile):
        if self.operation_type not in INCOME_TYPES:
            raise UserError(_("The withholdings are taken from what the institution pays: a purchase has none."))
        if withholdings.tax_ids:
            raise UserError(_("The withholdings have no taxes."))
        journal = self._get_withholding_journal(profile)
        if self._uses_fiscal_documents(journal):
            raise UserError(_(
                "The journal %(journal)s uses fiscal documents. The withholdings need a purchase journal without them.",
                journal=journal.display_name))
        for product in withholdings.product_id:
            # sudo: operators cannot read every account. Only to validate it.
            account = product.sudo().with_company(self.company_id).product_tmpl_id.get_product_accounts()["expense"]
            if not account:
                raise UserError(_("The product %(product)s has no expense account.", product=product.display_name))

    def _validate_analytic(self, profile, charges):
        """The distribution comes from the browser, and Odoo only checks the
        mandatory plans when the user posts from the screen."""
        # sudo: operators may have no analytic rights. Only to validate.
        operation = self.sudo()
        Account = operation.env["account.analytic.account"].with_context(active_test=False)
        accounts = Account.browse(operation._get_analytic_account_ids_from_distributions(self.analytic_distribution))
        if accounts.exists() != accounts or any(
            not account.active or (account.company_id and account.company_id not in self.company_id.sudo().parent_ids)
            for account in accounts
        ):
            raise UserError(_("The analytic distribution has accounts that are archived or of another company."))
        operation = operation.with_context(validate_analytic=True)
        if not self._are_charges_in_cost(profile):
            for charge in charges:
                operation._validate_distribution(
                    company_id=self.company_id.id, product=charge.product_id.id, business_domain="bill")
        if self.operation_type in ("sell", "payment"):
            operation._validate_distribution(company_id=self.company_id.id, business_domain="general")
        if self.operation_type in ("dividend", "payment"):
            operation._validate_distribution(company_id=self.company_id.id, business_domain="bill")

    # ------------------------------------------------------------------
    # Values of the documents. Extension points.
    # ------------------------------------------------------------------
    def _get_document_env(self):
        """Clean environment for account.move: with sudo, the context keys of
        the browser would switch its checks off or set its values."""
        return self._get_clean_env(self.company_id)

    @api.model
    def _get_clean_env(self, company):
        context = {key: self.env.context[key] for key in ("lang", "tz") if key in self.env.context}
        return self.env(context={**context, "allowed_company_ids": company.ids}, su=True)

    def _prepare_move_vals(self, role, move_type, journal):
        self.ensure_one()
        vals = {
            "move_type": move_type,
            "journal_id": journal.id,
            "company_id": self.company_id.id,
            "date": self.trade_date,
            "ref": " - ".join(filter(None, (self.name, self.external_ref))),
            "investment_operation_id": self.id,
            "investment_role": role,
        }
        if move_type != "entry":
            vals.update({
                "partner_id": self.partner_id.id,
                "currency_id": self.currency_id.id,
                "invoice_currency_rate": 1.0 / self.rate,
                "invoice_date": self.trade_date,
                "invoice_date_due": self.settlement_date or self.trade_date,
                # Explicit: the ones of the institution do not apply.
                "invoice_payment_term_id": False,
                "fiscal_position_id": False,
            })
        return vals

    def _get_asset_line_name(self):
        return _(
            "%(instrument)s: %(quantity)s at %(price)s",
            instrument=self.instrument_id.display_name,
            quantity="%.12g" % self.quantity, price="%.12g" % self.price,
        )

    def _prepare_asset_move_vals(self, profile):
        """Vendor bill of a purchase, or vendor credit note of a sale."""
        product = self.instrument_id._get_effective_parameter("product_id", self.company_id)[0]
        quantity, price = self.quantity, self.price / (self.instrument_id.price_base or 1.0)
        digits = self.env["decimal.precision"].precision_get("Product Unit")
        # Odoo rounds the quantity, and converts the subtotal before rounding it.
        if (float_compare(quantity, round(quantity, digits), precision_digits=9)
                or float_compare(quantity * price, self.gross_amount, precision_digits=9)):
            quantity, price = 1.0, self.gross_amount
        return {
            **self._prepare_move_vals(
                "asset", "in_invoice" if self.operation_type == "buy" else "in_refund", profile.asset_journal_id),
            "invoice_line_ids": [Command.create({
                "product_id": product.id,
                "name": self._get_asset_line_name(),
                "account_id": self.asset_account_id.id,
                "quantity": quantity,
                "price_unit": price,
                # Explicit: the product, the account or an analytic model could add them.
                "tax_ids": [Command.clear()],
                "analytic_distribution": False,
            })],
        }

    def _prepare_dividend_move_vals(self, profile):
        """Vendor credit note, so it is reconciled with the collection.
        Decision D-09: it is only decided here."""
        return {
            **self._prepare_move_vals("dividend", "in_refund", profile.asset_journal_id),
            "invoice_line_ids": [Command.create({
                "name": _(
                    "Dividend of %(instrument)s: %(quantity)s at %(price)s",
                    instrument=self.instrument_id.display_name,
                    quantity="%.12g" % self.quantity, price="%.12g" % self.price,
                ),
                "account_id": (profile.dividend_income_account_id or profile.interest_income_account_id).id,
                "quantity": 1.0, "price_unit": self.gross_amount,
                "tax_ids": [Command.clear()], "analytic_distribution": self.analytic_distribution,
            })],
        }

    def _prepare_payment_move_vals(self, profile):
        """Vendor credit note of the income and the amortization, so it is
        reconciled with the collection. The income is a result, as in the
        dividends, unless the value of the holding includes it. Decision D-11."""
        product = self.instrument_id._get_effective_parameter("product_id", self.company_id)[0]
        name = self.instrument_id.display_name
        income_vals = {"account_id": self.asset_account_id.id, "analytic_distribution": False}
        if not self._is_income_in_value():
            income_vals = {
                "account_id": profile.interest_income_account_id.id, "analytic_distribution": self.analytic_distribution}
        lines = [
            (self.income_amount, {
                "name": _("Income of %(instrument)s", instrument=name),
                **income_vals}),
            (self.amortization_amount, {
                "product_id": product.id, "name": _("Amortization of %(instrument)s", instrument=name),
                "account_id": self.asset_account_id.id, "analytic_distribution": False}),
        ]
        return {
            **self._prepare_move_vals("asset", "in_refund", profile.asset_journal_id),
            "invoice_line_ids": [
                Command.create({**vals, "quantity": 1.0, "price_unit": amount, "tax_ids": [Command.clear()]})
                for amount, vals in lines if not self.currency_id.is_zero(amount)],
        }

    def _prepare_charge_move_vals(self, profile, charges):
        in_cost = self._are_charges_in_cost(profile)
        lines = []
        for charge in charges:
            accounts = charge.product_id.product_tmpl_id.get_product_accounts()
            lines.append(Command.create({
                "product_id": charge.product_id.id,
                "name": charge.name,
                "account_id": (self.asset_account_id if in_cost else accounts["expense"]).id,
                "quantity": 1.0,
                "price_unit": charge.amount,
                "tax_ids": [Command.set(charge.tax_ids.ids)],
                "analytic_distribution": False if in_cost else self.analytic_distribution,
            }))
        return {
            **self._prepare_move_vals("charges", "in_invoice", self._get_charges_journal(profile)),
            "invoice_line_ids": lines,
        }

    def _prepare_withholding_move_vals(self, profile, withholdings):
        """Owed to the institution, so it is netted with what it pays. Not a
        purchase: its journal has no fiscal documents."""
        lines = []
        for charge in withholdings:
            account = charge.product_id.product_tmpl_id.get_product_accounts()["expense"]
            is_result = account.internal_group in ("income", "expense")
            lines.append(Command.create({
                "product_id": charge.product_id.id, "name": charge.name, "account_id": account.id, "quantity": 1.0,
                "price_unit": charge.amount, "tax_ids": [Command.clear()],
                "analytic_distribution": self.analytic_distribution if is_result else False,
            }))
        return {
            **self._prepare_move_vals("withholding", "in_invoice", self._get_withholding_journal(profile)),
            "invoice_line_ids": lines,
        }

    def _prepare_entry_line(self, account, balance, name, analytic=False):
        return Command.create({
            "account_id": account.id, "partner_id": self.partner_id.id, "name": name,
            "balance": balance, "tax_ids": [Command.clear()], "analytic_distribution": analytic,
        })

    def _get_sale_result_accounts(self, profile):
        """Gain account, loss account and label of the result of a sale.
        Without an account, the ones of the interests are used."""
        name = _("Amortization result") if self.operation_type == "payment" else _("Sale result")
        return profile.sale_gain_account_id, profile.sale_loss_account_id, name

    def _get_sale_result_parts(self, profile):
        """Amount, gain account, loss account and label of what makes up the
        sale result. Extension point: it always adds up to it."""
        return [(self.sale_result, *self._get_sale_result_accounts(profile))]

    def _prepare_result_move_vals(self, profile):
        """Difference between the gross amount and the cost, or None."""
        currency = self.company_currency_id
        lines = []
        for amount, gain, loss, name in (
            *self._get_sale_result_parts(profile),
            (self.fx_result, profile.exchange_gain_account_id, profile.exchange_loss_account_id,
             _("Exchange difference")),
            (self.dollar_gap_result, profile.dollar_gap_account_id or profile.exchange_gain_account_id,
             profile.dollar_gap_account_id or profile.exchange_loss_account_id, _("Gap between dollars")),
        ):
            if currency.is_zero(amount):
                continue
            if amount > 0:
                account = gain or profile.interest_income_account_id
            else:
                account = loss or profile.interest_expense_account_id
            lines.append(self._prepare_entry_line(account, -amount, name, self.analytic_distribution))
        if not lines:
            return None
        total = currency.round(self.sale_result + self.fx_result + self.dollar_gap_result)
        if not currency.is_zero(total):
            lines.insert(0, self._prepare_entry_line(
                self.asset_account_id, total, _("Result of %(instrument)s", instrument=self.instrument_id.display_name)))
        return {**self._prepare_move_vals("result", "entry", profile.misc_journal_id), "line_ids": lines}

    def _get_asset_account(self):
        """The one of the holding: a change of the cost rule has none."""
        # sudo: users only read the pools. The one of the operation.
        return self.asset_account_id or self.sudo().ledger_ids.pool_id.asset_account_id[:1]

    def _prepare_accrual_move_vals(self, profile):
        """Interest, and index adjustment, booked before the operation. They
        are not part of its result."""
        name = _("Accrued interest of %(instrument)s", instrument=self.instrument_id.display_name)
        adjustment = self.accrual_index_amount
        interest = self.company_currency_id.round(self.accrual_amount - adjustment)

        def _get_interest_account(amount):
            return profile.interest_income_account_id if amount > 0 else profile.interest_expense_account_id

        parts = [
            (profile.index_adjustment_account_id or _get_interest_account(adjustment), adjustment,
             _("Index adjustment of %(instrument)s", instrument=self.instrument_id.display_name)),
            (_get_interest_account(interest), interest, name),
        ]
        return {
            **self._prepare_move_vals("accrual", "entry", profile.misc_journal_id),
            "line_ids": [
                self._prepare_entry_line(self._get_asset_account(), self.accrual_amount, name),
                *(self._prepare_entry_line(account, -amount, label, self.analytic_distribution)
                  for account, amount, label in parts if not self.company_currency_id.is_zero(amount))],
        }

    def _prepare_opening_move_vals(self, profile):
        name = _("Opening balance of %(instrument)s", instrument=self.instrument_id.display_name)
        # From the ledger, so both say the same: the cost and what it had gained.
        lines = self.ledger_ids.filtered(lambda line: not line.is_accrual)
        amount_currency = sum(lines.mapped(lambda line: line.amount_currency + line.adjustment_currency))
        balance = sum(lines.mapped(lambda line: line.cost + line.adjustment))
        return {
            **self._prepare_move_vals("opening", "entry", profile.misc_journal_id),
            "line_ids": [
                Command.create({
                    "account_id": account.id, "partner_id": self.partner_id.id, "name": name,
                    "currency_id": self.currency_id.id, "amount_currency": sign * amount_currency,
                    "balance": sign * balance,
                    "tax_ids": [Command.clear()], "analytic_distribution": False,
                })
                for account, sign in ((self.asset_account_id, 1), (self._get_opening_account(profile), -1))
            ],
        }

    # ------------------------------------------------------------------
    # Creation
    # ------------------------------------------------------------------
    def _create_documents(self):
        """Documents of a confirmed operation, posted according to the settings."""
        self.ensure_one()
        operation = self.with_env(self._get_document_env())
        profile = operation.profile_id
        Move = operation.env["account.move"]
        asset = charge = withholding = entry = accrual = Move
        if not operation.company_currency_id.is_zero(operation.accrual_amount):
            accrual = Move.create(operation._prepare_accrual_move_vals(profile))
        charges = operation._get_billed_charges()
        if operation.operation_type in ("buy", "sell"):
            asset = Move.create(operation._prepare_asset_move_vals(profile))
        elif operation.operation_type == "dividend":
            asset = Move.create(operation._prepare_dividend_move_vals(profile))
        elif operation.operation_type == "payment":
            asset = Move.create(operation._prepare_payment_move_vals(profile))
        if charges:
            charge = Move.create(operation._prepare_charge_move_vals(profile, charges))
        withholdings = operation._get_withholdings()
        if withholdings:
            withholding = Move.create(operation._prepare_withholding_move_vals(profile, withholdings))
        if operation.operation_type in ("sell", "payment"):
            vals = operation._prepare_result_move_vals(profile)
            entry = Move.create(vals) if vals else Move
        elif operation.operation_type == "opening" and not operation.opening_without_entry:
            entry = Move.create(operation._prepare_opening_move_vals(profile))
        vals = {"asset_move_id": asset.id, "charge_move_id": charge.id, "withholding_move_id": withholding.id,
                "result_move_id": entry.id, "accrual_move_id": accrual.id}
        if charge:
            # From the bill: Odoo may round the taxes per line or per document.
            sign = -1 if operation.operation_type in INCOME_TYPES else 1
            vals.update(
                tax_amount=charge.amount_tax, total_amount=operation.net_amount + sign * charge.amount_tax)
        operation.write(vals)
        operation._check_documents()
        if operation.company_id.investment_posting_mode == "auto":
            to_post = asset | withholding | entry | accrual
            # The number of a fiscal document is known when it arrives.
            if charge and not self._uses_fiscal_documents(charge.journal_id):
                to_post |= charge
            to_post._post(soft=False)
            operation._check_documents()

    def _check_documents(self):
        """The documents must say the same as the ledger, to the cent."""
        self.ensure_one()
        asset, charge, entry = self.asset_move_id, self.charge_move_id, self.result_move_id
        currency, company_currency = self.currency_id, self.company_currency_id
        withholding = self.withholding_move_id
        accrual = self.accrual_move_id
        moves = asset | charge | withholding | entry | accrual
        ok = all(move.date == self.trade_date for move in asset | withholding | entry | accrual)
        if asset:
            ok = ok and not asset.amount_tax and not currency.compare_amounts(asset.amount_total, self.gross_amount)
        if charge:
            billed = sum(self._get_billed_charges().mapped("amount"))
            ok = ok and not currency.compare_amounts(charge.amount_untaxed, billed)
        if withholding:
            withheld = sum(self._get_withholdings().mapped("amount"))
            ok = ok and not currency.compare_amounts(withholding.amount_total, withheld)
        if moves:
            balance = sum(moves.line_ids.filtered(
                lambda line: line.account_id == self._get_asset_account()).mapped("balance"))
            ok = ok and not company_currency.compare_amounts(balance, sum(
                self.ledger_ids.mapped(lambda line: line.cost + line.adjustment)))
        if not ok:
            raise UserError(_(
                "The documents of %(operation)s do not match its cost. Nothing was saved.",
                operation=self.display_name,
            ))

    # ------------------------------------------------------------------
    # Cancellation
    # ------------------------------------------------------------------
    def _get_charge_credits(self):
        """Posted credit notes that fully cancel the bill of the charges.

        The payment state is not enough: for Odoo, a bill netted with the
        credit note of any sale is reversed too.
        """
        charge = self.charge_move_id
        none = charge.browse()
        if charge.state != "posted" or not charge.currency_id.is_zero(charge.amount_residual):
            return none
        payable = charge.line_ids.filtered(lambda line: line.display_type == "payment_term")
        counterparts = (payable.matched_debit_ids.debit_move_id | payable.matched_credit_ids.credit_move_id).move_id
        counterparts -= payable.matched_debit_ids.exchange_move_id | payable.matched_credit_ids.exchange_move_id
        if not counterparts or any(
                move.reversed_entry_id != charge or move.state != "posted" for move in counterparts):
            return none
        return counterparts

    def _check_documents_cancellable(self):
        self.ensure_one()
        operation = self.with_env(self._get_document_env())
        payments = operation._get_unreconciled_payments()
        if payments:
            raise UserError(_(
                "%(operation)s has a registered payment: %(payments)s. Cancel the payment before cancelling the operation.",
                operation=self.display_name, payments=", ".join(payments.mapped("display_name")),
            ))
        credited = operation._get_charge_credits()
        for move in operation._get_current_moves().filtered(lambda move: move.state == "posted"):
            is_charge = move == operation.charge_move_id
            if is_charge and credited:
                continue
            payable = move.line_ids.filtered(lambda line: line.display_type == "payment_term")
            if payable.matched_debit_ids or payable.matched_credit_ids:
                raise UserError(_(
                    "%(document)s is reconciled. Undo the reconciliation before cancelling the operation.",
                    document=move.display_name,
                ))
            if is_charge and self._uses_fiscal_documents(move.journal_id):
                raise UserError(_(
                    "%(document)s is a posted fiscal document. Register first the credit note of the institution "
                    "for the charges.",
                    document=move.display_name,
                ))

    def _cancel_documents(self):
        """Cancel the drafts and reverse the posted ones, with their date."""
        self.ensure_one()
        operation = self.with_env(self._get_document_env())
        moves = operation._get_current_moves()
        moves.filtered(lambda move: move.state == "draft").button_cancel()
        credits = operation._get_charge_credits()
        posted = moves.filtered(lambda move: move.state == "posted")
        to_reverse = posted - operation.charge_move_id if credits else posted
        defaults = []
        for move in to_reverse:
            vals = {
                "date": move.date, "journal_id": move.journal_id.id,
                "ref": _("Cancellation of %(operation)s", operation=operation.display_name),
                "investment_operation_id": operation.id, "investment_role": move.investment_role,
            }
            if move.move_type != "entry":
                vals.update(
                    invoice_date=move.invoice_date, invoice_date_due=move.invoice_date_due,
                    invoice_currency_rate=move.invoice_currency_rate)
            defaults.append(vals)
        reversals = to_reverse._reverse_moves(defaults, cancel=True) if to_reverse else to_reverse
        # The credit note of the charges is not made by this flow: check its account too.
        balance = sum((posted | reversals | credits).line_ids.filtered(
            lambda line: line.account_id == operation._get_asset_account()).mapped("balance"))
        if not operation.company_currency_id.is_zero(balance):
            raise UserError(_(
                "The documents of %(operation)s do not match its cost. Nothing was saved.",
                operation=operation.display_name,
            ))

    # ------------------------------------------------------------------
    # Settlement and payment
    # ------------------------------------------------------------------
    def _update_settled(self):
        """Settled while every document is posted and nothing is left to pay."""
        # sudo: the user who reconciles may have no access to the operations.
        for operation in self.sudo():
            if operation.state not in ("confirmed", "settled") or not operation.asset_move_id:
                continue
            settled = all(
                move.state == "posted" and (
                    move.move_type == "entry" or move.currency_id.is_zero(move.amount_residual))
                for move in operation._get_current_moves()
            )
            state = "settled" if settled else "confirmed"
            if operation.state != state:
                operation.write({"state": state})

    def action_register_payment(self):
        self.ensure_one()
        self.check_access("read")
        if not self.env.user.has_group("investment_portfolio.group_investment_accountant"):
            raise AccessError(_("Only accountants can register payments."))
        moves = self._get_payable_moves()
        if self.state != "confirmed" or not moves:
            raise UserError(_("%(operation)s has nothing to pay.", operation=self.display_name))
        payments = self._get_unreconciled_payments()
        if payments:
            raise UserError(_(
                "%(operation)s already has a registered payment: %(payments)s. Reconcile it with the bank statement.",
                operation=self.display_name, payments=", ".join(payments.mapped("display_name")),
            ))
        action = moves.action_register_payment()
        journal = self.account_id.journal_line_ids.filtered(
            lambda line: line.currency_id == self.currency_id).journal_id[:1]
        if journal:
            action["context"] = {**action["context"], "default_journal_id": journal.id}
        return action

    def action_open_documents(self):
        self.ensure_one()
        self.check_access("read")
        # The rights on account.move are checked when the list opens.
        return {
            "type": "ir.actions.act_window",
            "name": _("Documents of %(operation)s", operation=self.display_name),
            "res_model": "account.move",
            "view_mode": "list,form",
            "domain": [("investment_operation_id", "=", self.id)],
            "context": {"create": False},
        }
