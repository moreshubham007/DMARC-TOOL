"""IMAP response parsing for the master inbox (app/inbox/imap_client.py). No network."""

from datetime import UTC, datetime

from app.database.models.enums import InboxFolderRole
from app.inbox.imap_client import (
    Moved,
    all_mail,
    decode_mutf7,
    parse_copyuid,
    parse_fetch,
    parse_list,
    quote,
)


def test_folder_names_in_modified_utf7_are_decoded() -> None:
    assert decode_mutf7("Entw&APw-rfe") == "Entwürfe"
    assert decode_mutf7("&ZeVnLIqe-") == "日本語"
    assert decode_mutf7("Tom &- Jerry") == "Tom & Jerry"
    assert decode_mutf7("Broken &AB-") == "Broken &AB-"  # left as is, never raises


def test_folders_get_roles_and_gmail_views_are_skipped() -> None:
    folders = parse_list(
        [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasChildren \\Noselect) "/" "[Gmail]"',
            b'(\\All \\HasNoChildren) "/" "[Gmail]/All Mail"',
            b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"',
            b'(\\HasNoChildren \\Junk) "/" "[Gmail]/Spam"',
            b'(\\Flagged \\HasNoChildren) "/" "[Gmail]/Starred"',
            b'(\\HasNoChildren \\Important) "/" "[Gmail]/Important"',
            b'(\\HasNoChildren) "/" "Clients/Acme"',
            b'(\\HasNoChildren) "/" Receipts',
        ]
    )
    assert [(f.name, f.display_name, f.role) for f in folders] == [
        ("INBOX", "Inbox", InboxFolderRole.INBOX),
        ("[Gmail]/Sent Mail", "Sent Mail", InboxFolderRole.SENT),
        ("[Gmail]/Spam", "Spam", InboxFolderRole.JUNK),
        ("Clients/Acme", "Clients/Acme", InboxFolderRole.OTHER),
        ("Receipts", "Receipts", InboxFolderRole.OTHER),
    ]


def test_roles_come_from_names_when_the_server_has_no_special_use() -> None:
    folders = parse_list(
        [
            b'(\\HasNoChildren) "." "INBOX.Sent Items"',
            b'(\\HasNoChildren) "." INBOX.Trash',
            b'(\\HasNoChildren) "." "Junk E-mail"',
            b'(\\HasNoChildren) "." "INBOX.Clients.Sent"',  # a client's folder, not Sent
            (b'(\\HasNoChildren) "/" {14}', b'Quoted "name"!'),  # a literal name
            b'(\\HasNoChildren) "/" "Entw&APw-rfe"',
        ]
    )
    assert [(f.display_name, f.role) for f in folders] == [
        ("Sent Items", InboxFolderRole.SENT),
        ("Trash", InboxFolderRole.TRASH),
        ("Junk E-mail", InboxFolderRole.JUNK),
        ("Clients/Sent", InboxFolderRole.OTHER),
        ('Quoted "name"!', InboxFolderRole.OTHER),
        ("Entwürfe", InboxFolderRole.OTHER),  # names are matched in English only
    ]
    assert folders[0].name == "INBOX.Sent Items"  # commands use the server's own name


def test_names_are_quoted_for_commands() -> None:
    assert quote('Sent "old" \\ stuff') == '"Sent \\"old\\" \\\\ stuff"'


def test_fetch_responses_with_items_before_and_after_the_body() -> None:
    raw = b"Subject: hi\r\n\r\nbody"
    messages = parse_fetch(
        [
            (
                b'1 (UID 41 RFC822.SIZE 9000 INTERNALDATE "17-Jul-2026 02:44:25 -0700" '
                b"BODY[]<0> {%d}" % len(raw),
                raw,
            ),
            b" FLAGS (\\Seen \\Answered))",
            b"7 (FLAGS (\\Deleted))",  # unsolicited: no UID, ignored
            # GreenMail's shape: UID late, no space before the literal
            (b"2 (FLAGS (\\Flagged $Label) UID 42 BODY[]<0>{%d}" % len(raw), raw),
            b")",
        ]
    )
    assert [(m.uid, m.flags, m.size, m.raw) for m in messages] == [
        (41, frozenset({"\\seen", "\\answered"}), 9000, raw),
        (42, frozenset({"\\flagged", "$label"}), len(raw), raw),
    ]
    assert messages[0].received_at == datetime(2026, 7, 17, 9, 44, 25, tzinfo=UTC)
    assert messages[1].received_at is None


def test_flags_only_fetch() -> None:
    messages = parse_fetch([b"1 (UID 5 FLAGS () MODSEQ (12))", b"2 (UID 6 FLAGS (\\Seen))"])
    assert {m.uid: m.flags for m in messages} == {5: frozenset(), 6: frozenset({"\\seen"})}


def test_new_uids_are_read_from_copyuid() -> None:
    assert parse_copyuid([b"38505 304,319:320 3956:3958"]) == Moved(
        38505, {304: 3956, 319: 3957, 320: 3958}
    )
    assert parse_copyuid([b"7 79,79:80 1,1:2"]) == Moved(7, {79: 1, 80: 2})  # GreenMail
    assert parse_copyuid([None]) is None  # the server didn't say
    assert parse_copyuid([b"7 1:3 4:5"]) is None  # not one new UID each
    assert parse_copyuid([b"7 1:4000000000 1:4000000000"]) is None  # no huge lists
    assert parse_copyuid([b"7 a b"]) is None


def test_gmails_all_mail_is_found_for_archiving() -> None:
    listed = [
        b'(\\HasNoChildren) "/" "INBOX"',
        b'(\\All \\HasNoChildren) "/" "[Gmail]/All Mail"',
    ]
    assert all_mail(listed) == "[Gmail]/All Mail"
    assert all_mail(listed[:1]) is None
