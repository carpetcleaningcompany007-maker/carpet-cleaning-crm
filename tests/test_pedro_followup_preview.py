import os
import tempfile
import unittest
from unittest.mock import Mock
from werkzeug.security import generate_password_hash
from pedro_workspace.app import create_app


class FollowupPreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sender = Mock()
        self.app = create_app({'TESTING': True, 'SECRET_KEY': 'test',
            'ADMIN_PASSWORD_HASH': generate_password_hash('password'),
            'DATABASE': os.path.join(self.tmp.name, 'appolo.db'), 'MAIL_SENDER': self.sender})
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_previews_require_login_and_never_send(self):
        self.assertEqual(self.client.get('/customer-emails/follow-up-preview').status_code, 302)
        with self.client.session_transaction() as session: session['workspace'] = 'pedro'
        for brand in ('appolo', 'carpet-company'):
            for kind in ('carpet', 'upholstery', 'christmas', 'easter'):
                response = self.client.get('/customer-emails/follow-up-preview', query_string={'brand': brand, 'kind': kind, 'months': '12'})
                self.assertEqual(response.status_code, 200)
                content = response.get_data(as_text=True)
                self.assertIn('Preview only', content)
                self.assertIn('Felix' if brand == 'appolo' else 'Paul', content)
                self.assertIn('<a class="selected" href="/customer-emails">Customer emails</a>', content)
        self.sender.assert_not_called()

    def test_appolo_contact_links_and_personalised_christmas_preview(self):
        with self.client.session_transaction() as session: session['workspace'] = 'pedro'
        response = self.client.get('/customer-emails/follow-up-preview?kind=christmas&months=6&include_reminder=yes')
        content = response.get_data(as_text=True)
        for value in ('07936 838502', 'appolocleaningservices.co.uk', 'facebook.com', 'instagram.com', 'over 6 months'):
            self.assertIn(value, content)
        self.assertIn('Your support means the world to us.', content)
        self.assertIn('a wonderful Christmas and a very Happy New Year', content)
        self.assertNotIn('the people who matter most', content)
        self.assertIn('christmas-card-village.png', content)
        image_response = self.client.get('/static/christmas-card-village.png')
        self.assertEqual(image_response.status_code, 200)
        image_response.close()
        self.sender.assert_not_called()

    def test_easter_art_and_audience_review_do_not_send(self):
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(self.app.config['DATABASE'])) as db, db:
            db.execute("INSERT INTO customers(name,email,status) VALUES ('Test Completed','person@example.org','Completed')")
            customer_id = db.execute('SELECT last_insert_rowid()').fetchone()[0]
            db.execute("INSERT INTO booking_requests(customer_id,token_hash,appointment_date,appointment_time,expires_at,submitted_at,created_at) VALUES (?, 'test-token', '2020-01-01', '10:00', 1, 1, 1)", (customer_id,))
            db.execute("INSERT INTO customers(name,email,status) VALUES ('Duplicate','PERSON@example.org','Enquiry')")
        self.assertEqual(self.client.get('/customer-emails/christmas-audience').status_code, 302)
        with self.client.session_transaction() as session: session['workspace'] = 'pedro'
        response = self.client.get('/customer-emails/christmas-audience?months=6')
        content = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn('Older than 6 months', content)
        self.assertIn('check service', content)
        self.assertIn('duplicate records', content)
        self.assertNotIn('>Duplicate</a>', content)
        self.assertEqual(self.client.get('/customer-emails/christmas-audience?months=7').status_code, 400)
        content = self.client.get('/customer-emails/follow-up-preview?kind=easter').get_data(as_text=True)
        self.assertIn('easter-card-spring.png', content)
        image_response = self.client.get('/static/easter-card-spring.png')
        self.assertEqual(image_response.status_code, 200)
        image_response.close()
        self.sender.assert_not_called()

    def test_unrecognised_choices_are_rejected(self):
        with self.client.session_transaction() as session: session['workspace'] = 'pedro'
        self.assertIn(self.client.get('/customer-emails/follow-up-preview?months=99').status_code, (400, 404))
        self.assertIn(self.client.get('/customer-emails/follow-up-preview?kind=unknown').status_code, (400, 404))
