"""Hardened readers for uploaded .xlsx / .csv files (plan C.6, C.10 E23).

* Only the parts MPCP needs are read. The Excel Data Model (xl/model/) and
  Power Query parts (customXml/) are never opened and do not count to limits.
* Uncompressed sizes are counted while streaming, never taken from zip headers.
* XML that MPCP parses itself (workbook, rels, tables) goes through defusedxml.
* Worksheet tables are resolved by name: workbook.xml -> workbook rels ->
  sheet rels -> xl/tables/*.xml, because openpyxl's read-only sheets expose no tables.

open_rows(path, sheet=None, table=None) -> Rows(header, iterator of (row_no, values), source)
Every failure is a ReadError with a code from docs/errors.md.
"""
import csv
import os
import posixpath
import zipfile

try:
    from defusedxml import ElementTree as SafeET
except ImportError:  # pragma: no cover - dependency pinned in requirements.txt
    SafeET = None

NS_MAIN = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
NS_REL = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
NS_PKG_REL = '{http://schemas.openxmlformats.org/package/2006/relationships}'
REL_TABLE = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/table'
SKIP_PREFIXES = ('xl/model/', 'customXml/')
CHUNK = 1024 * 1024


class ReadError(Exception):
    def __init__(self, code, message, fix=None, **details):
        super().__init__(message)
        self.code, self.message, self.fix, self.details = code, message, fix, details


def _env_int(name, default):
    try:
        return int(os.environ.get(name, '') or default)
    except ValueError:
        return default


def limits():
    """Configurable limits (plan C.9), read at call time so tests can set them."""
    return {
        'max_mb': _env_int('MPCP_IMPORT_MAX_MB', 20),
        'max_rows': _env_int('MPCP_IMPORT_MAX_ROWS', 200000),
        'part_max_mb': _env_int('MPCP_IMPORT_PART_MAX_MB', 100),
        'max_ratio': _env_int('MPCP_IMPORT_MAX_RATIO', 100),
    }


class Rows:
    def __init__(self, header, rows, source, info):
        self.header, self.rows, self.source, self.info = header, rows, source, info


def _too_large(which, actual, limit, env):
    return ReadError('file_too_large', f'{which} is {actual}, over the limit of {limit} ({env})',
                     'export a table-only workbook or a CSV of just this report',
                     limit_name=which, actual=actual, limit=limit, env_var=env)


# ── CSV ────────────────────────────────────────────────────────────────────

def _csv_rows(path, lim):
    size_mb = os.path.getsize(path) / CHUNK
    if size_mb > lim['part_max_mb']:
        raise _too_large('CSV size', f'{size_mb:.1f} MB', f"{lim['part_max_mb']} MB", 'MPCP_IMPORT_PART_MAX_MB')
    f = open(path, newline='', encoding='utf-8-sig')
    try:
        reader = csv.reader(f)
        header = next(reader, None)
    except UnicodeDecodeError:
        f.close()
        raise ReadError('file_type', 'The CSV is not UTF-8 text', 'save the CSV as "CSV UTF-8" and retry')
    except Exception:
        f.close()
        raise
    if header is None:
        f.close()
        raise ReadError('empty_file', 'The CSV has no header row', 'export the report with its header row')

    def gen():
        try:
            n = 0
            for i, row in enumerate(reader, start=2):
                if not any(c.strip() for c in row):
                    continue
                n += 1
                if n > lim['max_rows']:
                    raise _too_large('row count', f"more than {lim['max_rows']}", lim['max_rows'],
                                     'MPCP_IMPORT_MAX_ROWS')
                yield i, row
        except UnicodeDecodeError:
            raise ReadError('file_type', 'The CSV is not UTF-8 text', 'save the CSV as "CSV UTF-8" and retry')
        finally:
            f.close()
    return Rows([h.strip() for h in header], gen(), 'csv', {'file_mb': round(os.path.getsize(path) / CHUNK, 2)})


# ── XLSX ───────────────────────────────────────────────────────────────────

def _xml(zf, name):
    if SafeET is None:
        raise ReadError('dependency_missing', 'defusedxml is not installed', 'pip install -r requirements.txt')
    with zf.open(name) as fh:
        return SafeET.parse(fh).getroot()


