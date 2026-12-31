"""Attacks through RPC (docs/SECURITY.md, section 14).

Every method without a leading underscore can be called by any logged user
with any arguments and record ids. Case 4 is in test_concurrency; case 7
needs connectors, which do not exist yet.
"""

import ast
from pathlib import Path

from odoo import models
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from ..models.investment_operation import DRAFT_FIELDS, PROTECTED_FIELDS
from .common import InvestmentCommon

MODELS_DIR = Path(__file__).resolve().parents[1] / "models"
# Reviewed public methods. A new one must be added here with its attack test.
PUBLIC_METHODS = {"create", "write", "unlink", "copy_data", "default_get", "execute", "action_confirm", "action_cancel",
                  "action_register_payment", "action_open_documents", "action_open_operations",
                  "action_open_position", "action_download_template", "action_check", "action_import",
                  "action_calculate", "action_reverse", "action_change",
                  "action_wait", "action_stop_waiting", "action_load", "action_search_new"}


@tagged("post_install", "-at_install")
class TestSecurityAttacks(InvestmentCommon):

    def test_public_methods_are_reviewed(self):
        found = set()
        for path in MODELS_DIR.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
                    found.add(node.name)
        self.assertEqual(found, PUBLIC_METHODS)

    def _settings_vals(self):
        return {"cost_method": "fifo", "cost_scope": "company", "posting_mode": "draft"}

    def test_settings_refused_without_rights(self):
        settings = self.env["investment.settings"].create(self._settings_vals())
        for user in [self.plain_user, *(self.users[role] for role in ("reader", "operator", "accountant"))]:
            with self.assertRaises(AccessError):
                self.env["investment.settings"].with_user(user).create(self._settings_vals())
            self.env.invalidate_all()
            with self.assertRaises(AccessError):
                settings.with_user(user).execute()
        self.assertEqual(self.company_a.investment_cost_method, "average")

    def test_settings_of_another_company(self):
        """The company of the record comes from the browser."""
        admin = self.users["admin"]
        Settings = self.env["investment.settings"].with_user(admin)
        with self.assertRaises(AccessError):
            Settings.create({**self._settings_vals(), "company_id": self.company_b.id})
        settings = Settings.create(self._settings_vals())
        with self.assertRaises(AccessError):
            settings.with_context(allowed_company_ids=self.company_b.ids).execute()
        # A user of both companies cannot save the form of one into the other.
        admin.company_ids = self.company_a | self.company_b
        with self.assertRaises(UserError):
            settings.with_context(allowed_company_ids=(self.company_b | self.company_a).ids).execute()
        self.assertEqual(self.company_a.investment_cost_method, "average")
        self.assertEqual(self.company_b.investment_cost_method, "average")

    def test_settings_with_profile_of_another_company(self):
        with self.assertRaises(UserError):
            self.env["investment.settings"].with_user(self.users["admin"]).create({
                **self._settings_vals(), "profile_id": self.profile_b.id,
            }).execute()
        self.assertFalse(self.company_a.investment_profile_id)

    def test_company_parameters_cannot_be_written_directly(self):
        for user in self.users.values():
            with self.assertRaises(AccessError):
                self.company_a.with_user(user).write({"investment_cost_method": "fifo"})

    def test_accountant_cannot_set_parameters(self):
        accountant = self.users["accountant"]
        Instrument = self.env["investment.instrument"].with_user(accountant)
        vals = {"name": "Attack", "type_id": self.type_test.id}
        for name, value in (("cost_method", "fifo"), ("cost_scope", "company"), ("profile_id", self.profile_a.id),
                            ("product_id", self.asset_products[self.company_a].id)):
            with self.assertRaises(AccessError):
                Instrument.create({**vals, name: value})
            for new_value in (value, False):
                with self.assertRaises(AccessError):
                    self.instrument.with_user(accountant).write({name: new_value})
            with self.assertRaises(AccessError):
                self.type_test.with_user(accountant).write({name: value})

    def test_context_and_defaults_do_not_set_parameters(self):
        accountant = self.users["accountant"]
        Instrument = self.env["investment.instrument"].with_user(accountant)
        vals = {"name": "Attack", "type_id": self.type_test.id}
        instrument = Instrument.with_context(
            default_cost_method="fifo", default_cost_scope="company", default_profile_id=self.profile_a.id,
            can_edit_parameters=True,
        ).create(vals)
        self.env["ir.default"].with_user(accountant).set(
            "investment.instrument", "cost_method", "fifo", user_id=True)
        instrument |= Instrument.create(vals)
        self.env.invalidate_all()
        for record in instrument:
            self.assertFalse(record.cost_method)
            self.assertFalse(record.cost_scope)
            self.assertFalse(record.profile_id)
        with self.assertRaises(AccessError):
            instrument[0].with_context(can_edit_parameters=True, su=True).write({"cost_method": "fifo"})

    def test_ids_of_another_company(self):
        accountant = self.users["accountant"]
        instrument_b = self.env["investment.instrument"].create({
            "name": "Only B", "type_id": self.type_test.id, "company_id": self.company_b.id,
        })
        account_b = self._create_account(self.data_b)
        self.env.invalidate_all()
        for method, args in (("write", [{"name": "x"}]), ("copy", []), ("unlink", [])):
            with self.assertRaises(AccessError):
                getattr(instrument_b.with_user(accountant), method)(*args)
        with self.assertRaises(AccessError):
            self.env["investment.instrument.listing"].with_user(accountant).create({
                "instrument_id": instrument_b.id, "code": "HACK",
            })
        with self.assertRaises(AccessError):
            self.env["investment.account.journal"].with_user(self.users["admin"]).create({
                "account_id": account_b.id, "currency_id": self.foreign.id, "journal_id": self.bank_foreign.id,
            })

    def _assert_write_refused(self, record, vals):
        name = next(iter(vals))
        self.env.flush_all()
        before = record.sudo()[name]
        self.env.invalidate_all()
        try:
            with self.env.cr.savepoint():
                record.write(vals)
        except UserError:  # AccessError and ValidationError included
            pass
        else:
            self.fail("%s accepted %s" % (record, vals))
        self.env.invalidate_all()
        self.assertEqual(record.sudo()[name], before)

    def test_records_cannot_be_moved_to_another_company(self):
        """Record rules are checked before a write, not on its result."""
        instrument_b = self.env["investment.instrument"].create({
            "name": "Only B", "type_id": self.type_test.id, "company_id": self.company_b.id,
        })
        instrument_a = self.env["investment.instrument"].create({
            "name": "Only A", "type_id": self.type_test.id, "company_id": self.company_a.id,
        })
        self.instrument.listing_ids = [(0, 0, {"code": "MOVE"})]
        account_a = self._create_account()
        account_b = self._create_account(self.data_b, journal_line_ids=[])
        both = self.company_a | self.company_b
        for companies in (self.company_a, both):
            for role in ("accountant", "admin"):
                user = self.users[role]
                user.company_ids = companies
                context = {"allowed_company_ids": companies.ids}
                with self.subTest(role=role, companies=companies.mapped("name")):
                    listing = self.instrument.listing_ids.with_user(user).with_context(**context)
                    self._assert_write_refused(listing, {"instrument_id": instrument_b.id})
                    for instrument in (self.instrument, instrument_a):
                        self._assert_write_refused(
                            instrument.with_user(user).with_context(**context), {"company_id": self.company_b.id})
                    # Taking a shared instrument away from the other companies.
                    self._assert_write_refused(
                        self.instrument.with_user(user).with_context(**context), {"company_id": self.company_a.id})
                    if role != "admin":
                        continue
                    line = account_a.journal_line_ids.with_user(user).with_context(**context)
                    self._assert_write_refused(line, {"account_id": account_b.id})
                    for record in (account_a, self.profile_a):
                        self._assert_write_refused(
                            record.with_user(user).with_context(**context), {"company_id": self.company_b.id})

    def test_context_cannot_skip_the_audit(self):
        admin = self.users["admin"]
        account = self._create_account()
        self.env.flush_all()
        self.cr.flush()
        for record, vals in (
            (self.profile_a, {"interest_income_account_id": self.company_data["default_account_expense"].id}),
            (account, {"charges_mode": "external"}),
            (self.type_test, {"code": "CHANGED"}),
            (self.instrument, {"price_base": 100}),
        ):
            before = record.message_ids
            record.with_user(admin).with_context(
                allowed_company_ids=self.company_a.ids, tracking_disable=True, mail_notrack=True,
            ).write(vals)
            self.env.flush_all()
            self.cr.flush()
            self.env.invalidate_all()
            message = record.message_ids - before
            self.assertEqual(message.author_id, admin.partner_id, record)
            self.assertEqual(message.sudo().tracking_value_ids.field_id.mapped("name"), list(vals))

    def test_calculated_fields_cannot_be_written(self):
        """A stored related company is read-only on the screens only."""
        self.instrument.listing_ids = [(0, 0, {"code": "CALC"})]
        account = self._create_account()
        for record, user in (
            (self.instrument.listing_ids, self.users["accountant"]), (account.journal_line_ids, self.users["admin"]),
        ):
            for company in (self.company_b.id, False):
                self._assert_write_refused(record.with_user(user), {"company_id": company})
        Listing = self.env["investment.instrument.listing"].with_user(self.users["accountant"])
        vals = {"instrument_id": self.instrument.id, "code": "CTX"}
        with self.assertRaises(AccessError):
            Listing.create({**vals, "company_id": self.company_b.id})
        listing = Listing.with_context(default_company_id=self.company_b.id).create(vals)
        self.assertFalse(listing.sudo().company_id)

    # ------------------------------------------------------------------
    # Operations
    # ------------------------------------------------------------------
    def _as(self, record, role):
        user = self.plain_user if role == "plain" else self.users[role]
        return record.with_user(user).with_context(allowed_company_ids=self.company_a.ids)

    def test_every_operation_field_is_classified(self):
        """A new field must be of the user, of the flow or calculated."""
        module_fields = {
            name for name, field in self.env["investment.operation"]._fields.items()
            if field.store and field._module == "investment_portfolio"
        } - set(models.MAGIC_COLUMNS)
        self.assertEqual(module_fields - DRAFT_FIELDS - PROTECTED_FIELDS, set())

    def test_operation_steps_refused_without_rights(self):
        self._setup_operations()
        draft = self._operation("buy", 1, 10, confirm=False)
        done = self._operation("buy", 1, 10)
        for role in ("plain", "reader"):
            with self.assertRaises(AccessError):
                self._as(draft, role).action_confirm()
            with self.assertRaises(AccessError):
                self._as(draft, role).action_wait()
            with self.assertRaises(AccessError):
                self._as(draft, role).action_stop_waiting()
            with self.assertRaises(AccessError):
                self._as(done, role).action_cancel()
        with self.assertRaises(AccessError):
            self._as(done, "operator").action_cancel()
        self.assertEqual((draft + done).mapped("state"), ["draft", "confirmed"])

    def test_flow_fields_cannot_be_written(self):
        self._setup_operations()
        done = self._operation("buy", 10, 10)
        draft = self._operation("buy", 10, 10, confirm=False)
        values = {
            "state": "cancelled", "name": "HACK", "cost_amount": 1, "sale_result": 1, "fx_result": 1,
            "gross_amount": 1, "gross_company_amount": 1, "charges_amount": 1, "net_amount": 1,
            "profile_id": self.profile_a.id, "confirmed_by_id": 1, "company_id": self.company_b.id,
            "tax_amount": 1, "total_amount": 1, "asset_account_id": self.asset_account.id,
            "asset_move_id": done.asset_move_id.id, "charge_move_id": done.asset_move_id.id,
            "withholding_move_id": done.asset_move_id.id,
            "result_move_id": done.asset_move_id.id, "move_ids": [(5, 0, 0)],
            "accrual_move_id": done.asset_move_id.id, "accrual_amount": 1, "accrual_index_amount": 1, "lot_adjustment_ids": [(5, 0, 0)],
            "is_price_pending": True, "is_rate_pending": True,
            "lot_ids": [(5, 0, 0)], "consumption_ids": [(5, 0, 0)], "ledger_ids": [(5, 0, 0)],
        }
        for role in ("operator", "accountant", "admin"):
            for name, value in values.items():
                for operation in (done, draft):
                    with self.assertRaises(AccessError, msg=name):
                        self._as(operation, role).write({name: value})
                with self.assertRaises(AccessError, msg=name):
                    self._as(self.env["investment.operation"], role).create({
                        "account_id": self.broker_account.id, "instrument_id": self.instrument.id, name: value,
                    })
        # Nor through the lines of the operation.
        with self.assertRaises(UserError):
            self._as(done, "admin").write({"charge_ids": [(0, 0, {"name": "x", "amount": 1})]})
        with self.assertRaises(UserError):
            self._as(self.env["investment.operation.charge"], "admin").create({
                "operation_id": done.id, "name": "x", "amount": 1,
            })

    def test_context_cannot_confirm_nor_change_amounts(self):
        self._setup_operations()
        operation = self._as(self.env["investment.operation"], "operator").with_context(
            default_state="confirmed", default_name="HACK", default_cost_amount=1, default_gross_amount=1,
            default_company_id=self.company_b.id, default_sale_result=5, default_asset_move_id=1,
            default_asset_account_id=self.payable_account.id, default_total_amount=7,
        ).create({
            "account_id": self.broker_account.id, "instrument_id": self.instrument.id, "quantity": 10, "price": 10,
            "trade_date": self.day, "currency_id": self.company_a.currency_id.id,
        })
        self.assertRecordValues(operation.sudo(), [{
            "state": "draft", "name": False, "cost_amount": 0, "gross_amount": 100, "sale_result": 0,
            "company_id": self.company_a.id, "asset_move_id": False, "asset_account_id": False, "total_amount": 100,
        }])

    # ------------------------------------------------------------------
    # Documents
    # ------------------------------------------------------------------
    def test_documents_cannot_be_changed_outside(self):
        self._setup_operations()
        other = self.env["account.account"].search([
            ("company_ids", "=", self.company_a.id), ("account_type", "=", "asset_current"),
            ("id", "!=", self.asset_account.id),
        ], limit=1)
        withholding = self._new_service(other.copy({"code": "TWH1"}), is_investment_withholding=True)
        self.profile_a.charge_product_ids += withholding
        for mode in ("auto", "draft"):
            self.company_a.investment_posting_mode = mode
            self._operation("buy", 10, 10, **self._charges(5))
            sale = self._operation("sell", 5, 12, charge_ids=[
                *self._charges(5)["charge_ids"], (0, 0, {"product_id": withholding.id, "amount": 1})])
            self.assertTrue(sale.withholding_move_id)
            for move in (sale.asset_move_id, sale.charge_move_id, sale.withholding_move_id, sale.result_move_id):
                as_admin = self._as(move, "admin")
                line = as_admin.line_ids[0]
                product_line = as_admin.line_ids.filtered(lambda line: line.balance)[0]
                attacks = [
                    as_admin.unlink, as_admin.button_cancel,
                    lambda: as_admin.write({"state": "cancel"}),
                    lambda: as_admin.write({"journal_id": self.profile_a.asset_journal_id.id
                                            if move == sale.charge_move_id else self.company_data["default_journal_purchase"].id}),
                    lambda: as_admin.write({"partner_id": self.company_b.partner_id.id}),
                    lambda: as_admin.write({"line_ids": [(5, 0, 0)]}),
                    lambda: as_admin.write({"line_ids": [(0, 0, {"account_id": other.id, "balance": 1})]}),
                    lambda: product_line.write({"account_id": other.id}),
                    lambda: product_line.write({"balance": 99}),
                    lambda: product_line.with_context(check_move_validity=False, skip_invoice_sync=True).write(
                        {"balance": 99}),
                    line.unlink, line.with_context(dynamic_unlink=True, force_delete=True).unlink,
                    lambda: line.copy({"move_id": move.id}),
                ]
                if mode == "auto":
                    attacks.append(as_admin.button_draft)
                if move != sale.charge_move_id:
                    attacks += [
                        lambda: as_admin.write({"date": "2024-05-05"}), lambda: as_admin._reverse_moves(cancel=True),
                    ]
                if move == sale.asset_move_id:
                    attacks += [
                        as_admin.action_switch_move_type, lambda: as_admin.write({"invoice_currency_rate": 5}),
                        lambda: product_line.write({"price_unit": 5}),
                    ]
                for number, attack in enumerate(attacks):
                    with self.subTest(mode=mode, role=move.investment_role, attack=number):
                        with self.assertRaises(UserError):
                            attack()
            self._assert_books()
            sale.action_cancel()

    def test_document_link_cannot_be_forged(self):
        self._setup_operations()
        buy = self._operation("buy", 10, 10)
        admin = self.users["admin"]
        Move = self.env["account.move"].with_user(admin).with_context(allowed_company_ids=self.company_a.ids)
        with self.assertRaises(AccessError):
            Move.create({"move_type": "entry", "investment_operation_id": buy.id})
        move = Move.with_context(default_investment_operation_id=buy.id, default_investment_role="asset").create({
            "move_type": "entry"})
        self.assertFalse(move.investment_operation_id or move.investment_role)
        for vals in ({"investment_operation_id": buy.id}, {"investment_role": "charges"}):
            with self.assertRaises(AccessError):
                move.write(vals)
            with self.assertRaises(AccessError):
                self._as(buy.asset_move_id, "admin").write(dict.fromkeys(vals, False))
        self.assertFalse(self._as(buy.asset_move_id, "admin").copy().investment_operation_id)

    def test_hostile_context_does_not_reach_the_documents(self):
        self._setup_operations()
        draft = self._operation("buy", 10, 10, confirm=False, **self._charges(5))
        self._as(draft, "operator").with_context(
            default_move_type="out_invoice", default_journal_id=self.company_data["default_journal_sale"].id,
            default_state="posted", default_partner_id=self.company_b.partner_id.id, default_name="HACK",
            default_account_id=self.payable_account.id, default_tax_ids=[], default_currency_id=self.foreign.id,
            skip_invoice_sync=True, check_move_validity=False, move_reverse_cancel=True,
        ).action_confirm()
        self.assertRecordValues(draft.asset_move_id, [{
            "move_type": "in_invoice", "state": "posted", "amount_total": 100, "partner_id": self.broker.id,
            "journal_id": self.profile_a.asset_journal_id.id, "currency_id": self.company_a.currency_id.id,
        }])
        self.assertAlmostEqual(draft.charge_move_id.amount_total, 6.05)
        self._assert_books()

    def test_payment_and_documents_need_rights(self):
        self._setup_operations()
        buy = self._operation("buy", 10, 10)
        for role in ("plain", "reader", "operator"):
            with self.assertRaises(AccessError):
                self._as(buy, role).action_register_payment()
        for role in ("reader", "operator"):
            action = self._as(buy, role).action_open_documents()
            with self.assertRaises(AccessError):
                self._as(self.env["account.move"], role).search(action["domain"]).read(["name"])
            # The screens of these users work without accounting rights.
            self._as(buy, role).read(["state", "is_charge_number_pending", "has_draft_documents", "total_amount"])
            self._as(buy, role).web_read({"name": {}, "document_count": {}, "charge_product_ids": {}})
        self.assertTrue(self._as(buy, "accountant").action_register_payment())

    def test_charges_only_with_the_products_of_the_profile(self):
        self._setup_operations()
        other = self._new_service(self.company_data["default_account_expense"])
        for vals in ({"product_id": other.id}, {"product_id": False, "name": "x"}):
            draft = self._operation("buy", 1, 10, confirm=False, **self._charges(5, **vals))
            with self.assertRaises(UserError):
                self._as(draft, "operator").action_confirm()
        with self.assertRaises(UserError):
            self._as(self.env["investment.operation"], "operator").create({
                "account_id": self.broker_account.id, "instrument_id": self.instrument.id,
                **self._charges(5, product_id=self.charge_products[self.company_b].id),
            })

    def test_position_date_from_the_browser(self):
        self._setup_operations()
        self._operation("buy", 10, 10)
        Report = self._as(self.env["investment.position.report"], "reader")
        for value in ("2024-01-01'; DROP TABLE investment_ledger; --", "x", 5, [1], {"a": 1}, "2024-13-45"):
            with self.subTest(value=value), self.assertRaises(UserError):
                Report.with_context(investment_position_date=value).search([])
        self.assertEqual(len(Report.search([])), 1)

    def test_position_is_read_only_and_needs_rights(self):
        self._setup_operations()
        self._operation("buy", 10, 10)
        line = self.env["investment.position.report"].search([("company_id", "=", self.company_a.id)])
        for role in ("reader", "operator", "accountant", "admin"):
            record = self._as(line, role)
            self.assertTrue(record.action_open_operations())
            for func in (lambda: record.write({"cost": 1}), record.unlink, lambda: record.create({"cost": 1})):
                with self.assertRaises(AccessError):
                    func()
        with self.assertRaises(AccessError):
            self._as(line, "plain").action_open_operations()
        wizard = self.env["investment.position.date"].with_user(self.users["admin"]).create({})
        with self.assertRaises(AccessError):
            self._as(wizard, "reader").action_open_position()

    def test_ledger_is_append_only(self):
        self._setup_operations()
        line = self._operation("buy", 10, 10).ledger_ids
        for record in (line, line.sudo()):
            with self.assertRaises(UserError):
                record.write({"quantity": 1})
            with self.assertRaises(UserError):
                record.unlink()
        with self.assertRaises(AccessError):
            self._as(line, "admin").copy()

    def test_operation_with_records_of_another_company(self):
        self._setup_operations()
        account_b = self._create_account(self.data_b, number="B-9")
        instrument_b = self.env["investment.instrument"].create({
            "name": "Only B", "type_id": self.type_test.id, "company_id": self.company_b.id,
        })
        draft = self._operation("transfer", 1, confirm=False, dest_account_id=self.bank_account.id)
        for role in ("operator", "admin"):
            for vals in (
                {"account_id": account_b.id}, {"dest_account_id": account_b.id}, {"instrument_id": instrument_b.id},
            ):
                self._assert_write_refused(self._as(draft, role), vals)
        with self.assertRaises(AccessError):
            self._as(self.env["investment.operation"], "operator").create({
                "account_id": account_b.id, "instrument_id": self.instrument.id,
            })

    def test_draft_moved_to_the_other_company_of_the_user(self):
        """With access to both companies, the records of one never mix with the other."""
        self._setup_operations()
        account_b = self._create_account(self.data_b, number="B-9")
        instrument_a = self.env["investment.instrument"].create({
            "name": "Only A", "type_id": self.type_test.id, "company_id": self.company_a.id,
        })
        both = self.company_a | self.company_b
        admin = self.users["admin"]
        admin.company_ids = both
        for draft in (
            self._operation("transfer", 1, confirm=False, dest_account_id=self.bank_account.id),
            self._operation("buy", 1, 10, confirm=False, instrument_id=instrument_a.id),
        ):
            as_admin = draft.with_user(admin).with_context(allowed_company_ids=both.ids)
            self._assert_write_refused(as_admin, {"account_id": account_b.id})
            # Even if a draft were already mixed, it is not confirmed.
            draft.flush_recordset()
            self.env.cr.execute(
                "UPDATE investment_operation SET account_id = %s, company_id = %s WHERE id = %s",
                (account_b.id, self.company_b.id, draft.id))
            self.env.invalidate_all()
            with self.assertRaises(UserError) as error:
                as_admin.action_confirm()
            self.assertIn("belongs to", str(error.exception))

    def test_operator_cannot_register_opening_balances(self):
        self._setup_operations()
        vals = {"account_id": self.broker_account.id, "instrument_id": self.instrument.id}
        Operation = self._as(self.env["investment.operation"], "operator")
        with self.assertRaises(AccessError):
            Operation.create({**vals, "operation_type": "opening"})
        with self.assertRaises(AccessError):
            Operation.with_context(default_operation_type="opening").create(vals)
        draft = Operation.create(vals)
        self._assert_write_refused(draft, {"operation_type": "opening"})

    def test_html_is_escaped_in_the_chatter(self):
        html = "<script>alert(1)</script><img src=x onerror=alert(1)>"
        self.profile_a.name = html
        self.instrument.write({"name": html, "profile_id": self.profile_a.id})
        self.bank_foreign.name = html
        account = self._create_account()
        account.journal_line_ids = [(0, 0, {"currency_id": self.foreign.id, "journal_id": self.bank_foreign.id})]
        for record in (self.instrument, account):
            bodies = "".join(record.message_ids.mapped("body"))
            self.assertIn("&lt;script&gt;", bodies)
            self.assertNotIn("<script", bodies)
            self.assertNotIn("<img", bodies)

    def test_managed_instruments_are_not_changed_directly(self):
        """They belong to records of other modules, which work with sudo."""
        managed = self.env["investment.instrument"].sudo().create({
            "name": "Managed", "type_id": self.type_test.id, "is_managed": True})
        for role in ("accountant", "admin"):
            Instrument = self.env["investment.instrument"].with_user(self.users[role])
            vals = {"name": "Attack", "type_id": self.type_test.id}
            with self.assertRaises(AccessError):
                Instrument.create({**vals, "is_managed": True})
            self.assertFalse(Instrument.with_context(default_is_managed=True).create(vals).is_managed)
            with self.assertRaises(AccessError):
                self.instrument.with_user(self.users[role]).write({"is_managed": True})
            record = managed.with_user(self.users[role])
            for vals in ({"name": "x"}, {"is_managed": False}, {"active": False}):
                with self.assertRaises(AccessError):
                    record.write(vals)
            with self.assertRaises(AccessError):
                record.unlink()
            with self.assertRaises(AccessError):
                record.listing_ids.write({"code": "x"})
            with self.assertRaises(AccessError):
                record.listing_ids.unlink()
            with self.assertRaises(AccessError):
                record.listing_ids.create({"instrument_id": record.id, "code": "x"})
        action = self.env["ir.actions.act_window"]._for_xml_id("investment_portfolio.action_investment_instrument")
        self.assertNotIn(managed, self.env["investment.instrument"].search(ast.literal_eval(action["domain"])))
