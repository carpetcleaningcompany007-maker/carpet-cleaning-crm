import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo
from werkzeug.security import generate_password_hash
from pedro_workspace.app import create_app


class AdsSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.path=str(Path(self.folder.name)/'crm.sqlite')
        self.app=create_app({'TESTING':True,'SECRET_KEY':'test','ADMIN_PASSWORD_HASH':generate_password_hash('pw'),'DATABASE':self.path})
        self.client=self.app.test_client()
        with self.client.session_transaction() as sess:
            sess['workspace']='pedro'; sess['csrf']='token'
        self.day=datetime.now(ZoneInfo('Europe/London')).date().isoformat()
        with closing(sqlite3.connect(self.path)) as db, db:
            for name,source in [('First','unsure'),('Second','website'),('Third','google_ads'),('TEST ONLY','unsure')]:
                cid=db.execute('INSERT INTO customers(name) VALUES(?)',(name,)).lastrowid
                payload=json.dumps({'name':name,'_date':self.day+'T10:00:00'})
                db.execute('INSERT INTO formspree_imports VALUES(?,?,?,?)',(name,cid,payload,''))
                db.execute('INSERT INTO enquiry_source_marks VALUES(?,?)',(name,source))
                if name=='First': db.execute('INSERT INTO formspree_imports VALUES(?,?,?,?)',('duplicate',cid,payload,''))
            db.execute("UPDATE customers SET status='Booked',booked_value_pence=29500 WHERE name='First'")

    def tearDown(self): self.folder.cleanup()

    def save(self,**overrides):
        data={'csrf':'token','start_date':self.day,'end_date':self.day,'impressions':'100','clicks':'10','spend':'30.00','account_spend':'36.00','conversions':'0'}
        data.update(overrides)
        return self.client.post('/performance/ads-snapshot',data=data,follow_redirects=True)

    def test_snapshot_deduplicates_and_tracks_source_and_booked_value(self):
        page=self.save().get_data(as_text=True)
        self.assertIn('£30.00',page)
        self.assertIn('£10.00',page) # 30 / 3 genuine customers
        self.assertIn('£15.00',page) # 30 / 2 assumed Ads
        self.assertIn('£12.00',page) # 36 / 3 genuine, including other campaign spend
        self.assertIn('£295.00',page)
        self.client.post('/customers/1/enquiry-source',data={'csrf':'token','enquiry_attribution':'website','source_key':'First'})
        page=self.client.get('/performance').get_data(as_text=True)
        self.assertIn('£30.00',page) # 30 / 1 assumed Ads
        self.assertIn('£10.00',page) # all three remain

    def test_snapshot_validates_and_requires_session_and_csrf(self):
        self.save()
        self.save(spend='-1')
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT spend_pence FROM ads_performance_snapshot').fetchone()[0],3000)
        self.assertEqual(self.client.post('/customers/1/enquiry-source',data={'csrf':'token','enquiry_attribution':'bogus'}).status_code,400)
        self.assertEqual(self.client.post('/performance/ads-snapshot',data={'spend':'10'}).status_code,400)
        with self.client.session_transaction() as sess: sess.pop('workspace')
        self.assertEqual(self.client.post('/performance/ads-snapshot',data={'csrf':'token'}).status_code,302)


if __name__=='__main__': unittest.main()
