"""Mail built in the inbox: reply recipients, threading, HTML and text with the quoted original,
files, Bcc and safe headers."""

import email
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage

from app.database.models import InboxMessage
from app.inbox import reply
from app.inbox.reply import Contact

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
OWN = "sales@acme.example"


def _message(**fields: object) -> InboxMessage:
    values: dict[str, object] = {
        "message_id": "<m2@client.example>",
        "in_reply_to": "<m1@acme.example>",
        "references_header": "<m0@client.example> <m1@acme.example>",
        "from_name": "Priya Patel",
        "from_address": "priya@client.example",
        "to_addresses": [
            {"name": "Sales", "address": "Sales@Acme.example"},
            {"name": "Ben", "address": "ben@client.example"},
        ],
        "cc_addresses": [
            {"name": None, "address": "carol@partner.example"},
            {"name": "Priya again", "address": "PRIYA@client.example"},
        ],
        "reply_to_addresses": [],
        "subject": "Invoice 42",
        "sent_at": datetime(2026, 12, 21, 10, 30, tzinfo=UTC),
        "received_at": datetime(2026, 12, 21, 10, 31, tzinfo=UTC),
        "body_text": "Please pay.\n\n> earlier\nThanks",
    }
    return InboxMessage(**(values | fields))


def _addresses(contacts: list[Contact]) -> list[str | None]:
    return [c["address"] for c in contacts]


def test_reply_goes_to_the_sender_and_reply_all_to_everyone_else_but_us() -> None:
    message = _message()
    assert reply.recipients(message, OWN, reply_all=False) == (
        [{"name": "Priya Patel", "address": "priya@client.example"}],
        [],
    )
    to, cc = reply.recipients(message, OWN, reply_all=True)
    assert _addresses(to) == ["priya@client.example", "ben@client.example"]  # never ourselves
    assert _addresses(cc) == ["carol@partner.example"]  # Priya once, whatever the case


def test_reply_to_wins_and_our_own_mail_is_answered_to_its_recipients() -> None:
    billing = _message(
        reply_to_addresses=[{"name": "Billing", "address": "billing@client.example"}]
    )
    assert _addresses(reply.recipients(billing, OWN, reply_all=False)[0]) == [
        "billing@client.example"
    ]
    ours = _message(from_address="SALES@acme.example")  # in Sent: answer the people it went to
    assert reply.recipients(ours, OWN, reply_all=False) == (
        [{"name": "Ben", "address": "ben@client.example"}],
        [],
    )
    unusable = _message(
        from_address=None,
        to_addresses=[],
        cc_addresses=[
            {"name": None, "address": "not an address"},
            {"name": None, "address": "jörg@client.example"},  # would need SMTPUTF8
        ],
    )
    assert reply.recipients(unusable, OWN, reply_all=True) == ([], [])


def test_threading_headers_follow_the_thread() -> None:
    assert reply.threading(_message()) == (
        "<m2@client.example>",
        "<m0@client.example> <m1@acme.example> <m2@client.example>",
    )
    first = _message(references_header=None, in_reply_to=None)
    assert reply.threading(first) == ("<m2@client.example>", "<m2@client.example>")
    long = _message(references_header=" ".join(f"<r{n}@x.example>" for n in range(30)))
    chain = (reply.threading(long)[1] or "").split()
    assert len(chain) == 20 and chain[0] == "<r0@x.example>" and chain[-1] == "<m2@client.example>"
    junk = _message(message_id="no id", references_header="junk <ok@x.example> more")
    assert reply.threading(junk) == (None, "<ok@x.example>")


def _parse(raw: bytes) -> EmailMessage:
    msg = email.message_from_bytes(raw, policy=policy.default)
    assert isinstance(msg, EmailMessage)
    return msg


