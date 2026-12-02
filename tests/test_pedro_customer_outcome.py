import re, sqlite3, tempfile, unittest
from pathlib import Path
from contextlib import closing
from werkzeug.security import generate_password_hash
from pedro_workspace.app import create_app

class CustomerOutcomeTest(unittest.TestCase):
    def test_values_lost_remove_and_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            path=str(Path(folder)/'db.sqlite')
            app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('password'),'DATABASE':path,'SESSION_COOKIE_SECURE':False})
            client=app.test_client()
            with client.session_transaction() as session:
                session['workspace']='pedro';session['csrf']='csrf'
            csrf={'csrf':'csrf'}
            client.post('/customers',data={**csrf,'name':'Test Customer','email':'test@example.test'})
            page=client.get('/customers').data
            self.assertIn(b'Customer library',page);self.assertIn(b'Was this job booked?',page)
            self.assertEqual(client.get('/customers/1/booking-outcome?choice=yes').status_code,200)
            invalid=client.post('/customers/1/booking-outcome',data={**csrf,'choice':'yes','quoted_value':'-1','booked_value':'100'})
            self.assertEqual(invalid.status_code,400)
            response=client.post('/customers/1/booking-outcome',data={**csrf,'choice':'yes','quoted_value':'120.50','booked_value':'100'})
            self.assertEqual(response.status_code,302)
            page=client.get('/customers').data
            self.assertIn(b'120.50',page);self.assertIn(b'100.00',page)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute('SELECT status,booking_outcome,quoted_value_pence,booked_value_pence FROM customers').fetchone(),('Booked','yes',12050,10000))
                self.assertEqual(db.execute('SELECT COUNT(*) FROM income_entries').fetchone()[0],0)
            response=client.post('/customers/1/booking-outcome',data={**csrf,'choice':'no'})
            self.assertIn(b'Would you like to remove',response.data)
            self.assertIn(b'Test Customer',client.get('/customers').data)
            client.post('/customers/1/remove-from-library',data=csrf)
            self.assertNotIn(b'Test Customer',client.get('/customers').data)
            self.assertIn(b'Test Customer',client.get('/customers/removed').data)
            client.post('/customers/1/restore-to-library',data=csrf)
            self.assertIn(b'Test Customer',client.get('/customers').data)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute('SELECT status,booking_outcome,quoted_value_pence FROM customers').fetchone(),('Closed','no',12050))

if __name__=='__main__':unittest.main()
