import base64
import io
import zipfile
from datetime import date, timedelta

import openpyxl

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from ..models import investment_import_mixin as importer
from .common import InvestmentCommon


@tagged("post_install", "-at_install")
class TestOpeningImport(InvestmentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()
        cls.instrument.isin = "US0000000001"
        cls.local = cls.company_a.currency_id.name
        cls.accountant = cls.users["accountant"]

    def _wizard(self, content=None, user=None, **vals):
        if isinstance(content, list):
            content = self._xlsx(content)
        return self.env["investment.opening.import"].with_user(user or self.accountant).with_context(
            allowed_company_ids=self.company_a.ids).create({
                "date": self.day, "file": content and base64.b64encode(content), **vals})

    def _template(self):
        wizard = self._wizard()
        wizard.action_download_template()
        return openpyxl.load_workbook(io.BytesIO(base64.b64decode(wizard.template_file)))

    def _xlsx(self, rows):
        """Always over the real template."""
        book = self._template()
        for row in rows:
            book.worksheets[0].append(row)
        output = io.BytesIO()
        book.save(output)
        return output.getvalue()

    def _row(self, reference="CI-001", account="B-1", instrument="SHRD", day=None, quantity=100, currency=None,
             cost=1000, rate=None):
        return [reference, account, instrument, day, quantity, currency or self.local, cost, rate]

    def _import(self, rows, **vals):
        action = self._wizard(rows, **vals).action_import()
        return self.env["investment.operation"].search(action["domain"], order="id")

    def _error(self, row):
        wizard = self._wizard([row])
        wizard.action_check()
        self.assertEqual((wizard.row_count, wizard.error_count), (1, 1), row)
        with self.assertRaises(UserError):
            wizard.action_import()
        return wizard.line_ids.error

    # ------------------------------------------------------------------
    # Import
    # ------------------------------------------------------------------
    def test_import_with_entries(self):
        rows = [
            self._row(day=date(2020, 5, 4), quantity=3, cost=100),
            self._row("CI-002", "b-2", "us0000000001", None, 1000000, self.foreign.name, 1234.57, 950.123456),
        ]
        wizard = self._wizard(rows)
        wizard.action_check()
        self.assertFalse(self.env["investment.operation"].search_count([("company_id", "=", self.company_a.id)]))
        self.assertEqual((wizard.row_count, wizard.error_count), (2, 0))
        operations = self._import(rows)
        foreign_cost = self.company_a.currency_id.round(1234.57 * 950.123456)
        self.assertAlmostEqual(wizard.total_cost, 100 + foreign_cost, 2)
        self.assertRecordValues(operations, [
            {"state": "confirmed", "trade_date": self.day, "cost_amount": 100, "external_ref": "CI-001",
             "account_id": self.broker_account.id},
            {"state": "confirmed", "trade_date": self.day, "cost_amount": foreign_cost, "external_ref": "CI-002",
             "account_id": self.bank_account.id},
        ])
        self.assertEqual(operations.lot_ids.sorted("id").mapped("date"), [date(2020, 5, 4), self.day])
        self.assertEqual(operations.move_ids.mapped("date"), [self.day] * 2)
        self.assertEqual(set(operations.move_ids.mapped("state")), {"posted"})
        self.assertEqual(operations[1].ledger_ids.amount_currency, 1234.57)
        self._assert_books()
        position = self.env["investment.position.report"].search([("company_id", "=", self.company_a.id)])
        self.assertAlmostEqual(sum(position.mapped("cost")), 100 + foreign_cost, 2)

    def test_import_without_entries(self):
        operations = self._import([self._row()], without_entry=True)
        self.assertFalse(operations.move_ids)
        self.assertEqual(operations.cost_amount, 1000)
        self._assert_books()

    def test_exact_cost(self):
        """The unit price cannot give these costs with its decimals."""
        for index, (quantity, cost) in enumerate(((7777777, 1234567.89), (1000000, 0.01), (0.000003, 99.99), (3, 100))):
            instrument = self.instrument.copy({"ticker": "EX%s" % index})
            operation = self._import([self._row("EX-%s" % index, instrument=instrument.ticker, quantity=quantity, cost=cost)])
            self.assertEqual((operation.quantity, operation.cost_amount), (quantity, cost))
            self.assertAlmostEqual(operation.price, cost / quantity, 6)
        self._assert_books()

    def test_original_date_orders_fifo(self):
        self.instrument.cost_method = "fifo"
        self._import([
            self._row("NEW", day=date(2023, 1, 1), quantity=10, cost=200),
            self._row("OLD", day=date(2019, 1, 1), quantity=10, cost=100),
        ])
        self.assertEqual(self._operation("sell", 10, 30, days=1).cost_amount, 100)
        self._assert_books()

    def test_average(self):
        self._import([self._row("A", quantity=10, cost=200), self._row("B", quantity=10, cost=100)])
        self.assertEqual(self._operation("sell", 10, 30, days=1).cost_amount, 150)
        self._assert_books()

    def test_cancel_and_import_again(self):
        operation = self._import([self._row()])
        operation.with_user(self.accountant).action_cancel()
        self._assert_books()
        self.assertEqual(self._import([self._row()]).cost_amount, 1000)
        self._assert_books()

    def test_same_file_twice(self):
        self._import([self._row()])
        self.assertIn("already used", self._error(self._row()))
        self.assertEqual(self.env["investment.operation"].search_count([("external_ref", "=", "CI-001")]), 1)

    def test_all_or_nothing(self):
        rows = [self._row(), self._row("CI-002", instrument="NONE"), self._row("CI-003", quantity=-1)]
        wizard = self._wizard(rows)
        wizard.action_check()
        self.assertEqual({line.row: bool(line.error) for line in wizard.line_ids}, {3: True, 4: True})
        # Even if the browser says that there are no errors.
        wizard.write({"error_count": 0})
        wizard.line_ids.write({"error": False})
        with self.assertRaisesRegex(UserError, "row 3"):
            wizard.action_import()
        self.assertFalse(self.env["investment.operation"].search_count([("company_id", "=", self.company_a.id)]))

    def test_error_while_confirming(self):
        """What the check cannot see also cancels everything, with its row."""
        rows = [self._row(), self._row("CI-002")]
        Operation = type(self.env["investment.operation"])
        confirm = Operation._confirm

        def fail(operation):
            if operation.external_ref == "CI-002":
                raise UserError("Broken")
            return confirm(operation)

        self.patch(Operation, "_confirm", fail)
        # This one rolls back, as the request does.
        with self.assertRaises(UserError) as error:
            self._import(rows)
        self.assertIn("Row 3: Broken", str(error.exception))
        self.assertFalse(self.env["investment.operation"].search_count([("company_id", "=", self.company_a.id)]))

    # ------------------------------------------------------------------
    # Row errors
    # ------------------------------------------------------------------
    def test_row_errors(self):
        self._create_account(name="Same number", number="B-1", partner_id=self.plain_user.partner_id.id)
        self._create_account(self.data_b, name="Of B", number="ONLY-B")
        self.env["investment.instrument"].create([
            {"name": "Of B", "ticker": "ONLYB", "type_id": self.type_test.id, "company_id": self.company_b.id},
            {"name": "Old", "ticker": "OLD", "type_id": self.type_test.id, "active": False},
            {"name": "Twin", "ticker": "SHRD", "type_id": self.type_stock.id},
        ])
        good = {"account": "B-2", "instrument": "US0000000001"}
        for vals, message in (
            ({"account": "B-1"}, "several"),
            ({"account": "ONLY-B"}, "does not exist"),
            ({"instrument": "ONLYB"}, "does not exist"),
            ({"instrument": "OLD"}, "does not exist"),
            ({"instrument": "SHRD"}, "several"),
            ({"currency": "XXX"}, "does not exist"),
            ({"reference": None}, "Reference"),
            ({"reference": "   "}, "Reference"),
            ({"quantity": None}, "Quantity"),
            ({"quantity": 0}, "greater than zero"),
            ({"quantity": -5}, "greater than zero"),
            ({"quantity": 1e15}, "less than"),
            ({"quantity": 1.1234567}, "decimals"),
            ({"quantity": "100"}, "number"),
            ({"quantity": True}, "number"),
            ({"cost": 0.001}, "greater than zero"),
            ({"cost": "1.000,00"}, "number"),
            ({"cost": "=1+1"}, "formula"),
            ({"reference": "=HYPERLINK(1)"}, "formula"),
            ({"rate": 2}, "must be 1"),
            ({"currency": self.foreign.name}, "Enter the exchange rate"),
            ({"currency": self.foreign.name, "rate": -1}, "greater than zero"),
            ({"day": "01/02/2020"}, "date format"),
            ({"day": self.day + timedelta(days=1)}, "after the cut-off"),
        ):
            with self.subTest(vals=vals):
                self.assertIn(message, self._error(self._row(**{**good, **vals})))
        operations = self._import([self._row(account="Same number", instrument="US0000000001")])
        self.assertEqual(operations.account_id.name, "Same number")

    def test_repeated_reference_in_the_file(self):
        wizard = self._wizard([self._row(), self._row(), self._row(account="B-2")])
        wizard.action_check()
        self.assertEqual(wizard.error_count, 1)
        self.assertIn("repeated", wizard.line_ids.filtered("error").error)

    def test_configuration_errors_are_seen_in_the_check(self):
        self._operation("buy", 1, 10, days=5)
        self.assertIn("already has an operation", self._error(self._row()))
        self.assertFalse(self._wizard([self._row(account="B-2")]).action_check() is None)
        self.company_a.fiscalyear_lock_date = self.day
        self.assertIn("locked", self._error(self._row(account="B-2")))
        self.company_a.fiscalyear_lock_date = False
        self.profile_a.opening_account_id = False
        self.assertIn("counterpart", self._error(self._row(account="B-2")))
        self.type_test.with_company(self.company_a).product_id = False
        other = self.instrument.copy({"ticker": "NOPROD"})
        self.assertIn("counterpart", self._error(self._row(instrument=other.ticker)))
        wizard = self._wizard([self._row(instrument=other.ticker)], without_entry=True)
        wizard.action_check()
        self.assertIn("no product", wizard.line_ids.error)

    def test_future_cut_off(self):
        with self.assertRaises(UserError):
            self._wizard([self._row()], date=fields.Date.today() + timedelta(days=2)).action_check()

    # ------------------------------------------------------------------
    # File
    # ------------------------------------------------------------------
    def _edit_zip(self, content, change):
        output = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(content)) as source, zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
            files = {name: source.read(name) for name in source.namelist()}
            change(files)
            for name, data in files.items():
                target.writestr(name, data)
        return output.getvalue()

    def test_bad_files(self):
        good = self._xlsx([self._row()])

        def entity(files, encoding="utf-8"):
            text = files["xl/worksheets/sheet1.xml"].decode()
            text = text[text.index("<worksheet"):]
            files["xl/worksheets/sheet1.xml"] = (
                '<?xml version="1.0" encoding="%s"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>' % encoding
                + text).encode(encoding)

        cases = {
            "empty": b"", "text": b"Reference;Account", "xls": b"\xd0\xcf\x11\xe0" + b"0" * 600,
            "cut": good[:len(good) // 2],
            "zip": self._edit_zip(good, lambda files: files.pop("xl/workbook.xml")),
            "macro": self._edit_zip(good, lambda files: files.update({"xl/vbaProject.bin": b"x"})),
            "entity": self._edit_zip(good, entity),
            "entity16": self._edit_zip(good, lambda files: entity(files, "utf-16")),
            "damaged": self._edit_zip(good, lambda files: files.update({"xl/worksheets/sheet1.xml": b"<worksheet"})),
            "bomb": self._edit_zip(good, lambda files: files.update({"xl/x.bin": b"0" * (importer.MAX_CONTENT_SIZE + 1)})),
            "large": good + b"0" * importer.MAX_FILE_SIZE,
        }
        for name, content in cases.items():
            with self.subTest(name=name):
                wizard = self._wizard(content)
                for method in (wizard.action_check, wizard.action_import):
                    with self.assertRaises(UserError):
                        method()

    def test_other_columns_and_too_many_rows(self):
        book = openpyxl.Workbook()
        book.active.append(["Cuenta", "Referencia"])
        book.active.append(self._row())
        output = io.BytesIO()
        book.save(output)
        with self.assertRaisesRegex(UserError, "columns"):
            self._wizard(output.getvalue()).action_check()
        # Without headers, the values could be read in the wrong column.
        book = openpyxl.Workbook()
        book.active.append([])
        book.active["A2"] = "x"
        for index, value in enumerate(self._row(), start=1):
            book.active.cell(row=2, column=index, value=value)
        output = io.BytesIO()
        book.save(output)
        with self.assertRaisesRegex(UserError, "columns"):
            self._wizard(output.getvalue()).action_check()
        with self.assertRaisesRegex(UserError, "no rows"):
            self._wizard(self._xlsx([])).action_check()
        self.patch(type(self.env["investment.opening.import"]), "_max_rows", 2)
        self._wizard([self._row("%s" % index) for index in range(2)]).action_check()
        with self.assertRaisesRegex(UserError, "too many"):
            self._wizard([self._row("%s" % index) for index in range(3)]).action_check()

    def test_template(self):
        self.instrument.name = "=1+1"
        book = self._template()
        self.assertEqual(len(book.worksheets), 2)
        self.assertEqual(self._wizard().action_download_template()["target"], "self")
        cells = [cell for row in book.worksheets[1].iter_rows() for cell in row if cell.value == "=1+1"]
        self.assertTrue(cells)
        self.assertEqual({(cell.data_type, cell.number_format) for cell in cells}, {("s", "@")})
        # A template in another language is valid too.
        self.env["res.lang"]._activate_lang("es_AR")
        wizard = self._wizard().with_context(lang="es_AR")
        wizard.action_download_template()
        self.assertIn(
            tuple(cell.value.lower() for cell in openpyxl.load_workbook(
                io.BytesIO(base64.b64decode(wizard.template_file))).worksheets[0][1]),
            self._wizard()._get_valid_headers())

    # ------------------------------------------------------------------
    # Rights and form
    # ------------------------------------------------------------------
    def test_script_in_the_file(self):
        script = "<script>alert(1)</script>"
        self.assertIn(script, self._error(self._row(account=script)))
        operation = self._import([self._row(script)])
        self.assertEqual(operation.external_ref, script)
        self.env.flush_all()
        messages = operation.message_ids | operation.move_ids.message_ids
        self.assertTrue(messages)
        self.assertFalse([body for body in messages.mapped("body") if "<script" in body])

    def test_access(self):
        for model in ("investment.opening.import", "investment.opening.import.line"):
            for role, user in [*self.users.items(), ("plain", self.plain_user)]:
                for operation in ("read", "create", "write", "unlink"):
                    self.assertEqual(
                        self.env[model].with_user(user).has_access(operation), role in ("accountant", "admin"),
                        "%s: %s on %s" % (role, operation, model))

    def test_only_accountants(self):
        content = self._xlsx([self._row()])
        wizard = self._wizard(content)
        for user in (self.users["reader"], self.users["operator"], self.plain_user):
            with self.assertRaises(AccessError):
                self._wizard(content, user=user)
            for method in ("action_check", "action_import", "action_download_template"):
                with self.assertRaises(AccessError):
                    getattr(wizard.with_user(user), method)()
        # Nor the file of another accountant.
        with self.assertRaises(AccessError):
            wizard.with_user(self.users["admin"]).action_import()

    def test_only_the_active_company(self):
        account_b = self._create_account(self.data_b, name="Of B", number="ONLY-B")
        self.accountant.company_ids = self.company_a | self.company_b
        self.assertIn("does not exist", self._error(self._row(account=account_b.number)))

    def test_exact_cost_only_in_openings(self):
        for vals in ({"opening_cost": 5}, {"acquisition_date": self.day}):
            with self.assertRaises(UserError):
                self._operation("buy", 1, 10, **vals)
        with self.assertRaises(UserError):
            self._operation("opening", 1, opening_cost=5, acquisition_date=self.day + timedelta(days=1))
        with self.assertRaises(UserError):
            self._operation("opening", 1, 10, opening_cost=-5)
        operation = self._operation("opening", 3, 999, opening_cost=100)
        self.assertEqual((operation.cost_amount, operation.price), (100, 33.333333))
        with self.assertRaises(UserError):
            operation.opening_cost = 1