def test_a_reply_is_html_and_text_with_the_original_below_an_outlook_header() -> None:
    sent = reply.build_mail(
        own_address=OWN,
        own_name="Sales Team",
        to=[
            {"name": "Priya Patel", "address": "priya@client.example"},
            {"name": "Ben", "address": "ben@client.example"},
        ],
        cc=[{"name": None, "address": "carol@partner.example"}],
        bcc=[],
        subject="Re: Invoice 42",
        html="<p>Paid today.</p><p>Thanks, <b>Zoë</b>!</p>",
        now=NOW,
        original=_message(
            body_html='<p>Please pay.</p><img src="cid:logo@x"><img src="https://x/a.png">'
        ),
    )
    assert sent.raw.isascii() and b"\r\n" in sent.raw  # 7bit, with SMTP line endings
    assert sent.delivered == sent.raw  # no Bcc to leave out
    msg = _parse(sent.raw)
    assert msg["From"] == "Sales Team <sales@acme.example>"
    assert msg["To"] == "Priya Patel <priya@client.example>, Ben <ben@client.example>"
    assert msg["Cc"] == "carol@partner.example"
    assert msg["Subject"] == "Re: Invoice 42"
    assert msg["Date"] == "Wed, 23 Dec 2026 12:00:00 +0000"
    assert msg["In-Reply-To"] == "<m2@client.example>"
    assert msg["References"] == "<m0@client.example> <m1@acme.example> <m2@client.example>"
    assert msg["Message-ID"] == sent.message_id and sent.message_id.endswith("@acme.example>")
    assert msg.get_content_type() == "multipart/alternative"
    html = msg.get_body(("html",)).get_content()  # type: ignore[union-attr]
    assert (
        "<p>Paid today.</p><p>Thanks, <b>Zoë</b>!</p><hr><p>"
        "<b>From:</b> Priya Patel &lt;priya@client.example&gt;<br>"
        "<b>Sent:</b> Monday, 21 December 2026 10:30 UTC<br>"
        "<b>To:</b> Sales &lt;Sales@Acme.example&gt;; Ben &lt;ben@client.example&gt;<br>"
        "<b>Cc:</b> carol@partner.example; Priya again &lt;PRIYA@client.example&gt;<br>"
        "<b>Subject:</b> Invoice 42</p><p>Please pay.</p>"
    ) in html
    assert "cid:" not in html and "https://x/a.png" in html  # inline images aren't carried over
    text = msg.get_body(("plain",)).get_content()  # type: ignore[union-attr]
    assert text.replace("\r\n", "\n") == (
        "Paid today.\nThanks, Zoë!\n"
        "From: Priya Patel <priya@client.example>\n"
        "Sent: Monday, 21 December 2026 10:30 UTC\n"
        "To: Sales <Sales@Acme.example>; Ben <ben@client.example>\n"
        "Cc: carol@partner.example; Priya again <PRIYA@client.example>\n"
        "Subject: Invoice 42\nPlease pay.\n"
    )
    assert sent.recipients == [
        "priya@client.example",
        "ben@client.example",
        "carol@partner.example",
    ]

    text_only = reply.build_mail(
        own_address=OWN,
        own_name=None,
        to=[{"name": None, "address": "priya@client.example"}],
        cc=[],
        bcc=[],
        subject="Re: Invoice 42",
        html="<p>Ok</p>",
        now=NOW,
        original=_message(body_html=None),
    )
    parsed = _parse(text_only.raw)
    assert parsed["From"] == OWN
    assert (
        '<div style="white-space: pre-wrap">Please pay.\n\n&gt; earlier\nThanks</div>'
        in parsed.get_body(("html",)).get_content().replace("\r\n", "\n")  # type: ignore[union-attr]
    )


