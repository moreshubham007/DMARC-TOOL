"""Read only the report's domain, to find its tenant: <policy_published><domain> in a
DMARC report, the first policy's "policy-domain" in a TLS-RPT report.

The collector needs the report's domain before anything is stored, because the
owning organization is derived from it (see app/ingestion/domain_owner.py) and
attachments cannot be written without a tenant. Running the full normalizer here
would reject reports for unrelated reasons (missing org_name, bad dates) before
the tenant is known, so this reads the one field and nothing else.

Returns None rather than raising: a report we cannot read is left to the parse
worker, which records the real error against the stored attachment.
"""

import json
from xml.etree.ElementTree import ParseError as XmlParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import DefusedXMLParser

from app.ingestion.safety import is_tls_report

MAX_DOMAIN = 253
# policy_published sits before the <record> list, so the whole document never has to
# be parsed. A 5 MiB report holds thousands of records; building that tree twice (here
# and again in the parse worker) costs over a second per email.
_MAX_SCAN_BYTES = 256 * 1024


def _clean(domain: str) -> str | None:
    domain = domain.strip().lower().rstrip(".")
    return domain if domain and len(domain) <= MAX_DOMAIN else None


def _tls_policy_domain(document: bytes) -> str | None:
    # A TLS report covers one recipient domain; its policies (sts, tlsa...) all name it.
    try:
        domain = json.loads(document)["policies"][0]["policy"]["policy-domain"]
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    return _clean(domain) if isinstance(domain, str) else None


def policy_domain_of(xml: bytes) -> str | None:
    """The report's published policy domain, lowercased without a trailing dot.

    Stops reading as soon as the element is closed, so cost does not grow with the
    number of records in the report.
    """
    if is_tls_report(xml):
        return _tls_policy_domain(xml)
    found: list[str] = []
    path: list[str] = []

    def start(tag: str, _attrib: dict[str, str]) -> None:
        path.append(tag.rpartition("}")[2])  # drop any namespace

    def end(_tag: str) -> None:  # expat passes the tag; the stack is enough
        if path:
            path.pop()

    def data(text: str) -> None:
        if path[-2:] == ["policy_published", "domain"]:
            found.append(text)

    parser = DefusedXMLParser(
        forbid_dtd=True, forbid_entities=True, forbid_external=True, target=None
    )
    target = parser.parser
    target.StartElementHandler = start
    target.EndElementHandler = end
    target.CharacterDataHandler = data

    try:
        for offset in range(0, min(len(xml), _MAX_SCAN_BYTES), 8192):
            parser.feed(xml[offset : offset + 8192])
            if found:
                break
    except (DefusedXmlException, XmlParseError, ValueError):
        return None  # malformed or hostile: the parse worker records the real error

    return _clean("".join(found))
