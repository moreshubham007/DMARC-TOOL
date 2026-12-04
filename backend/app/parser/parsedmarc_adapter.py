"""parsedmarc behind the ReportParser interface.

Safety (plan §7.3):
- The XML is first parsed with defusedxml (DTDs and entities forbidden). parsedmarc
  only ever sees documents that passed that check.
- parsedmarc runs with offline=True and always_use_local_files=True: no reverse DNS,
  no IP-database or map downloads. Its reverse-DNS enrichment is pointed at an empty
  local map (we store raw source IPs; enrichment is not part of v1).
"""

from pathlib import Path
from typing import Any
from xml.etree.ElementTree import Element
from xml.etree.ElementTree import ParseError as XmlParseError

import defusedxml.ElementTree as SafeET
import parsedmarc
from defusedxml import DefusedXmlException

from app.parser.adapter import ParseErrorCode, ReportParseError
from app.parser.normalizer import normalize
from app.parser.schemas import NormalizedReport

_EMPTY_REVERSE_DNS_MAP = str(Path(__file__).parent / "resources" / "empty_reverse_dns_map.csv")


def _epoch(root: Element, field: str) -> int:
    node = root.find(f".//{{*}}date_range/{{*}}{field}")
    if node is None or not (node.text or "").strip():
        raise ReportParseError(ParseErrorCode.INVALID_REPORT, f"missing date_range/{field}")
    try:
        return int(float(node.text.strip()))  # type: ignore[union-attr]
    except ValueError:
        raise ReportParseError(
            ParseErrorCode.INVALID_REPORT, f"invalid date_range/{field}"
        ) from None


class ParsedmarcParser:
    def parse(self, xml: bytes) -> NormalizedReport:
        try:
            root = SafeET.fromstring(
                xml, forbid_dtd=True, forbid_entities=True, forbid_external=True
            )
        except DefusedXmlException as exc:
            raise ReportParseError(ParseErrorCode.UNSAFE_XML, type(exc).__name__) from exc
        except XmlParseError as exc:
            raise ReportParseError(ParseErrorCode.INVALID_XML, str(exc)) from exc

        begin, end = _epoch(root, "begin"), _epoch(root, "end")

        try:
            parsed: Any = parsedmarc.parse_aggregate_report_xml(
                xml,
                offline=True,
                always_use_local_files=True,
                reverse_dns_map_path=_EMPTY_REVERSE_DNS_MAP,
                nameservers=[],
            )
        except parsedmarc.InvalidAggregateReport as exc:
            raise ReportParseError(ParseErrorCode.INVALID_REPORT, str(exc)) from exc

        # parsedmarc skips records it cannot parse (it only logs a warning). Storing the
        # rest would silently undercount messages, so the whole report is rejected.
        expected = len(root.findall(".//{*}record"))
        got = len(parsed.get("records") or [])
        if got != expected:
            raise ReportParseError(
                ParseErrorCode.VALIDATION_FAILED,
                f"{expected - got} of {expected} records could not be parsed",
            )

        return normalize(dict(parsed), begin_epoch=begin, end_epoch=end)
