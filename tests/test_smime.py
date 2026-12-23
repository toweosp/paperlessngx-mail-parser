import subprocess
from base64 import encodebytes
from contextlib import _GeneratorContextManager
from email import message_from_bytes
from email.message import Message
from pathlib import Path

import pytest
from imap_tools.message import MailMessage
from paperless.parsers import ParserContext
from paperless_mail.models import MailRule

from paperlessngx_mail_parser.smime import (
    extract_signed_content,
    unwrap_signed_message,
)

SIGNED_DATA = bytes.fromhex("06092a864886f70d010702")
ENVELOPED_DATA = bytes.fromhex("06092a864886f70d010703")
DATA = bytes.fromhex("06092a864886f70d010701")


def tlv(tag: int, *values: bytes) -> bytes:
    """Encode an element with definite length."""
    value = b"".join(values)
    return bytes([tag, 0x82]) + len(value).to_bytes(2) + value


def signed(*encapsulated: bytes) -> bytes:
    signed_data = tlv(
        0x30, tlv(0x02, b"\x01"), tlv(0x31), tlv(0x30, DATA, *encapsulated)
    )
    return tlv(0x30, SIGNED_DATA, tlv(0xA0, signed_data))


def smime_mail(payload: bytes) -> Message:
    message = Message()
    message["Subject"] = "outer"
    message["Content-Type"] = "application/pkcs7-mime"
    message["Content-Transfer-Encoding"] = "base64"
    message.set_payload(encodebytes(payload).decode())
    return message


@pytest.fixture
def sample(samples_dir: Path) -> Path:
    return samples_dir / "smime_opaque_signed.eml"


def test_extract_definite_length():
    content = tlv(0xA0, tlv(0x04, b"hello"))
    assert extract_signed_content(signed(content)) == b"hello"


def test_extract_chunked():
    content = tlv(0xA0, tlv(0x24, tlv(0x04, b"hel"), tlv(0x04, b"lo")))
    assert extract_signed_content(signed(content)) == b"hello"


def test_extract_without_embedded_content():
    assert extract_signed_content(signed()) is None


def test_every_truncation_is_rejected():
    data = signed(tlv(0xA0, tlv(0x04, b"hello")))
    for length in range(len(data)):
        with pytest.raises(ValueError):
            extract_signed_content(data[:length])


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"garbage",
        b"\x30\x80" * 100,
        tlv(0x30, ENVELOPED_DATA, tlv(0xA0, tlv(0x30))),
    ],
    ids=["empty", "garbage", "too_deep", "encrypted"],
)
def test_unreadable_messages_are_left_unchanged(payload: bytes):
    message = smime_mail(payload)
    before = message.as_bytes()
    assert not unwrap_signed_message(message)
    assert message.as_bytes() == before


def test_unwrap_nested_signatures():
    inner = signed(tlv(0xA0, tlv(0x04, b"Content-Type: text/plain\r\n\r\nhello")))
    outer_content = (
        b"Subject: inner\r\nContent-Type: application/pkcs7-mime\r\n"
        b"Content-Transfer-Encoding: base64\r\n\r\n" + encodebytes(inner)
    )
    message = smime_mail(signed(tlv(0xA0, tlv(0x04, outer_content))))
    assert unwrap_signed_message(message)
    assert message.get_content_type() == "text/plain"
    assert message.get_payload(decode=True) == b"hello"
    assert message.get_all("Subject") == ["outer"]


def test_unwrap_leaves_other_mails_unchanged(samples_dir: Path):
    raw = (samples_dir / "html_content_attachment.eml").read_bytes()
    message = message_from_bytes(raw)
    before = message.as_bytes()
    assert not unwrap_signed_message(message)
    assert message.as_bytes() == before


def test_unwrap_sample(sample: Path):
    mail = MailMessage.from_bytes(sample.read_bytes())
    assert unwrap_signed_message(mail.obj)

    assert mail.from_ == "erika.testfrau@example.com"
    assert mail.subject == "Testmail S/MIME opaque signiert – Import-Prüfung"
    assert (
        "Umlaute und Sonderzeichen: ä ö ü Ä Ö Ü ß € \u201eAnführungszeichen\u201c"
        in mail.text
    )
    assert "cid:logo001.png@beispiel.example" in mail.html
    assert [(a.filename, a.content_disposition) for a in mail.attachments] == [
        ("logo001.png", "inline"),
        ("Testanhang.txt", "attachment"),
    ]
    assert mail.attachments[0].payload.startswith(b"\x89PNG")
    # spans several chunks of the signed content
    assert "Zeile 120:" in mail.attachments[1].payload.decode()


@pytest.mark.parametrize(
    "consumption_scope",
    [MailRule.ConsumptionScope.EML_ONLY, MailRule.ConsumptionScope.EVERYTHING],
)
@pytest.mark.django_db
def test_parse_sample(
    make_mail_parser: _GeneratorContextManager,
    sample: Path,
    monkeypatch: pytest.MonkeyPatch,
    consumption_scope: MailRule.ConsumptionScope,
):
    """The attachments must be included regardless of the consumption scope."""
    rule = MailRule(
        pdf_layout=MailRule.PdfLayout.TEXT_HTML, consumption_scope=consumption_scope
    )
    monkeypatch.setattr(MailRule.objects, "get", lambda pk: rule)

    with make_mail_parser as parser:
        parser.configure(ParserContext(mailrule_id=1))
        parser.parse(document_path=sample, mime_type="message/rfc822")
        text = parser.get_text()
        pdf_text = subprocess.run(
            ["pdftotext", "-layout", str(parser._archive_path), "-"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    for result in (text, pdf_text):
        assert "Viele Grüße" in result
        assert "Testanhang.txt" in result
        assert "Zeile 120:" in result
        assert "smime.p7m" not in result
