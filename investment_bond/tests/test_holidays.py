from datetime import date
from unittest.mock import patch

from odoo.addons.investment_portfolio.sources import SourceError
from odoo.addons.investment_portfolio.tests.test_sources import search_button, web
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, freeze_time, tagged

from ..sources import BcraSource, InteriorSource
from .common import BondCommon

LOGGER = "odoo.addons.investment_bond.models.investment_holiday"
FIXED = [(1, 1), (3, 24), (4, 2), (5, 1), (5, 25), (7, 9), (12, 8), (12, 25)]
MONTHS = "ene feb mar abr may jun jul ago sep oct nov dic".split()


def interior(year, *extra):
    events = [*((date(year, *day), "inamovible", "Fixed") for day in FIXED), *extra]
    return {"mainEntity": {"itemListElement": [
        {"item": {"name": name, "startDate": day.isoformat(), "additionalProperty": {"name": "tipo", "value": kind}}}
        for day, kind, name in events]}}


def bcra(year, *extra):
    days = [*((date(year, *day), "Fixed") for day in FIXED), *extra]
    return ("<table>" + "".join(
        f"<tr>  <td>{day.day:02} {MONTHS[day.month - 1]} {day.year}</td>   <td>{name}</td> </tr>" for day, name in days
    ) + "</table>").encode()


