import os
import json
import re
from urllib.parse import urlsplit, parse_qs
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
            response = self.client.post('/send-contact-form', data={'first_name':'Rey', 'phone':'07700900123', 'preferred_time':'11:30', 'send_sms':'1'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(sms.call_args.kwargs['sender_override'], '07802563213')
        self.assertEqual(sms.call_args.kwargs['category'], 'Customer Form')
        message = sms.call_args.args[1]
        match = re.search(r'https://www\.thecarpetcleaningcrew\.co\.uk/customer-form\.html\?ref=([A-Za-z0-9_-]{22})', message)
        self.assertIsNotNone(match)
        response = self.client.get('/f/' + match.group(1), follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'value="Rey"', response.data)
        self.assertIn(b'value="11:30"', response.data)

    def test_prepare_copy_creates_working_private_link_without_sending(self):
        with patch.object(self.mod, 'send_clicksend_env_sms') as sms, patch.object(self.mod, 'send_env_email') as email:
            response = self.client.post('/send-contact-form', data={'first_name':'Rey','last_name':'Smith', 'phone':'07700900123',
                'preferred_date':'2026-12-21','preferred_time':'14:00','full_address':'3 New Road','town':'Ludlow',
                'postcode':'SY8 1AA','what3words':'one.two.three','stain_details':'Tea stain','prepare_copy':'1'})
        self.assertEqual(response.status_code, 200)
        sms.assert_not_called(); email.assert_not_called()
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(response.data, 'html.parser')
        message = soup.select_one('#copyFormMessage').text
        link = next(line for line in message.splitlines() if 'customer-form.html?' in line)
        self.assertIn('Hi Rey Smith', message)
        parsed = urlsplit(link)
        self.assertEqual(parsed.netloc, 'www.thecarpetcleaningcrew.co.uk')
        self.assertNotIn('Rey', link)
        token = parse_qs(parsed.query)['ref'][0]
        self.assertEqual(len(token), 22)
        branded_redirect = self.client.get('/f/' + token)
        self.assertEqual(branded_redirect.status_code, 302)
        lead = self.mod.q("SELECT * FROM intake_submissions ORDER BY id DESC LIMIT 1", one=True)
        self.assertEqual(lead['update_form_status'], 'Link prepared for copying; not sent by the CRM')
        link_response = self.client.get(urlsplit(branded_redirect.headers['Location']).path)
        initial = self.client.get(link_response.headers['Location'])
        prefill = BeautifulSoup(initial.data, 'html.parser')
        self.assertEqual(prefill.select_one('[name=first_name]')['value'], 'Rey')
        self.assertEqual(prefill.select_one('[name=preferred_time]')['value'], '14:00')
        self.assertEqual(prefill.select_one('[name=town]')['value'], 'Ludlow')
        self.assertIn('Tea stain', prefill.select_one('[name=stain_details]').text)
        with patch.object(self.mod, 'send_contact_form_owner_alerts'):
            submission = self.client.post(link_response.headers['Location'], data={
                'first_name':'Test','last_name':'Person','phone':'07700900123',
                'email':'test@example.invalid','privacy_acknowledgement':'1'})
        self.assertEqual(submission.status_code, 200)
        lead = self.mod.q('SELECT * FROM intake_submissions WHERE id=?', (lead['id'],), one=True)
        self.assertEqual(lead['status'], 'Waiting for review')
        self.assertEqual(lead['update_form_status'], 'Customer sent updated details')
        self.mod.run("UPDATE customer_form_links SET created_at=datetime('now','-31 days') WHERE token=?", (token,))
        self.assertEqual(self.client.get('/f/' + token).status_code, 404)

    def test_preparing_copy_keeps_selected_customer_in_sender(self):
        from bs4 import BeautifulSoup
        response = self.client.post('/send-contact-form', data={'customer_id': str(self.customer), 'prepare_copy':'1'})
        soup = BeautifulSoup(response.data, 'html.parser')
        selected = soup.select_one('#formCustomerPicker option[selected]')
        self.assertEqual(selected['value'], str(self.customer))

    def test_blank_surname_is_not_inferred_from_first_name(self):
        from bs4 import BeautifulSoup
        response = self.client.post('/send-contact-form', data={'first_name':'Paul Test', 'last_name':'', 'prepare_copy':'1'})
        message = BeautifulSoup(response.data, 'html.parser').select_one('#copyFormMessage').text
        link = next(line for line in message.splitlines() if 'customer-form.html?' in line)
        token = parse_qs(urlsplit(link).query)['ref'][0]
        customer_form = self.client.get('/f/' + token, follow_redirects=True)
        fields = BeautifulSoup(customer_form.data, 'html.parser')
        self.assertEqual(fields.select_one('[name=first_name]')['value'], 'Paul Test')
        self.assertEqual(fields.select_one('[name=last_name]')['value'], '')

    def test_sender_uses_same_field_layout_as_customer_form(self):
        from bs4 import BeautifulSoup
        sender = BeautifulSoup(self.client.get('/send-contact-form').data, 'html.parser')
        customer = BeautifulSoup(self.client.get('/booking-form').data, 'html.parser')
        selector = '.details-simple .field label'
        self.assertEqual([x.get_text(strip=True) for x in sender.select(selector)],
                         [x.get_text(strip=True) for x in customer.select(selector)])
        self.assertEqual(sender.select_one('.details-simple h1').text, customer.select_one('.details-simple h1').text)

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
