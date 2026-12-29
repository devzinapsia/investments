import ast
from datetime import timedelta
from pathlib import Path

from odoo.exceptions import AccessError, UserError
from odoo.fields import Command
from odoo.tests import Form, tagged

from ..models.investment_term_deposit import DRAFT_FIELDS, FLOW_FIELDS
from .common import TermDepositCommon

MODELS_DIR = Path(__file__).resolve().parents[1] / "models"
# Reviewed public methods. A new one must be added here with its attack test.
PUBLIC_METHODS = {"create", "write", "action_constitute", "action_collect", "action_cancel", "action_cancel_collection",
                  "action_register_payment", "action_open_operations", "action_open_term_deposit", "action_load"}
EDITORS = {
    "investment.term.deposit": {"operator", "accountant", "admin"},
    "investment.term.deposit.collect": {"accountant", "admin"},
    "investment.term.deposit.collect.line": {"accountant", "admin"},
    "investment.term.deposit.opening": {"accountant", "admin"},
    "investment.term.deposit.import": {"accountant", "admin"},
    "investment.term.deposit.import.line": {"accountant", "admin"},
}


@tagged("post_install", "-at_install")
class TestSecurity(TermDepositCommon):

    def test_access_matrix(self):
        for model, editors in EDITORS.items():
            for role, user in {**self.users, "plain": self.plain_user}.items():
                records = self.env[model].with_user(user)
                for operation in ("create", "write", "unlink"):
                    self.assertEqual(records.has_access(operation), role in editors, "%s: %s on %s" % (role, operation, model))
                if model == "investment.term.deposit":
                    self.assertEqual(records.has_access("read"), role != "plain")

    def test_public_methods_are_reviewed(self):
        found = {
            node.name for path in MODELS_DIR.glob("*.py") for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")}
        self.assertEqual(found, PUBLIC_METHODS)

    def test_every_field_is_classified(self):
        """A new stored field must be of the draft, of the flow or free."""
        free = {"certificate", "early_rate", "maturity_instruction", "user_id", "analytic_distribution", "partner_id", "company_id", "maturity_amount",
                "message_main_attachment_id", "id", "create_uid", "create_date", "write_uid", "write_date"}
        stored = {
            name for name, field in self.env["investment.term.deposit"]._fields.items()
            if field.store and field.column_type}
        self.assertEqual(stored - free, DRAFT_FIELDS | FLOW_FIELDS)


@tagged("post_install", "-at_install")
class TestSecurityAttacks(TermDepositCommon):

    def test_operator_constitutes_without_accounting_rights(self):
        operator = self.users["operator"]
        with Form(self.env["investment.term.deposit"].with_user(operator)) as form:
            form.account_id = self.broker_account
            form.start_date = self.day
            form.capital = 1000000
            form.nominal_rate = 36.5
        deposit = form.record
        deposit.action_constitute()
        self.assertEqual(deposit.state, "matured")
        self.assertEqual(deposit.sudo().purchase_operation_id.confirmed_by_id, operator)
        for role in ("reader", "operator"):
            self.env.invalidate_all()
            Form(deposit.with_user(self.users[role]))
            Form(deposit.purchase_operation_id.with_user(self.users[role]))
        for method in ("action_cancel", "action_cancel_collection", "action_register_payment"):
            with self.assertRaises(AccessError):
                getattr(deposit, method)()
        with self.assertRaises(AccessError):
            self.env["investment.term.deposit.collect"].with_user(operator).create({"deposit_id": deposit.id})
        self._assert_books()

    def test_accountant_does_the_rest(self):
        accountant = self.users["accountant"]
        deposit = self._deposit().with_user(accountant)
        wizard = self.env["investment.term.deposit.collect"].with_user(accountant).with_context(
            default_deposit_id=deposit.id)
        form = Form(wizard)
        self.assertEqual((form.date, form.maturity_amount), (deposit.maturity_date, 1030000))
        form.save().action_collect()
        self.assertEqual(deposit.state, "collected")
        deposit.action_cancel_collection()
        deposit.action_cancel()
        self.assertEqual(deposit.state, "cancelled")

    def test_reader_changes_nothing(self):
        reader = self.users["reader"]
        draft, deposit = self._deposit(constitute=False).with_user(reader), self._deposit().with_user(reader)
        for record, method in ((draft, "action_constitute"), (deposit, "action_cancel"),
                               (deposit, "action_cancel_collection"), (deposit, "action_register_payment"),
                               (draft, "unlink")):
            with self.assertRaises(AccessError):
                getattr(record, method)()
        with self.assertRaises(AccessError):
            draft.write({"user_id": reader.id})
        for method in ("action_open_operations",):
            with self.assertRaises(AccessError):
                getattr(deposit.with_user(self.plain_user), method)()
        with self.assertRaises(AccessError):
            deposit.purchase_operation_id.with_user(self.plain_user).action_open_term_deposit()

    def test_flow_fields_cannot_be_written(self):
        deposit = self._deposit(constitute=False)
        other = self._deposit()
        values = {
            "name": "X", "state": "collected", "instrument_id": other.instrument_id.id,
            "purchase_operation_id": other.purchase_operation_id.id, "sale_operation_id": other.purchase_operation_id.id,
            "is_notified": True, "opening_interest": 5,
            "opening_adjustment": 5, "settled_adjustment": 5, "settled_interest": 5, "is_early": True,
            "renewed_from_id": other.id,
        }
        self.assertEqual(set(values), FLOW_FIELDS)
        vals = {"account_id": self.broker_account.id, "capital": 1000, "nominal_rate": 1}
        for role in ("operator", "admin"):
            Deposit = self.env["investment.term.deposit"].with_user(self.users[role])
            for name, value in values.items():
                with self.assertRaises(AccessError):
                    deposit.with_user(self.users[role]).write({name: value})
                with self.assertRaises(AccessError):
                    Deposit.create({**vals, name: value})
                created = Deposit.with_context(**{"default_%s" % name: value}).create(vals)
                self.assertEqual((created.state, bool(created[name])), ("draft", name == "state"))
            for name in ("company_id", "partner_id", "maturity_amount"):
                with self.assertRaises(AccessError):
                    deposit.with_user(self.users[role]).write({name: 1})

    def test_context_does_not_change_the_operation(self):
        """default_* keys would reach the operation, which is created with sudo."""
        self._set_rate(1000)
        deposit = self._deposit(100, constitute=False, currency_id=self.foreign.id)
        deposit.with_user(self.users["operator"]).with_context(
            default_rate=1, default_exact_amount=5, default_external_ref="X", default_settlement_date="2030-01-01",
            default_is_managed=False, default_move_type="entry", su=True,
        ).action_constitute()
        operation = deposit.purchase_operation_id
        self.assertEqual((operation.rate, operation.gross_amount, operation.external_ref), (1000, 100, False))
        self.assertFalse(operation.settlement_date)
        self.assertTrue(deposit.instrument_id.is_managed)

    def test_another_company(self):
        account = self._create_account(self.data_b)
        deposit = self.env["investment.term.deposit"].with_company(self.company_b).create({
            "account_id": account.id, "currency_id": self.company_b.currency_id.id, "capital": 777, "nominal_rate": 1,
            "start_date": self.day})
        deposit.action_constitute()
        self.assertEqual(deposit.instrument_id.company_id, self.company_b)
        accountant = self.users["accountant"]
        foreign = self.env["investment.term.deposit"].with_user(accountant).browse(deposit.id)
        self.env.invalidate_all()
        self.assertNotIn(deposit, foreign.search([]))
        for method in ("action_constitute", "action_cancel", "action_cancel_collection", "action_register_payment",
                       "action_open_operations"):
            with self.assertRaises(AccessError):
                getattr(foreign, method)()
        # The wizard must neither act on it nor show its amounts.
        with self.assertRaises(AccessError):
            wizard = self.env["investment.term.deposit.collect"].with_user(accountant).create({
                "deposit_id": deposit.id, "date": deposit.maturity_date})
            self.env.invalidate_all()
            wizard.read(["capital"])
        wizard = self.env["investment.term.deposit.collect"].sudo().create({"deposit_id": deposit.id})
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            wizard.with_user(accountant).action_collect()
        mine = self._deposit(constitute=False).with_user(accountant)
        with self.assertRaises(AccessError):
            mine.write({"account_id": account.id})
            mine.flush_recordset()

    def test_e3_21_only_accountants_load_openings(self):
        deposit = self._deposit(constitute=False)
        operator = self.users["operator"]
        day = self.day + timedelta(days=10)
        for model in ("opening", "import"):
            with self.assertRaises(AccessError):
                self.env["investment.term.deposit.%s" % model].with_user(operator).create({"deposit_id": deposit.id} if model == "opening" else {})
        wizard = self._opening(deposit, 10)
        for user in (operator, self.users["reader"]):
            with self.assertRaises(AccessError):
                wizard.with_user(user).action_load()
            with self.assertRaises(AccessError):
                deposit.with_user(user)._load_opening(day, 0, 1)
        self.assertEqual(deposit.state, "draft")
        with self.assertRaises(AccessError):
            self.env["investment.term.deposit"].with_user(operator).create({
                "account_id": self.broker_account.id, "capital": 1, "nominal_rate": 1, "opening_interest": 1})
        other = self._create_account(self.data_b)
        foreign = self.env["investment.term.deposit"].with_company(self.company_b).create({
            "account_id": other.id, "currency_id": self.company_b.currency_id.id, "capital": 777, "nominal_rate": 1,
            "start_date": self.day})
        wizard = self.env["investment.term.deposit.opening"].sudo().create({"deposit_id": foreign.id, "date": day})
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            wizard.with_user(self.users["accountant"]).action_load()
        self.assertEqual(foreign.state, "draft")

    def test_responsible_of_another_company(self):
        other = self.users["admin"].copy({
            "login": "investment_other", "company_id": self.company_b.id, "company_ids": [Command.set(self.company_b.ids)]})
        with self.assertRaises(UserError):
            self._deposit(constitute=False, user_id=other.id)

    def test_the_instrument_is_protected(self):
        instrument = self._deposit().instrument_id
        for role in ("accountant", "admin"):
            record = instrument.with_user(self.users[role])
            for vals in ({"type_id": self.type_test.id}, {"currency_id": self.foreign.id}, {"active": False}):
                with self.assertRaises(AccessError):
                    record.write(vals)

    def test_text_is_escaped(self):
        deposit = self._deposit(certificate="<script>x</script>")
        self.env.flush_all()
        self.assertNotIn("<script>", "".join(deposit.message_ids.mapped("body")))
