"""Resolve a bounded, explicit question scope against the reader's catalog."""
from dataclasses import dataclass
from datetime import date, datetime
import re

from app.schemas import RenewalFilters

ID = r"[a-z0-9][a-z0-9-]{0,47}"
TYPED = re.compile(rf"\b(property|region)\s+(?:id\s+)?({ID})\b")
LEADING_TYPED = re.compile(rf"\b(?:in|at|for|within)\s+(?:the\s+)?{TYPED.pattern}")
REGION_SUFFIX = re.compile(rf"\b({ID})\s+region\b")
WITHIN = re.compile(rf"\bwithin\s+(?:the\s+)?(?:region\s+)?({ID})\b")
SCOPE_LEAD = re.compile(rf"\b(in|at|for|within|across|among|between|near|around|from|throughout)\s+(?:the\s+)?({ID})\b")
SCOPE_CONNECTOR = r"(?:\band/or\b|\band\b|\bor\b|\bplus\b|\bas well as\b|\balong with\b|[,/&+])"
NON_LOCATION = {"usd", "dollars", "cents", "percent", "percentage", "days", "units", "the", "next"}
LOCATION_TAIL = re.compile(rf"\s+({ID})\b")
LOCATION_BOUNDARIES = set(
    "the on as at in for within over with specifically give show report count how have has had "
    "is are does do was were region property occupancy occupied rentable delinquency "
    "unpaid renewals renewal make-ready make vacancy".split()
)
DATE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|(?:january|february|march|april|may|june|july|"
    r"august|september|october|november|december)\s+\d{1,2},?\s+\d{4})\b"
)
ONES = "one two three four five six seven eight nine".split()
TEENS = "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
NUMBERS = {"a": 1, "an": 1, **dict(zip(ONES + TEENS, range(1, 20), strict=True))}
NUMBERS.update({word: number for word, number in zip(TENS, range(20, 100, 10), strict=True)})
NUMBERS.update({
    f"{tens}-{ones}": NUMBERS[tens] + NUMBERS[ones]
    for tens in TENS for ones in ONES
})
NUMBER = rf"\d{{1,3}}|(?:{'|'.join(TENS)})[ -](?:{'|'.join(ONES)})|{'|'.join(word for word in NUMBERS if '-' not in word)}"
DURATION = re.compile(rf"\b({NUMBER})[ -]+(?:calendar )?(days?|weeks?)\b")
DURATION_CLAUSE = re.compile(rf"\b(?:within|in|for|over)\s+(?:the\s+)?(?:(?:next|coming|following)\s+)?{DURATION.pattern}(?:\s+window)?")
DATE_CLAUSE = re.compile(rf"\b(?:as of|on|for)\s+{DATE.pattern}")
DATE_DIRECTION = re.compile(rf"\b(?:before|after|since|until|through|from|starting|ending|not on)\s+{DATE.pattern}")
TIME_UNIT = re.compile(r"\b(?:days?|weeks?|weekdays?|weekends?|fortnights?|months?|quarters?|years?|"
                       r"hours?|minutes?|daily|weekly|monthly|quarterly|yearly)\b")
WINDOW_CUE = re.compile(r"\b(?:next|coming|following|past|last|previous|rolling|timeframe|"
                        r"(?:reporting|renewal|expiration) window)\b")
