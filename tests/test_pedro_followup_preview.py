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

    def test_unrecognised_choices_are_rejected(self):
        with self.client.session_transaction() as session: session['workspace'] = 'pedro'
        self.assertIn(self.client.get('/customer-emails/follow-up-preview?months=99').status_code, (400, 404))
        self.assertIn(self.client.get('/customer-emails/follow-up-preview?kind=unknown').status_code, (400, 404))
