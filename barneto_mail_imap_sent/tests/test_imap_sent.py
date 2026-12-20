import base64
import imaplib
from datetime import timedelta
from unittest import SkipTest
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from ..models.ir_mail_server import IMAP_SENT_MAIL_HEADER, IMAP_SENT_SERVER_HEADER
from ..models.mail_imap_sent_queue import MAX_ATTEMPTS

IMAPLIB_SSL = (
    "odoo.addons.barneto_mail_imap_sent.models.ir_mail_server.imaplib.IMAP4_SSL"
)
IMAPLIB_PLAIN = "odoo.addons.barneto_mail_imap_sent.models.ir_mail_server.imaplib.IMAP4"
SENDER = "info@barneto.example"


class FakeImapClient:
    """Minimal in-memory replacement of ``imaplib.IMAP4_SSL``."""

    def __init__(self, existing_message_ids=(), append_status="OK"):
        self.folders = [
            b'(\\HasChildren) "." INBOX',
            b'(\\HasNoChildren \\Sent) "." "INBOX.Enviados"',
        ]
        self.existing_message_ids = set(existing_message_ids)
        self.append_status = append_status
        self.appended = []
        self.selected = None
        self.logged_out = False
        self.credentials = None
        self.starttls_called = False

    def __call__(self, *args, **kwargs):
        return self

    def starttls(self, ssl_context=None):
        self.starttls_called = True

    def login(self, user, password):
        self.credentials = (user, password)
        return "OK", [b"Logged in"]

    def list(self, *args):
        return "OK", list(self.folders)

    def select(self, mailbox, readonly=False):
        self.selected = mailbox
        return "OK", [b"1"]

    def search(self, charset, *criteria):
        message_id = criteria[-1].strip('"')
        found = b"1" if message_id in self.existing_message_ids else b""
        return "OK", [found]

    def append(self, mailbox, flags, date_time, message):
        self.appended.append(
            {"mailbox": mailbox, "flags": flags, "date": date_time, "raw": message}
        )
        return self.append_status, [b"APPEND"]

    def logout(self):
        self.logged_out = True
        return "BYE", [b""]


class ImapSentCommon:
    @classmethod
    def _setup_imap_sent(cls):
        cls.env.user.email = f"Barneto Modas <{SENDER}>"
        cls.mail_server = cls.env["ir.mail_server"].create(
            {
                "name": "Visualtec",
                "smtp_host": "smtp.barneto.example",
                "from_filter": "barneto.example",
                "imap_sent_enabled": True,
                "imap_host": "imap.barneto.example",
                "imap_user": SENDER,
                "imap_password": "secret",
                "imap_sent_folder": "INBOX/Enviados",
            }
        )
        cls.customer = cls.env["res.partner"].create(
            {"name": "Cliente Externo", "email": "cliente@customer.example"}
        )
        cls.internal_user = (
            cls.env["res.users"]
            .with_context(no_reset_password=True)
            .create(
                {
                    "name": "Empleado Interno",
                    "login": "empleado.interno",
                    "email": "empleado@barneto.example",
                    "groups_id": [(6, 0, cls.env.ref("base.group_user").ids)],
                }
            )
        )
        cls.queue = cls.env["mail.imap.sent.queue"]

    def _send_pending_mails(self):
        self.env["mail.mail"].search([("state", "=", "outgoing")]).send()

    def _post(self, record, **kwargs):
        kwargs.setdefault("body", "Mensaje de prueba")
        kwargs.setdefault("message_type", "comment")
        kwargs.setdefault("subtype_xmlid", "mail.mt_comment")
        message = record.message_post(**kwargs)
        self._send_pending_mails()
        return message

    def _run_cron(self, fake_client):
        with patch(IMAPLIB_SSL, fake_client):
            self.queue._cron_process_queue()


