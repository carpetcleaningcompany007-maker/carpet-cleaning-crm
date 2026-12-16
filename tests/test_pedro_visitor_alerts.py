import os, json, tempfile, unittest
from unittest.mock import patch, MagicMock
from werkzeug.security import generate_password_hash
from pedro_workspace.app import create_app

class VisitorAlertsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('test'),'DATABASE':os.path.join(self.tmp.name,'test.db')})
        self.client=self.app.test_client()
        self.body={'event':'visit','visit_id':'12345678-1234-1234-1234-123456789abc'}
        self.env={'PEDRO_VISITOR_ALERT_EMAIL':'owner@example.test','SMTP_FROM':'sender@example.test','SMTP_USER':'sender@example.test','SMTP_PASSWORD':'password'}
    def tearDown(self): self.tmp.cleanup()
    def post(self, data, origin='https://www.appolocleaningservices.co.uk'):
        return self.client.post('/integrations/visitor-alert',data=json.dumps(data),content_type='text/plain',headers={'Origin':origin})
    @patch('pedro_workspace.app.smtplib.SMTP_SSL')
    def test_send_once_per_event_and_reject_personal_data(self, smtp):
        with patch.dict(os.environ,self.env):
            self.assertEqual(self.post(self.body,'https://other.example').status_code,403)
            self.assertEqual(self.post({**self.body,'email':'customer@example.test'}).status_code,400)
            self.assertEqual(self.post(self.body).status_code,204)
            self.assertEqual(self.post(self.body).status_code,204)
            self.assertEqual(smtp.return_value.__enter__.return_value.send_message.call_count,1)
            self.assertEqual(self.post({**self.body,'event':'form_start'}).status_code,204)
            self.assertEqual(smtp.return_value.__enter__.return_value.send_message.call_count,2)
    @patch('pedro_workspace.app.smtplib.SMTP_SSL')
    def test_failed_email_can_retry(self,smtp):
        with patch.dict(os.environ,self.env):
            sender=smtp.return_value.__enter__.return_value
            sender.send_message.side_effect=[RuntimeError('failed'),None]
            self.assertEqual(self.post(self.body).status_code,503)
            self.assertEqual(self.post(self.body).status_code,204)

if __name__=='__main__': unittest.main()
