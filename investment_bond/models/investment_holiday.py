from datetime import timedelta

from odoo import api, fields, models, tools


class InvestmentHoliday(models.Model):
    """Days without banks, to find the date of the index of a bond.

    Without company: they are the public holidays of the country, and the
    bonds that use them can be shared."""

    _name = "investment.holiday"
    _description = "Investment holiday"
    _order = "date desc"
    _rec_name = "date"

    date = fields.Date(required=True)
    name = fields.Char(string="Reason", required=True)

    _date_uniq = models.Constraint("UNIQUE (date)", "The holiday is already loaded.")

    @api.model_create_multi
    def create(self, vals_list):
        holidays = super().create(vals_list)
        self.env.registry.clear_cache()
        return holidays

    def write(self, vals):
        result = super().write(vals)
        self.env.registry.clear_cache()
        return result

    def unlink(self):
        result = super().unlink()
        self.env.registry.clear_cache()
        return result

    @api.model
    @tools.ormcache()
    def _get_dates(self):
        # sudo: public dates, the same for every user.
        return frozenset(self.sudo().search([]).mapped("date"))

    @api.model
    def _go_back(self, day, count):
        """The business day that is ``count`` business days before a date."""
        holidays = self._get_dates()
        while count > 0:
            day -= timedelta(days=1)
            if day.weekday() < 5 and day not in holidays:
                count -= 1
        return day

    @api.model
    def _get_missing_years(self, periods):
        """Years of some periods without any holiday loaded.

        :param periods: list of (start, end)
        """
        loaded = {day.year for day in self._get_dates()}
        return sorted({year for period in periods for year in range(period[0].year, period[1].year + 1)} - loaded)
