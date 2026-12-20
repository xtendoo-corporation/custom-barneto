import base64
import imaplib
import logging
from datetime import timedelta, timezone

from odoo import api, fields, models, modules

from .imap_tools import imap_mailbox, imap_quote

_logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
DONE_RETENTION_DAYS = 30


class ImapSentError(Exception):
    """The IMAP server refused a command."""


class MailImapSentQueue(models.Model):
    _name = "mail.imap.sent.queue"
    _description = "IMAP Sent Copy Queue"
    _order = "id desc"
    _rec_name = "subject"

    mail_server_id = fields.Many2one(
        comodel_name="ir.mail_server",
        string="Outgoing Mail Server",
        required=True,
        ondelete="cascade",
        index=True,
        readonly=True,
    )
    raw_message = fields.Binary(attachment=True, required=True, readonly=True)
    message_id = fields.Char(string="Message-ID", index=True, readonly=True)
    subject = fields.Char(readonly=True)
    email_to = fields.Char(string="To", readonly=True)
    date = fields.Datetime(
        string="Sent On", required=True, default=fields.Datetime.now, readonly=True
    )
    state = fields.Selection(
        selection=[
            ("pending", "Pending"),
            ("done", "Done"),
            ("error", "Error"),
        ],
        default="pending",
        required=True,
        index=True,
        readonly=True,
    )
    attempts = fields.Integer(readonly=True)
    last_error = fields.Text(readonly=True)

    @api.model
    def _enqueue(self, mail_server, message):
        """Store the final ``EmailMessage`` sent through ``mail_server``.

        Several emails may share the same Message-ID (one per notified
        partner); only the first one is copied, as the Sent folder keeps one
        message per Message-ID.
        """
        message_id = message.get("Message-Id") or False
        if message_id and self.search_count(
            [("mail_server_id", "=", mail_server.id), ("message_id", "=", message_id)],
            limit=1,
        ):
            return self.browse()
        return self.create(
            {
                "mail_server_id": mail_server.id,
                "raw_message": base64.b64encode(message.as_bytes()),
                "message_id": message_id,
                "subject": message.get("Subject"),
                "email_to": message.get("To"),
            }
        )

    # ------------------------------------------------------------
    # Processing
    # ------------------------------------------------------------

    @api.model
    def _cron_process_queue(self, batch_size=200):
        records = self.search([("state", "=", "pending")], order="id", limit=batch_size)
        for server, server_records in records.grouped("mail_server_id").items():
            server_records._process_server_batch(server)
            if not modules.module.current_test:
                self.env.cr.commit()  # pylint: disable=invalid-commit

    def _process_server_batch(self, server):
        """Upload the records of ``server`` using a single IMAP session."""
        try:
            client = server._imap_sent_connect()
        except Exception as error:  # pylint: disable=broad-except
            _logger.warning("IMAP connection to %s failed: %s", server.imap_host, error)
            self._register_failure(error)
            return
        try:
            folder = server._imap_sent_resolve_folder(client)
            mailbox = imap_mailbox(folder)
            status, data = client.select(mailbox, readonly=True)
            if status != "OK":
                raise ImapSentError(
                    self.env._(
                        "Cannot open the folder %(folder)s: %(error)s",
                        folder=folder,
                        error=data,
                    )
                )
            for record in self:
                record._upload(client, mailbox)
        except Exception as error:  # pylint: disable=broad-except
            _logger.warning("IMAP Sent copy on %s failed: %s", server.imap_host, error)
            self.filtered(lambda record: record.state == "pending")._register_failure(
                error
            )
        finally:
            server._imap_sent_disconnect(client)

    def _upload(self, client, mailbox):
        self.ensure_one()
        try:
            if not self._exists_in_mailbox(client):
                raw_message = base64.b64decode(
                    self.with_context(bin_size=False).raw_message
                )
                internal_date = imaplib.Time2Internaldate(
                    self.date.replace(tzinfo=timezone.utc)
                )
                status, data = client.append(
                    mailbox, r"(\Seen)", internal_date, raw_message
                )
                if status != "OK":
                    raise ImapSentError(
                        self.env._("APPEND refused: %(error)s", error=data)
                    )
        except Exception as error:  # pylint: disable=broad-except
            _logger.warning("IMAP Sent copy of %s failed: %s", self.message_id, error)
            self._register_failure(error)
            return
        self.write({"state": "done", "last_error": False})

    def _exists_in_mailbox(self, client):
        self.ensure_one()
        if not self.message_id:
            return False
        status, data = client.search(
            None, "HEADER", "Message-ID", imap_quote(self.message_id)
        )
        if status != "OK":
            raise ImapSentError(self.env._("SEARCH refused: %(error)s", error=data))
        return bool(data and data[0] and data[0].split())

    def _register_failure(self, error):
        for record in self:
            attempts = record.attempts + 1
            record.write(
                {
                    "attempts": attempts,
                    "last_error": str(error),
                    "state": "error" if attempts >= MAX_ATTEMPTS else "pending",
                }
            )

    # ------------------------------------------------------------
    # Actions and maintenance
    # ------------------------------------------------------------

    def action_retry(self):
        self.filtered(lambda record: record.state != "done").write(
            {"state": "pending", "attempts": 0, "last_error": False}
        )
        self.env.ref("barneto_mail_imap_sent.ir_cron_imap_sent_queue")._trigger()
        return True

    @api.model
    def _cron_cleanup_done(self, days=DONE_RETENTION_DAYS):
        limit_date = fields.Datetime.now() - timedelta(days=days)
        self.search([("state", "=", "done"), ("date", "<", limit_date)]).unlink()
