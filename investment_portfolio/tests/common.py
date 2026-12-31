import re
from datetime import timedelta
from pathlib import Path

from odoo import fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.fields import Command
from odoo.modules import get_module_path
from odoo.tests import new_test_user
from odoo.tools.translate import CodeTranslations

GROUP = "investment_portfolio.group_investment_%s"


class TranslationChecks:
    """Checks of the translations of a module, for its own test class."""

    allow_inherited_tests_method = True  # Odoo skips them otherwise
    module = None
    # A term of the Python code and its translation.
    sample = ()

    def _entries(self, name):
        path = Path(get_module_path(self.module)) / "i18n" / name
        return path.read_text(encoding="utf-8").strip().split("\n\n")[1:]

    def test_no_empty_translation(self):
        for name in ("es.po", "es_AR.po"):
            for block in self._entries(name):
                self.assertFalse(re.search(r'^msgstr ""\Z', block, re.M), "%s: %s" % (name, block))

    def test_same_terms_in_every_file(self):
        terms = [
            {re.search(r"^msgid .*?(?=^msgstr)", block, re.M | re.S).group() for block in self._entries(name)}
            for name in (self.module + ".pot", "es.po", "es_AR.po")
        ]
        self.assertEqual(terms[0], terms[1])
        self.assertEqual(terms[0], terms[2])

    def test_python_strings_are_translated_at_run_time(self):
        term, translation = self.sample
        for lang in ("es", "es_AR"):
            translations = CodeTranslations().get_python_translations(self.module, lang)
            self.assertEqual(translations.get(term), translation)


