import os
import json
from urllib.parse import urlsplit
import tempfile
import unittest
from unittest.mock import patch


class CustomerFormPreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ['CRM_DB_PATH'] = os.path.join(self.tmp.name, 'test.db')
        os.environ['DISABLE_CRM_BACKGROUND_AUTOMATION'] = '1'
        import importlib
        import app
        self.mod = importlib.reload(app)
        self.mod.app.config.update(TESTING=True)
        self.ctx = self.mod.app.app_context()
        self.ctx.push()
        self.mod.init_db()
        customer = self.mod.run('INSERT INTO customers(first_name,last_name,email,phone) VALUES (?,?,?,?)', ('Test', 'Customer', 'test@example.invalid', '07700900123'))
        self.customer = customer
        self.job = self.mod.run('INSERT INTO jobs(customer_id,title,status) VALUES (?,?,?)', (customer, 'Test job', 'Booked'))
        self.client = self.mod.app.test_client()
        with self.client.session_transaction() as session:
            session['logged_in'] = True

    def tearDown(self):
        self.ctx.pop()
        self.tmp.cleanup()

    def test_preview_is_read_only_and_uses_current_fields(self):
        before = self.mod.db().total_changes
        with patch.object(self.mod, 'send_env_email') as email, patch.object(self.mod, 'send_clicksend_env_sms') as sms, patch.object(self.mod, 'send_owner_customer_message_copy') as owner:
            response = self.client.post(f'/customers/{self.customer}/send-contact-form', data={'preview':'1','name':'Edited Name','email':'edited@example.invalid','preferred_date':'2026-10-20','agreed_quote_price':'125'})
            self.assertEqual(response.status_code, 200)
            data = response.get_json()
            self.assertIn('Hi Edited Name', data['email_body'])
            self.assertIn('preferred_date=2026-10-20', data['sms_body'])
            self.assertEqual(data['email_to'], 'edited@example.invalid')
            self.assertIn('<a href=', data['email_html'])
            email.assert_not_called(); sms.assert_not_called(); owner.assert_not_called()
            self.assertEqual(before, self.mod.db().total_changes)

    def test_edits_match_delivery_and_do_not_change_defaults(self):
        payload = {'email_subject':'Temporary subject','email_body':'Email only <script>alert(1)</script>','sms_body':'Text only','send_email':'1','send_sms':'1'}
        url = f'/customers/{self.customer}/send-contact-form'
        preview = self.client.post(url, data=dict(payload, preview='1')).get_json()
        self.assertNotIn('<script>', preview['email_html'])
        with patch.object(self.mod, 'CUSTOMER_FORM_SENDING_PAUSED', False), patch.object(self.mod, 'send_env_email', return_value=(True,'Sent')) as email, patch.object(self.mod, 'send_clicksend_env_sms', return_value=(True,'Sent')) as sms, patch.object(self.mod, 'send_owner_customer_message_copy'):
            self.assertEqual(self.client.post(url,data=payload).status_code,302)
            self.assertEqual(email.call_args.args[1:4], (preview['subject'],preview['email_text'],preview['email_html']))
            self.assertEqual(sms.call_args.args[1],preview['sms_body'])
        fresh = self.client.post(url,data={'preview':'1'}).get_json()
        self.assertNotEqual(fresh['subject'],payload['email_subject'])
        self.assertIn('Please fill in this quick contact form',fresh['sms_body'])
        self.assertIn('Please fill in this quick contact form',fresh['email_body'])

    def test_preview_requires_login(self):
        with self.client.session_transaction() as session:
            session.clear()
        response = self.client.post(f'/customers/{self.customer}/send-contact-form',data={'preview':'1'})
        self.assertEqual(response.status_code,302)

    def test_quick_send_form_uses_verified_mobile_sender(self):
        with patch.object(self.mod, 'CUSTOMER_FORM_SENDING_PAUSED', False), patch.object(self.mod, 'send_clicksend_env_sms', return_value=(True, 'Sent')) as sms, patch.object(self.mod, 'send_owner_customer_message_copy'):
            response = self.client.post('/send-contact-form', data={'name':'Test', 'phone':'07700900123', 'send_sms':'1'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(sms.call_args.kwargs['sender_override'], '07802563213')
        self.assertEqual(sms.call_args.kwargs['category'], 'Customer Form')

    def test_prepare_copy_creates_working_private_link_without_sending(self):
        with patch.object(self.mod, 'send_clicksend_env_sms') as sms, patch.object(self.mod, 'send_env_email') as email:
            response = self.client.post('/send-contact-form', data={'name':'Test Person', 'prepare_copy':'1'})
        self.assertEqual(response.status_code, 200)
        sms.assert_not_called(); email.assert_not_called()
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(response.data, 'html.parser')
        message = soup.select_one('#copyFormMessage').text
        link = next(line for line in message.splitlines() if '/u/' in line)
        self.assertIn('Hi Test Person', message)
        self.assertEqual(self.client.get(urlsplit(link).path).status_code, 302)
        lead = self.mod.q("SELECT * FROM intake_submissions ORDER BY id DESC LIMIT 1", one=True)
        self.assertEqual(lead['update_form_status'], 'Link prepared for copying; not sent by the CRM')
        link_response = self.client.get(urlsplit(link).path)
        with patch.object(self.mod, 'send_contact_form_owner_alerts'):
            submission = self.client.post(link_response.headers['Location'], data={
                'first_name':'Test','last_name':'Person','phone':'07700900123',
                'email':'test@example.invalid','privacy_acknowledgement':'1'})
        self.assertEqual(submission.status_code, 200)
        lead = self.mod.q('SELECT * FROM intake_submissions WHERE id=?', (lead['id'],), one=True)
        self.assertEqual(lead['status'], 'Waiting for review')
        self.assertEqual(lead['update_form_status'], 'Customer sent updated details')

    def test_clicksend_override_is_sent_to_provider_without_changing_default(self):
        reply = json.dumps({'response_code':'SUCCESS','data':{'messages':[{'message_id':'test-id','status':'SUCCESS'}]}})
        with patch.dict(os.environ, {'CLICKSEND_USERNAME':'test', 'CLICKSEND_API_KEY':'test'}), patch.object(self.mod, 'http_post_basic_json', return_value=reply) as post, patch.object(self.mod, 'log_sms_event'), patch.object(self.mod, 'clicksend_reply_number', return_value='+447000000001'):
            ok, _ = self.mod._raw_send_clicksend_env_sms('07700900123', 'Test', sender_override='07802563213')
            self.assertTrue(ok)
            self.assertEqual(post.call_args.args[1]['messages'][0]['from'], self.mod.normalize_phone('07802563213'))
            self.mod._raw_send_clicksend_env_sms('07700900123', 'Test')
            self.assertEqual(post.call_args.args[1]['messages'][0]['from'], '+447000000001')

    def test_saved_footer_is_previewed_once_and_not_appended_again(self):
        self.mod.run("UPDATE settings SET email_footer_html=? WHERE id=1", ('<p>Kind regards<br>Paul<br>07802 563213</p>',))
        url=f'/customers/{self.customer}/send-contact-form'
        data={'send_email':'1','email_body':'Please complete your form.\n\nKind regards,\nPaul\nThe Carpet Cleaning Company'}
        preview=self.client.post(url,data=dict(data,preview='1')).get_json()
        self.assertEqual(preview['email_html'].count('Kind regards'),1)
        self.assertEqual(preview['email_text'].count('Kind regards'),1)
        self.assertNotIn('Kind regards',preview['email_body'])
        with patch.object(self.mod,'CUSTOMER_FORM_SENDING_PAUSED',False), patch.object(self.mod,'send_env_email',return_value=(True,'Sent')) as email, patch.object(self.mod,'send_owner_customer_message_copy'):
            self.client.post(url,data=data)
            self.assertFalse(email.call_args.kwargs['append_footer'])
            self.assertEqual(email.call_args.args[3],preview['email_html'])
