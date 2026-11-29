"""Import a Pedro Formspree CSV into a separate workspace database.

Run only against Pedro's database, after backup. The import never sends messages.
"""
import csv
import hashlib
import io
import json
import sqlite3
from contextlib import closing
from pathlib import Path


def import_formspree(db_path, csv_path):
    source = Path(csv_path).read_bytes()
    rows = list(csv.DictReader(io.StringIO(source.decode('utf-8-sig'), newline='')))
    summary = {'imported': 0, 'test': 0, 'possible_duplicates': 0}
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS formspree_imports (source_key TEXT PRIMARY KEY, customer_id INTEGER, raw_json TEXT NOT NULL, flag TEXT NOT NULL)')
        seen = {}
        occurrences = {}
        for position, row in enumerate(rows, start=2):
            row = {str(k or '').strip(): str(v or '').replace('\r\n', '\n').strip() for k, v in row.items()}
            name = row.get('name', '') or 'Name not supplied'
            phone, email = row.get('phone', ''), row.get('email', '')
            identity = (email.lower(), ''.join(c for c in phone if c.isdigit()))
            fingerprint = (identity, row.get('message', ''), row.get('enquiry_summary', ''))
            is_test = 'test only' in row.get('message', '').lower() or 'do not contact' in name.lower()
            duplicate = fingerprint in seen and any(identity)
            seen[fingerprint] = True
            flag = 'Test - do not contact' if is_test else ('Possible duplicate - review' if duplicate else '')
            fingerprint_key = hashlib.sha256(json.dumps(row,ensure_ascii=False,sort_keys=True).encode('utf8')).hexdigest()
            occurrences[fingerprint_key] = occurrences.get(fingerprint_key, 0) + 1
            source_key = f'{fingerprint_key}:{occurrences[fingerprint_key]}'
            if db.execute('SELECT 1 FROM formspree_imports WHERE source_key=?', (source_key,)).fetchone():
                continue
            details = '\n'.join(f'{label}: {row[key]}' for key, label in [('_date','Enquiry date'),('service','Service'),('postcode','Postcode'),('message','Enquiry'),('enquiry_summary','Enquiry summary')] if row.get(key))
            if flag: details = f'{flag}\n{details}'
            result = db.execute('INSERT INTO customers(name,email,phone,notes) VALUES(?,?,?,?)', (name,email,phone,details))
            db.execute('INSERT INTO formspree_imports VALUES(?,?,?,?)', (source_key,result.lastrowid,json.dumps(row,ensure_ascii=False),flag))
            summary['imported'] += 1
            summary['test'] += int(is_test)
            summary['possible_duplicates'] += int(duplicate)
    return summary