@tagged("post_install", "-at_install")
class TestImapSent(ImapSentCommon, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_imap_sent()

    def test_customer_message_is_queued_and_appended(self):
        message = self._post(
            self.customer,
            partner_ids=self.customer.ids,
            attachments=[("albaran.txt", b"contenido del adjunto")],
        )
        entry = self.queue.search([("message_id", "=", message.message_id)])
        self.assertEqual(len(entry), 1)
        self.assertEqual(entry.state, "pending")
        self.assertEqual(entry.mail_server_id, self.mail_server)
        raw = base64.b64decode(entry.with_context(bin_size=False).raw_message)
        self.assertIn(message.message_id.encode(), raw)
        self.assertIn(b"albaran.txt", raw)
        self.assertNotIn(IMAP_SENT_MAIL_HEADER.encode(), raw)
        self.assertNotIn(IMAP_SENT_SERVER_HEADER.encode(), raw)

        fake_client = FakeImapClient()
        self._run_cron(fake_client)
        self.assertEqual(entry.state, "done")
        self.assertEqual(len(fake_client.appended), 1)
        appended = fake_client.appended[0]
        self.assertEqual(appended["mailbox"], '"INBOX.Enviados"')
        self.assertEqual(appended["flags"], r"(\Seen)")
        self.assertEqual(appended["raw"], raw)
        self.assertEqual(fake_client.credentials, (SENDER, "secret"))
        self.assertTrue(fake_client.logged_out)

    def test_internal_notifications_are_not_queued(self):
        internal_partner = self.internal_user.partner_id
        # Log note, even with an internal partner notified
        self._post(
            self.customer,
            subtype_xmlid="mail.mt_note",
            partner_ids=internal_partner.ids,
        )
        # Discussion sent only to an internal user
        self._post(self.customer, partner_ids=internal_partner.ids)
        # User notification (activity assignment, follower invitation...)
        self.customer.message_notify(body="Asignado", partner_ids=internal_partner.ids)
        # Email sent directly (password reset, invitation...)
        direct_mail = self.env["mail.mail"].create(
            {
                "subject": "Restablecer contraseña",
                "body_html": "<p>Enlace</p>",
                "email_from": SENDER,
                "email_to": "cliente@customer.example",
            }
        )
        self._send_pending_mails()
        self.assertEqual(direct_mail.state, "sent")
        self.assertFalse(self.queue.search([]))

        # The option allows to copy them too
        self.mail_server.imap_copy_notifications = True
        direct_copy = self.env["mail.mail"].create(
            {
                "subject": "Restablecer contraseña",
                "body_html": "<p>Enlace</p>",
                "email_from": SENDER,
                "email_to": "cliente@customer.example",
            }
        )
        direct_copy.send()
        self.assertEqual(len(self.queue.search([])), 1)

    def test_customer_message_with_internal_follower(self):
        self.customer.message_subscribe(partner_ids=self.internal_user.partner_id.ids)
        message = self._post(self.customer, partner_ids=self.customer.ids)
        entries = self.queue.search([])
        self.assertEqual(entries.message_id, message.message_id)
        raw = base64.b64decode(entries.with_context(bin_size=False).raw_message)
        self.assertIn(b"cliente@customer.example", raw)
        self.assertNotIn(b"empleado@barneto.example", raw)

    def test_from_filter_and_disabled_server(self):
        self.mail_server.imap_copy_from_filter = "ventas@barneto.example"
        self._post(self.customer, partner_ids=self.customer.ids)
        self.assertFalse(self.queue.search([]))

        self.mail_server.imap_copy_from_filter = "INFO@barneto.example"
        self.mail_server.imap_sent_enabled = False
        self._post(self.customer, partner_ids=self.customer.ids)
        self.assertFalse(self.queue.search([]))

        self.mail_server.imap_sent_enabled = True
        self._post(self.customer, partner_ids=self.customer.ids)
        self.assertEqual(len(self.queue.search([])), 1)

    def test_imap_failure_does_not_break_sending(self):
        self._post(self.customer, partner_ids=self.customer.ids)
        entry = self.queue.search([])
        self.assertEqual(entry.state, "pending")

        failing_client = patch(IMAPLIB_SSL, side_effect=OSError("Connection refused"))
        with failing_client:
            for attempt in range(1, MAX_ATTEMPTS + 1):
                self.queue._cron_process_queue()
                self.assertEqual(entry.attempts, attempt)
        self.assertEqual(entry.state, "error")
        self.assertIn("Connection refused", entry.last_error)

        # Errors are not processed again by the cron
        fake_client = FakeImapClient()
        self._run_cron(fake_client)
        self.assertFalse(fake_client.appended)

        # Retry puts the entry back in the queue
        entry.action_retry()
        self.assertEqual(entry.state, "pending")
        self.assertEqual(entry.attempts, 0)
        self._run_cron(fake_client)
        self.assertEqual(entry.state, "done")
        self.assertEqual(len(fake_client.appended), 1)

    def test_append_refused_and_queue_error_are_isolated(self):
        self._post(self.customer, partner_ids=self.customer.ids)
        entry = self.queue.search([])
        self._run_cron(FakeImapClient(append_status="NO"))
        self.assertEqual(entry.state, "pending")
        self.assertEqual(entry.attempts, 1)
        self.assertIn("APPEND", entry.last_error)

        # An unexpected error while queuing never reaches the sending flow
        with (
            patch.object(
                type(self.queue), "_enqueue", side_effect=RuntimeError("boom")
            ),
            mute_logger("odoo.addons.barneto_mail_imap_sent.models.ir_mail_server"),
        ):
            message = self._post(self.customer, partner_ids=self.customer.ids)
        notification = message.notification_ids.filtered(
            lambda notif: notif.res_partner_id == self.customer
        )
        self.assertEqual(notification.notification_status, "sent")
        self.assertEqual(len(self.queue.search([])), 1)

    def test_duplicate_message_id_is_not_appended(self):
        message = self._post(self.customer, partner_ids=self.customer.ids)
        entry = self.queue.search([])
        # Enqueuing the same Message-ID again is ignored
        self.env["mail.mail"].create(
            {
                "mail_message_id": message.id,
                "recipient_ids": [(6, 0, self.customer.ids)],
                "body_html": "<p>Reenvío</p>",
            }
        ).send()
        self.assertEqual(self.queue.search([]), entry)

        # The message already exists in the Sent folder
        fake_client = FakeImapClient(existing_message_ids=[message.message_id])
        self._run_cron(fake_client)
        self.assertEqual(entry.state, "done")
        self.assertFalse(fake_client.appended)

    def test_copyable_criteria_with_raw_recipients(self):
        comment = self.env.ref("mail.mt_comment")
        values = {
            "body_html": "<p>Hola</p>",
            "message_type": "comment",
            "subtype_id": comment.id,
            "model": "res.partner",
            "res_id": self.customer.id,
        }
        mail_model = self.env["mail.mail"]
        external = mail_model.create(dict(values, email_to="otro@customer.example"))
        internal = mail_model.create(dict(values, email_to="empleado@barneto.example"))
        no_recipient = mail_model.create(values)
        no_document = mail_model.create(
            dict(values, model=False, res_id=False, email_to="otro@customer.example")
        )
        self.assertTrue(external._imap_sent_is_copyable())
        self.assertFalse(internal._imap_sent_is_copyable())
        self.assertFalse(no_recipient._imap_sent_is_copyable())
        self.assertFalse(no_document._imap_sent_is_copyable())
        channel = self.env["discuss.channel"].create({"name": "Tienda"})
        channel_mail = mail_model.create(
            dict(
                values,
                model="discuss.channel",
                res_id=channel.id,
                email_to="otro@customer.example",
            )
        )
        self.assertFalse(channel_mail._imap_sent_is_copyable())

    def test_folder_select_failure(self):
        self._post(self.customer, partner_ids=self.customer.ids)
        entry = self.queue.search([])
        fake_client = FakeImapClient()
        fake_client.select = lambda mailbox, readonly=False: ("NO", [b"No such"])
        self._run_cron(fake_client)
        self.assertEqual(entry.state, "pending")
        self.assertEqual(entry.attempts, 1)
        self.assertIn("No such", entry.last_error)
        self.assertTrue(fake_client.logged_out)

    def test_port_follows_encryption(self):
        server_form = self.env["ir.mail_server"].new({"imap_encryption": "ssl"})
        server_form.imap_encryption = "starttls"
        server_form._onchange_imap_encryption()
        self.assertEqual(server_form.imap_port, 143)
        server_form.imap_encryption = "ssl"
        server_form._onchange_imap_encryption()
        self.assertEqual(server_form.imap_port, 993)

    def test_cleanup_done_entries(self):
        self._post(self.customer, partner_ids=self.customer.ids)
        self._post(self.customer, partner_ids=self.customer.ids)
        old_entry, recent_entry = self.queue.search([], order="id")
        old_entry.write(
            {"state": "done", "date": fields.Datetime.now() - timedelta(days=31)}
        )
        recent_entry.state = "done"
        self.queue._cron_cleanup_done()
        self.assertFalse(old_entry.exists())
        self.assertTrue(recent_entry.exists())

    def test_connection_test_action(self):
        fake_client = FakeImapClient()
        with patch(IMAPLIB_SSL, fake_client):
            action = self.mail_server.action_imap_sent_test_connection()
        params = action["params"]
        self.assertEqual(params["type"], "success")
        self.assertIn("INBOX.Enviados", params["message"])
        self.assertTrue(fake_client.logged_out)

        self.mail_server.imap_sent_folder = "Sent"
        with patch(IMAPLIB_SSL, fake_client):
            action = self.mail_server.action_imap_sent_test_connection()
        self.assertEqual(action["params"]["type"], "warning")

        with patch(IMAPLIB_SSL, side_effect=imaplib.IMAP4.error("bad login")):
            with self.assertRaises(UserError):
                self.mail_server.action_imap_sent_test_connection()

    def test_starttls_connection(self):
        self.mail_server.write({"imap_encryption": "starttls", "imap_port": 143})
        fake_client = FakeImapClient()
        with patch(IMAPLIB_PLAIN, fake_client):
            client = self.mail_server._imap_sent_connect()
        self.assertTrue(client.starttls_called)

    def test_configuration_constraints(self):
        with self.assertRaises(ValidationError):
            self.mail_server.imap_host = False
        with self.assertRaises(ValidationError):
            self.mail_server.imap_port = 0
        with self.assertRaises(UserError):
            self.env["ir.mail_server"].create(
                {"name": "Sin IMAP", "smtp_host": "localhost"}
            )._imap_sent_connect()


@tagged("post_install", "-at_install")
class TestImapSentInvoice(ImapSentCommon, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "account.move" not in cls.env:
            raise SkipTest("The account module is not installed")
        cls._setup_imap_sent()

    def test_invoice_sent_to_customer_is_appended(self):
        product = self.env["product.product"].create(
            {"name": "Vestido", "list_price": 100.0}
        )
        invoice = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.customer.id,
                "invoice_line_ids": [
                    (0, 0, {"product_id": product.id, "price_unit": 100.0})
                ],
            }
        )
        invoice.action_post()
        template = self.env.ref("account.email_template_edi_invoice")
        composer = (
            self.env["mail.compose.message"]
            .with_context(
                default_model="account.move",
                default_res_ids=invoice.ids,
                default_template_id=template.id,
                default_composition_mode="comment",
            )
            .create({})
        )
        composer.action_send_mail()
        self._send_pending_mails()

        message = invoice.message_ids.filtered(
            lambda msg: msg.message_type == "comment"
        )[:1]
        entry = self.queue.search([("message_id", "=", message.message_id)])
        self.assertEqual(len(entry), 1)
        fake_client = FakeImapClient()
        self._run_cron(fake_client)
        self.assertEqual(entry.state, "done")
        self.assertEqual(fake_client.appended[0]["mailbox"], '"INBOX.Enviados"')
