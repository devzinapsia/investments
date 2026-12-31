import ast
from pathlib import Path
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import CalendarCommon

MODELS_DIR = Path(__file__).resolve().parents[1] / "models"
# Reviewed public methods. A new one must be added here with its attack test.
PUBLIC_METHODS = {"execute", "action_sync_calendar"}


@tagged("post_install", "-at_install")
class TestSecurity(CalendarCommon):

    def test_access_matrix(self):
        Entry = self.env["investment.calendar.entry"]
        for role, user in {**self.users, "plain": self.plain_user}.items():
            self.assertEqual(Entry.with_user(user).has_access("read"), role == "admin", role)
            for operation in ("create", "write", "unlink"):
                self.assertFalse(Entry.with_user(user).has_access(operation), role)

    def test_public_methods_are_reviewed(self):
        found = {
            node.name for path in MODELS_DIR.glob("*.py") for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")}
        self.assertEqual(found, PUBLIC_METHODS)

    def test_other_company(self):
        self._item(company=self.company_b)
        self.users["admin"].company_ids |= self.company_b
        self.company_b.investment_calendar_user_ids = self.users["admin"]
        self._sync(self.company_b)
        entry = self._entries()
        self.assertEqual(entry.company_id, self.company_b)
        self.users["admin"].company_ids = self.company_a
        self.assertFalse(self.env["investment.calendar.entry"].with_user(self.users["admin"]).search([]))
        with self.assertRaises(AccessError):
            entry.with_user(self.users["admin"]).read(["key"])


@tagged("post_install", "-at_install")
class TestSecurityAttacks(CalendarCommon):

    def test_only_administrators_update(self):
        settings = self.env["investment.settings"].with_user(self.users["admin"]).create({})
        for role in ("reader", "operator", "accountant"):
            with self.assertRaises(AccessError):
                settings.with_user(self.users[role]).action_sync_calendar()

    def test_the_group_is_checked(self):
        """The right on the settings alone is not enough."""
        settings = self.env["investment.settings"].with_user(self.users["admin"]).create({})
        with patch.object(type(settings), "check_access", lambda *args: None), \
                self.assertRaisesRegex(AccessError, "Only investment administrators"):
            settings.with_user(self.users["operator"]).action_sync_calendar()

    def test_other_company(self):
        settings = self.env["investment.settings"].with_user(self.users["admin"]).create({})
        settings.sudo().company_id = self.company_b
        with self.assertRaises(UserError):
            settings.action_sync_calendar()

    def test_context_of_the_browser(self):
        """It changes neither the owner, nor the privacy, nor the document."""
        self._item()
        settings = self.env["investment.settings"].with_user(self.users["admin"]).create({})
        settings.with_context(
            default_privacy="public", default_user_id=self.plain_user.id, default_partner_ids=self.plain_user.partner_id.ids,
            default_res_id=1, active_model="res.partner", active_id=1, default_recurrency=True,
        ).action_sync_calendar()
        self.assertRecordValues(self._events(), [{
            "privacy": "private", "user_id": self.reader.id, "partner_ids": self.reader.partner_id.ids,
            "res_id": self.instrument.id, "recurrency": False}])

    @mute_logger("odoo.addons.base.models.ir_rule")
    def test_other_employees_do_not_see_the_amount(self):
        self._item()
        self._sync()
        event = self._events().with_user(self.plain_user)
        values = event.read(["name", "display_name", "description", "res_model", "res_id"])[0]
        self.assertNotIn("100", str({**values, "id": 0, "res_id": 0}))
        self.assertFalse(values["description"] or values["res_model"] or values["res_id"])
        for action in (lambda: event.write({"privacy": "public"}), event.unlink):
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                action()
        self.assertEqual(self._events().with_user(self.reader).name, "Payment, $ 100")
