from odoo.tests import BaseCase, tagged

from ..models.imap_tools import (
    imap_mailbox,
    imap_quote,
    imap_utf7_decode,
    imap_utf7_encode,
    parse_list_response,
    resolve_folder_name,
)


@tagged("post_install", "-at_install")
class TestImapTools(BaseCase):
    def test_utf7_round_trip(self):
        cases = {
            "Sent": "Sent",
            "Entwürfe": "Entw&APw-rfe",
            "Elementos enviados": "Elementos enviados",
            "Envíos & más": "Env&AO0-os &- m&AOE-s",
            "日本語": "&ZeVnLIqe-",
        }
        for decoded, encoded in cases.items():
            self.assertEqual(imap_utf7_encode(decoded), encoded)
            self.assertEqual(imap_utf7_decode(encoded), decoded)
            self.assertEqual(imap_utf7_decode(encoded.encode()), decoded)

    def test_quote_and_mailbox(self):
        self.assertEqual(imap_quote('a "b" \\c'), '"a \\"b\\" \\\\c"')
        self.assertEqual(imap_mailbox("INBOX.Envíos"), '"INBOX.Env&AO0-os"')

    def test_parse_list_response(self):
        folders = parse_list_response(
            [
                b'(\\HasNoChildren \\Sent) "." "INBOX.Enviados"',
                b'(\\HasChildren) "/" INBOX',
                (b'(\\HasNoChildren) "/" {11}', b"Entw&APw-rfe"),
                b"(\\Noselect) NIL Public",
                b"garbage",
                None,
            ]
        )
        self.assertEqual(
            [folder["name"] for folder in folders],
            ["INBOX.Enviados", "INBOX", "Entwürfe", "Public"],
        )
        self.assertEqual(folders[0]["delimiter"], ".")
        self.assertIn("\\sent", folders[0]["flags"])
        self.assertEqual(folders[3]["delimiter"], "")

    def test_resolve_folder_name(self):
        dotted = [
            {"name": "INBOX", "delimiter": ".", "flags": set()},
            {"name": "INBOX.Enviados", "delimiter": ".", "flags": set()},
        ]
        slashed = [{"name": "INBOX/Sent", "delimiter": "/", "flags": set()}]
        self.assertEqual(
            resolve_folder_name("INBOX.Enviados", dotted), "INBOX.Enviados"
        )
        self.assertEqual(
            resolve_folder_name("INBOX/Enviados", dotted), "INBOX.Enviados"
        )
        self.assertEqual(
            resolve_folder_name("inbox.enviados", dotted), "INBOX.Enviados"
        )
        self.assertEqual(resolve_folder_name("INBOX.Sent", slashed), "INBOX/Sent")
        self.assertEqual(resolve_folder_name(" Missing ", dotted), "Missing")
