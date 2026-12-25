from datetime import timedelta

from odoo import fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.fields import Command
from odoo.tests import new_test_user

GROUP = "investment_portfolio.group_investment_%s"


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
        cls.profile_a = cls._create_profile(cls.company_data, "Profile A")
        cls.profile_b = cls._create_profile(cls.data_b, "Profile B")
        cls.type_stock = cls.env.ref("investment_portfolio.instrument_type_stock")
        cls.type_test = cls.env["investment.instrument.type"].create({"name": "Test type", "code": "TEST_TYPE"})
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
            "payable_account_id": data["default_account_payable"].id,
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

    def _foreign(self, rate):
        return {"currency_id": self.foreign.id, "rate": rate}

    def _pool(self, account=None, instrument=None):
        return self.env["investment.cost.pool"].search([
            ("company_id", "=", self.company_a.id), ("instrument_id", "=", (instrument or self.instrument).id),
            ("account_id", "=", account.id if account else False),
        ])

    def _assert_books(self):
        """Rule 2 of the FRD, as far as this step goes: pools = ledger = lots."""
        self.env.flush_all()
        self.env.invalidate_all()
        for pool in self.env["investment.cost.pool"].search([]):
            lines = self.env["investment.ledger"].search([("pool_id", "=", pool.id)])
            self.assertAlmostEqual(sum(lines.mapped("quantity")), pool.quantity, 6)
            self.assertAlmostEqual(sum(lines.mapped("cost")), pool.cost, 2)
            self.assertAlmostEqual(sum(pool.lot_ids.mapped("remaining_quantity")), pool.quantity, 6)
            if pool.cost_method == "fifo" or not pool.quantity:
                self.assertAlmostEqual(sum(pool.lot_ids.mapped("remaining_cost")), pool.cost, 2)
