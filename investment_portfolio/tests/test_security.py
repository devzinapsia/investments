from odoo.exceptions import AccessError
from odoo.fields import Command
from odoo.tests import tagged

from .common import InvestmentCommon

EDITORS = {
    "investment.instrument.type": {"admin"},
    "investment.instrument": {"accountant", "admin"},
    "investment.instrument.listing": {"accountant", "admin"},
    "investment.account": {"admin"},
    "investment.account.journal": {"admin"},
    "investment.accounting.profile": {"admin"},
    "investment.operation": {"operator", "accountant", "admin"},
    "investment.operation.charge": {"operator", "accountant", "admin"},
    "investment.price": {"operator", "accountant", "admin"},
    "investment.fx.rate": {"operator", "accountant", "admin"},
    "investment.index": {"operator", "accountant", "admin"},
    # Written only by the operation flow.
    "investment.cost.pool": set(),
    "investment.lot": set(),
    "investment.lot.consumption": set(),
    "investment.ledger": set(),
    "investment.lot.adjustment": set(),
    "investment.valuation": {"accountant", "admin"},
    "investment.position.report": set(),
    "investment.position.date": {"reader", "operator", "accountant", "admin"},
}


@tagged("post_install", "-at_install")
class TestSecurity(InvestmentCommon):

    def test_access_matrix(self):
        for model, editors in EDITORS.items():
            for role, user in self.users.items():
                records = self.env[model].with_user(user)
                self.assertTrue(records.has_access("read"), "%s reads %s" % (role, model))
                for operation in ("create", "write", "unlink"):
                    self.assertEqual(
                        records.has_access(operation), role in editors, "%s: %s on %s" % (role, operation, model))
            for operation in ("read", "create", "write", "unlink"):
                self.assertFalse(self.env[model].with_user(self.plain_user).has_access(operation))
        for role, user in self.users.items():
            self.assertEqual(self.env["investment.settings"].with_user(user).has_access("create"), role == "admin")

    def test_accounting_rights_of_each_role(self):
        for role in ("reader", "operator"):
            for group in ("account.group_account_readonly", "account.group_account_invoice"):
                self.assertFalse(self.users[role].has_group(group), "%s has %s" % (role, group))
        self.assertTrue(self.users["accountant"].has_group("account.group_account_user"))
        for role in ("accountant", "admin"):
            self.assertFalse(self.users[role].has_group("base.group_system"))

    def test_reader_opens_every_form(self):
        """Readers have no rights on journals: the masters must open anyway."""
        account = self._create_account()
        self.company_a.investment_profile_id = self.profile_a
        self.env.invalidate_all()
        reader = self.users["reader"]
        many2one = {"fields": {"display_name": {}}}
        values = account.with_user(reader).web_read({
            "name": {}, "partner_id": many2one,
            "journal_line_ids": {"fields": {"currency_id": many2one, "journal_id": many2one}},
        })[0]
        self.assertTrue(values["journal_line_ids"][0]["journal_id"]["display_name"])
        values = self.profile_a.with_user(reader).web_read({
            "asset_journal_id": many2one, "payable_account_id": many2one,
        })[0]
        self.assertTrue(values["asset_journal_id"]["display_name"])
        values = self.instrument.with_user(reader).web_read({
            "effective_cost_method": {}, "cost_method_source": {}, "effective_profile_id": many2one,
            "can_edit_parameters": {},
        })[0]
        self.assertEqual(values["effective_cost_method"], "average")
        self.assertEqual(values["effective_profile_id"]["id"], self.profile_a.id)
        self.assertFalse(values["can_edit_parameters"])

    def test_accountant_maintains_instruments_but_not_parameters(self):
        accountant = self.users["accountant"]
        instrument = self.env["investment.instrument"].with_user(accountant).create({
            "name": "By accountant", "type_id": self.type_test.id,
            "listing_ids": [Command.create({"code": "BYA"})],
            # The web client sends the empty parameters of the form.
            "cost_method": False, "cost_scope": False, "profile_id": False,
        })
        instrument.name = "Renamed"
        self.assertFalse(instrument.can_edit_parameters)
        with self.assertRaises(AccessError):
            instrument.cost_method = "fifo"
        self.instrument.cost_method = "fifo"
        self.assertFalse(self.instrument.with_user(accountant).copy().cost_method)

    def test_uat_09_e1_12_other_company(self):
        """No access to the records of another company, lines included."""
        instrument_b = self.env["investment.instrument"].create({
            "name": "Only B", "type_id": self.type_test.id, "company_id": self.company_b.id,
            "listing_ids": [Command.create({"code": "ONLYB"})],
        })
        account_b = self._create_account(self.data_b)
        self.company_b.investment_profile_id = self.profile_b
        Operation = self.env["investment.operation"].with_company(self.company_b)
        vals = {
            "account_id": account_b.id, "instrument_id": instrument_b.id, "quantity": 2, "price": 10,
            "trade_date": "2024-03-01", "currency_id": self.company_b.currency_id.id,
        }
        operation_b = Operation.create({**vals, "charge_ids": [Command.create({
            "product_id": self.charge_products[self.company_b].id, "amount": 1})]})
        operation_b.action_confirm()
        sale_b = Operation.create({**vals, "operation_type": "sell", "quantity": 1})
        sale_b.action_confirm()
        records_b = [
            instrument_b, instrument_b.listing_ids, account_b, account_b.journal_line_ids, self.profile_b,
            operation_b, operation_b.charge_ids, operation_b.lot_ids, operation_b.ledger_ids,
            operation_b.ledger_ids.pool_id, sale_b.consumption_ids,
            self.env["investment.position.report"].search([("company_id", "=", self.company_b.id)]),
        ]
        self.env.flush_all()
        for role, user in self.users.items():
            for record in records_b:
                self.assertTrue(record, "missing test data")
                as_user = record.with_user(user).with_context(allowed_company_ids=self.company_a.ids)
                self.assertFalse(as_user.search([("id", "in", record.ids)]), "%s finds %s" % (role, record))
                self.env.invalidate_all()
                with self.assertRaises(AccessError):
                    as_user.read(["display_name"])
            self.assertTrue(self.instrument.with_user(user).read(["name"]))

    def test_who_confirms_and_cancels(self):
        self._setup_operations()
        context = {"allowed_company_ids": self.company_a.ids}
        for role in ("operator", "accountant", "admin"):
            draft = self._operation("buy", 1, 10, confirm=False).with_user(self.users[role]).with_context(**context)
            draft.action_confirm()
            self.assertEqual(draft.confirmed_by_id, self.users[role])
            if role == "operator":
                with self.assertRaises(AccessError):
                    draft.action_cancel()
            else:
                draft.action_cancel()
                self.assertEqual(draft.state, "cancelled")
        opening = self._operation("opening", 1, 10, confirm=False)
        with self.assertRaises(AccessError):
            opening.with_user(self.users["operator"]).with_context(**context).action_confirm()
        opening.with_user(self.users["accountant"]).with_context(**context).action_confirm()
        self.assertEqual(opening.cost_amount, 10)

    def test_admin_cannot_touch_other_company(self):
        admin = self.users["admin"]
        with self.assertRaises(AccessError):
            self.profile_b.with_user(admin).name = "Changed"
        with self.assertRaises(AccessError):
            self.env["investment.instrument"].with_user(admin).create({
                "name": "For B", "type_id": self.type_test.id, "company_id": self.company_b.id,
            })
