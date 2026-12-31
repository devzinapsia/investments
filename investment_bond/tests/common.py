from datetime import date

from odoo.fields import Command

from odoo.addons.investment_portfolio.tests.common import InvestmentCommon


class BondCommon(InvestmentCommon):
    """Invented bonds."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()
        cls.type_bond = cls.env.ref("investment_bond.instrument_type_sovereign")
        for company, product in cls.asset_products.items():
            cls.type_bond.with_company(company).product_id = product
        cls.local = cls.company_a.currency_id

    @classmethod
    def _bond(cls, rows=(), ticker="BND1", **vals):
        """:param rows: tuples of (date, income, amortization)"""
        return cls.env["investment.instrument"].create({
            "name": "Bond %s" % ticker, "ticker": ticker, "type_id": cls.type_bond.id, "currency_id": cls.local.id,
            "payment_ids": [Command.create({
                "payment_date": day, "income_amount": income, "amortization_amount": amortization,
            }) for day, income, amortization in rows], **vals})

    @classmethod
    def _amortizing(cls, **vals):
        """Residual value of 80 from January 2024 on, at 6% each half-year."""
        return cls._bond([
            (date(2024, 1, 1), 3, 20), (date(2024, 7, 1), 2.4, 20), (date(2025, 1, 1), 1.8, 60),
        ], **{"issue_date": date(2023, 7, 1), **vals})

    def _values(self, bond, *day):
        """Residual value, accrued interest and technical value of a date."""
        values = bond._get_bond_values(date(*day)).get(bond, {})
        return tuple(
            None if values.get(name) is None else round(values[name], 6) for name in ("residual", "interest", "technical"))

    def _position(self, days=0, currency="company"):
        self.env.flush_all()
        self.env.invalidate_all()
        return self.env["investment.position.report"].with_context(
            investment_position_date=str(self._day(days)), investment_position_currency=currency).search([
                ("company_id", "=", self.company_a.id)])

    def _day(self, days):
        return date.fromordinal(self.day.toordinal() + days)
