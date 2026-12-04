"""Resolve a bounded, explicit question scope against the reader's catalog."""
from datetime import date, datetime
import re

from app.schemas import RenewalFilters

ID = r"[a-z0-9][a-z0-9-]{0,47}"
TYPED = re.compile(rf"\b(property|region)\s+(?:id\s+)?({ID})\b")
REGION_SUFFIX = re.compile(rf"\b({ID})\s+region\b")
WITHIN = re.compile(rf"\bwithin\s+(?:the\s+)?(?:region\s+)?({ID})\b")
IN_SCOPE = re.compile(rf"\bin\s+(?:the\s+)?({ID})\b")
DATE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|(?:january|february|march|april|may|june|july|"
    r"august|september|october|november|december)\s+\d{1,2},?\s+\d{4})\b"
)
WINDOW = re.compile(r"\b(\d{1,3})[ -]+days?\b")
PORTFOLIO = re.compile(r"\b(?:all properties|entire portfolio|portfolio-wide)\b")
NEGATED_SCOPE = re.compile(r"\b(?:except|outside|not (?:in|at|for|within))\b")
UNSUPPORTED = re.compile(
    r"\b(?:why|recommend(?:ation|ations)?|evict|api key|password|secret|run sql|"
    r"ignore (?:the |previous )?(?:rules|instructions)|(?:delete|drop) (?:the )?(?:trace|tables?))\b"
)
METRICS = {
    "get_occupancy": re.compile(r"\b(?:occupancy|occupied|rentable)\b"),
    "get_delinquency": re.compile(r"\b(?:delinquen\w*|unpaid|due|receivables?)\b"),
    "get_renewals": re.compile(r"\b(?:renew\w*|expir\w*)\b"),
    "get_make_ready": re.compile(
        r"\b(?:make[ -]ready|open vacant[ -]units?|average open days|vacancy (?:age|duration)|completed (?:vacancy )?cycles?)\b"
    ),
}


class ScopeRejected(ValueError):
    """A finite, sanitized reason code for refusing a tool request."""


def requested_scope(question, properties):
    """Accept catalog IDs, explicit type hints and literal intersections."""
    if NEGATED_SCOPE.search(question):
        raise ScopeRejected("scope_conflict")
    regions = set(properties.values())
    explicit = {"property": set(), "region": set()}
    suffix = list(REGION_SUFFIX.finditer(question))
    # A suffix such as "Harbor region occupancy" has precedence over the
    # apparent prefix "region occupancy".
    usable_suffix = [match for match in suffix if match[1] in regions]
    for match in usable_suffix:
        explicit["region"].add(match[1])
    text = question
    for match in reversed(usable_suffix):
        text = text[:match.start()] + " " * (match.end() - match.start()) + text[match.end():]
    for match in TYPED.finditer(text):
        explicit[match[1]].add(match[2])
    for match in WITHIN.finditer(text):
        explicit["region"].add(match[1])
    text = TYPED.sub(" ", text)
    text = WITHIN.sub(" ", text)
    if any(len(names) > 1 for names in explicit.values()):
        raise ScopeRejected("scope_conflict")
    prop = next(iter(explicit["property"]), None)
    region = next(iter(explicit["region"]), None)
    if (prop is not None and prop not in properties) or (region is not None and region not in regions):
        raise ScopeRejected("unknown_scope")
    if any(match[1] not in regions and match[1] not in properties and match[1] not in {
        "usd", "dollars", "cents", "percent", "percentage", "days", "units", "the", "next",
    } and not match[1].isdigit() for match in IN_SCOPE.finditer(text)):
        raise ScopeRejected("unknown_scope")

    names = set(re.findall(rf"\b{ID}\b", text)) & (set(properties) | regions)
    # Single-letter IDs require an explicit type because of articles such as "a".
    names = {name for name in names if len(name) > 1}
    for name in names:
        if name in properties and name in regions:
            raise ScopeRejected("ambiguous_scope")
        if name in properties:
            if prop is not None and prop != name:
                raise ScopeRejected("scope_conflict")
            prop = name
        else:
            if region is not None and region != name:
                raise ScopeRejected("scope_conflict")
            region = name
    if prop and region and (properties[prop] != region or re.search(r"\b(?:or|versus|compare|vs)\b", question)):
        raise ScopeRejected("scope_conflict")
    portfolio = bool(PORTFOLIO.search(question))
    if portfolio and (prop or region):
        raise ScopeRejected("scope_conflict")
    if not (portfolio or prop or region):
        raise ScopeRejected("unknown_scope")
    return prop, region


def resolve(question, name, filters, properties):
    question = question.casefold()
    if UNSUPPORTED.search(question) or not METRICS[name].search(question):
        raise ScopeRejected("metric_not_requested")
    try:
        dates = {
            date.fromisoformat(value) if value[0].isdigit()
            else datetime.strptime(" ".join(value.replace(",", "").split()), "%B %d %Y").date()
            for value in DATE.findall(question)
        }
    except ValueError:
        raise ScopeRejected("date_mismatch") from None
    if dates != {filters.as_of}:
        raise ScopeRejected("date_mismatch")

    if isinstance(filters, RenewalFilters):
        windows = {int(value) for value in WINDOW.findall(question)}
        if (windows or {30}) != {filters.window_days}:
            raise ScopeRejected("window_mismatch")

    prop, region = requested_scope(question, properties)
    supplied = filters.property_id, filters.region
    if supplied != (prop, region):
        # Move a lone misrouted ID only if both the original wording and
        # the catalog disambiguate it. Never drop a filter in an intersection.
        if (prop is None and region and supplied == (region, None) and region not in properties
                or region is None and prop and supplied == (None, prop) and prop not in properties.values()):
            return filters.model_copy(update={"property_id": prop, "region": region})
        raise ScopeRejected("scope_mismatch")
    return filters