SHORT_DURATION = re.compile(r"\b\d{1,3}\s*(?:d|wk|wks|w|mo|yr|yrs|y|h)\b")
WINDOW_RANGE = re.compile(
    rf"\b\d+[.,/]\d+|\b\d+\s*[-–]\s*\d+\s+(?:days?|weeks?)\b|"
    rf"\b(?:{NUMBER})\s+(?:to|or)\s+(?:{NUMBER})\s+(?:days?|weeks?)\b"
)
PORTFOLIO = re.compile(r"\b(?:all properties|entire portfolio|portfolio-wide)\b")
NEGATED_SCOPE = re.compile(r"\b(?:except|outside|not (?:in|at|for|within))\b")
UNSUPPORTED_COMBINATION = re.compile(
    r"\b(?:compare|versus|vs|breakdown|grouped by|break down|per property|per region|"
    r"by property|by region|across dates|range of dates|trends?|forecasts?|revenue|noi)\b"
)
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
REPORT_WORDS = frozenset(
    "a an the in at for within property region id on as of specifically give show report count what "
    "is are how many much has have their its s and with including if applicable any undefined "
    "counts number numbers all total totals remains already out next over too please tell me can could you".split()
)
RATE_WORDS = frozenset("rate ratio percent percentage numerator denominator".split())
UNSUPPORTED_PROJECTION = re.compile(r"\b(?:delinquen\w*|make[ -]ready)\s+(?:rate|ratio|percent|percentage)\b")
OCCUPIED_COUNT = re.compile(
    r"\b(?:occupied(?:\s+(?:and\s+)?rentable)?\s+(?:units?|counts?)|"
    r"(?:how many|count of|number of)\s+occupied(?:\s+(?:rentable\s+)?(?:units?|counts?))?)\b"
)
RENTABLE_COUNT = re.compile(
    r"\b(?:rentable(?:\s+and\s+occupied)?\s+(?:units?|counts?)|"
    r"(?:how many|count of|number of)\s+rentable(?:\s+(?:units?|counts?))?)\b"
)
INVENTORY_MEASURE = re.compile(r"\b(?:units?|inventory|non[- ]?rentable)\b")
DENOMINATOR = re.compile(
    r"\b(?:(?:out of|divided by|over|per|(?:percent|percentage)\s+of|denominator\s+(?:is|of|using))\s+"
    r"|denominator\s*:\s*)"
)
POSTFIX_DENOMINATOR = re.compile(r"\s+as\s+(?:(?:the|a)\s+)?denominator\b")
RENTABLE_DENOMINATOR = re.compile(r"(?:(?:the|all|total)\s+)*rentable\s+units?\b")
RENTABLE_SUFFIX = re.compile(r"\brentable\s+units?$")
OCCUPANCY_RATIO_LEFT = re.compile(
    r"\b(?:occupied\s+(?:rentable\s+)?units?|occupancy)"
    r"(?:\s+(?:as\s+a|percent|percentage|rate|ratio))*\s*$"
)
REPORT_METRIC_WORDS = {
    "get_occupancy": RATE_WORDS | frozenset("occupancy occupied rentable unit units".split()),
    "get_delinquency": frozenset(
        "delinquency delinquent balance due unpaid outstanding charge charges receivable receivables usd cents".split()
    ),
    "get_renewals": RATE_WORDS | frozenset("renewal renewals renewed eligible lease leases expiring expirations window".split()),
    "get_make_ready": frozenset(
        "make-ready open vacant vacant-unit units unit age completed cycle cycles vacancy duration work average mean days".split()
    ),
}


class ScopeRejected(ValueError):
    """A finite, sanitized reason code for refusing a tool request."""


@dataclass(frozen=True)
class Request:
    metrics: frozenset[str]
    as_of: date
    property_id: str | None
    region: str | None
    window_days: int | None
    occupancy_fields: frozenset[str]


def requested_metrics(question):
    return frozenset(name for name, pattern in METRICS.items() if pattern.search(question))


def occupancy_projection(question, metrics=None):
    """Bind the occupancy record to occupied and rentable populations only."""
    question = question.casefold()
    if metrics is None:
        metrics = requested_metrics(question)
    if not metrics and INVENTORY_MEASURE.search(question):
        raise ScopeRejected("unsupported_occupancy_projection")
    if "get_occupancy" not in metrics:
        return frozenset()
    text = question.replace("%", " percent ")
    specified = list(DENOMINATOR.finditer(text))
    postfix = list(POSTFIX_DENOMINATOR.finditer(text))
    for match in specified:
        if not RENTABLE_DENOMINATOR.match(text, match.end()):
            raise ScopeRejected("unsupported_occupancy_denominator")
        if not match[0].startswith("denominator") and not OCCUPANCY_RATIO_LEFT.search(text[:match.start()]):
            raise ScopeRejected("unsupported_occupancy_projection")
    for match in postfix:
        if not RENTABLE_SUFFIX.search(text[:match.start()]):
            raise ScopeRejected("unsupported_occupancy_denominator")

    # Unqualified units can refer to a larger population than rentable units.
    # When make-ready is also requested, its own vacant-unit field is explicit.
    remainder = RENTABLE_COUNT.sub(" ", OCCUPIED_COUNT.sub(" ", text))
    if "get_make_ready" in metrics:
        remainder = re.sub(r"\b(?:open\s+)?vacant[- ]units?\b", " ", remainder)
    if INVENTORY_MEASURE.search(remainder):
        raise ScopeRejected("unsupported_occupancy_projection")

    fields = set()
    if OCCUPIED_COUNT.search(text):
        fields.add("occupied_units")
    separate_rentable = re.sub(r"\boccupied\s+rentable\s+(?:units?|counts?)\b", " ", text)
    if RENTABLE_COUNT.search(separate_rentable):
        fields.add("rentable_units")
    if specified or postfix or re.search(r"\b(?:occupancy|percent|percentage|rate|ratio)\b", text) or not fields:
        fields.add("occupancy_pct")
    if re.search(r"\b(?:numerator|denominator)\b", text) and "get_renewals" in metrics:
        raise ScopeRejected("unsupported_occupancy_projection")
    if re.search(r"\bnumerator\b", text):
        fields.add("occupied_units")
    if re.search(r"\bdenominator\b", text):
        fields.add("rentable_units")
    return frozenset(fields)


