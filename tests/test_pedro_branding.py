import io
import os
import tempfile
import unittest
from PIL import Image
from werkzeug.security import generate_password_hash
from pedro_workspace.app import create_app


class BrandingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({'TESTING': True, 'SECRET_KEY': 'test',
            'ADMIN_PASSWORD_HASH': generate_password_hash('password'),
            'DATABASE': os.path.join(self.tmp.name, 'appolo.db')})
        self.client = self.app.test_client()

    def tearDown(self): self.tmp.cleanup()

    def logo_bytes(self):
        response = self.client.get('/business-logo')
        data = response.data
        response.close()
        return data

    def test_logo_upload_is_private_and_reused(self):
        source = io.BytesIO()
        Image.new('RGB', (16, 10), '#173953').save(source, format='PNG')
        image = source.getvalue()
        original = self.logo_bytes()
        self.assertNotEqual(original, image)
        with self.client.session_transaction() as session:
            session['workspace'] = 'pedro'
            session['csrf'] = 'csrf-test'
        result = self.client.post('/business-settings/logo', data={'csrf': 'csrf-test',
            'logo': (io.BytesIO(image), 'logo.png')}, content_type='multipart/form-data')
        self.assertEqual(result.status_code, 302)
        self.assertEqual(self.logo_bytes(), image)
        page = self.client.get('/customer-emails/follow-up-preview').get_data(as_text=True)
        self.assertIn('/business-logo', page)
        self.assertIn('Appolo Cleaning Services', page)
        self.assertIn('/business-logo', self.client.get('/business-settings').get_data(as_text=True))

    def test_invalid_upload_cannot_replace_logo(self):
        with self.client.session_transaction() as session:
            session['workspace'] = 'pedro'
            session['csrf'] = 'csrf-test'
        before = self.logo_bytes()
        self.client.post('/business-settings/logo', data={'csrf': 'csrf-test',
            'logo': (io.BytesIO(b'not an image'), 'logo.png')}, content_type='multipart/form-data')
        self.assertEqual(self.logo_bytes(), before)
