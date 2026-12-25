"""Attacks through RPC (docs/SECURITY.md, section 14).

Every method without a leading underscore can be called by any logged user
with any arguments and record ids. Cases 2, 4 and 7 need operations or
connectors, which do not exist yet.
"""

import ast
from pathlib import Path

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import InvestmentCommon

MODELS_DIR = Path(__file__).resolve().parents[1] / "models"
# Reviewed public methods. A new one must be added here with its attack test.
PUBLIC_METHODS = {"create", "write", "unlink", "copy_data", "default_get", "execute"}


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
        for name, value in (("cost_method", "fifo"), ("cost_scope", "company"), ("profile_id", self.profile_a.id)):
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
