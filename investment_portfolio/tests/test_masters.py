import ast

from psycopg2 import IntegrityError

from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command
from odoo.tests import Form, tagged
from odoo.tools import mute_logger

from .common import InvestmentCommon


@tagged("post_install", "-at_install")
class TestMasters(InvestmentCommon):

    def _assert_db_refuses(self, func):
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"), self.env.cr.savepoint():
            func()
            self.env.flush_all()

    def test_accounting_comes_first(self):
        """The module selects journals, accounts and currencies, never creates them."""
        models = ("account.journal", "account.account", "res.currency", "account.reconcile.model")
        before = {name: self.env[name].with_context(active_test=False).search_count([]) for name in models}
        self._create_account()
        self.env["investment.accounting.profile"].create({
            **self.profile_a.copy_data()[0], "name": "Another profile",
        })
        settings = self.env["investment.settings"].create({"profile_id": self.profile_a.id})
        settings.execute()
        after = {name: self.env[name].with_context(active_test=False).search_count([]) for name in models}
        self.assertEqual(before, after)

    def test_seed_types(self):
        cedear = self.env.ref("investment_portfolio.instrument_type_cedear")
        self.assertEqual((self.type_stock | cedear).mapped("behavior"), ["quantity", "quantity"])

    def test_type_code_unique_and_copy(self):
        self._assert_db_refuses(
            lambda: self.env["investment.instrument.type"].create({"name": "Repeated", "code": " test_type "}))
        copies = self.type_test.copy() | self.type_test.copy()
        self.assertEqual(copies.mapped("code"), ["TEST_TYPE_COPY", "TEST_TYPE_COPY_COPY"])

    def test_instrument_ticker_unique(self):
        Instrument = self.env["investment.instrument"]
        vals = {"name": "Repeated", "ticker": "shrd ", "type_id": self.type_test.id}
        self._assert_db_refuses(lambda: Instrument.create(vals))
        with self.assertRaises(ValidationError):
            Instrument.create({**vals, "company_id": self.company_a.id})
        # Same ticker for another type: a stock and its CEDEAR.
        self.assertEqual(Instrument.create({**vals, "type_id": self.type_stock.id}).ticker, "SHRD")
        # Without ticker there is nothing to compare.
        Instrument.create([{"name": "No ticker", "type_id": self.type_test.id}] * 2)

    def test_instrument_ticker_unique_shared_after_company(self):
        Instrument = self.env["investment.instrument"]
        vals = {"name": "Late", "ticker": "LATE", "type_id": self.type_test.id}
        own = Instrument.create({**vals, "company_id": self.company_a.id})
        with self.assertRaises(ValidationError):
            Instrument.create(vals)
        # A company instrument can be shared later.
        self.env.user.group_ids += self.env.ref("base.group_multi_company")
        with Form(own) as form:
            form.company_id = self.env["res.company"]
        self.assertFalse(own.company_id)

    def test_result_account_domain(self):
        domain = self.env["investment.accounting.profile"]._fields["interest_income_account_id"].domain
        accounts = self.env["account.account"].search(ast.literal_eval(domain))
        self.assertIn(self.company_data["default_account_revenue"], accounts)
        self.assertIn(self.company_data["default_account_expense"], accounts)
        self.assertNotIn(self.company_data["default_account_payable"], accounts)

    def test_instrument_values(self):
        Instrument = self.env["investment.instrument"]
        vals = {"name": "Values", "type_id": self.type_test.id}
        self.assertEqual(Instrument.create({**vals, "isin": "us0000000001"}).isin, "US0000000001")
        for isin in ("US000000001", "120000000001", "US000000000X"):
            with self.assertRaises(ValidationError):
                Instrument.create({**vals, "isin": isin})
        for price_base in (0, -1):
            self._assert_db_refuses(lambda price_base=price_base: Instrument.create({**vals, "price_base": price_base}))

    def test_instrument_listings(self):
        self.instrument.listing_ids = [
            Command.create({"code": "shrd", "currency_id": self.company_a.currency_id.id}),
            Command.create({"code": "SHRDD", "currency_id": self.foreign.id}),
            Command.create({"code": "SHRDC", "currency_id": self.foreign.id}),
        ]
        self.assertEqual(set(self.instrument.listing_ids.mapped("code")), {"SHRD", "SHRDD", "SHRDC"})
        self.assertIn(self.instrument.id, [r[0] for r in self.env["investment.instrument"].name_search("SHRDC")])
        self._assert_db_refuses(lambda: self.instrument.listing_ids.create({
            "instrument_id": self.instrument.id, "code": "SHRD", "currency_id": self.foreign.id,
        }))

    def test_account_form(self):
        form = Form(self.env["investment.account"].with_user(self.users["admin"]))
        form.partner_id = self.broker
        form.number = "77"
        with form.journal_line_ids.new() as line:
            line.currency_id = self.foreign
            line.journal_id = self.bank_foreign
        account = form.save()
        self.assertEqual(account.name, "Test broker 77")
        self.assertEqual(account.charges_mode, "per_operation")
        self.assertEqual(account.journal_line_ids.company_id, self.company_a)

    def test_account_one_journal_per_currency(self):
        account = self._create_account()
        account.journal_line_ids = [Command.create({
            "currency_id": self.foreign.id, "journal_id": self.bank_foreign.id,
        })]
        self.assertEqual(len(account.journal_line_ids), 2)
        other_bank = self.company_data["default_journal_bank"].copy()
        self._assert_db_refuses(lambda: account.journal_line_ids.create({
            "account_id": account.id, "currency_id": self.company_a.currency_id.id, "journal_id": other_bank.id,
        }))

    def test_account_journal_checks(self):
        currency = self.company_a.currency_id
        for journal, line_currency in (
            (self.company_data["default_journal_cash"], currency),
            (self.bank_foreign, currency),
            (self.company_data["default_journal_bank"], self.foreign),
        ):
            with self.assertRaises(ValidationError):
                self._create_account(journal_line_ids=[Command.create({
                    "currency_id": line_currency.id, "journal_id": journal.id,
                })])
        with self.assertRaises(UserError):
            self._create_account(journal_line_ids=[Command.create({
                "currency_id": self.company_b.currency_id.id, "journal_id": self.data_b["default_journal_bank"].id,
            })])

    def test_account_number_unique_per_institution(self):
        self._create_account()
        self._assert_db_refuses(self._create_account)
        self._create_account(self.data_b)

    def test_account_journal_changes_are_logged(self):
        account = self._create_account(journal_line_ids=[])
        line = self.env["investment.account.journal"].create({
            "account_id": account.id, "currency_id": self.foreign.id, "journal_id": self.bank_foreign.id,
        })
        line.unlink()
        bodies = " ".join(account.message_ids.mapped("body"))
        self.assertIn("Journal added: Test bank foreign", bodies)
        self.assertIn("Journal removed: Test bank foreign", bodies)

    def test_profile_journal_types(self):
        for field, journal in (
            ("asset_journal_id", "default_journal_sale"),
            ("charges_journal_id", "default_journal_misc"),
            ("misc_journal_id", "default_journal_purchase"),
        ):
            with self.assertRaises(ValidationError):
                self.profile_a[field] = self.company_data[journal]

    def test_profile_accounts(self):
        with self.assertRaises(ValidationError):
            self.profile_a.payable_account_id = self.company_data["default_account_receivable"]
        with self.assertRaises(ValidationError):
            self.profile_a.sale_gain_account_id = self.company_data["default_account_assets"]
        with self.assertRaises(UserError):
            self.profile_a.sale_gain_account_id = self.data_b["default_account_revenue"]
        for field in ("interest_income_account_id", "interest_expense_account_id"):
            vals = {**self.profile_a.copy_data()[0], "name": "Incomplete %s" % field, field: False}
            self._assert_db_refuses(lambda vals=vals: self.env["investment.accounting.profile"].create(vals))

    def test_e1_17_asset_journal_without_fiscal_documents(self):
        """Phase 1 step 1 covers the journal check only; the VAT book is step 3."""
        journal = self.profile_a.asset_journal_id
        if "l10n_latam_use_documents" not in journal._fields:
            self.skipTest("l10n_latam_invoice_document is not installed")
        fiscal = self.company_data["default_journal_purchase"]
        fiscal.l10n_latam_use_documents = True
        with self.assertRaises(ValidationError):
            self.profile_a.asset_journal_id = fiscal
        self.profile_a.charges_journal_id = fiscal
