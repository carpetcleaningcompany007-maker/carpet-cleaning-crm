import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch
from werkzeug.security import generate_password_hash
from pedro_workspace.app import create_app


class WebsiteSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, 'pedro.db')
        self.app = create_app({'TESTING': True, 'SECRET_KEY': 'test',
                               'ADMIN_PASSWORD_HASH': generate_password_hash('password'),
                               'DATABASE': self.path})
        self.client = self.app.test_client()
        self.key = 'test-key-' + 'x' * 40
        self.lead = {'submission_id': 'test-submission-123456789', '_date': '2026-12-01T10:00:00Z',
                     'name': 'Test Customer', 'email': 'nobody@example.test', 'phone': '07123456789',
                     'postcode': 'OX1 1AA', 'service': 'Carpet cleaning',
                     'message': 'Two rooms', 'gclid': 'example-click', 'utm_campaign': 'Oxford'}

    def tearDown(self): self.tmp.cleanup()

    def test_sync_requires_secret_and_is_idempotent(self):
        with patch.dict(os.environ, {'PEDRO_WEBSITE_SYNC_KEY': self.key}):
            url = '/integrations/website-enquiry'
            self.assertEqual(self.client.post(url, json=self.lead).status_code, 403)
            self.assertEqual(self.client.post(url, json=self.lead, headers={'X-Website-Sync-Key':'wrong'}).status_code, 403)
            header = {'X-Website-Sync-Key': self.key}
            self.assertEqual(self.client.post(url, json=self.lead, headers=header).get_json()['status'], 'imported')
            self.assertEqual(self.client.post(url, json=self.lead, headers=header).get_json()['status'], 'already imported')
            with closing(sqlite3.connect(self.path)) as db, db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM customers').fetchone()[0], 1)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM formspree_imports').fetchone()[0], 1)
            with self.client.session_transaction() as session: session['workspace'] = 'pedro'
            listing = self.client.get('/customers?source=google_ads').get_data(as_text=True)
            self.assertIn('Test Customer', listing)
            self.assertIn('Google Ads', self.client.get('/customers/1').get_data(as_text=True))

    def test_unknown_source_not_assumed_to_be_google_ads_and_matching_keeps_status(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO customers(name,email,phone,status,notes) VALUES('Existing', 'nobody@example.test', '', 'Booked', 'Keep')")
        lead = dict(self.lead, submission_id='second-submission-123456', gclid='', utm_source='google', utm_medium='organic')
        with patch.dict(os.environ, {'PEDRO_WEBSITE_SYNC_KEY': self.key}):
            self.assertEqual(self.client.post('/integrations/website-enquiry', json=lead, headers={'X-Website-Sync-Key':self.key}).status_code, 200)
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM customers').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT status,notes FROM customers').fetchone(), ('Booked','Keep'))
        with self.client.session_transaction() as session: session['workspace'] = 'pedro'
        self.assertNotIn('>Existing</a>', self.client.get('/customers?source=google_ads').get_data(as_text=True))
        self.assertIn('Not recorded', self.client.get('/customers/1').get_data(as_text=True))

    def test_invalid_input_does_not_save(self):
        with patch.dict(os.environ, {'PEDRO_WEBSITE_SYNC_KEY': self.key}):
            response = self.client.post('/integrations/website-enquiry', json={'name':'Test'}, headers={'X-Website-Sync-Key':self.key})
            self.assertEqual(response.status_code, 400)
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM customers').fetchone()[0], 0)
