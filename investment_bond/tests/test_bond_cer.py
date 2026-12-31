import base64
import io
from datetime import date
from unittest.mock import patch

import openpyxl
from psycopg2 import IntegrityError

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged
from odoo.tools import mute_logger

from .common import BondCommon


@tagged("post_install", "-at_install")
class TestBondCer(BondCommon):
    """100,000 nominals at 62 of a bond with a base index of 100. The first
    payment, of 2 of income and 10 of amortization, uses the index of
    February 26th, ten business days before."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["investment.holiday"].search([]).unlink()
        cls.bond = cls._bond([
            (date(2024, 3, 11), 2, 10), (date(2024, 9, 11), 1.8, 40), (date(2025, 3, 11), 1, 50),
        ], issue_date=date(2023, 9, 11), adjustment_index="cer", index_base_value=100)
        cls.first, cls.second, cls.last = cls.bond.payment_ids.sorted("payment_date")

    @classmethod
    def _index(cls, day, value, company=None, index_type="cer"):
        return cls.env["investment.index"].create({
            "company_id": (company or cls.company_a).id, "index_type": index_type, "date": day, "value": value})

    def _holiday(self, *day):
        return self.env["investment.holiday"].create({"date": date(*day), "name": "Holiday"})

    def _buy(self, **vals):
        return self._operation("buy", 100000, 62, instrument_id=self.bond.id, **vals)

    def _collection(self, payment=None):
        return self.env["investment.bond.collection"].create({"payment_id": (payment or self.first).id})

    # ------------------------------------------------------------------
    # Dates
    # ------------------------------------------------------------------
    def test_business_days(self):
        self.assertEqual(self.first.used_index_date, date(2024, 2, 26))
        self._holiday(2024, 3, 1)
        self.assertEqual(self.bond._get_index_date(date(2024, 3, 11)), date(2024, 2, 23))
        # On a Saturday it changes nothing, and removing them neither leaves a trace.
        self._holiday(2024, 3, 2)
        self.assertEqual(self.bond._get_index_date(date(2024, 3, 11)), date(2024, 2, 23))
        self.env["investment.holiday"].search([]).unlink()
        self.assertEqual(self.bond._get_index_date(date(2024, 3, 11)), date(2024, 2, 26))
        self.bond.index_lag_days = 5
        self.assertEqual(self.first.used_index_date, date(2024, 3, 4))
        self.bond.index_lag_days = 0
        self.assertEqual(self.first.used_index_date, date(2024, 3, 11))
        self.first.index_date = date(2024, 2, 1)
        self.assertEqual(self.first.used_index_date, date(2024, 2, 1))

    def test_no_adjustment_no_index_date(self):
        self.bond.adjustment_index = False
        self.assertFalse(self.first.used_index_date)
        self.assertEqual(self.bond._get_index_ratio(self.company_a, False), 1)

    def test_missing_holidays(self):
        with patch.object(fields.Date, "context_today", lambda *args, **kwargs: date(2024, 1, 5)):
            self.env.invalidate_all()
            self.assertEqual(self.bond.missing_holiday_years, "2023, 2024")
            self._holiday(2023, 12, 25)
            self.env.invalidate_all()
            self.assertEqual(self.bond.missing_holiday_years, "2024")
            self._holiday(2024, 1, 1)
            self.env.invalidate_all()
            self.assertFalse(self.bond.missing_holiday_years)

    # ------------------------------------------------------------------
    # Values
    # ------------------------------------------------------------------
    def test_values(self):
        """170 of 180 days of an income of 2, with a coefficient of 1.2."""
        self.assertEqual(self._values(self.bond, 2024, 3, 1), (100, None, None))
        self._index(date(2024, 2, 16), 120)
        self.assertEqual(self._values(self.bond, 2024, 3, 1), (100, 2.266667, 122.266667))
        # The index of other day is never used instead.
        self.assertEqual(self._values(self.bond, 2024, 3, 4), (100, None, None))
        self.bond.index_base_value = 0
        self.assertEqual(self._values(self.bond, 2024, 3, 1), (100, None, None))

    def test_position(self):
        self._buy()
        self._set_price(61.133333, instrument=self.bond)
        line = self._position()
        self.assertEqual((line.residual_value, line.accrued_interest, line.parity), (100, 0, 0))
        self._index(date(2024, 2, 16), 120)
        line = self._position()
        self.assertAlmostEqual(line.accrued_interest, 2266.67)
        self.assertAlmostEqual(line.parity, 50, 2)

    def test_each_company_has_its_index(self):
        self._index(date(2024, 2, 16), 120)
        self._index(date(2024, 2, 16), 200, self.company_b)
        ratios = [
            self.bond._get_index_ratio(company, date(2024, 2, 16)) for company in (self.company_a, self.company_b)]
        self.assertEqual(ratios, [1.2, 2])
        self._index(date(2024, 2, 19), 300, index_type="uva")
        self.assertIsNone(self.bond._get_index_ratio(self.company_a, date(2024, 2, 19)))

    # ------------------------------------------------------------------
    # Collections
    # ------------------------------------------------------------------
    def test_collection(self):
        """Income 3,000; amortization 15,000, which writes off 6,200 of 62,000."""
        self._buy()
        self.assertTrue(self.first.is_unadjusted)
        self.assertEqual(self.first.estimated_amount, 12000)
        with self.assertRaisesRegex(UserError, "no CER"), self.env.cr.savepoint():
            self._collection()
        index = self._index(date(2024, 2, 26), 150)
        self.env.invalidate_all()
        self.assertFalse(self.first.is_unadjusted)
        self.assertEqual(self.first.estimated_amount, 18000)
        collection = self._collection()
        self.assertRecordValues(collection, [{
            "index_date": date(2024, 2, 26), "index_value": 150, "index_ratio": 1.5, "income_amount": 3000,
            "amortization_amount": 15000, "missing_holiday_years": "2024"}])
        collection.action_confirm()
        self.assertEqual(collection.line_ids.sale_result, 8800)
        self.assertEqual(self._pool(self.broker_account, self.bond).cost, 55800)
        self._assert_books()
        # A correction does not change what was registered.
        index.value = 180
        self.env.invalidate_all()
        self.assertEqual((collection.index_ratio, collection.net_amount, self.first.estimated_amount), (1.5, 18000, 18000))
        collection.action_cancel()
        self.assertEqual(self._pool(self.broker_account, self.bond).cost, 62000)
        self._assert_books()
        self.assertEqual(self._collection().index_ratio, 1.8)

    def test_draft_with_an_old_index(self):
        self._buy()
        index = self._index(date(2024, 2, 26), 150)
        collection = self._collection()
        collection.line_ids.income_amount = 2999
        self.assertFalse(collection.is_changed)
        index.value = 160
        self.env.invalidate_all()
        self.assertTrue(collection.is_changed)
        with self.assertRaisesRegex(UserError, "The index is not"):
            collection.action_confirm()
        collection.action_recalculate()
        self.assertEqual((collection.index_ratio, collection.income_amount), (1.6, 3200))
        # A holiday loaded later moves the date.
        self._holiday(2024, 3, 1)
        self.env.invalidate_all()
        self.assertTrue(collection.is_changed)
        with self.assertRaisesRegex(UserError, "no CER"):
            collection.action_confirm()
        index.unlink()
        self._index(date(2024, 2, 23), 140)
        collection.action_recalculate()
        self.assertEqual((collection.index_date, collection.index_ratio), (date(2024, 2, 23), 1.4))
        collection.action_confirm()
        self.assertEqual(collection.state, "confirmed")

    def test_amount_corrected_by_hand(self):
        self._buy()
        self._index(date(2024, 2, 26), 150)
        collection = self._collection()
        collection.line_ids.income_amount = 2990
        collection.action_confirm()
        self.assertEqual(collection.net_amount, 17990)
        self._assert_books()

    def test_collected_row_keeps_its_index_date(self):
        self._buy()
        self._index(date(2024, 2, 26), 150)
        self._collection().action_confirm()
        with self.assertRaisesRegex(UserError, "has a collection"):
            self.first.index_date = date(2024, 2, 1)
        self.second.index_date = date(2024, 8, 1)

    def test_due_date_of_the_calendar(self):
        self._buy()
        due = self.first._prepare_due_date()
        self.assertIn("plus CER", due["title"])
        self.assertIn("not loaded yet", due["lines"][-1])
        self._index(date(2024, 2, 26), 150)
        self.env.invalidate_all()
        due = self.first._prepare_due_date()
        self.assertNotIn("CER", due["title"])
        self.assertIn("18,000", due["title"])
        self.assertIn("3,000", due["lines"][1])

    # ------------------------------------------------------------------
    # Rules
    # ------------------------------------------------------------------
    def test_adjustment_is_fixed_at_amortized_cost(self):
        self.profile_a.measurement_method = "amortized_cost"
        with self.assertRaisesRegex(UserError, "no CER"), self.env.cr.savepoint():
            self._buy()
        self.bond.adjustment_index = False
        self._buy()
        with self.assertRaisesRegex(UserError, "operations at amortized cost"):
            self.bond.adjustment_index = "cer"

    def test_checks(self):
        foreign = self.env.ref("base.EUR")
        foreign.active = True
        with self.assertRaisesRegex(ValidationError, "company currency"):
            self._bond(ticker="FOR", currency_id=foreign.id, adjustment_index="cer", index_base_value=1)
        with self.assertRaisesRegex(ValidationError, "Only bonds"):
            self.instrument.adjustment_index = "cer"
        for record, vals in (
            (self.bond, {"index_lag_days": 61}), (self.bond, {"index_lag_days": -1}), (self.bond, {"index_base_value": -1}),
            (self.first, {"index_date": date(2024, 3, 12)}),
        ):
            with self.assertRaises(IntegrityError), \
                    mute_logger("odoo.sql_db"), self.env.cr.savepoint():
                record.write(vals)
                record.flush_recordset()

    def test_form_proposes_the_base(self):
        self._holiday(2023, 12, 25)
        self._index(date(2023, 8, 28), 90)
        form = Form(self.env["investment.instrument"], "investment_portfolio.investment_instrument_view_form")
        form.type_id = self.type_bond
        form.name = "New bond"
        form.issue_date = date(2023, 9, 11)
        form.adjustment_index = "cer"
        self.assertEqual((form.index_base_date, form.index_base_value), (date(2023, 8, 28), 90))

    def test_import_with_index_date(self):
        accountant = self.users["accountant"]
        wizard = self.env["investment.bond.import"].with_user(accountant).create({"instrument_id": self.bond.id})
        wizard.action_download_template()
        book = openpyxl.load_workbook(io.BytesIO(base64.b64decode(wizard.template_file)))
        self.assertEqual(book.worksheets[0].cell(1, 6).value, "Index date")

        def _load(width, index_date):
            sheet = openpyxl.Workbook()
            for row in (
                ("Payment date", "Record date", "Annual rate (%)", "Income", "Amortization", "Index date"),
                (date(2030, 1, 1), None, None, 1, 100, index_date),
            ):
                sheet.worksheets[0].append(row[:width])
            stream = io.BytesIO()
            sheet.save(stream)
            wizard.file = base64.b64encode(stream.getvalue())
            wizard.action_check()

        _load(6, date(2030, 1, 2))
        self.assertIn("cannot be after", wizard.line_ids.error)
        _load(5, None)
        self.assertFalse(wizard.line_ids.error)
        _load(6, date(2029, 12, 3))
        wizard.action_import()
        self.assertEqual(self.bond.payment_ids.index_date, date(2029, 12, 3))

    def test_index_dates_are_not_lost(self):
        """Neither with the generator, nor by a file with other date for a
        payment that is already collected."""
        self.second.index_date = date(2024, 8, 1)
        wizard = self.env["investment.bond.schedule"].create({
            "instrument_id": self.bond.id, "first_date": date(2024, 3, 11), "payment_count": 3, "nominal_rate": 4})
        wizard.action_generate()
        self.assertEqual(wizard.line_ids.mapped("index_date"), [False, date(2024, 8, 1), False])
        wizard.action_save()
        payments = self.bond.payment_ids.sorted("payment_date")
        self.assertEqual(payments.mapped("index_date"), [False, date(2024, 8, 1), False])
        self._buy()
        self._index(date(2024, 2, 26), 150)
        self._collection(payments[0]).action_confirm()

        def _rows(index_date):
            return [{
                "payment_date": item.payment_date, "income_amount": item.income_amount,
                "amortization_amount": item.amortization_amount,
                "index_date": index_date if item.payment_date == date(2024, 3, 11) else None,
            } for item in self.bond.payment_ids]

        for index_date in (None, date(2024, 2, 26)):
            self.bond._replace_schedule(_rows(index_date))
        with self.assertRaisesRegex(UserError, "must be the same"):
            self.bond._replace_schedule(_rows(date(2024, 2, 1)))

    def test_attacks(self):
        self._buy()
        self._index(date(2024, 2, 26), 150)
        operator = self.users["operator"]
        Collection = self.env["investment.bond.collection"].with_user(operator)
        for name in ("index_ratio", "index_value", "index_date"):
            value = date(2024, 1, 1) if name == "index_date" else 9
            with self.assertRaises(AccessError):
                Collection.create({"payment_id": self.first.id, name: value})
            created = Collection.with_context(**{"default_" + name: value}).create({"payment_id": self.first.id})
            self.assertEqual((created.index_ratio, created.index_value, created.index_date), (1.5, 150, date(2024, 2, 26)))
            with self.assertRaises(AccessError):
                created.write({name: value})
            created.unlink()
        Holiday = self.env["investment.holiday"]
        for role, user in {**self.users, "plain": self.plain_user}.items():
            for right in ("create", "write", "unlink"):
                self.assertEqual(Holiday.with_user(user).has_access(right), role in ("accountant", "admin"))
            self.assertEqual(Holiday.with_user(user).has_access("read"), role != "plain")
