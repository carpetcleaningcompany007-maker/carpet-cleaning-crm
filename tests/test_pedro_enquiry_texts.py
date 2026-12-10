import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch
from werkzeug.security import generate_password_hash
from pedro_workspace.app import create_app


class EnquiryTextSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, 'appolo.db')
        self.app = create_app({'TESTING': True, 'SECRET_KEY': 'test',
                               'ADMIN_PASSWORD_HASH': generate_password_hash('password'),
                               'DATABASE': self.path})
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_message_settings_are_private_and_cannot_send(self):
        self.assertEqual(self.client.get('/enquiry-texts').status_code, 302)
        with self.client.session_transaction() as session:
            session['workspace'] = 'pedro'
            session['csrf'] = 'csrf-test'
        page = self.client.get('/enquiry-texts').get_data(as_text=True)
        self.assertIn('Automatic sending is off', page)
        self.assertIn('07936 838502', page)
        self.assertIn('Hiago', page)
        self.assertIn('close-up photos', page)
        self.assertNotIn('07802 563213', page)
        with patch('urllib.request.urlopen', side_effect=AssertionError('No text should be sent')):
            result = self.client.post('/enquiry-texts', data={'csrf': 'csrf-test', 'phone': '07936 838502',
                'message': 'Hi {name}, please send photos to {phone}. Hiago'})
        self.assertEqual(result.status_code, 302)
        page = self.client.get('/enquiry-texts').get_data(as_text=True)
        self.assertIn('Hi Alex, please send photos to 07936 838502.', page)
        self.assertIn('Automatic sending is off', page)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM message_queue').fetchone()[0], 0)

    def test_missing_placeholders_are_rejected(self):
        with self.client.session_transaction() as session:
            session['workspace'] = 'pedro'
            session['csrf'] = 'csrf-test'
        result = self.client.post('/enquiry-texts', data={'csrf': 'csrf-test', 'phone': '07936 838502', 'message': 'Hello'})
        self.assertIn('keeping both', result.get_data(as_text=True))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT message FROM enquiry_text_settings').fetchone()[0], '')
