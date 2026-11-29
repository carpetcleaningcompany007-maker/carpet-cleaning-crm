import io, os, tempfile, unittest
from contextlib import closing
import sqlite3
from werkzeug.security import generate_password_hash
from pedro_workspace.app import create_app
from pedro_workspace.import_whatconverts import import_leads

class ImportTests(unittest.TestCase):
    def test_import_reuses_contact_and_preserves_existing_status(self):
        with tempfile.TemporaryDirectory() as folder:
            path=os.path.join(folder,'crm.sqlite')
            app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('pw'),'DATABASE':path})
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("INSERT INTO customers(name,email,phone,status,notes) VALUES('A','a@example.com','07123456789','Booked','Keep this')")
            data=('[Leads],,,,,,,,\nLead ID,Contact Name,Email Address,Phone Number,Lead Type,Source,Quote Value,Sales Value,Date\n123,A,a@example.com,+447123456789,Form,google,180,120,2026-11-01\n').encode()
            first=import_leads(path,data); second=import_leads(path,data)
            self.assertEqual((first['imported'],first['matched'],second['skipped']),(1,1,1))
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute('select count(*) from customers').fetchone()[0],1)
                self.assertEqual(db.execute('select status,notes from customers').fetchone(),('Booked','Keep this'))
            c=app.test_client()
            with c.session_transaction() as sess: sess['workspace']='pedro'
            self.assertIn('Transferred from WhatConverts',c.get('/customers/1').get_data(as_text=True))
            self.assertEqual(c.get('/performance').status_code,200)
            self.assertIn('Transferred from WhatConverts',c.get('/customers?source=whatconverts').get_data(as_text=True))
    def test_custom_form_name_and_phone_are_imported(self):
        with tempfile.TemporaryDirectory() as folder:
            path=os.path.join(folder,'crm.sqlite')
            app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('pw'),'DATABASE':path})
            data=('[Leads],,,,,,\nLead ID,Lead Type,First Name *,Phone Number *,Date,rooms,stains\n777,Web Form,Example,07123456789,2026-11-01,Two bedrooms,Pet stains\n').encode()
            self.assertEqual(import_leads(path,data)['imported'],1)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute('select name,phone from customers').fetchone(),('Example','07123456789'))
            client=app.test_client()
            with client.session_transaction() as sess: sess['workspace']='pedro'
            for url in ('/customers', '/customers/1'):
                page=client.get(url).get_data(as_text=True)
                self.assertIn('Two bedrooms',page); self.assertIn('Pet stains',page)
    def test_rejects_unrelated_file(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError): import_leads(os.path.join(folder,'none.db'),b'name,email\nJane,a@example.com\n')

if __name__=='__main__': unittest.main()
