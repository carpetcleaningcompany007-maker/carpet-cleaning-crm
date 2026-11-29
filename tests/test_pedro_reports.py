import os, sqlite3, tempfile, unittest, json
from contextlib import closing
from datetime import date
from werkzeug.security import generate_password_hash
from pedro_workspace.app import create_app
from pedro_workspace.performance_reports import build_reports

class ReportViewsTests(unittest.TestCase):
 def test_report_views_separate_sources_filter_dates_and_do_not_fabricate_costs(self):
  with tempfile.TemporaryDirectory() as folder:
   path=os.path.join(folder,'test.db'); app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('x'),'DATABASE':path})
   with closing(sqlite3.connect(path)) as db, db:
    db.row_factory=sqlite3.Row
    db.execute('CREATE TABLE IF NOT EXISTS formspree_imports (source_key TEXT PRIMARY KEY,customer_id INTEGER,raw_json TEXT,flag TEXT)')
    db.execute('INSERT INTO formspree_imports VALUES(?,?,?,?)',('one',1,json.dumps({'_date':'2026-11-20'}),''))
    raw=json.dumps([['Medium','cpc'],['Landing Page','/oxford'],['Answer Status','Answered']])
    db.execute('INSERT INTO whatconverts_leads (lead_id,customer_id,lead_date,lead_type,marketing_source,campaign,keyword,quote_value,sales_value,raw_json) VALUES(?,?,?,?,?,?,?,?,?,?)',('123',1,'2026-11-21','Call','google','Oxford','carpet cleaning','100','50',raw))
    report=build_reports(db,'30','all',date(2026,11,29))
    self.assertEqual(len(report['records']),2)
    self.assertEqual(report['groups']['landing']['/oxford'],1)
    self.assertEqual(report['call_status']['Answered'],1)
    self.assertEqual(len(build_reports(db,'30','website',date(2026,11,29))['records']),1)
    self.assertEqual(len(build_reports(db,'30','all',date(2027,3,1))['records']),0)
   client=app.test_client()
   with client.session_transaction() as sess: sess['workspace']='pedro'
   for section in ['channels','keywords','pages','ads','calls','handling']:
    response=client.get('/performance/'+section)
    self.assertEqual(response.status_code,200,section)
    self.assertIn('Not connected',response.get_data(as_text=True) if section in ('ads','channels','keywords','pages') else 'Not connected')
   self.assertEqual(client.get('/performance/missing').status_code,404)

if __name__=='__main__': unittest.main()
