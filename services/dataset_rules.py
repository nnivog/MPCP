"""Record rules for performance datasets (plan C.0, C.10 E9, E10, E12).

Shared by the DM-0 probe (tools/probe_dataset.py) and, from DM-3, by the dataset
engine, so a file that the probe passes is classified the same way on import.
Nothing here touches a database.
"""
import datetime
import json
import re
import unicodedata

# C.0 standard upload format
REQUIRED = ('Company', 'Doc_No', 'CP_Ref', 'Emp_Code', 'Event_Date', 'Branch_Code', 'Sector_Code', 'Status')
OPTIONAL = ('Doc_Line', 'Raw_Status', 'FY', 'Window_From', 'Window_To')
STATUSES = ('C', 'NC', 'PENDING', 'EXCLUDED')
COUNTED = ('C', 'NC')
KEYS = {'Doc_No': False, 'Doc_No+Doc_Line': True}  # key choice -> includes Doc_Line

NAV_EMPTY_DATE = datetime.date(1753, 1, 1)  # NAV's "no date" sentinel
_ISO = re.compile(r'^(\d{4})-(\d{2})-(\d{2})(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?$')
_INT_TEXT = re.compile(r'^-?\d+\.0+$')

# Rejected-row reason codes and the fix shown to the report owner (plan C.9).
FIXES = {
    'missing_key': 'fill Doc_No (and Doc_Line when the dataset key includes it)',
    'company_not_allowed': "use one of the dataset's allowed Company values",
    'cp_not_linked': 'link the CP in Dataset Setup, or correct CP_Ref',
    'unknown_cp': 'create the CP in MPCP first, or correct CP_Ref',
    'unknown_emp': 'correct Emp_Code, or add the employee in MPCP',
    'ambiguous_emp': 'two MPCP employee rows share this Emp_Code and both owned the CP; fix the duplicate employee',
    'not_owner_on_date': 'correct Emp_Code, or back-date the ownership of the CP in MPCP',
    'unknown_branch': 'add the code in Locations, or correct Branch_Code in the report',
    'unknown_sector': 'add the code in Sectors, or correct Sector_Code in the report',
    'invalid_status': 'map the label to C, NC, PENDING or EXCLUDED in the Power Query StatusMap',
    'missing_date': 'fill Event_Date (the date the report filters its window on)',
    'date_format': 'emit Event_Date as an Excel date or ISO text YYYY-MM-DD',
    'date_out_of_range': 'the date is outside the supported BS calendar range; correct it',
    'fy_locked': 'ask a master_admin to unlock the FY, or drop these rows',
    'duplicate_key': 'two rows have the same Company + Doc_No (+ Doc_Line) + CP_Ref; fix the key columns or the unpivot',
}

WARNINGS = {
    'emp_inactive_today': 'the employee is deleted in MPCP today; history still counts',
    'cp_closed_today': 'the CP is closed today; history still counts',
    'emp_not_linked_branch': 'the employee is not linked to this Branch_Code in MPCP',
    'emp_not_linked_sector': 'the employee is not linked to this Sector_Code in MPCP',
    'fy_mismatch': "the FY column disagrees with MPCP's calendar",
    'outside_window': 'Event_Date lies outside the coverage window',
    'not_owner_on_date': 'Emp_Code did not own CP_Ref on Event_Date (owner_check: warn)',
}


def canon(value):
    """Canonical text for keys and hashes (C.10 E9): trimmed, NFC, integer-valued
    numbers as integer strings, dates as ISO YYYY-MM-DD."""
    if value is None:
        return ''
    if isinstance(value, bool):
        return '1' if value else '0'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, datetime.datetime):
        return value.date().isoformat()
    if isinstance(value, datetime.date):
        return value.isoformat()
    s = unicodedata.normalize('NFC', str(value)).strip()
    if _INT_TEXT.match(s):
        s = s.split('.')[0]
    return s


def canon_code(value):
    """Codes compared case-insensitively (Company, CP_Ref, Branch, Sector, Emp_Code)."""
    return canon(value).upper()


def record_key(company, doc_no, doc_line, cp_ref):
    """JSON array, so a separator inside a value can never collide (C.10 E9)."""
    return json.dumps([canon_code(company), canon(doc_no), canon(doc_line), canon_code(cp_ref)],
                      ensure_ascii=False, separators=(',', ':'))


def parse_date(value, date_format=None):
    """Return (date, None) or (None, reason_code). Accepts an Excel date cell or
    ISO text; other text only with an explicit per-dataset date_format (E12).
    A time part is dropped. NAV's 1753-01-01 counts as empty."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, 'missing_date'
    if isinstance(value, datetime.datetime):
        d = value.date()
    elif isinstance(value, datetime.date):
        d = value
    elif isinstance(value, (int, float)):
        return None, 'date_format'  # a number in a cell not formatted as a date
    else:
        s = str(value).strip()
        m = _ISO.match(s)
        if m:
            try:
                d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                return None, 'date_format'
        elif date_format:
            try:
                d = datetime.datetime.strptime(s, date_format).date()
            except ValueError:
                return None, 'date_format'
        else:
            return None, 'date_format'
    if d == NAV_EMPTY_DATE:
        return None, 'missing_date'
    return d, None


def norm_status(value):
    s = canon(value).upper()
    return s if s in STATUSES else None
