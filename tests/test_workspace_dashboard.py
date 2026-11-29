import unittest
from unittest.mock import patch
from html.parser import HTMLParser

import test_customer_conversation as fixture


class WorkspaceDashboardTests(unittest.TestCase):
    setUp = fixture.CustomerConversationTests.setUp
    tearDown = fixture.CustomerConversationTests.tearDown

    def lead(self, name='Real enquiry', is_test=0):
        return self.mod.run(
            'INSERT INTO intake_submissions(name,customer_id,phone,status,is_test) VALUES (?,?,?,?,?)',
            (name, self.customer, '01584 123456', 'New', is_test),
        )

    def test_live_dashboard_links_do_not_send_or_create_jobs(self):
        lead = self.lead()
        before = self.mod.q('SELECT COUNT(*) AS c FROM jobs', one=True)['c']
        with patch.object(self.mod, 'send_clicksend_env_sms') as sms, patch.object(self.mod, 'send_env_email') as email:
            response = self.client.get('/dashboard')
            self.assertEqual(response.status_code, 200)
            body = response.get_data(as_text=True)
            self.assertIn(f'/intake-forms/{lead}', body)
            for path in ('/jobs/new', '/customers', '/quotes', '/calendar', '/notifications'):
                self.assertIn(path, body)
            self.assertIn('workspace.css', body)
            self.assertNotIn('beautiful.css', body)
            self.assertNotIn('localStorage', body)
            self.assertNotIn('Design preview', body)
            sms.assert_not_called()
            email.assert_not_called()
        self.assertEqual(self.mod.q('SELECT COUNT(*) AS c FROM jobs', one=True)['c'], before)

    def test_workspace_fragment_escapes_names_and_excludes_test_leads(self):
        lead = self.lead('<img src=x onerror=alert(1)>')
        self.lead('Excluded test', is_test=1)
        response = self.client.get('/dashboard/enquiry-alerts?layout=workspace')
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn('&lt;img', body)
        self.assertNotIn('<img src=x', body)
        self.assertNotIn('Excluded test', body)
        self.assertIn('data-enquiry-kind="issues"', body)
        self.assertIn(f'/intake-forms/{lead}', body)
        self.assertIn('no-store', response.headers['Cache-Control'])
        with self.client.session_transaction() as session:
            session.clear()
        self.assertEqual(self.client.get('/dashboard/enquiry-alerts?layout=workspace').status_code, 302)

    def test_invoice_alerts_count_invoices_not_dictionary_keys(self):
        self.mod.run("INSERT INTO invoices(customer_id,total,status) VALUES (?,?,'Draft')", (self.customer, 120))
        body = self.client.get('/dashboard').get_data(as_text=True)
        class Metrics(HTMLParser):
            def __init__(self):
                super().__init__()
                self.values = []
                self.capture = False
            def handle_starttag(self, tag, attrs):
                if tag == 'div' and dict(attrs).get('class') == 'metric-value':
                    self.capture = True
            def handle_data(self, data):
                if self.capture and data.strip():
                    self.values.append(data.strip())
                    self.capture = False
        parser = Metrics()
        parser.feed(body)
        self.assertEqual(parser.values[3], '1')


if __name__ == '__main__':
    unittest.main()
