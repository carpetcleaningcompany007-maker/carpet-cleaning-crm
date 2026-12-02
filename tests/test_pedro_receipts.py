import io
import os
import tempfile
import unittest
import zipfile
import sqlite3
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

from openpyxl import load_workbook
from unittest.mock import patch
from werkzeug.security import generate_password_hash
from pedro_workspace.app import create_app


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.app = create_app({'TESTING': True, 'SECRET_KEY': 'test', 'ADMIN_PASSWORD_HASH': generate_password_hash('pw'), 'DATABASE': os.path.join(self.directory.name, 'pedro.db'), 'SESSION_COOKIE_SECURE': False})
        self.client = self.app.test_client()

    def tearDown(self): self.directory.cleanup()

    def login(self):
        with self.client.session_transaction() as session:
            session['workspace'] = 'pedro'; session['csrf'] = 'test-token'

    def add(self, supplier='Supply shop', category='Cleaning products', content=b'%PDF-1.4\nreceipt', filename='receipt.pdf'):
        response = self.client.post('/receipts', data={'csrf': 'test-token', 'expense_date': '2026-11-01', 'supplier': supplier, 'category': category, 'amount': '12.35', 'description': 'Cleaning spray', 'receipt': (io.BytesIO(content), filename)}, content_type='multipart/form-data')
        response.request.close()
        return response

    def test_upload_download_edit_and_filtered_accountant_export(self):
        self.login()
        self.assertEqual(self.add(supplier='=1+2').status_code, 302)
        self.assertEqual(self.add(supplier='Garage', category='Fuel and vehicle').status_code, 302)
        self.assertIn(b'Garage', self.client.get('/receipts').data)
        self.assertIn(b'receipt-pdf-icon', self.client.get('/receipts').data)
        self.assertEqual(self.client.get('/receipts/1/preview').data, b'%PDF-1.4\nreceipt')
        response = self.client.get('/receipts/1/file')
        self.assertEqual(response.data, b'%PDF-1.4\nreceipt')
        self.assertIn('attachment', response.headers['Content-Disposition'])
        response = self.client.get('/receipts/export?category=Cleaning+products')
        with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
            self.assertEqual(set(archive.namelist()), {'Expenses.xlsx', 'Receipts/receipt-1.pdf'})
            self.assertEqual(archive.read('Receipts/receipt-1.pdf'), b'%PDF-1.4\nreceipt')
            sheet = load_workbook(io.BytesIO(archive.read('Expenses.xlsx'))).active
            self.assertEqual(sheet.max_row, 2)
            self.assertEqual(sheet['B2'].value, "'=1+2")
            self.assertEqual(sheet['E2'].value, 12.35)
            self.assertEqual(sheet['F2'].hyperlink.target, 'Receipts/receipt-1.pdf')
        response.close()
        response = self.client.post('/receipts/1/edit', data={'csrf':'test-token','expense_date':'2026-10-10','supplier':'Corrected shop','category':'Other','amount':'19.99','description':'Corrected'})
        self.assertEqual(response.status_code, 302)
        self.assertIn(b'Corrected shop', self.client.get('/receipts?start=2026-10-01&end=2026-10-31').data)
        self.assertEqual(self.client.get('/receipts/1/file').data, b'%PDF-1.4\nreceipt')
        self.assertIn(b'Remove this receipt?', self.client.get('/receipts/1/delete').data)
        self.assertEqual(self.client.post('/receipts/1/delete',data={}).status_code, 400)
        self.assertEqual(self.client.post('/receipts/1/delete',data={'csrf':'test-token'}).status_code, 302)
        self.assertEqual(self.client.get('/receipts/1/file').status_code, 404)

    def test_authentication_csrf_and_invalid_upload(self):
        for url in ('/receipts', '/receipts/export', '/receipts/1/file', '/receipts/1/edit', '/receipts/1/delete'):
            self.assertEqual(self.client.get(url).status_code, 302)
        self.login()
        self.assertEqual(self.client.post('/receipts', data={}).status_code, 400)
        self.assertIn(b'Upload a PDF', self.add(content=b'not a receipt', filename='bad.pdf').data)
        self.assertIn(b'10 MB or smaller', self.add(content=b'%PDF-' + b'x' * (10 * 1024 * 1024)).data)
        too_large = self.add(content=b'%PDF-' + b'x' * (12 * 1024 * 1024))
        self.assertEqual(too_large.status_code, 302)
        self.assertIn(b'No receipts to show', self.client.get('/receipts').data)

    def test_low_disk_space_does_not_modify_saved_receipt(self):
        self.login()
        self.assertEqual(self.add().status_code, 302)
        from collections import namedtuple
        usage = namedtuple('usage', 'total used free')
        with patch('pedro_workspace.receipts.shutil.disk_usage', return_value=usage(100, 99, 1)):
            response = self.client.post('/receipts/1/edit', data={'csrf':'test-token','expense_date':'2026-10-10','supplier':'Changed','category':'Other','amount':'1.00','receipt':(io.BytesIO(b'%PDF-new'),'new.pdf')})
        self.assertIn(b'not enough storage', response.data)
        self.assertIn(b'Supply shop', self.client.get('/receipts').data)
        self.assertEqual(self.client.get('/receipts/1/file').data, b'%PDF-1.4\nreceipt')

    def test_date_and_amount_validation(self):
        self.login()
        response = self.client.post('/receipts', data={'csrf':'test-token','expense_date':'2026-99-99','supplier':'Test','category':'Other','amount':'NaN','receipt':(io.BytesIO(b'%PDF-abc'),'r.pdf')})
        self.assertIn(b'valid receipt date', response.data)
        self.assertEqual(self.client.get('/receipts?start=not-a-date').status_code, 400)

    def test_default_date_fuel_and_category_supplier_suggestions(self):
        self.login()
        page=self.client.get('/receipts').get_data(as_text=True)
        today=datetime.now(ZoneInfo('Europe/London')).date().isoformat()
        self.assertIn('value="' + today + '"', page)
        self.assertIn('value="Fuel and vehicle" selected', page)
        self.assertIn('Travel expenses – fuel', page)
        self.add(supplier='Asda', category='Fuel and vehicle')
        self.add(supplier='Asda', category='Fuel and vehicle')
        self.add(supplier='BP', category='Fuel and vehicle')
        self.add(supplier='Cleaner shop', category='Cleaning products')
        self.assertEqual(self.client.get('/receipts/suppliers?category=Fuel+and+vehicle').get_json(), ['Asda','BP'])
        self.assertEqual(self.client.get('/receipts/suppliers?category=Cleaning+products').get_json(), ['Cleaner shop'])
        self.assertEqual(self.client.get('/receipts/suppliers?category=bad').status_code,400)

    def test_saved_supplier_lookup_includes_all_categories_and_partial_matches(self):
        self.login()
        self.add(supplier='World of Clean', category='Cleaning products')
        self.add(supplier='ASDA', category='Fuel and vehicle')
        self.assertEqual(self.client.get('/receipts/suppliers?all=1&q=world').get_json(), ['World of Clean'])
        names=self.client.get('/receipts/suppliers?all=1').get_json()
        self.assertEqual(set(names), {'World of Clean','ASDA'})
        self.assertEqual(self.client.get('/receipts/suppliers?all=1&q=%25').get_json(), [])

    def test_money_performance_uses_saved_receipts_and_sent_invoices_only(self):
        self.login()
        self.add(supplier='Fuel station', category='Fuel and vehicle')
        with closing(sqlite3.connect(self.app.config['DATABASE'])) as db, db:
            db.execute("INSERT INTO customers(id,name,status) VALUES(1,'Example','Booked')")
            for status, amount, ref in [('Sent',25000,''),('Draft',30000,''),('Sent',50000,'SAMPLE ONLY — NO PAYMENT DUE')]:
                db.execute("INSERT INTO documents(kind,customer_id,document_date,reference,lines_json,total_pence,created_at,status) VALUES('invoice',1,'2026-11-01',?,'[]',?,1,?)",(ref,amount,status))
            db.execute("INSERT INTO booking_requests(customer_id,token_hash,appointment_date,appointment_time,expires_at,submitted_at,created_at) VALUES(1,'test','2026-11-10','10:00',1,1,1)")
        page=self.client.get('/performance/money?period=custom&start=2026-11-01&end=2026-11-30').get_data(as_text=True)
        self.assertIn('£12.35',page)
        self.assertIn('£250.00',page)
        self.assertNotIn('£800.00',page)
        self.assertIn('not necessarily paid',page)
        self.assertIn('Google Ads spend',page)
        self.assertIn('Scheduled appointments',page)
        self.assertEqual(self.client.get('/performance/money?period=custom&start=2026-12-01&end=2026-11-01').status_code,400)

    def test_duplicate_warning_and_confirmation(self):
        self.login()
        self.assertEqual(self.add(supplier='Asda').status_code, 302)
        self.assertTrue(self.client.get('/receipts/duplicates?supplier=asda&expense_date=2026-11-01&amount=12.35').get_json()['duplicate'])
        self.assertIn(b'Possible duplicate', self.add(supplier='asda').data)
        with closing(sqlite3.connect(self.app.config['DATABASE'])) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM expense_receipts').fetchone()[0], 1)
        response = self.client.post('/receipts', data={'csrf':'test-token', 'expense_date':'2026-11-01', 'supplier':'ASDA', 'category':'Other', 'amount':'12.35', 'duplicate_confirmed':'1', 'receipt':(io.BytesIO(b'%PDF-test'), 'receipt.pdf')}, content_type='multipart/form-data')
        self.assertEqual(response.status_code, 302)
        with closing(sqlite3.connect(self.app.config['DATABASE'])) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM expense_receipts').fetchone()[0], 2)

    def test_filters_export_and_supplier_category(self):
        self.login()
        self.add(supplier='Asda', category='Fuel and vehicle')
        self.add(supplier='Cleaners', category='Cleaning products')
        self.assertEqual(self.client.get('/receipts/supplier-category?supplier=asda').get_json()['category'], 'Fuel and vehicle')
        self.assertIsNone(self.client.get('/receipts/supplier-category?supplier=unknown').get_json()['category'])
        page=self.client.get('/receipts?supplier=Asda&month=2026-11&tax_year=2026').get_data(as_text=True)
        self.assertIn('1 shown', page)
        self.assertNotIn('<strong>Cleaners</strong>', page)
        result=self.client.get('/receipts/export?supplier=Asda&month=2026-11&tax_year=2026')
        with zipfile.ZipFile(io.BytesIO(result.data)) as archive:
            self.assertEqual(set(archive.namelist()), {'Expenses.xlsx', 'Receipts/receipt-1.pdf'})
        self.assertEqual(self.client.get('/receipts?month=2026-99').status_code,400)
        self.assertEqual(self.client.get('/receipts/export?tax_year=bad').status_code,400)

    def test_filtered_download_warning_and_download_all_option(self):
        self.login()
        self.add(supplier='Asda', category='Fuel and vehicle')
        self.add(supplier='Cleaning shop', category='Cleaning products')
        all_page=self.client.get('/receipts').get_data(as_text=True)
        self.assertNotIn('data-filtered-count=', all_page)
        filtered=self.client.get('/receipts?category=Fuel+and+vehicle').get_data(as_text=True)
        self.assertIn('Only the 1 receipt shown will be downloaded.', filtered)
        self.assertIn('data-filtered-count="1"', filtered)
        self.assertIn('Download all receipts instead', filtered)
        empty=self.client.get('/receipts?supplier=nonexistent').get_data(as_text=True)
        self.assertIn('Only the 0 receipts shown will be downloaded.', empty)

    def test_expense_choices_and_custom_description(self):
        self.login()
        page = self.client.get('/receipts').get_data(as_text=True)
        self.assertIn('value="Fuel" data-category="Fuel and vehicle" selected', page)
        self.assertLess(page.index('>Fuel</option>'), page.index('>Cleaning chemicals and materials</option>'))
        self.assertIn('PPE and protective clothing', page)
        self.assertIn('Something else', page)
        fields={'csrf':'test-token','expense_date':'2026-11-01','supplier':'Shop','category':'Other','amount':'2.00','description':'__other__','description_other':'Replacement hose','receipt':(io.BytesIO(b'%PDF-test'),'receipt.pdf')}
        self.assertEqual(self.client.post('/receipts',data=fields,content_type='multipart/form-data').status_code,302)
        with closing(sqlite3.connect(self.app.config['DATABASE'])) as db:
            self.assertEqual(db.execute('SELECT description FROM expense_receipts').fetchone()[0], 'Replacement hose')

    def test_navigation_order_is_private_saved_and_validated(self):
        self.assertEqual(self.client.post('/navigation/order',data={'csrf':'bad','order':'[]'}).status_code,400)
        self.login()
        order=['dashboard','receipts','customers','jobs','performance','prospect_search','review_card','documents','business_settings']
        import json
        self.assertEqual(self.client.post('/navigation/order',data={'csrf':'test-token','order':json.dumps(order)}).status_code,200)
        page=self.client.get('/receipts').get_data(as_text=True)
        self.assertLess(page.index('data-endpoint="receipts"'),page.index('data-endpoint="customers"'))
        self.assertEqual(self.client.post('/navigation/order',data={'csrf':'test-token','order':'["dashboard","dashboard"]'}).status_code,400)
        self.assertEqual(self.client.post('/navigation/order',data={'csrf':'bad','order':json.dumps(order)}).status_code,400)

    def test_reminder_is_private_and_only_full_export_resets_it(self):
        self.assertEqual(self.client.get('/receipts/suppliers?category=Fuel+and+vehicle').status_code,302)
        self.assertEqual(self.client.get('/receipts/1/preview').status_code,302)
        self.assertEqual(self.client.get('/receipts/1/thumbnail').status_code,302)
        self.login(); self.add()
        with closing(sqlite3.connect(self.app.config['DATABASE'])) as db, db:
            db.execute('UPDATE expense_receipts SET created_at=1')
        self.assertIn(b'Time to save a copy',self.client.get('/receipts').data)
        self.assertIn(b'Time to download a copy',self.client.get('/').data)
        partial=self.client.get('/receipts/export?category=Cleaning+products'); partial.close()
        self.assertIn(b'Time to save a copy',self.client.get('/receipts').data)
        full=self.client.get('/receipts/export'); full.close()
        self.assertNotIn(b'Time to save a copy',self.client.get('/receipts').data)
        with closing(sqlite3.connect(self.app.config['DATABASE'])) as db, db:
            db.execute('UPDATE receipt_backup_reminders SET remind_after=1')
        self.assertEqual(self.client.post('/receipts/remind-later',data={}).status_code,400)
        self.assertEqual(self.client.post('/receipts/remind-later',data={'csrf':'test-token'}).status_code,302)
        self.assertNotIn(b'Time to save a copy',self.client.get('/receipts').data)

    def test_preview_and_thumbnail_are_access_controlled(self):
        from PIL import Image
        self.login(); data=io.BytesIO(); Image.new('RGB',(40,80),'white').save(data,'JPEG')
        self.add(content=data.getvalue(),filename='receipt.jpg')
        preview=self.client.get('/receipts/1/preview')
        self.assertIn('inline',preview.headers['Content-Disposition'])
        self.assertIn('sandbox',preview.headers['Content-Security-Policy'])
        thumb=self.client.get('/receipts/1/thumbnail')
        self.assertEqual(thumb.status_code,200)
        self.assertEqual(thumb.mimetype,'image/jpeg')


if __name__ == '__main__': unittest.main()
