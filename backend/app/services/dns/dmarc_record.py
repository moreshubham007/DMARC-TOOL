"""Parse and render DMARC TXT records (RFC 7489 §6.3, §6.4)."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TypeVar

from app.database.models.enums import AlignmentMode, DmarcPolicy
from app.services.errors import ValidationError

_POLICIES = {p.value for p in DmarcPolicy}
_ALIGNMENT = {a.value for a in AlignmentMode}
_E = TypeVar("_E", bound=StrEnum)


class DmarcSyntaxError(ValidationError):
    pass


@dataclass(frozen=True)
class ReportUri:
    """One entry of rua/ruf, e.g. mailto:reports@example.net!10m."""

    raw: str
    scheme: str
    address: str  # for mailto: the email address; otherwise the URI body
    size_limit: str | None = None


@dataclass(frozen=True)
class DmarcRecord:
    raw: str
    # Tags in the order they appeared, with original values (used to re-render safely).
    tags: tuple[tuple[str, str], ...]
    policy: DmarcPolicy
    subdomain_policy: DmarcPolicy | None
    pct: int | None
    adkim: AlignmentMode | None
    aspf: AlignmentMode | None
    rua: tuple[ReportUri, ...]
    ruf: tuple[ReportUri, ...]
    warnings: tuple[str, ...] = field(default=())

    def rua_addresses(self) -> list[str]:
        return [u.address.lower() for u in self.rua if u.scheme == "mailto"]


def is_dmarc_record(txt: str) -> bool:
    """RFC 7489 §6.6.3: records not starting with v=DMARC1 are discarded."""
    head = txt.lstrip().split(";", 1)[0].replace(" ", "").replace("\t", "")
    return head == "v=DMARC1"


def parse_dmarc_record(txt: str) -> DmarcRecord:
    if not is_dmarc_record(txt):
        raise DmarcSyntaxError("Record does not start with v=DMARC1.")

    tags: list[tuple[str, str]] = []
    seen: set[str] = set()
    for part in txt.split(";"):
        part = part.strip()
        if not part:
            continue
        name, sep, value = part.partition("=")
        name, value = name.strip().lower(), value.strip()
        if not sep or not name:
            raise DmarcSyntaxError(f"Malformed tag: {part!r}.")
        if name in seen:
            raise DmarcSyntaxError(f"Duplicate tag: {name}.")
        seen.add(name)
        tags.append((name, value))

    values = dict(tags)
    warnings: list[str] = []

    rua = _parse_uris(values.get("rua"), "rua")
    ruf = _parse_uris(values.get("ruf"), "ruf")

    p_raw = values.get("p", "").lower()
    if p_raw in _POLICIES:
        policy = DmarcPolicy(p_raw)
    elif rua:
        # RFC 7489 §6.6.3: invalid/missing p with a valid rua is treated as p=none.
        policy = DmarcPolicy.NONE
        warnings.append("Missing or invalid p= tag; receivers treat this as p=none.")
    else:
        raise DmarcSyntaxError("Missing or invalid required p= tag.")

    sp = _optional_choice(values, "sp", _POLICIES, DmarcPolicy)
    adkim = _optional_choice(values, "adkim", _ALIGNMENT, AlignmentMode)
    aspf = _optional_choice(values, "aspf", _ALIGNMENT, AlignmentMode)

    pct: int | None = None
    if "pct" in values:
        if not values["pct"].isdigit() or not 0 <= int(values["pct"]) <= 100:
            raise DmarcSyntaxError("pct must be an integer from 0 to 100.")
        pct = int(values["pct"])

    known = {
        "v",
        "p",
        "sp",
        "np",
        "pct",
        "adkim",
        "aspf",
        "rua",
        "ruf",
        "fo",
        "rf",
        "ri",
        "psd",
        "t",
    }
    for name in values:
        if name not in known:
            warnings.append(f"Unknown tag {name}= is ignored by receivers.")

    return DmarcRecord(
        raw=txt,
        tags=tuple(tags),
        policy=policy,
        subdomain_policy=sp,
        pct=pct,
        adkim=adkim,
        aspf=aspf,
        rua=rua,
        ruf=ruf,
        warnings=tuple(warnings),
    )


def _optional_choice(
    values: dict[str, str], name: str, allowed: set[str], enum_cls: type[_E]
) -> _E | None:
    if name not in values:
        return None
    raw = values[name].lower()
    if raw not in allowed:
        raise DmarcSyntaxError(f"Invalid value for {name}=.")
    return enum_cls(raw)


def _parse_uris(value: str | None, tag: str) -> tuple[ReportUri, ...]:
    if value is None:
        return ()
    uris: list[ReportUri] = []
    for item in value.split(","):
        item = item.strip()
        if not item:
            continue
        body, _, size = item.partition("!")
        scheme, sep, rest = body.partition(":")
        if not sep or not rest:
            raise DmarcSyntaxError(f"Invalid {tag} URI: {item!r}.")
        scheme = scheme.lower()
        if scheme == "mailto" and "@" not in rest:
            raise DmarcSyntaxError(f"Invalid {tag} mailto address: {item!r}.")
        uris.append(ReportUri(raw=item, scheme=scheme, address=rest, size_limit=size or None))
    return tuple(uris)


def render_tags(tags: list[tuple[str, str]]) -> str:
    return "; ".join(f"{k}={v}" for k, v in tags)
