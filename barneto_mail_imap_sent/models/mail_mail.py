from odoo import models, tools

from .ir_mail_server import IMAP_SENT_MAIL_HEADER, IMAP_SENT_SERVER_HEADER

# Message types written by people (chatter, send wizards) or by automated
# acknowledgments sent to customers. See mail.message.message_type.
IMAP_SENT_MESSAGE_TYPES = ("comment", "auto_comment")
IMAP_SENT_EXCLUDED_MODELS = ("discuss.channel",)


class MailMail(models.Model):
    _inherit = "mail.mail"

    def _prepare_outgoing_list(
        self, mail_server=False, recipients_follower_status=None
    ):
        """Tag each outgoing email with its mail.mail and resolved mail server.

        The tags are private headers that ir.mail_server.send_email() removes
        before the SMTP delivery.
        """
        email_list = super()._prepare_outgoing_list(
            mail_server=mail_server,
            recipients_follower_status=recipients_follower_status,
        )
        mail_server_model = self.env["ir.mail_server"].sudo()
        if not mail_server_model.search_count(
            [("imap_sent_enabled", "=", True)], limit=1
        ):
            return email_list
        server = mail_server or self.mail_server_id
        for email in email_list:
            headers = dict(email["headers"])
            headers[IMAP_SENT_MAIL_HEADER] = str(self.id)
            if server:
                headers[IMAP_SENT_SERVER_HEADER] = str(server.id)
            email["headers"] = headers
        return email_list

    def _imap_sent_is_copyable(self):
        """Tell whether this email goes to customers or vendors from a document.

        Internal and automatic notifications of Odoo are excluded:

        * ``notification`` (tracking, system messages), ``user_notification``
          (activity assignments, follower invitations) and ``email_outgoing``
          (emails sent directly from a template: password reset, signup and
          portal invitations, digests...) message types;
        * internal subtypes (log notes, activities);
        * emails not linked to a document and discuss channels;
        * emails whose recipients are all internal users (the copy of a
          message notified to the internal followers).
        """
        self.ensure_one()
        if self.message_type not in IMAP_SENT_MESSAGE_TYPES:
            return False
        if not self.subtype_id or self.subtype_id.internal:
            return False
        if not self.model or not self.res_id:
            return False
        if self.model in IMAP_SENT_EXCLUDED_MODELS:
            return False
        return self._imap_sent_has_external_recipient()

    def _imap_sent_has_external_recipient(self):
        self.ensure_one()
        partners = self.recipient_ids.with_context(active_test=False)
        internal_partners = partners.filtered(
            lambda partner: partner.user_ids.filtered(lambda user: not user.share)
        )
        if partners - internal_partners:
            return True
        email_to = tools.mail.email_normalize_all(self.email_to or "")
        if not email_to:
            return False
        internal_users = (
            self.env["res.users"]
            .sudo()
            .with_context(active_test=False)
            .search([("share", "=", False), ("email_normalized", "in", email_to)])
        )
        internal_emails = set(internal_users.mapped("email_normalized"))
        return any(email not in internal_emails for email in email_to)
