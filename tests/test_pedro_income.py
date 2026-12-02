import re, sqlite3, tempfile, unittest
from contextlib import closing
from pathlib import Path
from werkzeug.security import generate_password_hash
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.test import Client
from werkzeug.wrappers import Response
from pedro_workspace.app import create_app

class IncomeTest(unittest.TestCase):
    def test_accept_partial_payments_receipt_email_and_totals(self):
        with tempfile.TemporaryDirectory() as folder:
            path=str(Path(folder)/'db.sqlite');sent=[]
            app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('password'),'DATABASE':path,'SESSION_COOKIE_SECURE':False,'MAIL_SENDER':lambda *args:sent.append(args)})
            client=Client(DispatcherMiddleware(Response('parent'),{'/pedro':app}),Response)
            login=client.get('/pedro/login');csrf=re.search(rb'name="csrf" value="([^"]+)',login.data).group(1).decode()
            client.post('/pedro/login',data={'username':'pedro','password':'password','csrf':csrf})
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/customers').data).group(1).decode()
            client.post('/pedro/customers',data={'csrf':csrf,'name':'Example','email':'example@example.test'})
            with closing(sqlite3.connect(path)) as db:
                db.execute("UPDATE business_settings SET business_email='felix@example.test',copy_email='paul@example.test'");db.commit()
            created=client.post('/pedro/documents/invoice/new',data={'csrf':csrf,'customer_id':'1','document_date':'2026-12-01','description':'Carpet clean','quantity':'1','unit_price':'250.00'})
            url=created.headers['Location']; self.assertEqual(client.post(url+'/accept',data={'csrf':csrf}).status_code,302)
            page=client.get(url);self.assertIn(b'Accepted on',page.data);self.assertIn(b'Record payment',page.data)
            client.post(url+'/edit',data={'csrf':csrf,'customer_id':'1','document_date':'2026-12-01','description':'Changed','quantity':'1','unit_price':'1'})
            self.assertIn(b'Carpet clean',client.get(url).data)
            form={'csrf':csrf,'received_date':'2026-12-01','amount':'100','method':'Cash'}
            saved=client.post(url+'/payment',data=form);self.assertEqual(saved.status_code,302)
            receipt=saved.headers['Location'];self.assertIn(b'100.00',client.get(receipt).data)
            self.assertTrue(client.get(receipt+'.pdf').data.startswith(b'%PDF'))
            self.assertIn(b'150.00',client.get(url).data)
            form['amount']='200';self.assertEqual(client.post(url+'/payment',data=form).status_code,200)
            self.assertIn(b'more than the balance',client.post(url+'/payment',data=form).data)
            form['amount']='150';self.assertEqual(client.post(url+'/payment',data=form).status_code,302)
            money='/pedro/performance/money?period=custom&start=2026-12-01&end=2026-12-31'
            self.assertIn(b'2 recorded payments',client.get(money).data)
            email=receipt.rsplit('/receipt',1)[0]+'/email'
            self.assertIn(b'Nothing has been sent yet',client.post(email,data={'csrf':csrf,'subject':'Receipt','body':'Thank you','action':'preview'}).data)
            self.assertEqual(sent,[])
            self.assertEqual(client.post(email,data={'csrf':csrf,'subject':'Receipt','body':'Thank you','action':'send'}).status_code,302)
            self.assertEqual(len(sent),1);self.assertTrue(sent[0][5][1].startswith(b'%PDF'))
            client.post(email,data={'csrf':csrf,'subject':'Receipt','body':'Thank you','action':'send'});self.assertEqual(len(sent),1)
            self.assertEqual(client.get(receipt+'.pdf').data,sent[0][5][1])
            client.post('/pedro/income/1/remove',data={'csrf':csrf})
            self.assertIn(b'100.00',client.get(url).data)
            self.assertIn(b'1 recorded payment',client.get(money).data)
            self.assertEqual(client.get(receipt).status_code,404)

    def test_manual_income_and_sample_are_separate(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('password'),'DATABASE':str(Path(folder)/'db.sqlite'),'SESSION_COOKIE_SECURE':False})
            client=Client(DispatcherMiddleware(Response('parent'),{'/pedro':app}),Response)
            self.assertEqual(client.get('/pedro/income/new').status_code,302)
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/login').data).group(1).decode()
            client.post('/pedro/login',data={'username':'pedro','password':'password','csrf':csrf})
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/customers').data).group(1).decode()
            client.post('/pedro/customers',data={'csrf':csrf,'name':'Example','email':'example@example.test'})
            sample=client.post('/pedro/documents/invoice/new',data={'csrf':csrf,'customer_id':'1','document_date':'2026-12-01','reference':'SAMPLE ONLY — NO PAYMENT DUE','description':'Sample','quantity':'1','unit_price':'1'})
            self.assertEqual(client.post(sample.headers['Location']+'/payment',data={'csrf':csrf,'received_date':'2026-12-01','amount':'1','method':'Cash'}).status_code,302)
            self.assertEqual(client.post('/pedro/income/new',data={'csrf':csrf,'payer':'Example','description':'Cash job','received_date':'2026-12-01','amount':'50','method':'Cash'}).status_code,302)
            self.assertIn(b'Cash job',client.get('/pedro/performance/money?period=custom&start=2026-12-01&end=2026-12-31').data)

if __name__=='__main__':unittest.main()
