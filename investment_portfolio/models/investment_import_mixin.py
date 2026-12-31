import base64
import binascii
import io
import logging
import zipfile
from datetime import date, datetime

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

MAX_FILE_SIZE = 5 * 1024 * 1024
MAX_CONTENT_SIZE = 50 * 1024 * 1024
MAX_NUMBER = 1e12


class InvestmentImportMixin(models.AbstractModel):
    """Import of a spreadsheet with a template: all the rows or none.

    The file is read again on import. What the check left in the wizard is
    only shown: it could be changed from the browser.
    """

    _name = "investment.import.mixin"
    _description = "Investment spreadsheet import"

    _max_rows = 500
    # Key of each column: (type, required).
    _column_types = {}

    company_id = fields.Many2one("res.company", compute="_compute_company_id")
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    file = fields.Binary(attachment=False)
    filename = fields.Char(string="File name")
    template_file = fields.Binary(string="Template", attachment=False, readonly=True)
    is_checked = fields.Boolean(string="Checked", readonly=True)
    row_count = fields.Integer(string="Rows", readonly=True)
    error_count = fields.Integer(string="Rows with errors", readonly=True)

    @api.depends_context("company")
    def _compute_company_id(self):
        self.company_id = self.env.company

    @api.onchange("file")
    def _onchange_file(self):
        self.is_checked = False

    # ------------------------------------------------------------------
    # To define in each import
    # ------------------------------------------------------------------
    def _check_import_access(self):
        self.check_access("write")

    def _get_columns(self):
        """Columns of the file, in order: (key, label, width)."""
        raise NotImplementedError

    def _get_titles(self):
        """Names of the wizard and of the template."""
        raise NotImplementedError

    def _get_guide(self):
        """Instructions of the template: lines, and tables as (headers, rows)."""
        raise NotImplementedError

    def _get_rows(self):
        """Values of each row, with its number in "row" and its "error"."""
        raise NotImplementedError

    def _import_rows(self, rows):
        """Save the rows, already without errors, and return an action."""
        raise NotImplementedError

    def _get_check_vals(self, rows):
        return {}

    # ------------------------------------------------------------------
    # Buttons
    # ------------------------------------------------------------------
    def action_download_template(self):
        self.ensure_one()
        self._check_import_access()
        self.template_file = base64.b64encode(self._build_template())
        name = self._get_titles()[1]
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
            "line_ids": [fields.Command.create(row) for row in errors or rows],
            **self._get_check_vals(rows),
        })
        return {
            "type": "ir.actions.act_window", "name": self._get_titles()[0], "res_model": self._name,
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
        return self._import_rows(rows)

    # ------------------------------------------------------------------
    # File
    # ------------------------------------------------------------------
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
            _logger.info("Investment import: unreadable file, user %s (%s)", self.env.uid, type(error).__name__)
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
                if not rows and number > self._max_rows + 1 or len(rows) >= self._max_rows:
                    raise UserError(_("The file has too many rows: the limit is %(limit)s.", limit=self._max_rows))
                rows.append((number, [(cell.value, cell.data_type) for cell in cells]))
        finally:
            book.close()
        if not rows:
            raise UserError(_("The file has no rows."))
        return rows

    # ------------------------------------------------------------------
    # Cells
    # ------------------------------------------------------------------
    def _parse_cells(self, cells):
        """Values by column, typed as COLUMN_TYPES says. Formulas and errors are refused."""
        values = {}
        for index, (key, label, _width) in enumerate(self._get_columns()):
            value, data_type = cells[index] if index < len(cells) else (None, "n")
            if data_type == "f":
                raise UserError(_("%(column)s has a formula. Paste its value.", column=label))
            if data_type == "e":
                raise UserError(_("%(column)s has an error.", column=label))
            if isinstance(value, str):
                value = value.strip() or None
            kind, required = self._column_types[key]
            values[key] = getattr(self, "_parse_%s" % kind)(value, label, required)
        return values

    def _parse_text(self, value, label, required):
        if value is None and not required:
            return None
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

    def _parse_amount(self, value, label, required):
        """A number where zero is valid, and the same as empty."""
        if value is None or not isinstance(value, bool) and value == 0:
            return 0.0
        return self._parse_number(value, label, required)

    def _parse_date(self, value, label, required):
        if value is None and not required:
            return None
        if not isinstance(value, date):
            raise UserError(_("%(column)s must be a cell with date format.", column=label))
        return value.date() if isinstance(value, datetime) else value

    @api.model
    def _index_records(self, pairs):
        """Records by the text that identifies them: {text: records}."""
        index = {}
        for text, record in pairs:
            if text and text.strip():
                key = text.strip().lower()
                index[key] = index.get(key, record) | record
        return index

    def _find_record(self, records, text, label):
        record = records.get(text.lower())
        if not record:
            raise UserError(_("%(column)s: %(value)s does not exist in this company, or is archived.",
                              column=label, value=text))
        if len(record) > 1:
            raise UserError(self._get_ambiguous_message(label, text))
        return record

    def _get_ambiguous_message(self, label, text):
        return _("%(column)s: %(value)s matches several records.", column=label, value=text)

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
            "text": text,
            "date": book.add_format({"num_format": "dd/mm/yyyy"}),
            "number": book.add_format({"num_format": "#,##0.00####"}),
        }
        formats["amount"] = formats["number"]
        sheet = book.add_worksheet(_("Data")[:31])
        sheet.freeze_panes(1, 0)
        for index, (key, label, width) in enumerate(self._get_columns()):
            sheet.set_column(index, index, width, formats[self._column_types[key][0]])
            sheet.write_string(0, index, label, title)

        guide = book.add_worksheet(_("Instructions")[:31])
        guide.set_column(0, 3, 32)
        lines, tables = self._get_guide()
        row = 0
        for line in [*lines, _("Values only, without formulas.")]:
            guide.write_string(row, 0, line)
            row += 1
        for headers, values in tables:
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