@tagged("post_install", "-at_install")
class TestHolidays(BondCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Holiday = cls.env["investment.holiday"].with_user(cls.users["accountant"])
        cls.Holiday.search([]).unlink()
        cls.env.company.investment_holiday_source = "interior"
        # The bonds of the database would ask for other years.
        cls.startClassPatcher(patch.object(
            cls.env.registry["investment.holiday"], "_get_years_to_search", lambda self: [2025, 2026, 2027]))

    def test_interior(self):
        """Neither the days of some religions, nor of some provinces, nor the
        first one of the next year, which would take it as loaded."""
        answers = {
            "holidays-2025-es.json": interior(2025),
            "holidays-2026-es.json": interior(
                2026, (date(2026, 4, 2), "no_laborable", "Pascua Judía (b)"), (date(2026, 6, 15), "trasladable", "Moved"),
                (date(2026, 7, 10), "turistico", "Bridge"), (date(2026, 4, 8), "no_laborable", "Pascua Judía (b)"),
                (date(2026, 4, 16), "no_laborable", "Jueves Santo Festividad Cristiana"),
                (date(2026, 11, 11), "especial", "Local"), (date(2027, 1, 1), "inamovible", "Año nuevo")),
            "holidays-2027-es.json": 404}
        with web(answers):
            action = search_button(self.Holiday)
        days = set(self.Holiday.search([]).mapped("date"))
        self.assertEqual(len(days), 8 + 11)
        self.assertLessEqual({date(2026, 4, 2), date(2026, 4, 16), date(2026, 6, 15), date(2026, 7, 10)}, days)
        self.assertEqual(self.Holiday.search([("date", "=", "2026-04-02")]).name, "Fixed")
        self.assertIn("2027", action["params"]["message"])
        self.assertEqual(self.Holiday._get_missing_years([(date(2026, 1, 1), date(2027, 1, 1))]), [2027])
        # Again: nothing new, and the name changed by a user stays.
        holiday = self.Holiday.search([("date", "=", "2026-07-10")])
        holiday.name = "My own name"
        with web(answers):
            search_button(self.Holiday)
        self.assertEqual((self.Holiday.search_count([]), holiday.name), (19, "My own name"))

    def test_default_source(self):
        """The CER follows the bank holidays."""
        company = self.env["res.company"].create({"name": "New company"})
        self.assertEqual(company.investment_holiday_source, "bcra")

    def test_bcra(self):
        """Its bank holidays, and a warning for the ones it does not have."""
        self.env.company.investment_holiday_source = "bcra"
        self.Holiday.create({"date": date(2026, 11, 11), "name": "Local"})
        with web({"-2025/": bcra(2025), "-2026/": bcra(2026, (date(2026, 11, 10), "Visita &amp; feriado")), "-2027/": 404}):
            action = search_button(self.Holiday)
        self.assertEqual(self.Holiday.search([("date", "=", "2026-11-10")]).name, "Visita & feriado")
        self.assertIn("2026", action["params"]["message"])
        self.assertEqual(self.Holiday.search_count([]), 8 + 9 + 1)

    def test_wrong_answers(self):
        short = {"mainEntity": {"itemListElement": interior(2025)["mainEntity"]["itemListElement"][:3]}}
        for answer in (short, {}, [], b"<html>", 500, interior(2024)):
            with self.subTest(answer=answer), web({"": answer}), self.assertLogs(LOGGER, "WARNING"), \
                    self.assertRaises(UserError):
                search_button(self.Holiday)
        with web({"": 404}), self.assertRaises(UserError):
            search_button(self.Holiday)
        with web({"": b"<td>31 feb 2026</td><td>x</td>"}), self.assertRaises(SourceError):
            BcraSource().fetch(2026)
        self.assertFalse(self.Holiday.search_count([]))

    def test_access_and_addresses(self):
        for role in ("reader", "operator"):
            with web({"": 200}) as mocked, self.assertRaises(AccessError):
                search_button(self.Holiday.with_user(self.users[role]))
            self.assertFalse(mocked.calls)
        self.env.company.investment_holiday_source = False
        with self.assertRaises(UserError):
            search_button(self.Holiday)
        for source in (InteriorSource, BcraSource):
            for method, url in source.endpoints:
                self.assertEqual(method, "GET")
                self.assertRegex(url, r"^https://www\.(argentina|bcra)\.gob\.ar/")
            with self.assertRaises(ValueError):
                source()._request("GET", source.url % "../x")


@tagged("post_install", "-at_install")
class TestHolidayYears(BondCommon):

    @freeze_time("2026-06-15")
    def test_years(self):
        """The ones of the screens that warn, too."""
        Holiday = self.env["investment.holiday"]
        Holiday.search([]).unlink()
        self.assertLessEqual({2025, 2026, 2027}, set(Holiday._get_years_to_search()))
        bond = self._bond([(date(2030, 1, 10), 0, 100)], issue_date=date(2011, 9, 15), adjustment_index="cer")
        self.assertIn(2011, Holiday._get_years_to_search())
        bond.index_base_value = 100
        self._operation("buy", 100, 80, instrument_id=bond.id, trade_date=date(2019, 5, 10), confirm=False)
        years = Holiday._get_years_to_search()
        self.assertNotIn(2011, years)

    def test_year_out_of_range(self):
        for source in (InteriorSource, BcraSource):
            with web({"": 200}) as mocked, self.assertRaises(SourceError) as error:
                source().fetch(2011)
            self.assertEqual((error.exception.reason, mocked.calls), ("missing", []))

    def test_base_index_is_not_proposed_without_holidays(self):
        """The whole series is loaded: the wrong day would give a value too."""
        self.env["investment.holiday"].search([]).unlink()
        self.env["investment.index"].search([("company_id", "=", self.env.company.id)]).unlink()
        self.env["investment.index"].create([
            {"index_type": "cer", "date": date(2020, 5, day), "value": day, "company_id": self.env.company.id}
            for day in range(1, 32)])
        bond = self._bond([(date(2030, 1, 10), 0, 100)], adjustment_index="cer")

        def _propose():
            bond.write({"issue_date": False, "index_base_date": False, "index_base_value": 0})
            with Form(bond) as form:
                form.issue_date = date(2020, 5, 29)
            return bond.index_base_date, bond.index_base_value
        self.assertEqual(_propose(), (False, 0))
        self.assertIn("2020", bond.missing_holiday_years)
        self.env["investment.holiday"].create({"date": date(2020, 5, 25), "name": "Test"})
        self.env.invalidate_all()
        self.assertEqual(_propose(), (date(2020, 5, 14), 14))