class InvestmentCommon(AccountTestInvoicingCommon):
    """Two companies with their accounting already set up. Invented data."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, lang="en_US"))
        cls.env.user.group_ids = [Command.link(cls.env.ref(GROUP % "admin").id)]
        cls.company_a = cls.company_data["company"]
        cls.data_b = cls.setup_other_company(name="Investment company B")
        cls.company_b = cls.data_b["company"]
        # Never depend on the settings of the database the tests run in.
        (cls.company_a | cls.company_b).write({
            "investment_cost_method": "average", "investment_cost_scope": "account",
            "investment_profile_id": False, "investment_posting_mode": "auto",
        })
        cls.foreign = cls.env.ref("base.EUR")
        if cls.company_a.currency_id == cls.foreign:
            cls.foreign = cls.env.ref("base.USD")
        cls.foreign.active = True
        # Everything that must NOT reach the documents of the assets: taxes on
        # the account and the product, and the payable account of the partner.
        cls.asset_accounts, cls.payable_accounts, cls.charge_products, asset_products = {}, {}, {}, {}
        for data in (cls.company_data, cls.data_b):
            company = data["company"]
            Account = cls.env["account.account"].with_company(company)
            vat_account = Account.create({"name": "Test VAT", "code": "TINV3", "account_type": "asset_current"})
            tax = cls.env["account.tax"].with_company(company).create({
                "name": "Test VAT 21%", "amount": 21, "type_tax_use": "purchase", "company_id": company.id,
                "price_include_override": "tax_excluded",
                "tax_group_id": data["default_tax_purchase"].tax_group_id.id,
                "country_id": data["default_tax_purchase"].country_id.id,
                **{name: [Command.create({"repartition_type": "base"}),
                          Command.create({"repartition_type": "tax", "account_id": vat_account.id})]
                   for name in ("invoice_repartition_line_ids", "refund_repartition_line_ids")},
            })
            cls.asset_accounts[company] = Account.create({
                "name": "Test investments", "code": "TINV1", "account_type": "asset_current",
                "tax_ids": [Command.set(tax.ids)],
            })
            cls.payable_accounts[company] = Account.create({
                "name": "Test investments payable", "code": "TINV2", "account_type": "liability_payable",
                "reconcile": True,
            })
            Product = cls.env["product.product"].with_company(company)
            asset_products[company], cls.charge_products[company] = Product.create([{
                "name": name, "type": "service", "company_id": company.id,
                "property_account_expense_id": account.id, "supplier_taxes_id": [Command.set(tax.ids)],
            } for name, account in (
                ("Test asset", cls.asset_accounts[company]), ("Test commission", data["default_account_expense"]),
            )])
        cls.asset_products = asset_products
        cls.asset_account = cls.asset_accounts[cls.company_a]
        cls.payable_account = cls.payable_accounts[cls.company_a]
        cls.charge_product = cls.charge_products[cls.company_a]
        cls.profile_a = cls._create_profile(cls.company_data, "Profile A")
        cls.profile_b = cls._create_profile(cls.data_b, "Profile B")
        cls.type_stock = cls.env.ref("investment_portfolio.instrument_type_stock")
        cls.type_test = cls.env["investment.instrument.type"].create({"name": "Test type", "code": "TEST_TYPE"})
        for company, product in asset_products.items():
            cls.type_test.with_company(company).product_id = product
        cls.instrument = cls.env["investment.instrument"].create({
            "name": "Shared instrument", "ticker": "SHRD", "type_id": cls.type_test.id,
        })
        cls.broker = cls.env["res.partner"].create({"name": "Test broker"})
        cls.bank_foreign = cls.env["account.journal"].create({
            "name": "Test bank foreign", "type": "bank", "code": "TBF", "currency_id": cls.foreign.id,
            "company_id": cls.company_a.id,
        })
        cls.users = {
            role: new_test_user(
                cls.env, login="investment_%s" % role, groups=GROUP % role,
                company_id=cls.company_a.id, company_ids=[Command.set(cls.company_a.ids)],
            )
            for role in ("reader", "operator", "accountant", "admin")
        }
        cls.plain_user = new_test_user(
            cls.env, login="investment_plain", groups="base.group_user",
            company_id=cls.company_a.id, company_ids=[Command.set(cls.company_a.ids)],
        )

    def _patch_enterprise_payments(self):
        """As with the accounting app of Enterprise: a payment has no entry if
        its journal has no outstanding account."""
        self.patch(self.env.registry["account.move"], "_get_invoice_in_payment_state", lambda move: "in_payment")
        journals = self.env["account.journal"].search([("type", "=", "bank"), ("company_id", "=", self.company_a.id)])
        (journals.inbound_payment_method_line_ids | journals.outbound_payment_method_line_ids).payment_account_id = False

    @classmethod
    def _profile_vals(cls, data, name):
        journal = cls.env["account.journal"].create({
            "name": "Assets %s" % name, "type": "purchase", "code": "IA%s" % name[-1],
            "company_id": data["company"].id,
        })
        if "l10n_latam_use_documents" in journal._fields:
            journal.l10n_latam_use_documents = False
        return {
            "name": name,
            "company_id": data["company"].id,
            "asset_journal_id": journal.id,
            "charges_journal_id": data["default_journal_purchase"].id,
            "misc_journal_id": data["default_journal_misc"].id,
            "payable_account_id": cls.payable_accounts[data["company"]].id,
            "charge_product_ids": [Command.set(cls.charge_products[data["company"]].ids)],
            "opening_account_id": data["default_account_assets"].id,
            "interest_income_account_id": data["default_account_revenue"].id,
            "interest_expense_account_id": data["default_account_expense"].id,
        }

    @classmethod
    def _create_profile(cls, data, name):
        return cls.env["investment.accounting.profile"].with_company(data["company"]).create(
            cls._profile_vals(data, name))

    @classmethod
    def _create_account(cls, data=None, **vals):
        data = data or cls.company_data
        journal = data["default_journal_bank"]
        return cls.env["investment.account"].with_company(data["company"]).create({
            "partner_id": cls.broker.id,
            "number": "1001",
            "company_id": data["company"].id,
            "journal_line_ids": [Command.create({
                "currency_id": data["company"].currency_id.id, "journal_id": journal.id,
            })],
            **vals,
        })

    @classmethod
    def _setup_operations(cls):
        """Accounts and dates for the operation tests. Fixed exchange rates."""
        cls.company_a.investment_profile_id = cls.profile_a
        cls.company_b.investment_profile_id = cls.profile_b
        cls.broker_account = cls._create_account(name="Broker account", number="B-1")
        cls.bank_account = cls._create_account(name="Bank account", number="B-2")
        cls.day = fields.Date.to_date("2024-03-01")
        cls.confirmed = cls.env["investment.operation"]

    def _operation(self, operation_type, quantity, price=0.0, days=0, confirm=True, **vals):
        operation = self.env["investment.operation"].create({
            "operation_type": operation_type,
            "account_id": self.broker_account.id,
            "instrument_id": self.instrument.id,
            "trade_date": self.day + timedelta(days=days),
            "quantity": quantity,
            "price": price,
            "currency_id": self.company_a.currency_id.id,
            **vals,
        })
        if confirm:
            operation.action_confirm()
        return operation

    def _new_service(self, account, **vals):
        return self.env["product.product"].with_company(self.company_a).create({
            "name": "Other product", "type": "service", "property_account_expense_id": account.id, **vals})

    def _charges(self, amount, **vals):
        return {"charge_ids": [Command.create({"product_id": self.charge_product.id, "amount": amount, **vals})]}

    def _foreign(self, rate):
        return {"currency_id": self.foreign.id, "rate": rate}

    def _set_price(self, price, days=0, instrument=None):
        instrument = instrument or self.instrument
        listing = instrument._get_valuation_listing(self.company_a)
        return self.env["investment.price"].create({
            "listing_id": listing.id,
            "date": self.day + timedelta(days=days), "price": price,
        })

    def _pool(self, account=None, instrument=None):
        return self.env["investment.cost.pool"].search([
            ("company_id", "=", self.company_a.id), ("instrument_id", "=", (instrument or self.instrument).id),
            ("account_id", "=", account.id if account else False),
        ])

    def _assert_books(self):
        """Rule 2 of the FRD: accounting = pools = ledger = lots."""
        self.env.flush_all()
        self.env.invalidate_all()
        for pool in self.env["investment.cost.pool"].search([]):
            lines = self.env["investment.ledger"].search([("pool_id", "=", pool.id)])
            self.assertAlmostEqual(sum(lines.mapped("quantity")), pool.quantity, 6)
            self.assertAlmostEqual(sum(lines.mapped("cost")), pool.cost, 2)
            self.assertAlmostEqual(sum(lines.mapped("adjustment")), pool.adjustment, 2)
            self.assertAlmostEqual(sum(pool.lot_ids.mapped("remaining_quantity")), pool.quantity, 6)
            if pool.cost_method == "fifo" or not pool.quantity:
                self.assertAlmostEqual(sum(pool.lot_ids.mapped("remaining_cost")), pool.cost, 2)
                self.assertAlmostEqual(sum(pool.lot_ids.mapped("remaining_adjustment")), pool.adjustment, 2)
                if not pool.is_adjustment_mixed:
                    self.assertAlmostEqual(
                        sum(pool.lot_ids.mapped("remaining_adjustment_currency")), pool.adjustment_currency, 2)
        for company, account in self.asset_accounts.items():
            [(balance,)] = self.env["account.move.line"]._read_group(
                [("account_id", "=", account.id), ("parent_state", "!=", "cancel")], aggregates=["balance:sum"])
            without_entry = self.env["investment.operation"].search([
                ("company_id", "=", company.id), ("opening_without_entry", "=", True),
                ("state", "in", ("confirmed", "settled")),
            ])
            cost = sum(self.env["investment.cost.pool"].search([("asset_account_id", "=", account.id)]).mapped("book_value"))
            self.assertAlmostEqual(balance or 0.0, cost - sum(
                operation.cost_amount + operation.adjustment_amount for operation in without_entry), 2)
