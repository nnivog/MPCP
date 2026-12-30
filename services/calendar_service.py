"""Verified Nepali (Bikram Sambat) calendar (plan 1.7, OD5).

AD <-> BS conversion comes from the month-length table in the pinned
`nepali-datetime` package, never from AD month names. FY = BS year starting
1 Shrawan (BS month 4). Dates outside the table's range are rejected, never
defaulted. Boundary dates for FY 2081-82 .. 2083-84 still need the owner's
cross-check against an official calendar (see MPCP_TEST_RESULTS.md).
"""
import datetime

import nepali_datetime as nd

from services.errors import ApiError

# FY month order: Shrawan (BS month 4) is FY month 1 ... Ashadh (BS month 3) is 12.
BS_MONTHS = ["Shrawan", "Bhadra", "Ashwin", "Kartik", "Mangsir", "Poush",
             "Magh", "Falgun", "Chaitra", "Baisakh", "Jestha", "Ashadh"]
QUARTER = {m: f"Q{i // 3 + 1}" for i, m in enumerate(BS_MONTHS)}

AD_MIN = nd.date(nd.MINYEAR, 1, 1).to_datetime_date()
AD_MAX = nd.date(nd.MAXYEAR, 12, nd._days_in_month(nd.MAXYEAR, 12)).to_datetime_date()

# Accepted spellings for imports (case-insensitive). AD month names are NOT
# accepted: an AD month does not map to one BS month.
_ALIASES = {m.lower(): m for m in BS_MONTHS}
_ALIASES.update({'srawan': 'Shrawan', 'sawan': 'Shrawan', 'bhadau': 'Bhadra', 'asoj': 'Ashwin',
                 'ashoj': 'Ashwin', 'kartik': 'Kartik', 'mangshir': 'Mangsir', 'push': 'Poush',
                 'pous': 'Poush', 'phalgun': 'Falgun', 'chait': 'Chaitra', 'baishakh': 'Baisakh',
                 'jeth': 'Jestha', 'jesth': 'Jestha', 'asar': 'Ashadh', 'ashar': 'Ashadh'})


def supported_range():
    return AD_MIN.isoformat(), AD_MAX.isoformat()


def parse_ad(value):
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.datetime.strptime(str(value).strip()[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        raise ApiError('invalid_date', f"Invalid date '{value}'. Use YYYY-MM-DD.", value=str(value))


def fy_label(bs_year_start):
    return f"{bs_year_start}-{(bs_year_start + 1) % 100:02d}"


def ad_to_bs(value):
    """Return dict(fy, bs_month, month_no, quarter, bs_date) for an AD date."""
    d = parse_ad(value)
    if d < AD_MIN or d > AD_MAX:
        lo, hi = supported_range()
        raise ApiError('date_out_of_range',
                       f'{d.isoformat()} is outside the supported calendar range {lo} to {hi}',
                       date=d.isoformat(), supported_from=lo, supported_to=hi)
    b = nd.date.from_datetime_date(d)
    fy_start = b.year if b.month >= 4 else b.year - 1
    idx = (b.month - 4) % 12
    month = BS_MONTHS[idx]
    return {'fy': fy_label(fy_start), 'bs_month': month, 'month_no': idx + 1,
            'quarter': QUARTER[month], 'bs_date': f'{b.year:04d}-{b.month:02d}-{b.day:02d}',
            'ad_date': d.isoformat()}


def today():
    return ad_to_bs(datetime.date.today())


def norm_month(value):
    """Normalise a BS month name; returns None when it is not a BS month."""
    m = str(value or '').strip().lower()
    return _ALIASES.get(m)


def month_no(month):
    return BS_MONTHS.index(month) + 1


def valid_fy(fy):
    try:
        a, b = str(fy).split('-')
        return len(a) == 4 and int(b) == (int(a) + 1) % 100
    except (ValueError, AttributeError):
        return False


def period_key(fy, month):
    """Phase 1 key: every frequency rolls up to the BS month ("<FY>/M<nn>")."""
    return f'{fy}/M{month_no(month):02d}'


def month_end_ad(fy, month):
    """The AD date on which a BS month of an FY ends (workflow policy 3.6).

    A deadline is counted in AD days from the end of the BS period, so this is
    the one place the two calendars meet for a due date. The month length comes
    from the pinned conversion table, never from an AD month: Shrawan is not
    July and the lengths differ year to year.
    """
    idx = BS_MONTHS.index(month) if month in BS_MONTHS else None
    if idx is None:
        raise ApiError('bad_request', f"Unknown BS month '{month}'", bs_month=str(month))
    if not valid_fy(fy):
        raise ApiError('bad_request', f"'{fy}' is not a valid FY", fy=str(fy))
    # Shrawan is BS month 4, so the FY's last three months fall in the next BS year
    bs_year = int(str(fy).split('-')[0]) + (1 if idx >= 9 else 0)
    bs_month = ((idx + 3) % 12) + 1
    if not nd.MINYEAR <= bs_year <= nd.MAXYEAR:
        lo, hi = supported_range()
        raise ApiError('date_out_of_range',
                       f'{month} {fy} is outside the supported calendar range {lo} to {hi}',
                       fy=str(fy), bs_month=month, supported_from=lo, supported_to=hi)
    return nd.date(bs_year, bs_month, nd._days_in_month(bs_year, bs_month)).to_datetime_date()


def period_end_ad(key):
    """The AD date a period key ("<FY>/M<nn>") ends on."""
    fy, _, mm = str(key).partition('/M')
    if not mm.isdigit() or not 1 <= int(mm) <= 12:
        raise ApiError('bad_request', f"'{key}' is not a period key", period_key=str(key))
    return month_end_ad(fy, BS_MONTHS[int(mm) - 1])


def resolve_period(date=None, fy=None, bs_month=None):
    """Decide (fy, bs_month, entry_date) for a write.

    * With a date: FY/month come from the date. If fy/bs_month are also sent
      and disagree, the write is rejected (date_fy_mismatch).
    * Without a date: the submitted fy and bs_month are validated and used.
    """
    month = norm_month(bs_month) if bs_month else None
    if bs_month and not month:
        raise ApiError('bad_request', f"Unknown BS month '{bs_month}'", bs_month=str(bs_month))
    if date:
        conv = ad_to_bs(date)
        if (fy and str(fy) != conv['fy']) or (month and month != conv['bs_month']):
            raise ApiError('date_fy_mismatch',
                           f"Date {conv['ad_date']} is {conv['bs_month']} {conv['fy']}, "
                           f"but {month or conv['bs_month']} {fy or conv['fy']} was submitted",
                           date_fy=conv['fy'], date_month=conv['bs_month'],
                           submitted_fy=fy, submitted_month=month)
        return conv['fy'], conv['bs_month'], conv['ad_date']
    if not fy or not valid_fy(fy):
        raise ApiError('bad_request', f"A valid FY (for example 2083-84) is required, got '{fy}'")
    if not month:
        raise ApiError('bad_request', 'A BS month is required when no date is given')
    return str(fy), month, ''


def month_bounds(fy):
    """AD first/last day of each BS month of an FY (used by the calendar tests)."""
    start = int(str(fy).split('-')[0])
    out = []
    for i in range(12):
        bs_month = (i + 3) % 12 + 1  # 4..12, 1..3
        year = start if bs_month >= 4 else start + 1
        first = nd.date(year, bs_month, 1).to_datetime_date()
        last = nd.date(year, bs_month, nd._days_in_month(year, bs_month)).to_datetime_date()
        out.append((BS_MONTHS[i], first.isoformat(), last.isoformat()))
    return out
