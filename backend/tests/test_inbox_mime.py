"""Parsing fetched mail for the master inbox (app/inbox/mime.py). All mail is synthetic."""

from datetime import UTC, datetime
from email.message import EmailMessage

from app.inbox.mime import (
    BODY_LIMIT,
    ParsedMessage,
    find_attachment,
    html_to_text,
    parse_message,
    sanitize_html,
)


def _mail(**headers: str) -> EmailMessage:
    msg = EmailMessage()
    for name, value in headers.items():
        msg[name.replace("_", "-")] = value
    return msg


def test_headers_text_and_html_of_a_reply() -> None:
    msg = _mail(
        From='"Doe, Jane" <jane@client.example>',
        To="sales@acme.example, Bob <bob@acme.example>",
        Cc="cc@acme.example",
        Subject="=?utf-8?q?R=C3=A9union_demain?=",
        Date="Tue, 14 Jul 2026 09:30:00 +0200",
        Message_ID="<reply-1@client.example>",
        In_Reply_To="<original@acme.example>",
        References="<first@acme.example> <original@acme.example>",
    )
    msg.set_content("Sounds good, see you then.\n\n> Can we meet?")
    msg.add_alternative("<p>Sounds <b>good</b>, see you then.</p>", subtype="html")

    parsed = parse_message(msg.as_bytes())

    assert parsed.from_name == "Doe, Jane"
    assert parsed.from_address == "jane@client.example"
    assert parsed.to == [
        {"name": None, "address": "sales@acme.example"},
        {"name": "Bob", "address": "bob@acme.example"},
    ]
    assert parsed.cc == [{"name": None, "address": "cc@acme.example"}]
    assert parsed.subject == "Réunion demain"
    assert parsed.sent_at == datetime(2026, 7, 14, 7, 30, tzinfo=UTC)
    assert parsed.message_id == "<reply-1@client.example>"
    assert parsed.in_reply_to == "<original@acme.example>"
    assert parsed.references == "<first@acme.example> <original@acme.example>"
    assert parsed.thread_key == "<first@acme.example>"  # the conversation's first message
    assert parsed.body_text is not None and parsed.body_text.startswith("Sounds good")
    assert parsed.body_html == "<p>Sounds <b>good</b>, see you then.</p>\n"
    assert parsed.snippet == "Sounds good, see you then. > Can we meet?"
    assert parsed.attachments == []


def test_without_references_the_conversation_is_the_parent_or_the_message_itself() -> None:
    parent = ParsedMessage(message_id="<b@x.example>", in_reply_to="Jane's <a@x.example>")
    assert parent.thread_key == "<a@x.example>"
    own = ParsedMessage(message_id="<a@x.example>", references="none")
    assert own.thread_key == "<a@x.example>"
    assert ParsedMessage(message_id="no brackets").thread_key is None


def test_html_is_sanitized_and_gives_the_text_when_there_is_no_text_part() -> None:
    msg = _mail(From="news@shop.example", Subject="Sale")
    msg.set_content(
        "<html><head><title>Hidden</title><style>p{color:red}</style></head><body>"
        '<script>alert("x")</script><p onclick="steal()" style="color:#333">Big sale</p>'
        '<a href="javascript:alert(1)">bad link</a> <a href="https://shop.example/">shop</a>'
        '<img src="https://tracker.example/pixel.gif" width="1"><form><input></form>'
        "<iframe src='https://evil.example'></iframe><div>Second line</div></body></html>",
        subtype="html",
    )

    parsed = parse_message(msg.as_bytes())

    html = parsed.body_html or ""
    for gone in ("script", "alert", "onclick", "javascript:", "<form", "<input", "iframe"):
        assert gone not in html
    for gone in ("Hidden", "color:red"):  # the title and style blocks' content
        assert gone not in html
    assert '<p style="color:#333">Big sale</p>' in html
    assert '<a href="https://shop.example/" rel="noopener noreferrer">shop</a>' in html
    assert '<img src="https://tracker.example/pixel.gif" width="1">' in html  # blocked by CSP
    assert parsed.body_text == "Big sale\nbad link shop\nSecond line"
    assert parsed.snippet == "Big sale bad link shop Second line"


