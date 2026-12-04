import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from werkzeug.security import generate_password_hash

from pedro_workspace.app import create_app


def test_planner_uses_recorded_money_within_last_30_days_and_requires_login():
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, 'crm.sqlite')
        app = create_app({'TESTING': True, 'SECRET_KEY': 'test',
                          'ADMIN_PASSWORD_HASH': generate_password_hash('pw'), 'DATABASE': path})
        today = datetime.now(ZoneInfo('Europe/London')).date()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('INSERT INTO income_entries(payer,received_date,amount_pence,created_at) VALUES(?,?,?,?)', ('A', today.isoformat(), 12000, 0))
            db.execute('INSERT INTO income_entries(payer,received_date,amount_pence,created_at) VALUES(?,?,?,?)', ('Old', (today-timedelta(days=30)).isoformat(), 20000, 0))
            db.execute('INSERT INTO expense_receipts(expense_date,supplier,category,amount_pence,original_name,file_extension,file_mime,file_data,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
                       (today.isoformat(),'Supplier','other',1500,'receipt.pdf','.pdf','application/pdf',b'pdf',0))
        client = app.test_client()
        assert client.get('/performance/planner').status_code == 302
        with client.session_transaction() as session:
            session['workspace'] = 'pedro'
        response = client.get('/performance/planner')
        body = response.get_data(as_text=True)
        assert response.status_code == 200
        assert '£120.00' in body and '£15.00' in body
        assert '£200.00' not in body
        assert 'Google Ads figures do not currently sync here' in body
        assert 'Actual profit after ads' in body and 'Not available' in body
