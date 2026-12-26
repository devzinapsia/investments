from odoo import _, api, fields, models


class InvestmentInstrumentType(models.Model):
    _name = "investment.instrument.type"
    _description = "Investment instrument type"
    _inherit = ["investment.record.mixin", "investment.parameter.mixin", "mail.activity.mixin"]
    _fixed_field = False  # shared by every company
    _order = "sequence, name, id"

    name = fields.Char(required=True, translate=True, tracking=True)
    code = fields.Char(required=True, tracking=True, help="Stable identifier, used by imports and other modules.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True, tracking=True)
    behavior = fields.Selection(
        [("quantity", "Quantity and price"), ("fund", "Mutual fund")], required=True, default="quantity", tracking=True,
        help="Logic that applies to the instruments of this type. Other modules add their own.",
    )
    price_base = fields.Float(
        string="Default price base", required=True, default=1.0, digits=(16, 6), tracking=True,
        help="Quantity the price refers to, proposed for the new instruments: usually 1,000 for mutual funds.",
    )

    _price_base_positive = models.Constraint("CHECK (price_base > 0)", "The price base must be greater than zero.")

    allows_dollar = fields.Boolean(
        string="Allows MEP and CCL", tracking=True,
        help="Its instruments can use the MEP or the CCL dollar, as CEDEARs do. The others always use the official one.",
    )

    _code_uniq = models.Constraint("UNIQUE (code)", "The code of the instrument type must be unique.")

    @api.model
    def _normalize_vals(self, vals):
        if vals.get("code"):
            vals["code"] = vals["code"].strip().upper()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._normalize_vals(vals)
        return super().create(vals_list)

    def write(self, vals):
        vals = dict(vals)
        self._normalize_vals(vals)
        return super().write(vals)

    def copy_data(self, default=None):
        default = dict(default or {})
        vals_list = super().copy_data(default=default)
        for record, vals in zip(self, vals_list):
            if "code" not in default:
                code = "%s_COPY" % record.code
                while self.with_context(active_test=False).search_count([("code", "=", code)], limit=1):
                    code += "_COPY"
                vals["code"] = code
            if "name" not in default:
                vals["name"] = _("%s (copy)", record.name)
        return vals_list
