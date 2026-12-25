import base64
import binascii
import io
import logging
import zipfile
from datetime import date, datetime

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_round

from .investment_cost_pool import QUANTITY_PRECISION

_logger = logging.getLogger(__name__)

MAX_FILE_SIZE = 5 * 1024 * 1024
MAX_CONTENT_SIZE = 50 * 1024 * 1024
# Each row posts its own entry: many more would exceed the time limits of a
# request (60 seconds of CPU, 120 in total, by default).
MAX_ROWS = 500
MAX_NUMBER = 1e12
# Columns of the file, in order, and their width in the template.
COLUMNS = [
    ("reference", 14), ("account", 18), ("instrument", 26), ("acquisition_date", 22),
    ("quantity", 16), ("currency", 10), ("cost", 18), ("rate", 28),
]


class InvestmentOpeningImport(models.TransientModel):
    """Opening balances from a spreadsheet: all the rows or none.

    The file is read again on import. What the check left in the wizard is
    only shown: it could be changed from the browser.
    """

    _name = "investment.opening.import"
    _description = "Investment opening balance import"

    company_id = fields.Many2one("res.company", compute="_compute_company_id")
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    date = fields.Date(
        string="Cut-off date", required=True, default=fields.Date.context_today,
        help="Date of all the operations and their entries. The original purchase date is kept in the lots.",
    )
    without_entry = fields.Boolean(
        string="Without journal entry",
        help="Use it when the balance is already in the opening entry of the accounting.",
    )
    file = fields.Binary(attachment=False)
    filename = fields.Char(string="File name")
    template_file = fields.Binary(string="Template", attachment=False, readonly=True)
    is_checked = fields.Boolean(string="Checked", readonly=True)
    row_count = fields.Integer(string="Rows", readonly=True)
    error_count = fields.Integer(string="Rows with errors", readonly=True)
    total_cost = fields.Monetary(string="Total cost", currency_field="company_currency_id", readonly=True)
    line_ids = fields.One2many("investment.opening.import.line", "import_id", string="Lines", readonly=True)

    @api.depends_context("company")
    def _compute_company_id(self):
        self.company_id = self.env.company

    @api.onchange("date", "without_entry", "file")
    def _onchange_values(self):
        self.is_checked = False

    # ------------------------------------------------------------------
    # Buttons
    # ------------------------------------------------------------------
    def action_download_template(self):
        self.ensure_one()
        self._check_import_access()
        self.template_file = base64.b64encode(self._build_template())
        name = _("Investment opening balances")
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{self._name}/{self.id}/template_file/{name}.xlsx?download=true",
            # Same tab: browsers may block a new one. The page stays open.
            "target": "self",
        }

    def action_check(self):
        """Show what would be imported, or every row with an error."""
        self.ensure_one()
        self._check_import_access()
        rows = self._get_rows()
        errors = [row for row in rows if row["error"]]
        self.line_ids.unlink()
        self.write({
            "is_checked": True,
            "row_count": len(rows),
            "error_count": len(errors),
            "total_cost": sum(row["company_cost"] for row in rows),
            "line_ids": [fields.Command.create(row) for row in errors or rows],
        })
        return {
            "type": "ir.actions.act_window", "name": _("Import opening balances"), "res_model": self._name,
            "res_id": self.id, "view_mode": "form", "target": "new", "context": {"dialog_size": "extra-large"},
        }

    def action_import(self):
        self.ensure_one()
        self._check_import_access()
        rows = self._get_rows()
        errors = [row for row in rows if row["error"]]
        if errors:
            raise UserError(_(
                "Nothing was imported: %(count)s rows have errors. The first one is row %(row)s: %(error)s",
                count=len(errors), row=errors[0]["row"], error=errors[0]["error"],
            ))
        operations = self.env["investment.operation"].create([self._prepare_operation_vals(row) for row in rows])
        for row, operation in zip(rows, operations):
            try:
                operation.action_confirm()
            except UserError as error:
                # Raised again, so nothing is saved.
                raise UserError(_("Row %(row)s: %(error)s Nothing was imported.", row=row["row"], error=error)) from error
        return {
            "type": "ir.actions.act_window", "name": _("Imported opening balances"),
            "res_model": "investment.operation", "view_mode": "list,form",
            "domain": [("id", "in", operations.ids)], "context": {"create": False},
        }

    def _check_import_access(self):
        self.check_access("write")
        self.env["investment.operation"].check_access("create")

    # ------------------------------------------------------------------
    # File
    # ------------------------------------------------------------------
    def _get_columns(self):
        """Columns of the file, in order: (key, label, width)."""
        labels = [
            _("Reference"),
            _("Account number"),
            _("Instrument (ticker or ISIN)"),
            _("Original purchase date"),
            _("Quantity"),
            _("Currency"),
            _("Total cost"),
            _("Exchange rate of the purchase"),
        ]
        return [(key, label, width) for (key, width), label in zip(COLUMNS, labels)]

    def _get_valid_headers(self):
        """The template can be in any of the languages installed."""
        codes = {"en_US", *(code for code, _name in self.env["res.lang"].get_installed())}
        return {
            tuple(label.strip().lower() for _key, label, _width in self.with_context(lang=code)._get_columns())
            for code in codes
        }

    def _read_file(self):
        """Rows of the first sheet, without blank ones: [(number, cells)].

        The file is not trusted: real type, size once unzipped, no macros, no
        formulas and no XML entities.
        """
        # In some requests the client asks for the size instead of the content.
        content = self.with_context(bin_size=False).file or b""
        if not content:
            raise UserError(_("Choose the file to import."))
        if len(content) > MAX_FILE_SIZE * 4 / 3 + 4:
            raise UserError(_("The file is too large: the limit is %(size)s MB.", size=MAX_FILE_SIZE // 1024 ** 2))
        try:
            content = base64.b64decode(content, validate=True)
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                members = archive.infolist()
                if sum(member.file_size for member in members) > MAX_CONTENT_SIZE:
                    raise UserError(_("The content of the file is too large."))
                names = {member.filename for member in members}
                if "xl/workbook.xml" not in names or any("vbaproject" in name.lower() for name in names):
                    raise UserError(_("Only .xlsx files without macros are accepted."))
                for name in names:
                    # Every part, whatever its name is. Null bytes out, to see
                    # the entities in UTF-16 too.
                    text = archive.read(name).replace(b"\0", b"")
                    if b"<!DOCTYPE" in text or b"<!ENTITY" in text:
                        raise UserError(_("Only .xlsx files without macros are accepted."))
            return self._read_sheet(content)
        except UserError:
            raise
        except (binascii.Error, zipfile.BadZipFile) as error:
            raise UserError(_("Only .xlsx files without macros are accepted.")) from error
        except Exception as error:  # noqa: BLE001, a damaged file can fail anywhere in the library
            _logger.info("Investment opening import: unreadable file, user %s (%s)", self.env.uid, type(error).__name__)
            raise UserError(_("The file cannot be read. Download the template and fill it in again.")) from error

    def _read_sheet(self, content):
        import openpyxl  # noqa: PLC0415, slow and only needed here

        size = len(self._get_columns())
        book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
        try:
            sheet = book.worksheets[0]
            # The size the file declares may be wrong.
            sheet.reset_dimensions()
            rows = []
            for number, cells in enumerate(sheet.iter_rows(), start=1):
                cells = list(cells)
                if number == 1:
                    header = tuple(str(cell.value or "").strip().lower() for cell in cells[:size])
                    if header not in self._get_valid_headers():
                        raise UserError(_("The columns are not the ones of the template."))
                    continue
                if all(cell.value is None or not str(cell.value).strip() for cell in cells):
                    continue
                if not rows and number > MAX_ROWS + 1 or len(rows) >= MAX_ROWS:
                    raise UserError(_("The file has too many rows: the limit is %(limit)s.", limit=MAX_ROWS))
                rows.append((number, [(cell.value, cell.data_type) for cell in cells]))
        finally:
            book.close()
        if not rows:
            raise UserError(_("The file has no rows."))
        return rows

    # ------------------------------------------------------------------
    # Rows
    # ------------------------------------------------------------------
    def _get_rows(self):
        """Values of each row and its error, if any."""
        if not self.date or self.date > fields.Date.context_today(self):
            raise UserError(_("The cut-off date cannot be in the future."))
        data = self._get_master_data()
        rows, seen = [], set()
        for number, cells in self._read_file():
            row = {"row": number, "error": False, "company_cost": 0.0}
            try:
                row.update(self._parse_row(cells, data))
                key = (row["account_id"], row["reference"])
                if key in seen:
                    raise UserError(_("The reference %(reference)s is repeated in the file.", reference=row["reference"]))
                seen.add(key)
                if key in data["used"]:
                    raise UserError(_(
                        "The reference %(reference)s was already used in the account.", reference=row["reference"]))
                row["company_cost"] = self._check_row(row, data)
            except UserError as error:
                row["error"] = str(error)
            rows.append(row)
        return rows

    def _get_master_data(self):
        """Active records of the company, by the texts that identify them."""
        company = self.env.company
        data = {"account": {}, "instrument": {}, "currency": {}, "checked": {}}

        def _add(kind, text, record):
            if text and text.strip():
                key = text.strip().lower()
                data[kind][key] = data[kind].get(key, record) | record

        accounts = self.env["investment.account"].search([("company_id", "=", company.id)])
        for account in accounts:
            _add("account", account.number, account)
            _add("account", account.name, account)
        for instrument in self.env["investment.instrument"].search([("company_id", "in", (False, company.id))]):
            _add("instrument", instrument.ticker, instrument)
            _add("instrument", instrument.isin, instrument)
        for currency in self.env["res.currency"].search([]):
            _add("currency", currency.name, currency)
        data["used"] = {
            (operation.account_id.id, operation.external_ref)
            for operation in self.env["investment.operation"].search([
                ("account_id", "in", accounts.ids), ("external_ref", "!=", False), ("state", "!=", "cancelled")])
        }
        return data

    def _parse_row(self, cells, data):
        columns = self._get_columns()
        values = {}
        for index, (key, label, _width) in enumerate(columns):
            value, data_type = cells[index] if index < len(cells) else (None, "n")
            if data_type == "f":
                raise UserError(_("%(column)s has a formula. Paste its value.", column=label))
            if data_type == "e":
                raise UserError(_("%(column)s has an error.", column=label))
            if isinstance(value, str):
                value = value.strip() or None
            if key in ("quantity", "cost", "rate"):
                value = self._parse_number(value, label, required=key != "rate")
            elif key == "acquisition_date":
                value = self._parse_date(value, label)
            else:
                value = self._parse_text(value, label)
            values[key] = value
        found = {
            key: self._find_record(data[key], values[key], label)
            for key, label, _width in columns if key in ("account", "instrument", "currency")
        }
        currency, rate = found["currency"], values["rate"]
        if currency == self.env.company.currency_id:
            if rate not in (None, 1):
                raise UserError(_("The exchange rate of the company currency must be 1."))
            rate = 1.0
        elif rate is None:
            raise UserError(_("Enter the exchange rate of the purchase: it is never completed with the current one."))
        quantity = float_round(values["quantity"], precision_digits=6)
        if abs(quantity - values["quantity"]) > 1e-9 * max(1, values["quantity"]):
            raise UserError(_("The quantity has more than 6 decimals."))
        return {
            "reference": values["reference"],
            "account_id": found["account"].id,
            "instrument_id": found["instrument"].id,
            "currency_id": currency.id,
            "acquisition_date": values["acquisition_date"] or self.date,
            "quantity": quantity,
            "cost": currency.round(values["cost"]),
            "rate": float_round(rate, precision_digits=6),
        }

    def _parse_text(self, value, label):
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if value is None or isinstance(value, (bool, float, date)):
            raise UserError(_("%(column)s is missing or is not a text.", column=label))
        return str(value)

    def _parse_number(self, value, label, required):
        if value is None and not required:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise UserError(_("%(column)s must be a number.", column=label))
        if not 0 < value < MAX_NUMBER:
            raise UserError(_("%(column)s must be greater than zero and less than %(limit)s.",
                              column=label, limit=f"{MAX_NUMBER:.0f}"))
        return float(value)

    def _parse_date(self, value, label):
        if value is None:
            return None
        if not isinstance(value, date):
            raise UserError(_("%(column)s must be a cell with date format.", column=label))
        value = value.date() if isinstance(value, datetime) else value
        if value > self.date:
            raise UserError(_("%(column)s cannot be after the cut-off date.", column=label))
        return value

    def _find_record(self, records, text, label):
        record = records.get(text.lower())
        if not record:
            raise UserError(_("%(column)s: %(value)s does not exist in this company, or is archived.",
                              column=label, value=text))
        if len(record) > 1:
            raise UserError(_(
                "%(column)s: %(value)s matches several records. Use the name of the account or the ISIN of the instrument.",
                column=label, value=text))
        return record

    def _prepare_operation_vals(self, row):
        return {
            "operation_type": "opening",
            "account_id": row["account_id"],
            "instrument_id": row["instrument_id"],
            "trade_date": self.date,
            "acquisition_date": row["acquisition_date"],
            "quantity": row["quantity"],
            "opening_cost": row["cost"],
            "currency_id": row["currency_id"],
            "rate": row["rate"],
            "external_ref": row["reference"],
            "opening_without_entry": self.without_entry,
        }

    def _check_row(self, row, data):
        """Checks of the confirmation, without saving anything.

        :return: cost in company currency
        """
        operation = self.env["investment.operation"].new(self._prepare_operation_vals(row))
        operation._set_amounts()
        instrument, account = operation.instrument_id._origin, operation.account_id._origin
        profile = instrument._get_effective_parameter("profile_id", self.env.company)[0]
        operation._validate_operation(profile)
        key = (account, instrument)
        if key not in data["checked"]:
            try:
                # sudo: as in the confirmation, users only read the pools.
                pool = self.env["investment.cost.pool"].sudo()._find(self.env.company, instrument, account)
                operation._check_chronology(pool)
                pool._get_asset_account(self.env.company, instrument)
                data["checked"][key] = False
            except UserError as error:
                data["checked"][key] = str(error)
        if data["checked"][key]:
            raise UserError(data["checked"][key])
        return operation.gross_company_amount

    # ------------------------------------------------------------------
    # Template
    # ------------------------------------------------------------------
    def _build_template(self):
        import xlsxwriter  # noqa: PLC0415, only needed here

        output = io.BytesIO()
        book = xlsxwriter.Workbook(output, {"in_memory": True})
        title = book.add_format({"bold": True, "bg_color": "#E7E6E6"})
        # Text cells, also when they start as a formula.
        text = book.add_format({"num_format": "@"})
        formats = {
            "acquisition_date": book.add_format({"num_format": "dd/mm/yyyy"}),
            "quantity": book.add_format({"num_format": "#,##0.######"}),
            "cost": book.add_format({"num_format": "#,##0.00"}),
            "rate": book.add_format({"num_format": "#,##0.00####"}),
        }
        sheet = book.add_worksheet(_("Opening balances")[:31])
        sheet.freeze_panes(1, 0)
        for index, (key, label, width) in enumerate(self._get_columns()):
            sheet.set_column(index, index, width, formats.get(key, text))
            sheet.write_string(0, index, label, title)

        guide = book.add_worksheet(_("Instructions")[:31])
        guide.set_column(0, 3, 32)
        lines = [
            _("One row for each purchase still held, or one for each instrument if there is no detail."),
            _("Reference: a text of your own, such as CI-001. It cannot be repeated in the account."),
            _("Account number: or the name of the account, if two institutions have the same number."),
            _("Original purchase date: optional. It sets the order of FIFO. If empty, the cut-off date is used."),
            _("Total cost: in the currency of the row, without charges nor VAT."),
            _("Exchange rate: only for currencies other than the one of the company, at the purchase date."),
            _("Values only, without formulas."),
        ]
        row = 0
        for line in lines:
            guide.write_string(row, 0, line)
            row += 1
        company = self.env.company
        accounts = self.env["investment.account"].search([("company_id", "=", company.id)])
        instruments = self.env["investment.instrument"].search([("company_id", "in", (False, company.id))])
        currencies = self.env["res.currency"].search([])
        for headers, values in (
            ((_("Account number"), _("Account"), _("Institution")),
             [(account.number, account.name, account.partner_id.name) for account in accounts]),
            ((_("Ticker"), _("ISIN"), _("Instrument"), _("Instrument type")),
             [(item.ticker, item.isin, item.name, item.type_id.name) for item in instruments]),
            ((_("Currency"),), [(currency.name,) for currency in currencies]),
        ):
            row += 1
            for index, header in enumerate(headers):
                guide.write_string(row, index, header, title)
            row += 1
            for record in values:
                for index, value in enumerate(record):
                    guide.write_string(row, index, value or "", text)
                row += 1
        book.close()
        return output.getvalue()


class InvestmentOpeningImportLine(models.TransientModel):
    """Result of the check, only to show it."""

    _name = "investment.opening.import.line"
    _description = "Investment opening balance import line"
    _order = "row, id"

    import_id = fields.Many2one("investment.opening.import", required=True, index=True, ondelete="cascade")
    row = fields.Integer()
    reference = fields.Char()
    account_id = fields.Many2one("investment.account")
    instrument_id = fields.Many2one("investment.instrument")
    acquisition_date = fields.Date(string="Original purchase date")
    quantity = fields.Float(digits=QUANTITY_PRECISION)
    currency_id = fields.Many2one("res.currency")
    cost = fields.Monetary(string="Total cost")
    rate = fields.Float(string="Exchange rate", digits=(16, 6))
    company_currency_id = fields.Many2one(related="import_id.company_currency_id", string="Company currency")
    company_cost = fields.Monetary(string="Cost in company currency", currency_field="company_currency_id")
    error = fields.Char()