def _resolve(base_dir, target):
    if target.startswith('/'):
        return target.lstrip('/')
    return posixpath.normpath(posixpath.join(base_dir, target))


def _workbook_map(zf):
    """Return ({sheet name: part}, {table name lower: (table name, sheet name, ref)})."""
    names = set(zf.namelist())
    if 'xl/workbook.xml' not in names:
        raise ReadError('file_type', 'This is not an Excel workbook (no xl/workbook.xml)',
                        'upload an .xlsx saved by Excel, or a CSV')
    wb = _xml(zf, 'xl/workbook.xml')
    rels = {}
    if 'xl/_rels/workbook.xml.rels' in names:
        for r in _xml(zf, 'xl/_rels/workbook.xml.rels').iter(NS_PKG_REL + 'Relationship'):
            rels[r.get('Id')] = _resolve('xl', r.get('Target', ''))
    sheets = {}
    for s in wb.iter(NS_MAIN + 'sheet'):
        part = rels.get(s.get(NS_REL + 'id'))
        if part:
            sheets[s.get('name')] = part
    tables = {}
    for sheet_name, part in sheets.items():
        rel_part = posixpath.join(posixpath.dirname(part), '_rels', posixpath.basename(part) + '.rels')
        if rel_part not in names:
            continue
        for r in _xml(zf, rel_part).iter(NS_PKG_REL + 'Relationship'):
            if r.get('Type') != REL_TABLE:
                continue
            tpart = _resolve(posixpath.dirname(part), r.get('Target', ''))
            if tpart not in names:
                continue
            t = _xml(zf, tpart)
            tname = t.get('displayName') or t.get('name') or ''
            tables[tname.lower()] = (tname, sheet_name, t.get('ref', ''), tpart)
    return sheets, tables


def _check_parts(zf, parts, lim):
    """Compressed total of parts read, then per-part streamed size and ratio."""
    infos = [zf.getinfo(p) for p in parts if p in zf.namelist()]
    total_mb = sum(i.compress_size for i in infos) / CHUNK
    if total_mb > lim['max_mb']:
        raise _too_large('the parts read', f'{total_mb:.1f} MB', f"{lim['max_mb']} MB", 'MPCP_IMPORT_MAX_MB')
    cap = lim['part_max_mb'] * CHUNK
    sizes = {}
    for i in infos:
        n = 0
        with zf.open(i) as fh:
            while True:
                b = fh.read(CHUNK)
                if not b:
                    break
                n += len(b)
                if n > cap:
                    raise _too_large(f'part {i.filename} (uncompressed)', f'more than {lim["part_max_mb"]} MB',
                                     f"{lim['part_max_mb']} MB", 'MPCP_IMPORT_PART_MAX_MB')
        ratio = n / max(i.compress_size, 1)
        if ratio > lim['max_ratio'] and n > CHUNK:
            raise _too_large(f'compression ratio of {i.filename}', f'{ratio:.0f}', lim['max_ratio'],
                             'MPCP_IMPORT_MAX_RATIO')
        sizes[i.filename] = round(n / CHUNK, 2)
    return round(total_mb, 2), sizes


def _cell_bounds(ref):
    from openpyxl.utils.cell import range_boundaries
    min_col, min_row, max_col, max_row = range_boundaries(ref)
    return min_col, min_row, max_col, max_row


