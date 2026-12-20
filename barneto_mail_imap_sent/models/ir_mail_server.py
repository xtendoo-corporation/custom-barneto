import imaplib
import logging
import ssl

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .imap_tools import parse_list_response, resolve_folder_name

_logger = logging.getLogger(__name__)

# Private headers set by mail.mail._prepare_outgoing_list() to link the built
# EmailMessage with its mail.mail. They are removed before the SMTP delivery.
IMAP_SENT_MAIL_HEADER = "X-Barneto-Imap-Sent-Mail-Id"
IMAP_SENT_SERVER_HEADER = "X-Barneto-Imap-Sent-Server-Id"
IMAP_TIMEOUT = 30
IMAP_DEFAULT_PORTS = {"ssl": 993, "starttls": 143, "none": 143}


class IrMailServer(models.Model):
    _inherit = "ir.mail_server"

    imap_sent_enabled = fields.Boolean(
        string="Copy to Sent folder (IMAP)",
        help="Store a copy of the emails sent through this server in the Sent "
        "folder of the mailbox, using IMAP APPEND.",
    )
    imap_host = fields.Char(string="IMAP Server")
    imap_port = fields.Integer(string="IMAP Port", default=993)
    imap_encryption = fields.Selection(
        selection=[
            ("ssl", "SSL/TLS"),
            ("starttls", "STARTTLS"),
            ("none", "None"),
        ],
        string="IMAP Encryption",
        default="ssl",
        required=True,
    )
    imap_user = fields.Char(string="IMAP Username")
    imap_password = fields.Char(string="IMAP Password", groups="base.group_system")
    imap_sent_folder = fields.Char(
        string="Sent Folder",
        default="Sent",
        help='Name of the Sent folder, e.g. "Enviados", "Sent" or "INBOX.Sent". '
        "Use the Test IMAP Connection button to list the folders of the mailbox.",
    )
    imap_copy_from_filter = fields.Char(
        string="Copy Only From",
        help="Only copy the emails whose From contains this address. When "
        "empty, the IMAP username is used.",
    )
    imap_copy_notifications = fields.Boolean(
        string="Copy Notifications",
        help="Also copy the internal and automatic notifications of Odoo "
        "(activities, notifications to internal followers, invitations, "
        "password reset...). By default only the emails sent to customers and "
        "vendors from documents are copied.",
    )

    @api.constrains(
        "imap_sent_enabled", "imap_host", "imap_user", "imap_sent_folder", "imap_port"
    )
    def _check_imap_sent_configuration(self):
        for server in self.filtered("imap_sent_enabled"):
            if not (server.imap_host and server.imap_user and server.imap_sent_folder):
                raise ValidationError(
                    self.env._(
                        "The IMAP server, username and Sent folder are required "
                        "to copy the emails of %(server)s to the Sent folder.",
                        server=server.display_name,
                    )
                )
            if not 0 < server.imap_port < 65536:
                raise ValidationError(self.env._("The IMAP port is not valid."))

    @api.onchange("imap_encryption")
    def _onchange_imap_encryption(self):
        self.imap_port = IMAP_DEFAULT_PORTS.get(self.imap_encryption, 993)

    # ------------------------------------------------------------
    # IMAP connection
    # ------------------------------------------------------------

    def _imap_sent_connect(self):
        """Return an authenticated ``imaplib`` client for this server."""
        self.ensure_one()
        server = self.sudo()
        if not (server.imap_host and server.imap_user):
            raise UserError(self.env._("The IMAP server and username are required."))
        ssl_context = ssl.create_default_context()
        if server.imap_encryption == "ssl":
            client = imaplib.IMAP4_SSL(
                server.imap_host,
                server.imap_port,
                ssl_context=ssl_context,
                timeout=IMAP_TIMEOUT,
            )
        else:
            client = imaplib.IMAP4(
                server.imap_host, server.imap_port, timeout=IMAP_TIMEOUT
            )
            if server.imap_encryption == "starttls":
                client.starttls(ssl_context=ssl_context)
        client.login(server.imap_user, server.imap_password or "")
        return client

    @api.model
    def _imap_sent_disconnect(self, client):
        try:
            client.logout()
        except Exception:  # pylint: disable=broad-except
            _logger.debug("Ignoring error while closing the IMAP session")

    @api.model
    def _imap_sent_list_folders(self, client):
        status, data = client.list()
        if status != "OK":
            raise UserError(self.env._("The IMAP server did not list the folders."))
        return parse_list_response(data)

    def _imap_sent_resolve_folder(self, client):
        """Return the real name of the configured Sent folder."""
        self.ensure_one()
        folders = self._imap_sent_list_folders(client)
        return resolve_folder_name(self.imap_sent_folder, folders)

    def action_imap_sent_test_connection(self):
        self.ensure_one()
        try:
            client = self._imap_sent_connect()
        except (imaplib.IMAP4.error, OSError) as error:
            raise UserError(
                self.env._("IMAP connection failed: %(error)s", error=error)
            ) from error
        try:
            folders = self._imap_sent_list_folders(client)
        except imaplib.IMAP4.error as error:
            raise UserError(
                self.env._("IMAP connection failed: %(error)s", error=error)
            ) from error
        finally:
            self._imap_sent_disconnect(client)
        return self._imap_sent_test_notification(folders)

    def _imap_sent_test_notification(self, folders):
        self.ensure_one()
        names = [folder["name"] for folder in folders]
        lines = [self.env._("Folders: %(folders)s", folders=", ".join(names))]
        notification_type = "success"
        sent_folders = [
            folder["name"] for folder in folders if "\\sent" in folder["flags"]
        ]
        if sent_folders:
            lines.append(
                self.env._("Suggested Sent folder: %(folder)s", folder=sent_folders[0])
            )
        configured = resolve_folder_name(self.imap_sent_folder, folders)
        if self.imap_sent_folder and configured not in names:
            notification_type = "warning"
            lines.append(
                self.env._(
                    'The configured folder "%(folder)s" does not exist.',
                    folder=self.imap_sent_folder,
                )
            )
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("IMAP connection successful"),
                "message": "\n".join(lines),
                "type": notification_type,
                "sticky": True,
            },
        }

    # ------------------------------------------------------------
    # Sending hook
    # ------------------------------------------------------------

    def _imap_sent_matches_from(self, email_from):
        self.ensure_one()
        address = (self.imap_copy_from_filter or self.imap_user or "").strip()
        return bool(address) and address.lower() in (email_from or "").lower()

    @api.model
    def _imap_sent_pop_tracking(self, message):
        """Remove the private headers from ``message`` and return their ids."""
        mail_id = message.get(IMAP_SENT_MAIL_HEADER)
        server_id = message.get(IMAP_SENT_SERVER_HEADER)
        del message[IMAP_SENT_MAIL_HEADER]
        del message[IMAP_SENT_SERVER_HEADER]
        try:
            return int(mail_id or 0), int(server_id or 0)
        except ValueError:
            return 0, 0

    @api.model
    def send_email(self, message, *args, **kwargs):
        mail_id, server_id = self._imap_sent_pop_tracking(message)
        message_id = super().send_email(message, *args, **kwargs)
        if mail_id:
            if not server_id:
                server_id = kwargs.get("mail_server_id") or (args[0] if args else 0)
            self._imap_sent_enqueue_safe(message, mail_id, server_id)
        return message_id

    @api.model
    def _imap_sent_enqueue_safe(self, message, mail_id, server_id):
        """Queue the IMAP copy; never raise towards the sending flow."""
        try:
            with self.env.cr.savepoint():
                self._imap_sent_enqueue(message, mail_id, server_id)
        except Exception:  # pylint: disable=broad-except
            _logger.exception(
                "Could not queue the IMAP Sent copy of %s", message.get("Message-Id")
            )

    @api.model
    def _imap_sent_enqueue(self, message, mail_id, server_id):
        server = self.sudo().browse(server_id).exists()
        if not server or not server.imap_sent_enabled:
            return
        if not server._imap_sent_matches_from(message.get("From")):
            return
        mail = self.env["mail.mail"].sudo().browse(mail_id).exists()
        if not mail:
            return
        if not server.imap_copy_notifications and not mail._imap_sent_is_copyable():
            return
        self.env["mail.imap.sent.queue"].sudo()._enqueue(server, message)
