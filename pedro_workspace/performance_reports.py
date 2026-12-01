"""Aggregate imported enquiry records for Felix's reports without inventing data."""
import json
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from .website_sync import marketing_source


def _read_json(raw, fallback):
    try: return json.loads(raw)
    except (TypeError, ValueError): return fallback


def _money(value):
    try:
        text=str(value or '').strip().replace('£','').replace(',','')
        if not text: return None
        number=Decimal(text)
        return number if number.is_finite() else None
    except InvalidOperation: return None


def _date(value):
    try: return date.fromisoformat(str(value)[:10])
    except (ValueError,TypeError): return None


def build_reports(db, period, origin, today):
    db.execute('CREATE TABLE IF NOT EXISTS formspree_imports (source_key TEXT PRIMARY KEY, customer_id INTEGER, raw_json TEXT NOT NULL, flag TEXT NOT NULL)')
    records=[]
    if origin in ('all','website'):
        for r in db.execute('SELECT raw_json,flag FROM formspree_imports'):
            f=_read_json(r['raw_json'], {})
            if not isinstance(f,dict): continue
            paid=marketing_source(f)=='Google Ads'
            records.append({'origin':'Website / Formspree','date':_date(f.get('_date')),'type':'Form', 'source':'google' if paid else 'Not recorded','medium':'cpc' if paid else 'Not recorded','campaign':f.get('utm_campaign') or 'Not recorded','keyword':f.get('utm_term') or 'Not recorded','landing':f.get('landing_page') or 'Not recorded','quote':None,'sales':None,'answer':'Not recorded','flag':r['flag']})
    if origin in ('all','whatconverts'):
        for r in db.execute('SELECT * FROM whatconverts_leads'):
            pairs=_read_json(r['raw_json'],[])
            try: f=dict(pairs)
            except (TypeError,ValueError): f={}
            records.append({'origin':'Transferred from WhatConverts','date':_date(r['lead_date']), 'type':r['lead_type'] or 'Not recorded', 'source':r['marketing_source'] or 'Not recorded', 'medium':f.get('Medium') or 'Not recorded', 'campaign':r['campaign'] or 'Not recorded', 'keyword':r['keyword'] or 'Not recorded', 'landing':f.get('Landing Page') or 'Not recorded', 'quote':_money(r['quote_value']), 'sales':_money(r['sales_value']), 'answer':f.get('Answer Status') or 'Not recorded', 'flag':r['review_flag']})
    if period!='all':
        start=today-timedelta(days=int(period)-1)
        records=[r for r in records if r['date'] is not None and start<=r['date']<=today]
    fields=['source','keyword','landing','campaign','type','answer']
    groups={k:Counter(str(r[k]).strip() or 'Not recorded' for r in records) for k in fields}
    calls=[r for r in records if 'call' in r['type'].lower()]
    call_status=Counter(r['answer'] for r in calls)
    return {'records':records,'groups':groups,'calls':calls,'call_status':call_status,
            'quote_total':sum((r['quote'] for r in records if r['quote'] is not None),Decimal(0)),
            'sales_total':sum((r['sales'] for r in records if r['sales'] is not None),Decimal(0)),
            'quote_count':sum(r['quote'] is not None for r in records),
            'sales_count':sum(r['sales'] is not None for r in records),
            'undated':sum(r['date'] is None for r in records)}