def _xlsx_rows(path, sheet, table, lim):
    if not zipfile.is_zipfile(path):
        raise ReadError('file_type', 'The file is not a valid .xlsx (not a zip package)',
                        'upload an .xlsx saved by Excel, or a CSV')
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        sheets, tables = _workbook_map(zf)
        has_model = any(n.startswith('xl/model/') for n in names)
        bounds = None
        if table:
            hit = tables.get(table.lower())
            if not hit:
                if has_model:
                    raise ReadError('data_model_only',
                                    f'This workbook keeps its data in the Excel Data Model, which MPCP cannot read. '
                                    f"Load the query '{table}' into a worksheet table, or export it as CSV.",
                                    'see docs/powerquery/Report_STPL_GDR.m (load the MPCP query to a table)',
                                    tables=sorted(t[0] for t in tables.values()))
                raise ReadError('table_not_found', f"No worksheet table named '{table}'",
                                'use --table with one of the listed names',
                                tables=sorted(t[0] for t in tables.values()))
            tname, sheet, ref, tpart = hit
            bounds = _cell_bounds(ref)
        elif not sheet:
            data_tables = [t for t in tables.values() if t[0].lower() != 'reportrange']
            if len(data_tables) == 1:
                tname, sheet, ref, tpart = data_tables[0]
                bounds = _cell_bounds(ref)
            elif not data_tables and has_model:
                raise ReadError('data_model_only',
                                'This workbook keeps its data in the Excel Data Model, which MPCP cannot read. '
                                'Load the report query into a worksheet table, or export it as CSV.',
                                'see docs/powerquery/Report_STPL_GDR.m (load the MPCP query to a table)')
            elif len(sheets) == 1 and not data_tables:
                sheet = next(iter(sheets))
            else:
                raise ReadError('choose_table', 'The workbook has several tables or sheets; choose one',
                                'pass --table NAME (preferred) or --sheet NAME',
                                tables=sorted(t[0] for t in data_tables), sheets=sorted(sheets))
        if sheet not in sheets:
            raise ReadError('sheet_not_found', f"No sheet named '{sheet}'", 'use --sheet with one of the listed names',
                            sheets=sorted(sheets))
        part = sheets[sheet]
        read_parts = [part, 'xl/workbook.xml', 'xl/sharedStrings.xml', 'xl/styles.xml']
        if bounds:
            read_parts.append(tpart)
        if any(p.startswith(SKIP_PREFIXES) for p in read_parts):
            raise ReadError('file_type', 'The selected sheet points into the Data Model, which MPCP never reads')
        total_mb, part_sizes = _check_parts(zf, read_parts, lim)

    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[sheet]
    kw = {'values_only': True}
    if bounds:
        min_col, min_row, max_col, max_row = bounds
        kw.update(min_col=min_col, min_row=min_row, max_col=max_col, max_row=max_row)
        first_row = min_row
    else:
        first_row = 1
    it = ws.iter_rows(**kw)
    try:
        header_vals = next(it)
    except StopIteration:
        wb.close()
        raise ReadError('empty_file', f"'{sheet}' has no header row", 'export the report with its header row')
    header = ['' if h is None else str(h).strip() for h in header_vals]

    def gen():
        try:
            n = 0
            for i, row in enumerate(it, start=first_row + 1):
                if row is None or all(v is None or (isinstance(v, str) and not v.strip()) for v in row):
                    continue
                n += 1
                if n > lim['max_rows']:
                    raise _too_large('row count', f"more than {lim['max_rows']}", lim['max_rows'],
                                     'MPCP_IMPORT_MAX_ROWS')
                yield i, list(row)
        finally:
            wb.close()
    src = f"table {tname} on sheet {sheet}" if bounds else f'sheet {sheet}'
    info = {'file_mb': round(os.path.getsize(path) / CHUNK, 2), 'parts_read_mb': total_mb,
            'parts_uncompressed_mb': part_sizes, 'data_model_present': has_model}
    return Rows(header, gen(), src, info)


def open_rows(path, sheet=None, table=None):
    if not os.path.isfile(path):
        raise ReadError('not_found', f'File not found: {path}', 'check the path')
    lim = limits()
    ext = os.path.splitext(path)[1].lower()
    if ext == '.csv':
        return _csv_rows(path, lim)
    if ext in ('.xlsx', '.xlsm'):
        return _xlsx_rows(path, sheet, table, lim)
    raise ReadError('file_type', f"Unsupported file type '{ext or '(none)'}'", 'upload .xlsx or .csv')


def read_report_range(path):
    """Coverage window from the workbook's ReportRange table (cached values), or None."""
    if os.path.splitext(path)[1].lower() not in ('.xlsx', '.xlsm'):
        return None
    try:
        rows = open_rows(path, table='ReportRange')
    except ReadError:
        return None
    hdr = [h.lower() for h in rows.header]
    try:
        for _, values in rows.rows:
            rec = dict(zip(hdr, values))
            return rec.get('startdate'), rec.get('enddate')
        return None
    finally:
        rows.rows.close()  # closes the workbook handle (Windows keeps open files locked)
