import html, re, sqlite3, tempfile, unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from werkzeug.security import generate_password_hash
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.test import Client
from werkzeug.wrappers import Response
from pedro_workspace.app import create_app

class WorkflowTest(unittest.TestCase):
    def test_customer_email_hub_and_sample_previews(self):
        with tempfile.TemporaryDirectory() as folder:
            sent=[]
            app=create_app({'TESTING':True,'SECRET_KEY':'key','ADMIN_PASSWORD_HASH':generate_password_hash('password'),'DATABASE':str(Path(folder)/'p.db'),'SESSION_COOKIE_SECURE':False,'MAIL_SENDER':lambda *args:sent.append(args)})
            client=Client(DispatcherMiddleware(Response('parent'),{'/pedro':app}),Response)
            self.assertEqual(client.get('/pedro/customer-emails').status_code,302)
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/login').data).group(1).decode()
            client.post('/pedro/login',data={'username':'pedro','password':'password','csrf':csrf})
            hub=client.get('/pedro/customer-emails')
            self.assertIn(b'Preview booking confirmation',hub.data);self.assertIn(b'Preview Google review email',hub.data)
            self.assertIn(b'Preview Google review email',client.get('/pedro/').data)
            for kind, expected in [('confirmation',b'Booking confirmed'),('review',b'Leave a Google review')]:
                page=client.get('/pedro/customer-emails/'+kind+'/preview')
                self.assertEqual(page.status_code,200);self.assertIn(b'Example only',page.data);self.assertIn(expected,page.data)
                self.assertIn("style-src 'self' 'unsafe-inline'",page.headers['Content-Security-Policy'])
                rendered=html.unescape(page.data.decode())
                self.assertNotIn('Paul Nicholas',rendered);self.assertNotIn('07802 563213',rendered)
                if kind=='confirmation':
                    for content in ('booking-cleaning.webp','Your technician','Job details','Before I arrive','Satisfaction guaranteed','To be confirmed'):
                        self.assertIn(content,rendered)
                    self.assertIn('appolo-skyline-logo.png',rendered)
                    self.assertIn('href="https://www.appolocleaningservices.co.uk/" target="_blank"',rendered)
                    self.assertIn('Leave a Google review',rendered)
                    self.assertIn('placeid=ChIJgWvD9cPBdkgRebRavtxPFVs',rendered)
                else:
                    self.assertIn('I really appreciate your business',rendered)
                    self.assertIn('placeid=ChIJgWvD9cPBdkgRebRavtxPFVs',rendered)
                self.assertIn('sandbox="allow-same-origin allow-popups allow-popups-to-escape-sandbox"',page.data.decode())
            self.assertEqual(client.get('/pedro/customer-emails/other/preview').status_code,404)
            with closing(sqlite3.connect(str(Path(folder)/'p.db'))) as db:
                db.execute("UPDATE business_settings SET review_url='https://example.test/review'");db.commit()
            for kind in ('confirmation','review'):
                page=client.get('/pedro/customer-emails/'+kind+'/preview')
                self.assertIn(b'https://example.test/review',page.data)
            self.assertEqual(sent,[])

    def test_completed_without_appointment_schedules_one_review(self):
        with tempfile.TemporaryDirectory() as folder:
            dbpath=str(Path(folder)/'p.db'); sent=[]
            app=create_app({'TESTING':True,'SECRET_KEY':'key','ADMIN_PASSWORD_HASH':generate_password_hash('password'),'DATABASE':dbpath,'SESSION_COOKIE_SECURE':False,'MAIL_SENDER':lambda *args: sent.append(args)})
            client=Client(DispatcherMiddleware(Response('parent'),{'/pedro':app}),Response)
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/login').data).group(1).decode()
            client.post('/pedro/login',data={'username':'pedro','password':'password','csrf':csrf})
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/customers').data).group(1).decode()
            client.post('/pedro/customers',data={'csrf':csrf,'name':'Example Customer','email':'test@example.test'})
            with closing(sqlite3.connect(dbpath)) as db:
                db.execute("UPDATE business_settings SET business_email='felix@example.test',copy_email='paul@example.test',review_url='https://example.test/review'");db.commit()
            for _ in range(2): client.post('/pedro/customers/1/mark-job',data={'csrf':csrf,'status':'Completed'})
            with closing(sqlite3.connect(dbpath)) as db:
                rows=db.execute('SELECT due_at,status FROM standalone_review_queue').fetchall()
                self.assertEqual(len(rows),1);self.assertEqual(rows[0][1],'pending')
                due=datetime.fromtimestamp(rows[0][0],ZoneInfo('Europe/London'))
                self.assertGreaterEqual((due.hour,due.minute),(17,30))
                db.execute('UPDATE standalone_review_queue SET due_at=0');db.commit()
            app.extensions['pedro_process_messages']()
            self.assertEqual(len(sent),1);self.assertIn('https://example.test/review',sent[0][2])
            app.extensions['pedro_process_messages']();self.assertEqual(len(sent),1)

    def test_repeat_reminders_are_opt_in_and_once_only(self):
        with tempfile.TemporaryDirectory() as folder:
            dbpath=str(Path(folder)/'p.db'); sent=[]
            app=create_app({'TESTING':True,'SECRET_KEY':'key','ADMIN_PASSWORD_HASH':generate_password_hash('password'),'DATABASE':dbpath,'SESSION_COOKIE_SECURE':False,'MAIL_SENDER':lambda *args: sent.append(args)})
            client=Client(DispatcherMiddleware(Response('parent'),{'/pedro':app}),Response)
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/login').data).group(1).decode()
            client.post('/pedro/login',data={'username':'pedro','password':'password','csrf':csrf})
            csrf=re.search(rb'name="csrf" value="([^"]+)',client.get('/pedro/customers').data).group(1).decode()
            client.post('/pedro/customers',data={'csrf':csrf,'name':'Example','email':'test@example.test'})
            with closing(sqlite3.connect(dbpath)) as db:
                db.execute("UPDATE business_settings SET business_email='felix@example.test',copy_email='paul@example.test',review_url='https://example.test/review'");db.commit()
            appointment=datetime.now(ZoneInfo('Europe/London'))+timedelta(days=1)
            client.post('/pedro/customers/1/appointment',data={'csrf':csrf,'date':appointment.strftime('%Y-%m-%d'),'time':'10:00'})
            client.post('/pedro/customers/1/mark-job',data={'csrf':csrf,'status':'Completed'})
            with closing(sqlite3.connect(dbpath)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM message_queue WHERE kind='repeat'").fetchone()[0],0)
            client.post('/pedro/customers/1',data={'csrf':csrf,'name':'Example','email':'test@example.test','status':'Completed','repeat_reminder_days':'180'})
            with closing(sqlite3.connect(dbpath)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM message_queue WHERE kind='repeat' AND status='pending'").fetchone()[0],1)
                db.execute("UPDATE message_queue SET due_at=0 WHERE kind='repeat'");db.commit()
            app.extensions['pedro_process_messages']()
            self.assertEqual(sum('freshen' in message[1] for message in sent),1)
            app.extensions['pedro_process_messages']()
            self.assertEqual(sum('freshen' in message[1] for message in sent),1)

    def test_booking_form_and_messages(self):
        with tempfile.TemporaryDirectory() as folder:
            dbpath=str(Path(folder)/'p.db'); sent=[]
            app=create_app({'TESTING':True,'SECRET_KEY':'key','ADMIN_PASSWORD_HASH':generate_password_hash('password'),'DATABASE':dbpath,'SESSION_COOKIE_SECURE':False,'MAIL_SENDER':lambda *args: sent.append(args)})
            client=Client(DispatcherMiddleware(Response('parent'),{'/pedro':app}),Response)
            login=client.get('/pedro/login'); csrf=re.search(rb'name="csrf" value="([^"]+)',login.data).group(1).decode()
            client.post('/pedro/login',data={'username':'pedro','password':'password','csrf':csrf})
            page=client.get('/pedro/customers'); csrf=re.search(rb'name="csrf" value="([^"]+)',page.data).group(1).decode()
            client.post('/pedro/customers',data={'csrf':csrf,'name':'Test Customer','email':'test@example.test','phone':'07000000000'})
            with closing(sqlite3.connect(dbpath)) as db:
                db.execute("UPDATE business_settings SET business_email='pedro@example.test',copy_email='paul@example.test',review_url='https://example.test/review'");db.commit()
            appointment=datetime.now(ZoneInfo('Europe/London'))+timedelta(days=2)
            preview=client.post('/pedro/customers/1/preview-form-email',data={'csrf':csrf,'date':appointment.strftime('%Y-%m-%d'),'time':'10:30'})
            self.assertEqual(preview.status_code,200);self.assertIn(b'Complete your contact details',preview.data);self.assertEqual(sent,[])
            form_preview=client.get('/pedro/customers/1/preview-customer-form');self.assertIn(b'What3words',form_preview.data);self.assertIn(b'disabled',form_preview.data)
            result=client.post('/pedro/customers/1/send-form',data={'csrf':csrf,'date':appointment.strftime('%Y-%m-%d'),'time':'10:30'})
            self.assertEqual(result.status_code,302);self.assertEqual(len(sent),1)
            link=re.search(r'https://carpet-cleaning-crm.onrender.com(/pedro/booking/[^\s]+)',sent[0][2]).group(1)
            form=client.get(link);self.assertEqual(form.status_code,200)
            customer_csrf=re.search(rb'name="csrf" value="([^"]+)',form.data).group(1).decode()
            result=client.post(link,data={'csrf':customer_csrf,'name':'Test Customer','email':'test@example.test','phone':'07000000000','address':'1 Test Road','postcode':'OX1 1AA','what3words':'filled.count.soap','access_info':'Gate code at arrival'})
            self.assertEqual(result.status_code,200)
            self.assertIn(b'Booked',client.get('/pedro/jobs').data)
            client.post(link,data={'csrf':customer_csrf,'name':'Test Customer','email':'test@example.test','phone':'07000000000','address':'1 Test Road','postcode':'OX1 1AA'})
            with closing(sqlite3.connect(dbpath)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM message_queue').fetchone()[0],1)
            confirmation_preview=client.get('/pedro/customers/1/preview-confirmation');self.assertIn(b'Booking confirmed',confirmation_preview.data)
            detail=client.get('/pedro/customers/1');self.assertIn(b'filled.count.soap',detail.data);self.assertIn(b'Gate code at arrival',detail.data)
            app.extensions['pedro_process_messages']()
            self.assertEqual(len(sent),2);self.assertIn('10:30',sent[1][2]); self.assertIn('furniture',sent[1][2]);self.assertIn(sent[1][6],html.unescape(confirmation_preview.data.decode()))
            app.extensions['pedro_process_messages']();self.assertEqual(len(sent),2)
            client.post('/pedro/customers/1/mark-job',data={'csrf':csrf,'status':'Completed'})
            with closing(sqlite3.connect(dbpath)) as db:
                due=db.execute("SELECT due_at FROM message_queue WHERE kind='review'").fetchone()[0]
                scheduled=datetime.fromtimestamp(due,ZoneInfo('Europe/London'))
                self.assertEqual(scheduled.date(),appointment.date());self.assertEqual((scheduled.hour,scheduled.minute),(17,30))
                db.execute("UPDATE message_queue SET due_at=0 WHERE kind='review'")
                db.execute("UPDATE customers SET status='Booked' WHERE id=1");db.commit()
            app.extensions['pedro_process_messages']();self.assertEqual(len(sent),2)
            client.post('/pedro/customers/1/mark-job',data={'csrf':csrf,'status':'Completed'})
            app.extensions['pedro_process_messages']();self.assertEqual(len(sent),3)
            self.assertIn('https://example.test/review',sent[2][2])
            self.assertIn('Leave a Google review',sent[2][6])
            self.assertTrue(all(m[4] for m in sent))
            # Manually recorded jobs appear in UK-local arrival order, without sending email.
            now=datetime.now(ZoneInfo('Europe/London'))
            client.post('/pedro/customers/1/mark-job',data={'csrf':csrf,'status':'Booked'})
            client.post('/pedro/customers',data={'csrf':csrf,'name':'Earlier customer'})
            client.post('/pedro/customers/1/appointment',data={'csrf':csrf,'date':now.strftime('%Y-%m-%d'),'time':'14:00'})
            client.post('/pedro/customers/2/appointment',data={'csrf':csrf,'date':now.strftime('%Y-%m-%d'),'time':'09:00'})
            dashboard=client.get('/pedro/').data
            self.assertLess(dashboard.index(b'Earlier customer'),dashboard.index(b'Test Customer'))
            self.assertIn(b'09:00',dashboard);self.assertIn(b'14:00',dashboard)
            self.assertEqual(len(sent),3)
            self.assertIn(b'Appointment',client.get('/pedro/customers/2').data)
            with closing(sqlite3.connect(dbpath)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM message_queue WHERE status='sent'").fetchone()[0],2)
                db.execute("UPDATE message_queue SET status='pending', due_at=0 WHERE kind='review'");db.commit()
            self.assertEqual(client.post('/pedro/bookings/1/cancel-review',data={'csrf':csrf}).status_code,302)
            app.extensions['pedro_process_messages']();self.assertEqual(len(sent),3)
            with closing(sqlite3.connect(dbpath)) as db:
                self.assertEqual(db.execute("SELECT status FROM message_queue WHERE kind='review'").fetchone()[0],'cancelled')

if __name__=='__main__': unittest.main()
