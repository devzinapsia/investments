from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = "product.template"

    is_investment_withholding = fields.Boolean(
        string="Withholding of investments", tracking=True,
        help="Tax that the institution takes from what it pays, e.g. from a dividend. It has its own document, apart from "
             "the bill of the commissions.")
