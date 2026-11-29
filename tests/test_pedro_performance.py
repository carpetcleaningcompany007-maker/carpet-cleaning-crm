import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from tests.test_pedro_whatconverts import ImportTests

class PerformanceChartTests(ImportTests):
    def test_monthly_figures_ignore_missing_dates_and_use_separate_sources(self):
        import os, sqlite3, tempfile, json
        from contextlib import closing
        from werkzeug.security import generate_password_hash
        from pedro_workspace.app import create_app
        with tempfile.TemporaryDirectory() as folder:
            path=os.path.join(folder,'crm.sqlite')
            app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('pw'),'DATABASE':path})
            now=datetime.now(ZoneInfo('Europe/London')).strftime('%Y-%m')
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('CREATE TABLE IF NOT EXISTS formspree_imports (source_key TEXT PRIMARY KEY, customer_id INTEGER, raw_json TEXT NOT NULL, flag TEXT NOT NULL)')
                db.execute('INSERT INTO formspree_imports VALUES(?,?,?,?)',('1',1,json.dumps({'_date':now+'-02T09:00:00'}),''))
                db.execute('INSERT INTO formspree_imports VALUES(?,?,?,?)',('2',1,json.dumps({'_date':''}),''))
                db.execute('INSERT INTO whatconverts_leads (lead_id,customer_id,lead_date,raw_json) VALUES(?,?,?,?)',('x',1,now+'-03T10:00:00+00:00','[]'))
            c=app.test_client()
            with c.session_transaction() as sess: sess['workspace']='pedro'
            text=c.get('/performance').get_data(as_text=True)
            self.assertIn('<td>'+now+'</td><td>1</td><td>1</td>',text)
            self.assertIn('not connected yet',text)

if __name__=='__main__': unittest.main()
