"""Run from project root: python add_12_field_report.py
Adds missing schema fields and CSV export without replacing existing extraction rules.
"""
from pathlib import Path
from datetime import datetime
import ast
import shutil
import sys

root = Path.cwd()
meta = root / 'src/extraction/metadata_extractor.py'
bulk = root / 'src/processing/bulk_processor.py'
try:
    m = meta.read_text(encoding='utf-8-sig')
    b = bulk.read_text(encoding='utf-8-sig')
    tree = ast.parse(m)
    funcs = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if 'extract_metadata' not in funcs:
        raise ValueError('extract_metadata function not found')
    # Require prior user changes to avoid overwriting them or calling missing functions.
    needed = ['extract_main_business_agreement', 'extract_nature_of_relationship', 'extract_appendix_territories']
    missing = [name for name in needed if name not in funcs]
    if missing:
        raise ValueError('Missing earlier extraction functions: ' + ', '.join(missing))
    if 'def extract_metadata(document_path, text=None):' not in m:
        raise ValueError('Single-read metadata signature missing; run previous single-read patch first')
    if 'metadata = extract_metadata(str(path), text=text)' not in b:
        raise ValueError('Single-read bulk call missing; run previous single-read patch first')

    # Insert immediately before return in extract_metadata, avoiding duplicate keys.
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'extract_metadata')
    return_nodes = [n for n in ast.walk(fn) if isinstance(n, ast.Return)]
    if len(return_nodes) != 1:
        raise ValueError('Expected one return in extract_metadata')
    ret = return_nodes[0]
    lines = m.splitlines(keepends=True)
    block = '''    # Additional metadata fields; preserve previously extracted values.
    metadata.setdefault("third_party_type", None)
    metadata.setdefault("third_party_category", None)
    metadata.setdefault("therapeutic_area", None)
    metadata.setdefault("service_line_category", None)
    metadata.setdefault("main_business_agreement", extract_main_business_agreement(text))
    metadata.setdefault("nature_of_relationship", extract_nature_of_relationship(text))

    appendix = extract_appendix_territories(text)
    metadata.setdefault("territory_candidates", appendix.get("territories", []))
    metadata.setdefault("territory_review_status", appendix.get("status", "NOT_FOUND"))
    metadata.setdefault("territory_source", appendix.get("source"))
    if metadata.get("territory_review_status") == "REVIEW_REQUIRED":
        metadata["territory"] = []  # Do not export ambiguous territory as verified.

'''
    # Add only when not already integrated in the function body.
    function_text = ''.join(lines[fn.lineno - 1:fn.end_lineno])
    if 'metadata.setdefault("third_party_type"' not in function_text:
        lines.insert(ret.lineno - 1, block)
    m_new = ''.join(lines)

    # Make CSV export extensible without disturbing original columns.
    anchor = "    with (OUTPUT / 'extraction_results.csv').open('w', encoding='utf-8-sig', newline='') as f:"
    if b.count(anchor) != 1:
        raise ValueError('CSV writer location not found uniquely')
    extra = '''    # Required business metadata and appendix-review columns.
    additional_columns = [
        'third_party_type', 'third_party_category', 'therapeutic_area',
        'service_line_category', 'main_business_agreement',
        'nature_of_relationship', 'territory_candidates',
        'territory_review_status', 'territory_source',
    ]
    columns.extend(c for c in additional_columns if c not in columns)
'''
    if 'additional_columns = [' not in b:
        b = b.replace(anchor, extra + anchor, 1)
    old = "                row[key] = metadata.get(key)\n"
    if b.count(old) != 1:
        raise ValueError('CSV metadata row assignment not found uniquely')
    new = old + "            for key in additional_columns:\n                row[key] = metadata.get(key)\n"
    if 'for key in additional_columns:' not in b:
        b = b.replace(old, new, 1)

    ast.parse(m_new)
    ast.parse(b)
except Exception as exc:
    print('NO CHANGES MADE:', exc, file=sys.stderr)
    raise SystemExit(1)

stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
for path, content in ((meta, m_new), (bulk, b)):
    backup = path.with_name(path.name + '.before_12_fields_' + stamp + '.bak')
    shutil.copy2(path, backup)
    path.write_text(content, encoding='utf-8')
    print('UPDATED:', path.relative_to(root))
    print('BACKUP:', backup.relative_to(root))
print('Syntax validated. Existing extraction logic preserved.')
