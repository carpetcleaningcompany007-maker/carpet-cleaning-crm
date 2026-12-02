import re, sqlite3, tempfile, unittest
from contextlib import closing
from pathlib import Path
from werkzeug.security import generate_password_hash
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.test import Client
from werkzeug.wrappers import Response
from pedro_workspace.app import create_app

class DocumentsTest(unittest.TestCase):
    def test_invoice_send_completes_job_and_queues_review(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path=Path(folder)/'pedro.db'; sent=[]
            app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('password'),'DATABASE':str(db_path),'SESSION_COOKIE_SECURE':False,'MAIL_SENDER':lambda *args:sent.append(args)})
            client=Client(DispatcherMiddleware(Response('parent'),{'/pedro':app}),Response)
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/login').data).group(1).decode()
            client.post('/pedro/login',data={'username':'pedro','password':'password','csrf':csrf})
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/customers').data).group(1).decode()
            client.post('/pedro/customers',data={'csrf':csrf,'name':'Example','email':'example@example.test'})
            with closing(sqlite3.connect(db_path)) as db:
                db.execute("UPDATE business_settings SET business_email='felix@example.test',copy_email='paul@example.test',review_url='https://example.test/review'");db.commit()
            created=client.post('/pedro/documents/invoice/new',data={'csrf':csrf,'customer_id':'1','document_date':'2026-12-01','description':'Cleaning','quantity':'1','unit_price':'80'})
            invoice=created.headers['Location']
            self.assertIn(b'Sending this invoice marks the job completed',client.get(invoice+'/email').data)
            self.assertEqual(client.post(invoice+'/email',data={'csrf':csrf,'action':'send','subject':'Invoice','body':'Thank you'}).status_code,302)
            with closing(sqlite3.connect(db_path)) as db:
                self.assertEqual(db.execute('SELECT status FROM customers WHERE id=1').fetchone()[0],'Completed')
                self.assertEqual(db.execute('SELECT status FROM standalone_review_queue').fetchone()[0],'pending')
                self.assertEqual(db.execute('SELECT status FROM documents').fetchone()[0],'Sent')
            self.assertEqual(len(sent),1)

    def test_accepted_quote_creates_one_editable_draft_invoice(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path=Path(folder)/'pedro.db'; sent=[]
            app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('password'),'DATABASE':str(db_path),'SESSION_COOKIE_SECURE':False,'MAIL_SENDER':lambda *args:sent.append(args)})
            client=Client(DispatcherMiddleware(Response('parent'),{'/pedro':app}),Response)
            self.assertEqual(client.post('/pedro/documents/quote/1/create-invoice').status_code,400)
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/login').data).group(1).decode()
            client.post('/pedro/login',data={'username':'pedro','password':'password','csrf':csrf})
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/customers').data).group(1).decode()
            client.post('/pedro/customers',data={'csrf':csrf,'name':'Example','email':'example@example.test'})
            created=client.post('/pedro/documents/quote/new',data={'csrf':csrf,'customer_id':'1','document_date':'2026-12-01','reference':'Office','address':'1 Test Road','notes':'Thanks','description':['Carpet clean','Protection'],'quantity':['1','2'],'unit_price':['100','25']})
            quote=created.headers['Location']
            self.assertIn(b'Mark quote accepted',client.get(quote).data)
            self.assertEqual(client.post(quote+'/create-invoice',data={'csrf':csrf}).headers['Location'],quote)
            client.post(quote+'/accept',data={'csrf':csrf})
            self.assertIn(b'Create draft invoice',client.get(quote).data)
            invoice=client.post(quote+'/create-invoice',data={'csrf':csrf}).headers['Location']
            self.assertIn('/documents/invoice/',invoice)
            self.assertEqual(client.post(quote+'/create-invoice',data={'csrf':csrf}).headers['Location'],invoice)
            self.assertIn(b'Edit draft',client.get(invoice).data)
            with closing(sqlite3.connect(db_path)) as db:
                db.row_factory=sqlite3.Row
                items=db.execute('SELECT * FROM documents ORDER BY id').fetchall()
                self.assertEqual(len(items),2)
                q,i=items
                for field in ('customer_id','reference','address','notes','lines_json','total_pence'): self.assertEqual(q[field],i[field])
                self.assertEqual(i['status'],'Draft');self.assertEqual(i['source_quote_id'],q['id'])
            self.assertEqual(sent,[])
            client.post(invoice+'/delete',data={'csrf':csrf})
            self.assertIn('deleted=1',client.post(quote+'/create-invoice',data={'csrf':csrf}).headers['Location'])
            client.post(quote+'/unaccept',data={'csrf':csrf})
            self.assertIn(b'Accepted on',client.get(quote).data)

    def test_deleted_documents_are_recoverable_private_and_keep_sent_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path=Path(folder)/'pedro.db'
            app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('password'),'DATABASE':str(db_path),'SESSION_COOKIE_SECURE':False,'MAIL_SENDER':lambda *args:None})
            client=Client(DispatcherMiddleware(Response('parent'),{'/pedro':app}),Response)
            self.assertEqual(client.post('/pedro/documents/invoice/1/delete',data={'csrf':'bad'}).status_code,400)
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/login').data).group(1).decode()
            client.post('/pedro/login',data={'username':'pedro','password':'password','csrf':csrf})
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/customers').data).group(1).decode()
            client.post('/pedro/customers',data={'csrf':csrf,'name':'Example','email':'example@example.test'})
            for kind in ('quote','invoice'):
                created=client.post('/pedro/documents/'+kind+'/new',data={'csrf':csrf,'customer_id':'1','document_date':'2026-12-01','due_date':'2026-12-02','description':'Cleaning','quantity':'1','unit_price':'80'})
                url=created.headers['Location']
                doc=client.get(url)
                self.assertIn(b'1 Dec 2026',doc.data)
                self.assertIn(b'Delete '+kind.encode(),doc.data)
                self.assertEqual(client.get(url+'/delete').status_code,405)
                self.assertEqual(client.post(url+'/delete',data={'csrf':'bad'}).status_code,400)
                if kind=='invoice':
                    with closing(sqlite3.connect(db_path)) as db:
                        db.execute("UPDATE documents SET status='Sent',pdf_snapshot=? WHERE kind='invoice'",(b'%PDF-saved-original',));db.commit()
                    money='/pedro/performance/money?period=custom&start=2026-12-01&end=2026-12-31'
                    self.assertIn(b'1 sent invoice',client.get(money).data)
                    self.assertIn(b'Preview new layout',client.get(url).data)
                    self.assertEqual(client.get(url+'/pdf').data,b'%PDF-saved-original')
                    preview=client.get(url+'/layout-preview')
                    self.assertEqual(preview.status_code,200)
                    self.assertTrue(preview.data.startswith(b'%PDF'))
                    self.assertNotEqual(preview.data,b'%PDF-saved-original')
                self.assertEqual(client.post(url+'/delete',data={'csrf':csrf}).status_code,302)
                self.assertEqual(client.get(url).status_code,404)
                self.assertEqual(client.get(url+'/pdf').status_code,404)
                self.assertEqual(client.get(url+'/layout-preview').status_code,404)
                self.assertNotIn(b'Example',client.get('/pedro/documents/'+kind).data)
                self.assertIn(b'Example',client.get('/pedro/documents/'+kind+'?deleted=1').data)
                if kind=='invoice': self.assertIn(b'0 sent invoices',client.get(money).data)
                self.assertEqual(client.post(url+'/restore',data={'csrf':csrf}).status_code,302)
                self.assertEqual(client.get(url).status_code,200)
                if kind=='invoice':
                    self.assertEqual(client.get(url+'/pdf').data,b'%PDF-saved-original')
                    self.assertIn(b'1 sent invoice',client.get(money).data)
            with closing(sqlite3.connect(db_path)) as db:
                db.execute("UPDATE documents SET status='Sending' WHERE kind='quote'");db.commit()
            self.assertEqual(client.post('/pedro/documents/quote/1/delete',data={'csrf':csrf}).status_code,302)
            self.assertEqual(client.get('/pedro/documents/quote/1').status_code,200)

    def test_pdf_handles_multiple_pages_and_long_references(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('password'),'DATABASE':str(Path(folder)/'pedro.db'),'SESSION_COOKIE_SECURE':False})
            client=Client(DispatcherMiddleware(Response('parent'),{'/pedro':app}),Response)
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/login').data).group(1).decode()
            client.post('/pedro/login',data={'username':'pedro','password':'password','csrf':csrf})
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/customers').data).group(1).decode()
            client.post('/pedro/customers',data={'csrf':csrf,'name':'Example','email':'example@example.test'})
            for kind in ('invoice','quote'):
                response=client.post('/pedro/documents/'+kind+'/new',data={'csrf':csrf,'customer_id':'1','document_date':'2026-12-01','due_date':'2026-12-02','reference':'A'*200,'address':'Long Road\nOxford','notes':'Thank you for your custom.','description':['Carpet and upholstery cleaning '*8]*20,'quantity':['1']*20,'unit_price':['10']*20})
                self.assertEqual(response.status_code,302)
                pdf=client.get(response.headers['Location']+'/pdf')
                self.assertEqual(pdf.status_code,200)
                self.assertTrue(pdf.data.startswith(b'%PDF'))

    def test_setup_checklist_and_invoice_payment_details(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('password'),'DATABASE':str(Path(folder)/'pedro.db'),'SESSION_COOKIE_SECURE':False})
            client=Client(DispatcherMiddleware(Response('parent'),{'/pedro':app}),Response)
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/login').data).group(1).decode()
            client.post('/pedro/login',data={'username':'pedro','password':'password','csrf':csrf})
            dashboard=client.get('/pedro/'); csrf=re.search(rb'name="csrf" value="([^"]+)',dashboard.data).group(1).decode()
            self.assertIn(b'Add your bank details',dashboard.data)
            details={'csrf':csrf,'business_name':'Appolo','owner_name':'Pedro','address':'Oxford','phone':'01234','website':'https://example.test','business_email':'pedro@example.test','copy_email':'paul@example.test','review_url':'https://example.test/review','bank_account_name':'Appolo Test','bank_sort_code':'12-34-56','bank_account_number':'12345678'}
            invalid=dict(details,bank_account_number='123')
            client.post('/pedro/business-settings',data=invalid)
            self.assertIn(b'Add your bank details',client.get('/pedro/').data)
            client.post('/pedro/business-settings',data=details)
            dashboard=client.get('/pedro/')
            self.assertNotIn(b'Add your bank details',dashboard.data)
            self.assertNotIn(b'Finish setting up your business',dashboard.data)
            client.post('/pedro/customers',data={'csrf':csrf,'name':'Example','email':'example@example.test'})
            for kind in ('invoice','quote'):
                response=client.post('/pedro/documents/'+kind+'/new',data={'csrf':csrf,'customer_id':'1','document_date':'2026-11-29','description':['Cleaning'],'quantity':['1'],'unit_price':['80']})
                page=client.get(response.headers['Location'])
                pdf=client.get(response.headers['Location']+'/pdf')
                self.assertTrue(pdf.data.startswith(b'%PDF'))
                if kind=='invoice':
                    self.assertIn(b'How to pay',page.data);self.assertIn(b'12-34-56',page.data)
                    Path(folder,'preview.pdf').write_bytes(pdf.data)
                    import os
                    if os.environ.get('PEDRO_PDF_CHECK_PATH'): Path(os.environ['PEDRO_PDF_CHECK_PATH']).write_bytes(pdf.data)
                else:
                    self.assertNotIn(b'How to pay',page.data);self.assertNotIn(b'12345678',page.data)

    def test_prospect_preferences_save_without_running_or_exposing_methods(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path=Path(folder)/'pedro.db'
            app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('password'),'DATABASE':str(db_path),'SESSION_COOKIE_SECURE':False})
            client=Client(DispatcherMiddleware(Response('parent'),{'/pedro':app}),Response)
            self.assertEqual(client.get('/pedro/prospect-search').status_code,302)
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/login').data).group(1).decode()
            client.post('/pedro/login',data={'username':'pedro','password':'password','csrf':csrf})
            page=client.get('/pedro/prospect-search');csrf=re.search(rb'name="csrf" value="([^"]+)',page.data).group(1).decode()
            self.assertNotIn(b'CQC',page.data);self.assertNotIn(b'reviews',page.data);self.assertIn(b'High-probability leads',page.data);self.assertIn(b'Business prospects',page.data)
            form={'csrf':csrf,'area':'Oxford, Banbury','business_types':'Hotels, care homes','frequency':'weekdays','search_limit':'8','email_limit':'3'}
            self.assertEqual(client.post('/pedro/prospect-search',data=form).status_code,302)
            with closing(sqlite3.connect(db_path)) as db:
                row=db.execute('SELECT area,frequency,search_limit,email_limit,search_reviews,search_cqc FROM prospect_preferences').fetchone()
                self.assertEqual(db.execute('SELECT owner_name FROM business_settings').fetchone()[0],'Felix')
            self.assertEqual(row,('Oxford, Banbury','weekdays',8,3,1,1))
            page=client.get('/pedro/prospect-search')
            self.assertIn(b'Search, email sending and inbox checking are not connected yet',page.data);self.assertIn(b'Example outreach email',page.data);self.assertIn(b'Check for replies',page.data)
            client.post('/pedro/prospect-search',data=dict(form,search_limit='-1'))
            with closing(sqlite3.connect(db_path)) as db:
                self.assertEqual(db.execute('SELECT search_limit FROM prospect_preferences').fetchone()[0],8)

    def test_review_card_uses_same_google_destination_for_link_and_qr(self):
        from unittest.mock import patch
        import qrcode
        with tempfile.TemporaryDirectory() as folder:
            db_path=Path(folder)/'pedro.db'
            app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('password'),'DATABASE':str(db_path),'SESSION_COOKIE_SECURE':False})
            client=Client(DispatcherMiddleware(Response('parent'),{'/pedro':app}),Response)
            self.assertEqual(client.get('/pedro/review-card').status_code,302)
            self.assertEqual(client.get('/pedro/review-card/qr.png').status_code,302)
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/login').data).group(1).decode()
            client.post('/pedro/login',data={'username':'pedro','password':'password','csrf':csrf})
            expected='https://search.google.com/local/writereview?placeid=ChIJgWvD9cPBdkgRebRavtxPFVs'
            page=client.get('/pedro/review-card')
            self.assertIn(expected.encode(),page.data)
            self.assertIn(b'/pedro/review-card/full-screen',page.data)
            self.assertIn('★★★★★'.encode(),page.data)
            full=client.get('/pedro/review-card/full-screen')
            self.assertEqual(full.status_code,200); self.assertIn(expected.encode(),full.data); self.assertIn('★★★★★'.encode(),full.data)
            with patch('qrcode.make',wraps=qrcode.make) as make:
                qr=client.get('/pedro/review-card/qr.png')
                self.assertEqual(qr.status_code,200);self.assertTrue(qr.data.startswith(b'\x89PNG'))
                self.assertEqual(make.call_args.args[0],expected)
            with closing(sqlite3.connect(db_path)) as db:
                db.execute("UPDATE business_settings SET review_url='https://example.test/reviews'");db.commit()
            self.assertIn(b'https://example.test/reviews',client.get('/pedro/review-card').data)
            with patch('qrcode.make',wraps=qrcode.make) as make:
                client.get('/pedro/review-card/qr.png')
                self.assertEqual(make.call_args.args[0],'https://example.test/reviews')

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
            preview=client.get(document_urls['invoice']+'/email');self.assertEqual(preview.status_code,200);self.assertIn(b'Send invoice to customer',preview.data);self.assertIn(b'Complete invoice email preview',preview.data);self.assertEqual(sent,[])
            self.assertIn(b'Hi Example,',preview.data);self.assertIn(b'invoice INV-0002',preview.data)
            message={'csrf':csrf,'subject':'A personal invoice','body':'Hello Example, here is your cleaning invoice.','action':'preview'}
            edit=client.post(document_urls['invoice']+'/email',data={**message,'action':'edit'});self.assertIn(b'Edit invoice email',edit.data);self.assertIn(b'here is your cleaning invoice',edit.data);self.assertEqual(sent,[])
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
