import io
import os
import tempfile
import unittest
import zipfile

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
        return self.client.post('/receipts', data={'csrf': 'test-token', 'expense_date': '2026-11-01', 'supplier': supplier, 'category': category, 'amount': '12.35', 'description': 'Cleaning spray', 'receipt': (io.BytesIO(content), filename)}, content_type='multipart/form-data')

    def test_upload_download_edit_and_filtered_accountant_export(self):
        self.login()
        self.assertEqual(self.add(supplier='=1+2').status_code, 302)
        self.assertEqual(self.add(supplier='Garage', category='Fuel and vehicle').status_code, 302)
        self.assertIn(b'Garage', self.client.get('/receipts').data)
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


if __name__ == '__main__': unittest.main()