def test_attachments_are_listed_with_their_imap_part_numbers() -> None:
    msg = _mail(From="a@x.example", Subject="Files")
    msg.set_content("See attached.")
    msg.add_alternative("<p>See attached.</p>", subtype="html")
    msg.add_attachment(
        b"%PDF-1.7 data", maintype="application", subtype="pdf", filename="quote.pdf"
    )
    msg.add_attachment("a,b\n1,2\n", subtype="csv", filename="=?utf-8?q?pr=C3=ACces.csv?=")
    inner = _mail(From="b@y.example", Subject="Forwarded")
    inner.set_content("inner")
    msg.add_attachment(inner)

    parsed = parse_message(msg.as_bytes())

    assert parsed.body_text == "See attached.\n"
    assert parsed.attachments == [
        {"part": "2", "filename": "quote.pdf", "content_type": "application/pdf", "size": 13},
        {"part": "3", "filename": "prìces.csv", "content_type": "text/csv", "size": 8},
        {"part": "4", "filename": None, "content_type": "message/rfc822", "size": None},
    ]


def test_a_listed_part_number_finds_that_attachment_again() -> None:
    msg = _mail(From="a@x.example", Subject="Files")
    msg.set_content("See attached.")
    msg.add_alternative("<p>See attached.</p>", subtype="html")
    msg.add_attachment(b"%PDF-1.7 data", maintype="application", subtype="pdf", filename="q.pdf")
    inner = _mail(From="b@y.example", Subject="Forwarded")
    inner.set_content("inner")
    msg.add_attachment(inner)
    raw = msg.as_bytes()

    assert [a["part"] for a in parse_message(raw).attachments] == ["2", "3"]
    assert find_attachment(raw, "2") == (b"%PDF-1.7 data", "q.pdf", "application/pdf")
    forwarded = find_attachment(raw, "3")
    assert forwarded is not None and forwarded[1:] == (None, "message/rfc822")
    assert b"Subject: Forwarded" in forwarded[0] and b"inner" in forwarded[0]
    for number in ("1", "2.1", "9", "0", "", "x", "1.1.1"):  # containers and nonsense
        assert find_attachment(raw, number) is None, number
    assert find_attachment(raw, "1.2") == (b"<p>See attached.</p>\n", None, "text/html")

    single = _mail(From="a@x.example", Content_Type="application/pdf")
    single.set_payload(b"%PDF raw")
    assert find_attachment(single.as_bytes(), "1") == (b"%PDF raw", None, "application/pdf")
    assert find_attachment(single.as_bytes(), "2") is None


def test_inline_images_keep_their_content_id() -> None:
    msg = _mail(From="a@x.example", Subject="Logo")
    msg.set_content("<p>Hi <img src='cid:logo1'></p>", subtype="html")
    msg.add_related(b"\x89PNG", maintype="image", subtype="png", cid="<logo1>")
    parsed = parse_message(msg.as_bytes())
    assert '<img src="cid:logo1">' in (parsed.body_html or "")
    assert parsed.attachments == [
        {
            "part": "2",
            "filename": None,
            "content_type": "image/png",
            "size": 4,
            "content_id": "logo1",
        }
    ]


def test_broken_mail_never_raises() -> None:
    raw = (
        b"From: =?bogus?q?x?= <<<>>>\r\n"
        b"To: undisclosed-recipients:;\r\n"
        b"Subject: nul \x00 byte\r\n"
        b"Date: not a date\r\n"
        b"Content-Type: multipart/mixed; boundary=nope\r\n\r\n"
        b"no boundary ever appears\x00"
    )
    parsed = parse_message(raw)
    assert parsed.subject == "nul byte"
    assert parsed.sent_at is None
    assert parsed.from_address is None
    assert parse_message(b"").subject is None
    unknown_charset = _mail(Subject="x")
    unknown_charset.set_content(b"caf\xe9", maintype="text", subtype="plain")
    unknown_charset.replace_header("Content-Type", "text/plain; charset=x-made-up")
    assert parse_message(unknown_charset.as_bytes()).body_text == "caf�"


def test_long_bodies_are_cut_to_the_limit() -> None:
    msg = _mail(Subject="Long")
    msg.set_content("<p>" + "word " * BODY_LIMIT + "</p>", subtype="html")
    parsed = parse_message(msg.as_bytes())
    assert len(parsed.body_html or "") <= BODY_LIMIT + 10  # the re-clean may close a tag
    assert len(parsed.body_text or "") <= BODY_LIMIT


def test_html_to_text_and_sanitize_helpers() -> None:
    assert html_to_text("<div>a</div><div>b<br>c</div>&amp; d") == "a\nb\nc\n& d"
    assert sanitize_html('<a href="cid:x" onmouseover="x()">x</a>') == (
        '<a href="cid:x" rel="noopener noreferrer">x</a>'
    )
