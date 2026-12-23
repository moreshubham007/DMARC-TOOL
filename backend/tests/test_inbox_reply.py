"""Replies built from a copied message: recipients, subject, threading, the quote, safe headers."""

import email
from datetime import UTC, datetime
from email import policy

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


def test_subjects_get_one_re() -> None:
    assert reply.subject("Invoice 42") == "Re: Invoice 42"
    assert reply.subject("RE: Invoice 42") == "RE: Invoice 42"
    assert reply.subject("Re[2]: Invoice 42") == "Re[2]: Invoice 42"
    assert reply.subject(None) == "Re:"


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


def test_a_reply_is_plain_text_with_the_original_quoted() -> None:
    sent = reply.build(
        _message(),
        own_address=OWN,
        own_name="Sales Team",
        text="Paid today.\r\nThanks, Zoë!\n",
        reply_all=True,
        now=NOW,
    )
    assert sent.raw.isascii() and b"\r\n" in sent.raw  # 7bit, with SMTP line endings
    msg = email.message_from_bytes(sent.raw, policy=policy.default)
    assert msg["From"] == "Sales Team <sales@acme.example>"
    assert msg["To"] == "Priya Patel <priya@client.example>, Ben <ben@client.example>"
    assert msg["Cc"] == "carol@partner.example"
    assert msg["Subject"] == "Re: Invoice 42"
    assert msg["Date"] == "Wed, 23 Dec 2026 12:00:00 +0000"
    assert msg["In-Reply-To"] == "<m2@client.example>"
    assert msg["References"] == "<m0@client.example> <m1@acme.example> <m2@client.example>"
    assert msg["Message-ID"] == sent.message_id and sent.message_id.endswith("@acme.example>")
    assert msg.get_content().replace("\r\n", "\n") == (
        "Paid today.\nThanks, Zoë!\n\n"
        "On Mon, 21 Dec 2026 at 10:30 UTC, Priya Patel <priya@client.example> wrote:\n"
        "> Please pay.\n>\n> > earlier\n> Thanks\n"
    )
    assert sent.recipients == [
        "priya@client.example",
        "ben@client.example",
        "carol@partner.example",
    ]

    plain = reply.build(
        _message(body_text=None),
        own_address=OWN,
        own_name=None,
        text="Ok",
        reply_all=False,
        now=NOW,
    )
    parsed = email.message_from_bytes(plain.raw, policy=policy.default)
    assert parsed["From"] == OWN and parsed.get_content() == "Ok\r\n"


def test_names_and_subjects_from_mail_cannot_add_headers() -> None:
    evil = _message(
        subject="Hi\r\nBcc: everyone@victims.example",
        from_name="Eve\r\nBcc: everyone@victims.example",
        reply_to_addresses=[{"name": "Eve\nBcc: a@b.example", "address": "eve@evil.example"}],
        cc_addresses=[{"name": None, "address": "bad\r\nBcc: c@d.example"}],
    )
    sent = reply.build(
        evil,
        own_address=OWN,
        own_name="Sales\r\nBcc: x@y.example",
        text="ok",
        reply_all=True,
        now=NOW,
    )
    msg = email.message_from_bytes(sent.raw, policy=policy.default)
    assert msg["Bcc"] is None
    assert not any(line.lower().startswith(b"bcc:") for line in sent.raw.split(b"\r\n"))
    assert msg["Subject"] == "Re: Hi Bcc: everyone@victims.example"
    assert sent.recipients == ["eve@evil.example", "ben@client.example"]
