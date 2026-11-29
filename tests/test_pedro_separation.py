import tempfile
import re
from io import BytesIO
import unittest
from pathlib import Path
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.test import Client
from werkzeug.wrappers import Response
from werkzeug.security import generate_password_hash
from pedro_workspace.app import create_app

class SeparationTest(unittest.TestCase):
    def test_mount_is_private_and_separate(self):
        with tempfile.TemporaryDirectory() as td:
            pedro=create_app({'TESTING':True,'SECRET_KEY':'test-secret','ADMIN_PASSWORD_HASH':generate_password_hash('test-password'),'DATABASE':str(Path(td)/'pedro.db'),'SESSION_COOKIE_SECURE':False})
            def parent(environ,start_response):
                return Response('Paul workspace')(environ,start_response)
            client=Client(DispatcherMiddleware(parent,{'/pedro':pedro}),Response)
            self.assertEqual(client.get('/').data,b'Paul workspace')
            response=client.get('/pedro/customers')
            self.assertEqual(response.status_code,302)
            self.assertIn('/pedro/login',response.headers['Location'])
            login=client.get('/pedro/login')
            self.assertEqual(login.status_code,200)
            token=re.search(rb'name="csrf" value="([^"]+)"',login.data).group(1).decode()
            response=client.post('/pedro/login',data={'username':'pedro','password':'test-password','csrf':token})
            self.assertEqual(response.status_code,302)
            customer_page=client.get('/pedro/customers')
            self.assertEqual(customer_page.status_code,200)
            self.assertIn(b'/pedro/customers/import-formspree',customer_page.data)
            self.assertIn(b'/pedro/logout',customer_page.data)
            token=re.search(rb'name="csrf" value="([^"]+)"',customer_page.data).group(1).decode()
            data={'csrf':token,'export':(BytesIO(b'name,email,phone,message\nExample,example@example.test,07123456789,Test enquiry\n'),'export.csv')}
            response=client.post('/pedro/customers/import-formspree',data=data)
            self.assertEqual(response.status_code,302)
            self.assertIn(b'07123456789',client.get('/pedro/customers').data)
            self.assertNotIn(b'Example',client.get('/pedro/jobs').data)
            self.assertEqual(client.post('/pedro/customers/1/mark-job',data={'csrf':token,'status':'Booked'}).status_code,302)
            self.assertIn(b'Example',client.get('/pedro/jobs').data)
            self.assertIn(b'Booked',client.get('/pedro/jobs').data)
            self.assertIn(b'Example',client.get('/pedro/customers').data)
            self.assertEqual(client.post('/pedro/customers/1/mark-job',data={'csrf':token,'status':'Completed'}).status_code,302)
            self.assertIn(b'Completed',client.get('/pedro/jobs').data)
            self.assertEqual(client.post('/pedro/customers/1/mark-job',data={'csrf':token,'status':'Invalid'}).status_code,400)
            self.assertEqual(client.post('/pedro/customers/1/mark-job',data={'status':'Booked'}).status_code,400)
            self.assertEqual(client.get('/').data,b'Paul workspace')
            self.assertFalse((Path(td)/'crm.db').exists())
if __name__=='__main__': unittest.main()