def supported_report(question, request):
    """Limit evidence rendering to the fields of the requested standard metrics."""
    text = DATE.sub(" ", question.casefold()).replace("%", " percent ")
    if "get_occupancy" in request.metrics:
        text = text.replace("divided by", "out of")
    if request.window_days is not None:
        text = DURATION.sub(" ", text)
    if not re.fullmatch(r"[a-z0-9\s,.'’?:-]+", text) or UNSUPPORTED_PROJECTION.search(text):
        return False
    words = set(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text))
    scope = {value for value in (request.property_id, request.region) if value}
    if not scope:
        scope = {"all", "properties", "entire", "portfolio", "portfolio-wide"}
    vocabulary = REPORT_WORDS.union(*(REPORT_METRIC_WORDS[metric] for metric in request.metrics))
    return words <= vocabulary | scope


def duration(question, metrics):
    occurrences = list(DURATION.finditer(question))
    # "Give the age in days" specifies output units. It has no reporting window.
    without_output_units = re.sub(r"\b(?:in|measured in) (?:calendar )?days\b|\b(?:open|completed) days\b", " ", question)
    remaining_units = DURATION.sub(" ", without_output_units)
    explicit = bool(occurrences or TIME_UNIT.search(remaining_units) or WINDOW_CUE.search(question)
                    or SHORT_DURATION.search(question))
    if not explicit:
        return None
    if (len(occurrences) != 1 or TIME_UNIT.search(remaining_units) or SHORT_DURATION.search(question)
            or WINDOW_RANGE.search(question)
            or re.search(r"\b(?:past|last|previous|rolling|business|working|half|about|approximately|"
                         r"at least|up to|more than|less than)\b|(?<!\w)[+-]\d+\s+(?:days?|weeks?)\b",
                         question)):
        raise ScopeRejected("unsupported_duration")
    if metrics != {"get_renewals"}:
        raise ScopeRejected("unsupported_combination")
    amount, unit = occurrences[0].groups()
    days = (int(amount) if amount.isdigit() else NUMBERS[amount.replace(" ", "-")]) * (7 if unit.startswith("week") else 1)
    if not 1 <= days <= 90:
        raise ScopeRejected("unsupported_duration")
    return days


def reject_location_lists(question, locations):
    """Reject unsupported combinations before catalog filtering can drop an ID."""
    ids = "|".join(map(re.escape, sorted(locations, key=len, reverse=True)))
    if not ids:
        return
    entity = rf"\b(?:(?:property|region)\s+)?(?:{ids})\b"
    adjacent = rf"(?:\b(?:property|region)\s+)?{ID}\b"
    # A comma immediately before an explicit date or a new clause separates
    # clauses, not locations. Other adjacency is intentionally conservative.
    text = DATE.sub(" ", DATE_CLAUSE.sub(" ", question))
    text = re.sub(r",\s*(?=(?:give|show|report|count|how|what|which|as of|on)\b)", " ", text)
    if (re.search(rf"{entity}\s*\(?\s*{SCOPE_CONNECTOR}\s*\(?\s*{adjacent}", text)
            or re.search(rf"{adjacent}\s*{SCOPE_CONNECTOR}\s*{entity}", text)):
        raise ScopeRejected("scope_conflict")


def check_location_tail(question, end):
    following = LOCATION_TAIL.match(question, end)
    if following and following[1] not in LOCATION_BOUNDARIES:
        raise ScopeRejected("unknown_scope")


