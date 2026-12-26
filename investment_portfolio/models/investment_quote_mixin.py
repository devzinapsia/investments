from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


QUOTE_SOURCES = [("manual", "Manual"), ("excel", "Spreadsheet")]


class InvestmentQuoteMixin(models.AbstractModel):
    """A value published on a date by a source: prices and exchange rates."""

    _name = "investment.quote.mixin"
    _description = "Investment quote"
    _inherit = ["investment.record.mixin"]
    _order = "date desc, id desc"

    # The first one wins when several sources publish on the same date.
    _source_priority = ("manual", "excel")

    date = fields.Date(required=True, default=fields.Date.context_today, index=True)
    source = fields.Selection(QUOTE_SOURCES, required=True, default="manual")

    @api.constrains("date")
    def _check_date(self):
        if any(quote.date > fields.Date.context_today(quote) for quote in self):
            raise ValidationError(_("The date cannot be in the future."))

    def _get_waiting_operations(self):
        """Operations that wait for these quotes. Each model has its own."""
        return self.env["investment.operation"]

    @api.model_create_multi
    def create(self, vals_list):
        quotes = super().create(vals_list)
        quotes._get_waiting_operations()._take_close_values()
        return quotes

    def write(self, vals):
        operations = self._get_waiting_operations()
        result = super().write(vals)
        (operations | self._get_waiting_operations())._take_close_values()
        return result

    def unlink(self):
        operations = self._get_waiting_operations()
        result = super().unlink()
        operations._take_close_values()
        return result

    def _sort_quotes(self):
        """The most recent first and, on the same date, by source."""
        priority = {source: index for index, source in enumerate(self._source_priority)}
        return self.sorted(lambda quote: (-quote.date.toordinal(), priority.get(quote.source, len(priority)), -quote.id))

    @api.model
    def _load_quotes(self, vals_list, key_fields, value_field):
        """Create or update by date and source, so loading twice is harmless.

        :param vals_list: values of each quote, all of the same source
        :return: the quotes, new, changed or already equal
        """
        quotes = self.browse()
        if not vals_list:
            return quotes
        names = [*key_fields, "date", "source"]
        existing = {
            tuple(quote[name].id if isinstance(quote[name], models.BaseModel) else quote[name] for name in names): quote
            for quote in self.search([
                ("source", "in", list({vals["source"] for vals in vals_list})),
                ("date", "in", list({vals["date"] for vals in vals_list})),
                *((name, "in", list({vals[name] for vals in vals_list})) for name in key_fields),
            ])
        }
        to_create = []
        for vals in vals_list:
            quote = existing.get(tuple(vals[name] for name in names))
            if not quote:
                to_create.append(vals)
                continue
            field = self._fields[value_field]
            if field.convert_to_cache(vals[value_field], quote) != quote[value_field]:
                quote.write({name: value for name, value in vals.items() if name not in names})
            quotes |= quote
        return quotes | self.create(to_create)

    def _check_import_date(self, day):
        if day > fields.Date.context_today(self):
            raise UserError(_("The date cannot be in the future."))
