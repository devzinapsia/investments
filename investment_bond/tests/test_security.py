import ast
from datetime import date
from pathlib import Path

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from .common import BondCommon

MODELS_DIR = Path(__file__).resolve().parents[1] / "models"
# Reviewed public methods. A new one must be added here with its attack test.
PUBLIC_METHODS = {"create", "write", "unlink", "action_generate", "action_recalculate", "action_save",
                  "action_confirm", "action_cancel", "action_collect", "action_collect_payment", "action_open_operations",
                  "action_open_payments", "action_open_bond_collection", "action_search_new"}
EDITORS = {"accountant", "admin"}
MODELS = ("investment.bond.payment", "investment.bond.schedule", "investment.bond.schedule.line",
          "investment.bond.import", "investment.bond.import.line", "investment.bond.collection",
          "investment.bond.collection.line", "investment.bond.collection.charge", "investment.bond.notice", "investment.holiday")
READABLE = {"investment.bond.payment", "investment.bond.notice", "investment.bond.collection",
            "investment.bond.collection.line", "investment.bond.collection.charge", "investment.holiday"}
# Public dates, the same for every company.
WITHOUT_COMPANY = {"investment.holiday"}


@tagged("post_install", "-at_install")
class TestSecurity(BondCommon):

    def test_access_matrix(self):
        for model in MODELS:
            editors = EDITORS | {"operator"} if "collection" in model else set() if "notice" in model else EDITORS
            for role, user in {**self.users, "plain": self.plain_user}.items():
                records = self.env[model].with_user(user)
                for operation in ("create", "write", "unlink"):
                    self.assertEqual(records.has_access(operation), role in editors, "%s: %s on %s" % (role, operation, model))
                if model in READABLE:
                    self.assertEqual(records.has_access("read"), role != "plain")

    def test_public_methods_are_reviewed(self):
        found = {
            node.name for path in MODELS_DIR.glob("*.py") for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")}
        self.assertEqual(found, PUBLIC_METHODS)

    def test_no_empty_company_rule(self):
        for model in set(MODELS) - WITHOUT_COMPANY:
            self.assertTrue(self.env["ir.rule"].search_count([("model_id.model", "=", model)]), model)


@tagged("post_install", "-at_install")
class TestSecurityAttacks(BondCommon):

    def _wizard(self, bond, user, **vals):
        return self.env["investment.bond.schedule"].with_user(user).create({
            "instrument_id": bond.id, "first_date": date(2026, 1, 1), **vals})

    def test_every_role_opens_the_screens(self):
        bond = self._amortizing()
        self._operation("buy", 100, 80, instrument_id=bond.id)
        for role in ("reader", "operator", "accountant", "admin"):
            self.env.invalidate_all()
            record = bond.with_user(self.users[role])
            form = Form(record, "investment_portfolio.investment_instrument_view_form")
            self.assertEqual(len(form.payment_ids), 3)
            record.web_search_read([("id", "=", bond.id)], {"residual_value": {}, "has_holding": {}, "parity": {}})

    def test_operator_does_not_touch_the_schedule(self):
        bond = self._amortizing()
        wizard = self._wizard(bond, self.users["accountant"])
        wizard.action_generate()
        for role in ("reader", "operator"):
            user = self.users[role]
            for action in (
                lambda: bond.payment_ids.with_user(user).write({"income_amount": 9}),
                lambda: bond.payment_ids.with_user(user).unlink(),
                lambda: self.env["investment.bond.payment"].with_user(user).create({
                    "instrument_id": bond.id, "payment_date": date(2030, 1, 1), "income_amount": 1}),
                lambda: bond.with_user(user).write({"payment_ids": [(5,)]}),
                lambda: self._wizard(bond, user),
                lambda: wizard.with_user(user).action_save(),
                lambda: wizard.with_user(user).action_generate(),
                lambda: wizard.with_user(user).action_recalculate(),
            ):
                with self.assertRaises(AccessError):
                    action()
        self.assertEqual(len(bond.payment_ids), 3)

    def test_wizards_of_other_user(self):
        wizard = self._wizard(self._amortizing(), self.users["accountant"])
        with self.assertRaises(AccessError):
            wizard.with_user(self.users["admin"]).action_save()

    def test_b_20_companies(self):
        """The schedule follows its bond: shared with every company, or only of one."""
        accountant = self.users["accountant"]
        shared, other = self._amortizing(), self._amortizing(ticker="OWNB", company_id=self.company_b.id)
        self.assertEqual(other.payment_ids.company_id, self.company_b)
        Payment = self.env["investment.bond.payment"].with_user(accountant)
        self.assertEqual(Payment.search([("instrument_id", "in", (shared | other).ids)]), shared.payment_ids)
        self.env.invalidate_all()
        for action in (
            lambda: other.payment_ids.with_user(accountant).read(["income_amount"]),
            lambda: other.payment_ids.with_user(accountant).write({"income_amount": 9}),
            lambda: Payment.create({"instrument_id": other.id, "payment_date": date(2030, 1, 1), "income_amount": 1}),
            lambda: self._wizard(other, accountant).action_generate(),
            lambda: self._wizard(other, accountant).action_save(),
            lambda: self.env["investment.bond.import"].with_user(accountant).create({
                "instrument_id": other.id}).action_download_template(),
        ):
            with self.assertRaises(AccessError):
                action()
        with self.assertRaises(AccessError):
            Payment.create({"instrument_id": shared.id, "company_id": self.company_b.id,
                            "payment_date": date(2030, 1, 1), "income_amount": 1})
        with self.assertRaises(UserError):
            shared.payment_ids[0].with_user(accountant).instrument_id = self._bond(ticker="BND3")

    def test_calculated_values_cannot_be_written(self):
        bond = self._bond().with_user(self.users["admin"])
        with self.assertRaises(AccessError):
            bond.is_schedule_complete = True
        created = bond.with_context(default_is_schedule_complete=True).create({
            "name": "Context", "type_id": self.type_bond.id})
        self.assertFalse(created.is_schedule_complete)

    def test_wizards_only_on_bonds(self):
        accountant = self.users["accountant"]
        wizard = self._wizard(self.instrument, accountant)
        for method in ("action_generate", "action_recalculate", "action_save"):
            with self.assertRaisesRegex(UserError, "Only bonds"):
                getattr(wizard, method)()

    def test_script_in_the_history(self):
        bond = self._amortizing(name="<script>alert(1)</script>")
        bond.payment_ids[0].income_amount = 5
        self.assertNotIn("<script", "".join(bond.message_ids.mapped("body")))
