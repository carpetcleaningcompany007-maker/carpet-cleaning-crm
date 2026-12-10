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
        self.assertIn('role="switch" disabled', page)
        self.assertIn('The switch cannot be turned on yet', page)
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

    def test_timing_can_be_saved_and_invalid_window_is_rejected(self):
        with self.client.session_transaction() as session:
            session['workspace'] = 'pedro'
            session['csrf'] = 'csrf-test'
        form = {'csrf': 'csrf-test', 'phone': '07936 838502', 'message': 'Hi {name}, text {phone}. Felix',
                'delay_minutes': '15', 'send_from': '09:00', 'send_until': '19:30'}
        self.assertEqual(self.client.post('/enquiry-texts', data=form).status_code, 302)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT delay_minutes,send_from,send_until FROM enquiry_text_settings').fetchone(), (15, '09:00', '19:30'))
        page = self.client.get('/enquiry-texts').get_data(as_text=True)
        self.assertIn('Automatic sending is off', page)
        self.assertIn('timing settings are not being applied', page)
        form.update(send_from='21:00', send_until='08:00')
        self.assertIn('No changes were saved', self.client.post('/enquiry-texts', data=form).get_data(as_text=True))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT delay_minutes,send_from,send_until FROM enquiry_text_settings').fetchone(), (15, '09:00', '19:30'))