def test_new_mail_and_forwards_start_threads_and_carry_files_and_bcc() -> None:
    new = reply.build_mail(
        own_address=OWN,
        own_name=None,
        to=[{"name": None, "address": "ann@x.example"}],
        cc=[],
        bcc=[
            {"name": "Boss", "address": "boss@acme.example"},
            {"name": None, "address": "ANN@x.example"},  # on To already
        ],
        subject="Hello",
        html="<p>Hi</p><script>alert(1)</script>",
        now=NOW,
        attachments=[
            reply.Attachment("C:\\Users\\ann\\report.pdf", "application/pdf", b"%PDF-1.7"),
            reply.Attachment("notes", "not a type\r\nX-Evil: 1", b"text"),
            reply.Attachment("fwd.eml", "message/rfc822", b"Subject: x\r\n\r\nhi"),
        ],
    )
    assert new.recipients == ["ann@x.example", "boss@acme.example"]
    filed, delivered = _parse(new.raw), _parse(new.delivered)
    assert filed["Bcc"] == "Boss <boss@acme.example>"  # kept in the copy in Sent
    assert delivered["Bcc"] is None and b"boss@" not in new.delivered  # only on the envelope
    assert filed["In-Reply-To"] is None and filed["References"] is None
    assert "script" not in filed.get_body(("html",)).get_content()  # type: ignore[union-attr]
    assert [
        (p.get_filename(), p.get_content_type(), p.get_content()) for p in filed.iter_attachments()
    ] == [
        ("report.pdf", "application/pdf", b"%PDF-1.7"),
        ("notes", "application/octet-stream", b"text"),
        (
            "fwd.eml",
            "application/octet-stream",
            b"Subject: x\r\n\r\nhi",
        ),  # can't be base64 as message/rfc822
    ]

    forward = reply.build_mail(
        own_address=OWN,
        own_name=None,
        to=[{"name": None, "address": "ann@x.example"}],
        cc=[],
        bcc=[],
        subject="Fw: Invoice 42",
        html="",
        now=NOW,
        original=_message(),
        forward=True,
    )
    fwd = _parse(forward.raw)
    assert fwd["In-Reply-To"] is None and fwd["References"] is None  # a conversation of its own
    text = fwd.get_body(("plain",)).get_content()  # type: ignore[union-attr]
    assert text.startswith("From: Priya Patel <priya@client.example>\r\n")
    assert "Subject: Invoice 42\r\nPlease pay." in text


def test_names_subjects_and_file_names_cannot_add_headers() -> None:
    evil = _message(
        subject="Hi\r\nBcc: everyone@victims.example",
        from_name="Eve\r\nBcc: everyone@victims.example",
    )
    sent = reply.build_mail(
        own_address=OWN,
        own_name="Sales\r\nBcc: x@y.example",
        to=[
            {"name": "Eve\nBcc: a@b.example", "address": "eve@evil.example"},
            {"name": None, "address": "bad\r\nBcc: c@d.example"},  # not an address: left out
        ],
        cc=[],
        bcc=[],
        subject="Re: Hi\r\nBcc: everyone@victims.example",
        html="ok",
        now=NOW,
        original=evil,
        attachments=[reply.Attachment("a\r\nBcc: e@f.example.txt", "text/plain", b"x")],
    )
    msg = _parse(sent.raw)
    assert msg["Bcc"] is None
    assert not any(line.lower().startswith(b"bcc:") for line in sent.raw.split(b"\r\n"))
    assert msg["Subject"] == "Re: Hi Bcc: everyone@victims.example"
    assert sent.recipients == ["eve@evil.example"]


def test_mail_kept_to_send_later_is_the_same_mail_with_a_new_date() -> None:
    bcc: list[Contact] = [
        {"name": f"Hidden Person {n}", "address": f"p{n}@acme.example"} for n in range(9)
    ]
    mail = reply.build_mail(
        own_address=OWN,
        own_name="Sales",
        to=[{"name": "Ann", "address": "ann@client.example"}],
        cc=[],
        bcc=bcc,  # long enough to be folded over several lines
        subject="Plan",
        html="<p>Date: today</p><p>Bcc: nobody</p>",
        now=NOW,
    )
    same = reply.finished_mail(mail.message_id, mail.recipients, mail.raw, NOW)
    assert (same.raw, same.delivered) == (mail.raw, mail.delivered)
    assert same.recipients == mail.recipients and len(same.recipients) == 10
    later = reply.finished_mail(mail.message_id, mail.recipients, mail.raw, NOW.replace(day=28))
    sent = email.message_from_bytes(later.delivered, policy=policy.default)
    assert (sent["Date"].datetime.day, sent["Bcc"]) == (28, None)
    assert later.raw.replace(b"28 Dec", b"23 Dec").replace(b"Mon,", b"Wed,") == mail.raw
