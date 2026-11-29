"""Safely import WhatConverts lead exports into Felix's isolated workspace."""
import csv, io, json, re, sqlite3
from contextlib import closing


def digits(value):
    n = re.sub(r'\D', '', value or '')
    return '0' + n[2:] if n.startswith('44') else n


def import_leads(db_path, raw):
    rows = list(csv.reader(io.StringIO(raw.decode('utf-8-sig'), newline='')))
    if not rows: raise ValueError('Empty export')
    pos = next((i for i, row in enumerate(rows[:3]) if 'Lead ID' in row and 'Lead Type' in row), None)
    if pos is None: raise ValueError('Not a WhatConverts export')
    headers = rows[pos]
    out = {'imported': 0, 'matched': 0, 'review': 0, 'skipped': 0}
    with closing(sqlite3.connect(db_path)) as db, db:
        db.row_factory = sqlite3.Row
        for values in rows[pos+1:]:
            pairs = [(name.strip(), value.strip()) for name, value in zip(headers, values) if name.strip() and value.strip()]
            fields = {}
            for key, value in pairs: fields.setdefault(key, value)
            lead_id = fields.get('Lead ID', '')
            if not lead_id: continue
            if db.execute('SELECT 1 FROM whatconverts_leads WHERE lead_id=?', (lead_id,)).fetchone():
                out['skipped'] += 1; continue
            name = fields.get('Contact Name') or fields.get('First Name *') or fields.get('First Name') or fields.get('Caller Name') or 'Name not supplied'
            email = fields.get('Email Address') or fields.get('Email') or fields.get('Email Address *') or fields.get('Email *') or ''
            phone = fields.get('Phone Number') or fields.get('Phone Number *') or fields.get('Phone') or ''
            matches=set()
            if email:
                matches.update(r['id'] for r in db.execute('SELECT id FROM customers WHERE lower(trim(email))=?', (email.lower().strip(),)))
            phone_norm=digits(phone)
            if len(phone_norm)>=7:
                matches.update(r['id'] for r in db.execute('SELECT id,phone FROM customers') if digits(r['phone']) == phone_norm)
            flag=''
            if len(matches)==1:
                customer_id=next(iter(matches)); out['matched']+=1
            else:
                if len(matches)>1: flag='Possible duplicate: check existing records'; out['review']+=1
                cur=db.execute('INSERT INTO customers(name,email,phone,notes) VALUES(?,?,?,?)', (name[:200],email[:200],phone[:100],flag))
                customer_id=cur.lastrowid
            db.execute('INSERT INTO whatconverts_leads(lead_id,customer_id,lead_date,lead_type,marketing_source,campaign,keyword,quote_value,sales_value,review_flag,raw_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                (lead_id,customer_id,fields.get('Date',''),fields.get('Lead Type',''),fields.get('Source',''),fields.get('Campaign',''),fields.get('Keyword',''),fields.get('Quote Value',''),fields.get('Sales Value',''),flag,json.dumps(pairs,ensure_ascii=False)))
            out['imported']+=1
    return out
