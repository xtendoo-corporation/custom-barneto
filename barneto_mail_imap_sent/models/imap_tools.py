"""Pure helpers for the IMAP protocol details used by the Sent copy.

They have no dependency on the ORM so they can be unit tested in isolation.
"""

import base64
import re

LIST_RESPONSE_RE = re.compile(
    r'^\((?P<flags>[^)]*)\)\s+(?P<delimiter>"(?:[^"\\]|\\.)*"|NIL)\s+(?P<name>.*)$',
    re.IGNORECASE,
)
MODIFIED_BASE64_RE = re.compile(r"&([^-]*)-")


def imap_utf7_encode(text):
    """Encode a folder name with the IMAP modified UTF-7 (RFC 3501, 5.1.3)."""
    result = []
    pending = []

    def flush_pending():
        if pending:
            encoded = base64.b64encode("".join(pending).encode("utf-16-be"))
            encoded = encoded.decode("ascii").rstrip("=").replace("/", ",")
            result.append(f"&{encoded}-")
            pending.clear()

    for char in text:
        if 0x20 <= ord(char) <= 0x7E:
            flush_pending()
            result.append("&-" if char == "&" else char)
        else:
            pending.append(char)
    flush_pending()
    return "".join(result)


def imap_utf7_decode(value):
    """Decode a folder name encoded with the IMAP modified UTF-7."""
    if isinstance(value, bytes):
        value = value.decode("ascii", errors="replace")

    def decode_chunk(match):
        chunk = match.group(1)
        if not chunk:
            return "&"
        chunk = chunk.replace(",", "/")
        chunk += "=" * (-len(chunk) % 4)
        return base64.b64decode(chunk).decode("utf-16-be")

    return MODIFIED_BASE64_RE.sub(decode_chunk, value)


def imap_quote(value):
    """Return ``value`` as an IMAP quoted string."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def imap_mailbox(folder_name):
    """Return the wire representation of a folder name (encoded and quoted)."""
    return imap_quote(imap_utf7_encode(folder_name))


def _unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        value = value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return value


def parse_list_response(data):
    """Parse the data returned by ``IMAP4.list()``.

    Each item is either ``bytes`` or a ``(bytes, bytes)`` tuple when the server
    sends the folder name as a literal.

    :return: list of dicts with ``name`` (decoded), ``delimiter`` and ``flags``
        (lowercase set, e.g. ``{"\\sent"}``)
    """
    folders = []
    for item in data or []:
        literal_name = None
        if isinstance(item, tuple):
            item, literal_name = item[0], item[1]
        if not item:
            continue
        line = (
            item.decode("utf-8", errors="replace") if isinstance(item, bytes) else item
        )
        match = LIST_RESPONSE_RE.match(line.strip())
        if not match:
            continue
        if literal_name is not None:
            raw_name = literal_name.decode("utf-8", errors="replace")
        else:
            raw_name = _unquote(match.group("name"))
        delimiter = match.group("delimiter")
        folders.append(
            {
                "name": imap_utf7_decode(raw_name),
                "delimiter": "" if delimiter.upper() == "NIL" else _unquote(delimiter),
                "flags": {flag.lower() for flag in match.group("flags").split()},
            }
        )
    return folders


def resolve_folder_name(wanted, folders):
    """Return the existing folder name that matches ``wanted``.

    The user may type the folder with "/" or "." regardless of the delimiter
    used by the server, and with a different case. If nothing matches, the
    name is returned unchanged and the server will decide.
    """
    wanted = (wanted or "").strip()
    names = [folder["name"] for folder in folders]
    if wanted in names:
        return wanted
    candidates = {wanted}
    for folder in folders:
        delimiter = folder["delimiter"]
        if delimiter:
            candidates.add(wanted.replace("/", delimiter).replace(".", delimiter))
    lowered = {candidate.lower() for candidate in candidates}
    for name in names:
        if name in candidates:
            return name
    for name in names:
        if name.lower() in lowered:
            return name
    return wanted
