from datetime import timedelta

from odoo import fields
from odoo.fields import Command

from odoo.addons.investment_portfolio.tests.common import InvestmentCommon


class TermDepositCommon(InvestmentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()
        cls.deposit_type = cls.env.ref("investment_term_deposit.instrument_type_term_deposit")
        for company, product in cls.asset_products.items():
            cls.deposit_type.with_company(company).product_id = product
        cls.local = cls.company_a.currency_id
        cls.bank_local = cls.company_data["default_journal_bank"]
        cls.broker_account.journal_line_ids = [
            Command.create({"currency_id": cls.foreign.id, "journal_id": cls.bank_foreign.id})]
        cls.income_account = cls.profile_a.interest_income_account_id

    @classmethod
    def _set_rate(cls, rate, days=0, currency=None):
        currency = currency or cls.foreign
        day = cls.day + timedelta(days=days)
        cls.env["res.currency.rate"].search([
            ("currency_id", "=", currency.id), ("name", "=", day),
            ("company_id", "in", (False, cls.company_a.id))]).unlink()
        return cls.env["res.currency.rate"].create({
            "currency_id": currency.id, "company_id": cls.company_a.id, "name": day, "inverse_company_rate": rate})

    @classmethod
    def _deposit(cls, capital=1000000, rate=36.5, days=0, constitute=True, **vals):
        deposit = cls.env["investment.term.deposit"].create({
            "account_id": cls.broker_account.id, "currency_id": cls.local.id, "capital": capital,
            "nominal_rate": rate, "start_date": cls.day + timedelta(days=days), "term_days": 30, **vals,
        })
        if constitute:
            deposit.action_constitute()
        return deposit

    def _collect(self, deposit, date=None, lines=()):
        wizard = self.env["investment.term.deposit.collect"].create({
            "deposit_id": deposit.id, **({"date": date} if date else {}),
            "line_ids": [Command.create(line) for line in lines]})
        wizard.action_collect()
        return deposit.sale_operation_id

    def _opening(self, deposit, days, load=False, **vals):
        wizard = self.env["investment.term.deposit.opening"].create({
            "deposit_id": deposit.id, "date": self.day + timedelta(days=days), **vals})
        if load:
            wizard.action_load()
        return wizard

    def _value(self, days):
        valuation = self.env["investment.valuation"].create({"date": self.day + timedelta(days=days)})
        valuation.action_calculate()
        valuation.action_confirm()
        return valuation

    def _balance(self, moves, account):
        return sum(moves.line_ids.filtered(lambda line: line.account_id == account).mapped("balance"))

    def _position(self, days=None, currency="company"):
        """Lines of the company; without days, today."""
        self.env.flush_all()
        self.env.invalidate_all()
        day = days is not None and fields.Date.to_string(self.day + timedelta(days=days))
        return self.env["investment.position.report"].with_context(
            investment_position_date=day, investment_position_currency=currency).search([
                ("company_id", "=", self.company_a.id)])