def requested_scope(question, properties):
    """Accept catalog IDs, explicit type hints and literal intersections."""
    if NEGATED_SCOPE.search(question):
        raise ScopeRejected("scope_conflict")
    question = DURATION_CLAUSE.sub(" ", question)
    regions = set(properties.values())
    # Single-letter IDs need an explicit type so ordinary articles cannot
    # trigger list detection or become accidentally selected properties.
    known = {name for name in set(properties) | regions if len(name) > 1}
    typed = {match[2] for match in TYPED.finditer(question)}
    reject_location_lists(question, known | typed)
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
        check_location_tail(text, match.end())
        explicit[match[1]].add(match[2])
    for match in WITHIN.finditer(text):
        check_location_tail(text, match.end())
        explicit["region"].add(match[1])
    text = TYPED.sub(" ", LEADING_TYPED.sub(" ", text))
    text = WITHIN.sub(" ", text)
    if any(len(names) > 1 for names in explicit.values()):
        raise ScopeRejected("scope_conflict")
    prop = next(iter(explicit["property"]), None)
    region = next(iter(explicit["region"]), None)
    if (prop is not None and prop not in properties) or (region is not None and region not in regions):
        raise ScopeRejected("unknown_scope")
    positions = PORTFOLIO.sub(" ", DURATION.sub(" ", DATE.sub(" ", text)))
    for match in SCOPE_LEAD.finditer(positions):
        lead, token = match.groups()
        if lead in {"across", "among", "between", "near", "around", "from"}:
            raise ScopeRejected("unsupported_combination")
        if token not in known and token not in NON_LOCATION and token not in {"on", "as", "over", "specifically"}:
            raise ScopeRejected("unknown_scope")

    locations = [match for match in re.finditer(rf"\b{ID}\b", text) if match[0] in known]
    for match in locations:
        check_location_tail(text, match.end())
        preceding = re.search(rf"\b({ID})\s+$", text[:match.start()])
        if preceding and preceding[1] not in LOCATION_BOUNDARIES:
            raise ScopeRejected("unknown_scope")
    names = {match[0] for match in locations}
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
    if prop and region:
        intersection = rf"\bproperty\s+(?:id\s+)?{re.escape(prop)}\s+(?:specifically\s+)?(?:in|within)\s+(?:the\s+)?(?:region\s+)?{re.escape(region)}\b"
        if properties[prop] != region or not re.search(intersection, question):
            raise ScopeRejected("scope_conflict")
    portfolio = bool(PORTFOLIO.search(question))
    if portfolio and (prop or region):
        raise ScopeRejected("scope_conflict")
    if not (portfolio or prop or region):
        raise ScopeRejected("unknown_scope")
    return prop, region


def validate_request(question, properties):
    question = question.casefold()
    if UNSUPPORTED.search(question):
        raise ScopeRejected("metric_not_requested")
    if UNSUPPORTED_COMBINATION.search(question):
        raise ScopeRejected("unsupported_combination")
    metrics = requested_metrics(question)
    occupancy_fields = occupancy_projection(question, metrics)
    if not metrics:
        raise ScopeRejected("metric_not_requested")
    try:
        dates = {
            date.fromisoformat(value) if value[0].isdigit()
            else datetime.strptime(" ".join(value.replace(",", "").split()), "%B %d %Y").date()
            for value in DATE.findall(question)
        }
    except ValueError:
        raise ScopeRejected("date_mismatch") from None
    if (len(dates) != 1 or DATE_DIRECTION.search(question)
            or re.search(r"\b(?:today|tomorrow|yesterday)\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b", question)):
        raise ScopeRejected("date_mismatch")
    window = duration(question, metrics)
    prop, region = requested_scope(question, properties)
    return Request(metrics, next(iter(dates)), prop, region, window, occupancy_fields)


def resolve(request, name, filters, properties):
    if name not in request.metrics:
        raise ScopeRejected("metric_not_requested")
    if request.as_of != filters.as_of:
        raise ScopeRejected("date_mismatch")

    if isinstance(filters, RenewalFilters):
        days = request.window_days if request.window_days is not None else 30
        if "window_days" not in filters.model_fields_set:
            filters = filters.model_copy(update={"window_days": days})
        elif days != filters.window_days:
            raise ScopeRejected("window_mismatch")

    prop, region = request.property_id, request.region
    supplied = filters.property_id, filters.region
    if supplied != (prop, region):
        if prop and region is None and filters.property_id is None and (
            filters.region is None or filters.region == properties[prop]
        ):
            return filters.model_copy(update={"property_id": prop, "region": None})
        # Move a lone misrouted ID only if both the original wording and
        # the catalog disambiguate it. Never drop a filter in an intersection.
        if (prop is None and region and supplied == (region, None) and region not in properties
                or region is None and prop and supplied == (None, prop) and prop not in properties.values()):
            return filters.model_copy(update={"property_id": prop, "region": region})
        raise ScopeRejected("scope_mismatch")
    return filters
