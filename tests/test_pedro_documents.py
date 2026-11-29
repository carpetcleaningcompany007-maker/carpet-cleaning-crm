import re, sqlite3, tempfile, unittest
from contextlib import closing
from pathlib import Path
from werkzeug.security import generate_password_hash
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.test import Client
from werkzeug.wrappers import Response
from pedro_workspace.app import create_app

class DocumentsTest(unittest.TestCase):
    def test_quote_invoice_drafts_are_private_and_itemised(self):
        with tempfile.TemporaryDirectory() as folder:
            sent=[]
            app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('password'),'DATABASE':str(Path(folder)/'pedro.db'),'SESSION_COOKIE_SECURE':False,'MAIL_SENDER':lambda *args:sent.append(args)})
            client=Client(DispatcherMiddleware(Response('parent'),{'/pedro':app}),Response)
            self.assertEqual(client.get('/pedro/documents/quote').status_code,302)
            login=client.get('/pedro/login');csrf=re.search(rb'name="csrf" value="([^"]+)',login.data).group(1).decode()
            client.post('/pedro/login',data={'username':'pedro','password':'password','csrf':csrf})
            page=client.get('/pedro/customers');csrf=re.search(rb'name="csrf" value="([^"]+)',page.data).group(1).decode()
            client.post('/pedro/customers',data={'csrf':csrf,'name':'Example','email':'example@example.test'})
            with closing(sqlite3.connect(str(Path(folder)/'pedro.db'))) as db:
                db.execute("UPDATE business_settings SET business_email='pedro@example.test',copy_email='paul@example.test'");db.commit()
            document_urls={}
            for kind in ('quote','invoice'):
                response=client.post('/pedro/documents/'+kind+'/new',data={'csrf':csrf,'customer_id':'1','document_date':'2026-11-29','reference':'Test house','address':'1 Test Road','description':['Carpet clean','Stairs','','',''],'quantity':['1','2','1','1','1'],'unit_price':['75.00','22.50','','','']})
                self.assertEqual(response.status_code,302)
                document_urls[kind]=response.headers['Location']
                page=client.get(response.headers['Location'])
                self.assertEqual(page.status_code,200)
                self.assertIn(b'120.00',page.data);self.assertIn(b'No VAT has been added',page.data)
                self.assertIn(b'Test house',page.data);self.assertIn(b'1 Test Road',page.data)
                self.assertIn(b'Carpet clean',page.data);self.assertIn(b'Stairs',page.data)
            self.assertEqual(sent,[])
            pdf=client.get(document_urls['invoice']+'/pdf');self.assertEqual(pdf.status_code,200);self.assertTrue(pdf.data.startswith(b'%PDF'))
            preview=client.get(document_urls['invoice']+'/email');self.assertEqual(preview.status_code,200);self.assertIn(b'Preview email',preview.data);self.assertEqual(sent,[])
            self.assertIn(b'Hi Example,',preview.data);self.assertIn(b'invoice INV-0002',preview.data)
            message={'csrf':csrf,'subject':'A personal invoice','body':'Hello Example, here is your cleaning invoice.','action':'preview'}
            response=client.post(document_urls['invoice']+'/email',data=message);self.assertEqual(response.status_code,200);self.assertIn(b'A personal invoice',response.data);self.assertIn(b'here is your cleaning invoice',response.data);self.assertEqual(sent,[])
            self.assertIn(b'Invoice #: INV-0002',response.data);self.assertIn(b'Carpet clean',response.data);self.assertIn(b'120.00',response.data)
            message['action']='send';response=client.post(document_urls['invoice']+'/email',data=message);self.assertEqual(response.status_code,302);self.assertEqual(sent[0][1],'A personal invoice');self.assertIn('here is your cleaning invoice',sent[0][6])
            self.assertEqual(len(sent),1);self.assertEqual(sent[0][0],'example@example.test');self.assertTrue(sent[0][5][1].startswith(b'%PDF'));self.assertEqual(client.get(document_urls['invoice']+'/pdf').data,sent[0][5][1])
            client.post(document_urls['invoice']+'/email',data=message);self.assertEqual(len(sent),1)
            with closing(sqlite3.connect(str(Path(folder)/'pedro.db'))) as db:
                db.execute("UPDATE business_settings SET business_email='',copy_email=''");db.commit()
            sample=client.post('/pedro/documents/invoice/new',data={'csrf':csrf,'customer_id':'1','document_date':'2026-11-29','reference':'SAMPLE ONLY — NO PAYMENT DUE','description':['Test only'],'quantity':['1'],'unit_price':['1']})
            sample_url=sample.headers['Location']+'/email'
            sample_message={'csrf':csrf,'subject':'SAMPLE ONLY','body':'No payment is required.','action':'preview'}
            self.assertIn(b'Send sample to this customer only',client.post(sample_url,data=sample_message).data)
            sample_message['action']='test';client.post(sample_url,data=sample_message)
            self.assertEqual(len(sent),2);self.assertFalse(sent[1][4]);self.assertEqual(sent[1][0],'example@example.test')
            client.post(sample_url,data=sample_message);self.assertEqual(len(sent),2)
            self.assertIn(b'Example',client.get('/pedro/documents/quote').data)
            self.assertIn(b'Example',client.get('/pedro/documents/invoice').data)

if __name__=='__main__':unittest.main()
