import json,os,sqlite3,tempfile,unittest
from contextlib import closing
from werkzeug.security import generate_password_hash
from pedro_workspace.app import create_app
class EnquiryHistoryTests(unittest.TestCase):
 def test_what_converts_search_finds_only_transferred_customers(self):
  with tempfile.TemporaryDirectory() as directory:
   path=os.path.join(directory,'crm.sqlite'); app=create_app({'TESTING':True,'SECRET_KEY':'x','ADMIN_PASSWORD_HASH':generate_password_hash('x'),'DATABASE':path})
   with closing(sqlite3.connect(path)) as db, db:
    db.execute("INSERT INTO customers(id,name) VALUES(1,'Transferred Person'),(2,'Website Person')")
    db.execute("INSERT INTO whatconverts_leads(lead_id,customer_id,raw_json) VALUES('1',1,'{}')")
   client=app.test_client()
   with client.session_transaction() as sess: sess['workspace']='pedro'
   for query in ('what converts','WhatConverts'):
    page=client.get('/customers',query_string={'q':query}).get_data(as_text=True)
    self.assertIn('Transferred Person',page); self.assertNotIn('Website Person',page)
 def test_website_enquiry_is_visible_on_customer_page(self):
  with tempfile.TemporaryDirectory() as directory:
   path=os.path.join(directory,'crm.sqlite'); app=create_app({'TESTING':True,'SECRET_KEY':'x','ADMIN_PASSWORD_HASH':generate_password_hash('x'),'DATABASE':path})
   with closing(sqlite3.connect(path)) as db, db:
    db.execute("INSERT INTO customers(id,name) VALUES(1,'Example')")
    db.execute('INSERT INTO formspree_imports VALUES(?,?,?,?)',('a',1,json.dumps({'_date':'2026-11-11T12:00','service':'Carpet cleaning','postcode':'OX1','message':'Please clean the lounge'}),''))
   client=app.test_client()
   with client.session_transaction() as sess: sess['workspace']='pedro'
   page=client.get('/customers/1').get_data(as_text=True)
   for expected in ['Website / Formspree','Please clean the lounge','Carpet cleaning','OX1','View all original form details']: self.assertIn(expected,page)
if __name__=='__main__': unittest.main()
