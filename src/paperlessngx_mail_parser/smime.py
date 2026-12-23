"""Unwrapping of opaque signed S/MIME messages (RFC 8551, RFC 5652).

In an opaque signed e-mail the whole content, including the attachments, is
embedded in a CMS SignedData structure (smime.p7m). Such structures are often
BER encoded with indefinite lengths, which strict DER parsers reject, so the few
fields needed are read here directly.

Signatures are NOT verified.
"""

import logging
from email import message_from_bytes
from email.message import Message

logger = logging.getLogger("paperless.parsing.mail")

_SMIME_CONTENT_TYPES = ("application/pkcs7-mime", "application/x-pkcs7-mime")
_OID_SIGNED_DATA = bytes.fromhex("2a864886f70d010702")  # 1.2.840.113549.1.7.2

_TAG_OID = 0x06
_TAG_OCTET_STRING = 0x04
_TAG_OCTET_STRING_CONSTRUCTED = 0x24
_TAG_SEQUENCE = 0x30
_TAG_CONTEXT_0 = 0xA0

_MAX_BER_DEPTH = 32
_MAX_SIGNATURE_LAYERS = 5

# (tag, value): the value is a list of elements if the tag is a constructed one
type _Element = tuple[int, bytes | list[_Element]]


def _read_element(data: bytes, pos: int, end: int, depth: int = 0) -> tuple[_Element, int]:
    """Read the BER element at pos, return it and the position following it."""
    if depth > _MAX_BER_DEPTH:
        raise ValueError("BER structure nested too deeply")
    if pos + 2 > end:
        raise ValueError("truncated BER element")

    tag, length = data[pos], data[pos + 1]
    pos += 2
    if tag & 0x1F == 0x1F:
        raise ValueError("unsupported BER tag")

    indefinite = length == 0x80
    if indefinite:
        if not tag & 0x20:
            raise ValueError("indefinite length of primitive BER element")
    else:
        if length > 0x80:
            length_end = pos + (length & 0x7F)
            if length_end > end:
                raise ValueError("truncated BER length")
            length = int.from_bytes(data[pos:length_end])
            pos = length_end
        if length > end - pos:
            raise ValueError("truncated BER element")
        end = pos + length

    if not tag & 0x20:
        return (tag, data[pos:end]), end

    children: list[_Element] = []
    while indefinite or pos < end:
        if indefinite and data[pos : min(pos + 2, end)] == b"\0\0":
            return (tag, children), pos + 2
        child, pos = _read_element(data, pos, end, depth + 1)
        children.append(child)
    return (tag, children), end


def _children(element: _Element, expected_tag: int) -> list[_Element]:
    tag, value = element
    if tag != expected_tag or not isinstance(value, list) or not value:
        raise ValueError("unexpected CMS structure")
    return value


def _octets(element: _Element) -> bytes:
    """Return the value of an OCTET STRING, which might be split into chunks."""
    tag, value = element
    if tag == _TAG_OCTET_STRING and isinstance(value, bytes):
        return value
    if tag == _TAG_OCTET_STRING_CONSTRUCTED and isinstance(value, list):
        return b"".join(_octets(chunk) for chunk in value)
    raise ValueError("unexpected CMS structure")


def extract_signed_content(data: bytes) -> bytes | None:
    """
    Return the content embedded in a CMS SignedData structure.

    Returns None if there is none, i.e. if data is another type of CMS structure
    (e.g. encrypted) or has no embedded content (e.g. certificates only).
    Raises ValueError if data is malformed.
    """
    root, _ = _read_element(data, 0, len(data))
    content_info = _children(root, _TAG_SEQUENCE)
    if content_info[0] != (_TAG_OID, _OID_SIGNED_DATA):
        return None
    if len(content_info) < 2:
        raise ValueError("unexpected CMS structure")

    # SignedData: version, digestAlgorithms, encapContentInfo, ...
    signed_data = _children(
        _children(content_info[1], _TAG_CONTEXT_0)[0], _TAG_SEQUENCE
    )
    if len(signed_data) < 3:
        raise ValueError("unexpected CMS structure")

    # EncapsulatedContentInfo: eContentType, eContent (optional)
    encapsulated = _children(signed_data[2], _TAG_SEQUENCE)
    if len(encapsulated) < 2:
        return None
    return _octets(_children(encapsulated[1], _TAG_CONTEXT_0)[0])


def unwrap_signed_message(message: Message) -> bool:
    """
    Replace the body of an opaque signed message by the content that was signed.

    The headers of the message (sender, subject, ...) are kept, except for those
    describing the body. Any other message, including encrypted and malformed
    ones, is left unchanged.

    Returns whether signed content was unwrapped.
    """
    unwrapped = False
    for _ in range(_MAX_SIGNATURE_LAYERS):
        if message.get_content_type() not in _SMIME_CONTENT_TYPES:
            break
        try:
            content = extract_signed_content(message.get_payload(decode=True) or b"")
        except ValueError as err:
            logger.warning("Could not read S/MIME content of e-mail: %s", err)
            break
        if content is None:
            logger.warning(
                "S/MIME content of e-mail is encrypted or has no signed content"
            )
            break

        inner = message_from_bytes(content)
        for name in set(message.keys()):
            if name.lower().startswith("content-"):
                del message[name]
        for name, value in inner.items():
            if name.lower().startswith("content-"):
                message[name] = value
        message.set_payload(inner.get_payload())
        unwrapped = True
    return unwrapped
