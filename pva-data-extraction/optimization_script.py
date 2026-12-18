"""Run from the PVA project root: python apply_single_read_patch.py
Backs up and patches three existing modules to reuse document text.
"""
from pathlib import Path
from datetime import datetime
import ast
import shutil
import sys

ROOT = Path.cwd()
files = {
    'classifier': ROOT / 'src/template_matching/rule_based_family_matcher.py',
    'metadata': ROOT / 'src/extraction/metadata_extractor.py',
    'bulk': ROOT / 'src/processing/bulk_processor.py',
}

def replace_once(text, old, new, label):
    count = text.count(old)
    if count != 1:
        raise RuntimeError(f'{label}: expected exactly one matching code block, found {count}. No files changed.')
    return text.replace(old, new, 1)

try:
    original = {key: path.read_text(encoding='utf-8-sig') for key, path in files.items()}
    c = original['classifier']
    c = replace_once(c, 'def classify_document(document_path):',
                     'def classify_document(document_path, text=None):', 'classifier signature')
    c = replace_once(c, '    text = get_document_text(\n        document_path\n    )',
                     '    if text is None:\n        text = get_document_text(document_path)', 'classifier text loading')
    m = original['metadata']
    m = replace_once(m, 'def extract_metadata(document_path):',
                     'def extract_metadata(document_path, text=None):', 'metadata signature')
    m = replace_once(m, '    text = get_document_text(\n        document_path\n    )',
                     '    if text is None:\n        text = get_document_text(document_path)', 'metadata text loading')
    m = replace_once(m, '        classify_document(\n            document_path\n        )',
                     '        classify_document(document_path, text=text)', 'metadata classification')
    b = original['bulk']
    b = replace_once(b, 'metadata = extract_metadata(str(path))',
                     'metadata = extract_metadata(str(path), text=text)', 'bulk metadata call')
    updated = {'classifier': c, 'metadata': m, 'bulk': b}
    for key, content in updated.items():
        ast.parse(content, filename=str(files[key]))
except Exception as exc:
    print(f'PATCH NOT APPLIED: {exc}', file=sys.stderr)
    raise SystemExit(1)

stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
for key, path in files.items():
    backup = path.with_name(f'{path.stem}_before_single_read_{stamp}{path.suffix}.bak')
    shutil.copy2(path, backup)
    path.write_text(updated[key], encoding='utf-8')
    print(f'UPDATED {path.relative_to(ROOT)}')
    print(f'BACKUP  {backup.relative_to(ROOT)}')
print('Syntax checks passed. Run your three-document regression test next.')
