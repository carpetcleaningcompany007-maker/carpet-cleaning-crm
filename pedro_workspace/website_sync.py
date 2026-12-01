"""Import form submissions from Felix's private Formspree spreadsheet."""
import json
import re

from .import_whatconverts import digits


def marketing_source(fields):
    """Only identify paid Google traffic when the form recorded evidence of it."""
    if any(str(fields.get(k, '')).strip() for k in ('gclid', 'gbraid', 'wbraid')):
        return 'Google Ads'
    source = str(fields.get('utm_source', '')).strip().lower()
    medium = str(fields.get('utm_medium', '')).strip().lower()
    if source == 'google' and medium in ('cpc', 'ppc', 'paidsearch', 'paid search'):
        return 'Google Ads'
    return 'Not recorded'


def import_website_submission(db, submission):
    if not isinstance(submission, dict):
        raise ValueError('Invalid submission')
    allowed = {'_date', '_subject', 'submission_id', 'name', 'phone', 'email', 'postcode',
               'service', 'message', 'property', 'business', 'date', 'area', 'channel',
               'enquiry_summary', 'estimated_total', 'minimum_booking', 'rooms', 'box_rooms',
               'flights_of_stairs', 'deodoriser', 'stain_protection', 'utm_source', 'utm_medium',
               'utm_campaign', 'utm_term', 'utm_content', 'gclid', 'gbraid', 'wbraid', 'landing_page'}
    fields = {key: str(value or '').strip()[:1500] for key, value in submission.items() if key in allowed}
    submission_id = fields.get('submission_id', '')
    if not re.fullmatch(r'[a-zA-Z0-9_-]{16,100}', submission_id):
        raise ValueError('Missing or invalid submission ID')
    name = fields.get('name', '')[:200]
    email = fields.get('email', '')[:200]
    phone = fields.get('phone', '')[:100]
    if not name or not (email or phone):
        raise ValueError('Missing customer details')
    source_key = 'website-sync:' + submission_id
    if db.execute('SELECT 1 FROM formspree_imports WHERE source_key=?', (source_key,)).fetchone():
        return 'already imported'
    matches = set()
    if email:
        matches.update(row['id'] for row in db.execute('SELECT id FROM customers WHERE lower(trim(email))=?', (email.lower(),)))
    phone_number = digits(phone)
    if len(phone_number) >= 7:
        matches.update(row['id'] for row in db.execute('SELECT id,phone FROM customers') if digits(row['phone']) == phone_number)
    flag = ''
    if len(matches) == 1:
        customer_id = next(iter(matches))
        db.execute("UPDATE customers SET email=CASE WHEN trim(email)='' THEN ? ELSE email END, "
                   "phone=CASE WHEN trim(phone)='' THEN ? ELSE phone END WHERE id=?",
                   (email, phone, customer_id))
    else:
        if len(matches) > 1:
            flag = 'Possible duplicate - review'
        customer_id = db.execute('INSERT INTO customers(name,email,phone,notes) VALUES(?,?,?,?)',
                                 (name, email, phone, flag)).lastrowid
    db.execute('INSERT INTO formspree_imports(source_key,customer_id,raw_json,flag) VALUES(?,?,?,?)',
               (source_key, customer_id, json.dumps(fields, ensure_ascii=False), flag))
    return 'imported'
