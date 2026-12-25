from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, tagged

from .common import InvestmentCommon


@tagged("post_install", "-at_install")
class TestParameters(InvestmentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Both companies selected, as in the company switcher.
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=(cls.company_a | cls.company_b).ids))
        cls.instrument = cls.instrument.with_env(cls.env)
        cls.type_test = cls.type_test.with_env(cls.env)

    def _assert_effective(self, instrument, name, value, source):
        instrument.invalidate_recordset()
        self.assertEqual(instrument._get_effective_parameter(name), (value, source))
        field = {"cost_method": ("effective_cost_method", "cost_method_source"),
                 "cost_scope": ("effective_cost_scope", "cost_scope_source"),
                 "profile_id": ("effective_profile_id", "profile_source")}[name]
        self.assertEqual((instrument[field[0]], instrument[field[1]]), (value, source))

    def test_uat_07_initial_values(self):
        fields = self.env["res.company"]._fields
        self.assertEqual(fields["investment_cost_method"].default(self.env["res.company"]), "average")
        self.assertEqual(fields["investment_cost_scope"].default(self.env["res.company"]), "account")
        self.assertEqual(fields["investment_posting_mode"].default(self.env["res.company"]), "auto")

    def test_uat_07_inheritance_three_levels(self):
        cases = [
            ("cost_method", "average", "fifo", "average"),
            ("cost_scope", "account", "company", "account"),
        ]
        for name, company_value, type_value, own_value in cases:
            self._assert_effective(self.instrument, name, company_value, "company")
            self.type_test[name] = type_value
            self._assert_effective(self.instrument, name, type_value, "type")
            self.instrument[name] = own_value
            self._assert_effective(self.instrument, name, own_value, "instrument")
            # Back to empty: inherits again, level by level.
            self.instrument[name] = False
            self._assert_effective(self.instrument, name, type_value, "type")
            self.type_test[name] = False
            self._assert_effective(self.instrument, name, company_value, "company")

    def test_uat_07_inheritance_profile(self):
        none = self.env["investment.accounting.profile"]
        profile_2 = self._create_profile(self.company_data, "Profile 2")
        self._assert_effective(self.instrument, "profile_id", none, False)
        self.company_a.investment_profile_id = self.profile_a
        self._assert_effective(self.instrument, "profile_id", self.profile_a, "company")
        self.type_test.profile_id = profile_2
        self._assert_effective(self.instrument, "profile_id", profile_2, "type")
        self.instrument.profile_id = self.profile_a
        self._assert_effective(self.instrument, "profile_id", self.profile_a, "instrument")

    def test_uat_07_each_company_has_its_own_values(self):
        self.type_test.with_company(self.company_a).cost_method = "fifo"
        self.instrument.with_company(self.company_b).cost_scope = "company"
        self.company_b.investment_profile_id = self.profile_b
        self._assert_effective(self.instrument.with_company(self.company_a), "cost_method", "fifo", "type")
        self._assert_effective(self.instrument.with_company(self.company_b), "cost_method", "average", "company")
        self._assert_effective(self.instrument.with_company(self.company_a), "cost_scope", "account", "company")
        self._assert_effective(self.instrument.with_company(self.company_b), "cost_scope", "company", "instrument")
        self._assert_effective(
            self.instrument.with_company(self.company_a), "profile_id", self.env["investment.accounting.profile"], False)
        self._assert_effective(self.instrument.with_company(self.company_b), "profile_id", self.profile_b, "company")

    def test_company_instrument_uses_its_company(self):
        instrument = self.env["investment.instrument"].create({
            "name": "Only B", "type_id": self.type_test.id, "company_id": self.company_b.id,
        })
        self.company_b.investment_cost_method = "fifo"
        self._assert_effective(instrument.with_company(self.company_a), "cost_method", "fifo", "company")
        # A value saved from company A would never apply.
        self.assertFalse(instrument.with_company(self.company_a).can_edit_parameters)
        with self.assertRaises(UserError):
            instrument.with_company(self.company_a).cost_method = "average"
        self.assertTrue(instrument.with_company(self.company_b).can_edit_parameters)
        instrument.with_company(self.company_b).cost_method = "average"
        self._assert_effective(instrument, "cost_method", "average", "instrument")

    def test_profile_of_another_company_is_refused(self):
        for record in (self.type_test, self.instrument):
            with self.assertRaises(ValidationError):
                record.with_company(self.company_a).profile_id = self.profile_b
        with self.assertRaises(ValidationError):
            self.company_a.investment_profile_id = self.profile_b

    def test_parameter_changes_are_logged_with_company(self):
        """Two companies changed in one transaction leave two messages."""
        admin = self.users["admin"]
        before = self.instrument.message_ids
        self.instrument.with_user(admin).with_context(
            allowed_company_ids=self.company_a.ids).cost_method = "fifo"
        self.instrument.with_company(self.company_b).cost_method = "average"
        messages = (self.instrument.message_ids - before).sorted("id")
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0].author_id, admin.partner_id)
        for message, company, change in zip(
            messages, (self.company_a, self.company_b), ("Inherited → FIFO", "Inherited → Weighted average"),
        ):
            self.assertIn(company.name, message.body)
            self.assertIn(change, message.body)

    def test_settings_screen_saves_and_logs(self):
        admin = self.users["admin"]
        # The company is created in this transaction: close its pending tracking.
        self.env.flush_all()
        self.cr.flush()
        before = self.company_a.message_ids
        Settings = self.env["investment.settings"].with_user(admin).with_context(
            allowed_company_ids=self.company_a.ids,
            tracking_disable=True, mail_notrack=True,  # an RPC call cannot skip the audit
        )
        with Form(Settings) as form:
            self.assertEqual(form.cost_method, "average")
            form.cost_method = "fifo"
            form.profile_id = self.profile_a
            form.posting_mode = "draft"
        form.record.execute()
        self.assertRecordValues(self.company_a, [{
            "investment_cost_method": "fifo", "investment_cost_scope": "account",
            "investment_profile_id": self.profile_a.id, "investment_posting_mode": "draft",
        }])
        self.assertEqual(self.company_b.investment_cost_method, "average")
        self.env.flush_all()
        self.cr.flush()  # creates the tracking values
        self.env.invalidate_all()
        message = self.company_a.message_ids - before
        self.assertEqual(message.author_id, admin.partner_id)
        self.assertEqual(
            set(message.sudo().tracking_value_ids.field_id.mapped("name")),
            {"investment_cost_method", "investment_profile_id", "investment_posting_mode"},
        )
