import base64
import io
from datetime import date

import openpyxl
from psycopg2 import IntegrityError

from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command
from odoo.tests import Form, tagged
from odoo.tools import mute_logger

from .common import BondCommon


@tagged("post_install", "-at_install")
class TestBondSchedule(BondCommon):

    def _generator(self, bond, **vals):
        wizard = self.env["investment.bond.schedule"].create({
            "instrument_id": bond.id, "first_date": date(2024, 7, 1), "payment_count": 4, "nominal_rate": 6, **vals})
        wizard.action_generate()
        return wizard

    def _rows(self, records):
        return [(row.payment_date, row.income_amount, row.amortization_amount) for row in records]

    # ------------------------------------------------------------------
    # By hand
    # ------------------------------------------------------------------
    def test_by_hand_in_the_form(self):
        with Form(self.env["investment.instrument"]) as form:
            form.name, form.type_id = "By hand", self.type_bond
            form.maturity_date = date(2030, 1, 1)
        bond = form.record
        self.assertEqual((bond.maturity_date, bond.is_schedule_complete), (date(2030, 1, 1), False))
        with Form(bond) as form:
            for day, amount in ((date(2025, 1, 1), 60), (date(2026, 1, 1), 40)):
                with form.payment_ids.new() as line:
                    line.payment_date, line.income_amount, line.amortization_amount = day, 1, amount
            self.assertEqual(form.maturity_date, date(2026, 1, 1))
        self.assertTrue(bond.is_schedule_complete)
        self.assertEqual(bond.payment_ids.mapped("residual_after"), [40, 0])

    def test_b_19_more_than_100(self):
        with self.assertRaisesRegex(ValidationError, "add up to 110"), self.env.cr.savepoint():
            self._bond([(date(2025, 1, 1), 0, 50), (date(2026, 1, 1), 0, 60)], "OVER")
        # Two rows changed at once: only the result counts.
        bond = self._bond([(date(2025, 1, 1), 0, 50), (date(2026, 1, 1), 0, 50)])
        first, second = bond.payment_ids
        bond.payment_ids = [
            Command.update(first.id, {"amortization_amount": 70}), Command.update(second.id, {"amortization_amount": 30})]
        self.assertTrue(bond.is_schedule_complete)

    def test_wrong_rows(self):
        bond = self._amortizing()
        for vals in ({"income_amount": -1, "amortization_amount": 5}, {"income_amount": 0},
                     {"income_amount": 1, "payment_date": date(2024, 7, 1)},
                     {"income_amount": 1, "record_date": date(2030, 1, 1)}):
            with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"), self.env.cr.savepoint():
                self.env["investment.bond.payment"].create({
                    "instrument_id": bond.id, "payment_date": date(2024, 9, 1), **vals})
        with self.assertRaisesRegex(ValidationError, "after the issue date"), self.env.cr.savepoint():
            self.env["investment.bond.payment"].create({
                "instrument_id": bond.id, "payment_date": date(2023, 7, 1), "income_amount": 1})
        with self.assertRaisesRegex(ValidationError, "last payment"), self.env.cr.savepoint():
            bond.maturity_date = date(2040, 1, 1)
        with self.assertRaisesRegex(ValidationError, "Only bonds"), self.env.cr.savepoint():
            self.env["investment.bond.payment"].create({
                "instrument_id": self.instrument.id, "payment_date": date(2024, 9, 1), "income_amount": 1})

    def test_history(self):
        bond = self._amortizing()
        self.assertIn("income 2.400000, amortization 20.000000", bond.message_ids[:1].body)
        bond.payment_ids[1].income_amount = 2.5
        self.assertIn("2.4 → 2.5", bond.message_ids[:1].body)
        count = len(bond.message_ids)
        bond.payment_ids[1].income_amount = 2.5
        self.assertEqual(len(bond.message_ids), count)
        bond.payment_ids[1].with_context(tracking_disable=True, mail_notrack=True).unlink()
        self.assertIn("Payments removed", bond.message_ids[:1].body)

    # ------------------------------------------------------------------
    # Generator
    # ------------------------------------------------------------------
    def test_generate_at_maturity(self):
        bond = self._bond(issue_date=date(2024, 1, 1))
        wizard = self._generator(bond)
        expected = [(date(2024, 7, 1), 3, 0), (date(2025, 1, 1), 3, 0), (date(2025, 7, 1), 3, 0), (date(2026, 1, 1), 3, 100)]
        self.assertEqual(self._rows(wizard.line_ids), expected)
        self.assertFalse(bond.payment_ids)
        wizard.action_save()
        self.assertEqual(self._rows(bond.payment_ids), expected)
        self.assertTrue(bond.is_schedule_complete)

    def test_generate_installments(self):
        """Interest over the capital left, and the last one takes the rounding."""
        wizard = self._generator(
            self._bond(issue_date=date(2024, 1, 1)), amortization_type="installments", installment_count=3)
        self.assertEqual(wizard.line_ids.mapped("amortization_amount"), [0, 33.333333, 33.333333, 33.333334])
        self.assertEqual(wizard.line_ids.mapped("income_amount"), [3, 3, 2, 1])
        self.assertAlmostEqual(wizard.total_amortization, 100, 6)

    def test_generate_with_actual_days(self):
        bond = self._bond(issue_date=date(2024, 1, 1), day_base="act_365")
        wizard = self._generator(bond, payment_count=2)
        self.assertEqual(wizard.line_ids.mapped("income_amount"), [round(6 * 182 / 365, 6), round(6 * 184 / 365, 6)])
        bond.day_base = "act_360"
        wizard.action_generate()
        self.assertEqual(wizard.line_ids.mapped("income_amount"), [round(6 * 182 / 360, 6), round(6 * 184 / 360, 6)])

    def test_generate_from_the_end_of_the_month(self):
        wizard = self._generator(self._bond(), first_date=date(2024, 8, 31))
        self.assertEqual(wizard.line_ids.mapped("payment_date"), [
            date(2024, 8, 31), date(2025, 2, 28), date(2025, 8, 31), date(2026, 2, 28)])
        self.assertEqual(wizard.line_ids.mapped("income_amount"), [3, 3, 3, 3])

    def test_generate_irregular_first_period(self):
        wizard = self._generator(self._bond(issue_date=date(2024, 3, 16)), payment_count=2)
        # 105 days of 360.
        self.assertEqual(wizard.line_ids.mapped("income_amount"), [1.75, 3])

    def test_generate_zero_coupon(self):
        wizard = self._generator(self._bond(issue_date=date(2024, 1, 1)), payment_count=1, nominal_rate=0)
        self.assertEqual(self._rows(wizard.line_ids), [(date(2024, 7, 1), 0, 100)])

    def test_step_up_rate(self):
        """The rate changes over time: rows corrected and income again."""
        wizard = self._generator(self._bond(issue_date=date(2024, 1, 1)))
        wizard.line_ids[2:].nominal_rate = 8
        wizard.line_ids[1].amortization_amount = 50
        wizard.line_ids[3].amortization_amount = 50
        wizard.action_recalculate()
        self.assertEqual(wizard.line_ids.mapped("income_amount"), [3, 3, 2, 2])

    def test_generate_replaces_or_nothing(self):
        bond = self._amortizing()
        before = self._rows(bond.payment_ids)
        wizard = self._generator(bond)
        self.assertEqual(wizard.current_count, 3)
        wizard.line_ids[3].amortization_amount = 90
        with self.assertRaisesRegex(UserError, "add up to 90"), self.env.cr.savepoint():
            wizard.action_save()
        self.assertEqual(self._rows(bond.payment_ids), before)
        wizard.line_ids[3].amortization_amount = 100
        wizard.action_save()
        self.assertEqual(len(bond.payment_ids), 4)
        self.assertEqual(bond.maturity_date, date(2026, 1, 1))

    def test_generator_limits(self):
        bond = self._bond(issue_date=date(2024, 1, 1))
        for vals in ({"payment_count": 0}, {"payment_count": 601}, {"nominal_rate": -1}):
            with self.assertRaises(ValidationError), self.env.cr.savepoint():
                self._generator(bond, **vals)
        for vals in ({"installment_count": 5}, {"installment_count": 0}):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                self._generator(bond, amortization_type="installments", **vals)
        with self.assertRaisesRegex(UserError, "after the issue date"), self.env.cr.savepoint():
            self._generator(bond, first_date=date(2024, 1, 1))

    # ------------------------------------------------------------------
    # Spreadsheet
    # ------------------------------------------------------------------
    def _import(self, bond, rows):
        wizard = self.env["investment.bond.import"].with_user(self.users["accountant"]).create({"instrument_id": bond.id})
        wizard.action_download_template()
        book = openpyxl.load_workbook(io.BytesIO(base64.b64decode(wizard.template_file)))
        for row in rows:
            book.worksheets[0].append(row)
        output = io.BytesIO()
        book.save(output)
        wizard.file = base64.b64encode(output.getvalue())
        return wizard

    def test_import(self):
        bond = self._amortizing()
        wizard = self._import(bond, [
            [date(2025, 1, 1), date(2024, 12, 27), 6, 3, 0], [date(2025, 7, 1), None, 6, 3, None],
            [date(2026, 1, 1), None, None, None, 100]])
        wizard.action_check()
        self.assertEqual((wizard.row_count, wizard.error_count), (3, 0), wizard.line_ids.mapped("error"))
        self.assertEqual(len(bond.payment_ids), 3)
        self.assertEqual(bond.payment_ids[0].payment_date, date(2024, 1, 1))
        wizard.action_import()
        self.assertEqual(self._rows(bond.payment_ids), [
            (date(2025, 1, 1), 3, 0), (date(2025, 7, 1), 3, 0), (date(2026, 1, 1), 0, 100)])
        self.assertEqual(bond.payment_ids[0].record_date, date(2024, 12, 27))

    def test_import_errors(self):
        bond = self._amortizing()
        before = self._rows(bond.payment_ids)
        good = [date(2026, 1, 1), None, 6, 3, 100]
        for bad, message in (
            ([date(2026, 1, 1), None, 6, 3, 0], "repeated"), ([date(2023, 1, 1), None, 6, 3, 0], "issue date"),
            ([date(2025, 1, 1), date(2025, 2, 1), 6, 3, 0], "record date"), ([date(2025, 1, 1), None, 6, 0, 0], "Enter an income"),
            ([date(2025, 1, 1), None, 6, -3, 0], "greater than zero"), ([date(2025, 1, 1), None, 6, "x", 0], "number"),
            ([date(2025, 1, 1), None, 6, True, 0], "number"), ([None, None, 6, 3, 0], "date format"),
            ([date(2025, 1, 1), None, 6, 3, 10], "add up to 110"),
        ):
            with self.subTest(message=message):
                wizard = self._import(bond, [good, bad])
                wizard.action_check()
                self.assertEqual(wizard.error_count, 1)
                self.assertRegex(wizard.line_ids.error, message)
                with self.assertRaises(UserError), self.env.cr.savepoint():
                    wizard.action_import()
        self.assertEqual(self._rows(bond.payment_ids), before)
