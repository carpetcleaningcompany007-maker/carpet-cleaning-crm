"""Pedro's isolated workspace, mounted beneath the existing CRM service."""
import csv, io, os, secrets, sqlite3, tempfile, time
from contextlib import closing, contextmanager
from datetime import timedelta
from functools import wraps
from pathlib import Path
from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from .import_formspree import import_formspree
ROOT = Path(__file__).resolve().parent

def create_app(test_config=None):
    app = Flask(__name__)
    raw_password = os.environ.get('PEDRO_PASSWORD')
    app.config.update(
        SECRET_KEY=os.environ.get('PEDRO_SECRET_KEY'),
        ADMIN_USER=os.environ.get('PEDRO_ADMIN_USER', 'pedro'),
        ADMIN_PASSWORD_HASH=os.environ.get('PEDRO_PASSWORD_HASH') or (generate_password_hash(raw_password) if raw_password else None),
        DATABASE=os.environ.get('PEDRO_DB_PATH', str(ROOT / 'instance' / 'pedro.sqlite3')),
        SESSION_COOKIE_NAME='pedro_workspace_session', SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Lax', SESSION_COOKIE_SECURE=os.environ.get('PEDRO_COOKIE_SECURE', '1') == '1',
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8), MAX_CONTENT_LENGTH=2 * 1024 * 1024)
    if test_config: app.config.update(test_config)
    if not app.config['SECRET_KEY'] or not app.config['ADMIN_PASSWORD_HASH']:
        raise RuntimeError('Pedro workspace credentials are not configured')
    db_path = Path(app.config['DATABASE']).resolve()
    if not app.testing and not (db_path.is_relative_to((ROOT / 'instance').resolve()) or db_path.is_relative_to(Path('/data/pedro').resolve())):
        raise RuntimeError('Pedro database must be isolated in its own directory')
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as db:
        db.executescript('''CREATE TABLE IF NOT EXISTS customers (id INTEGER PRIMARY KEY,name TEXT NOT NULL,email TEXT NOT NULL DEFAULT '',phone TEXT NOT NULL DEFAULT '',notes TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'Enquiry');
        CREATE TABLE IF NOT EXISTS login_attempts (address TEXT PRIMARY KEY,failures INTEGER NOT NULL,since REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS business_settings (id INTEGER PRIMARY KEY CHECK(id=1),business_name TEXT NOT NULL DEFAULT 'Appolo Cleaning Services',owner_name TEXT NOT NULL DEFAULT 'Pedro',phone TEXT NOT NULL DEFAULT '',business_email TEXT NOT NULL DEFAULT '',copy_email TEXT NOT NULL DEFAULT '',website TEXT NOT NULL DEFAULT '',review_url TEXT NOT NULL DEFAULT '');
        INSERT OR IGNORE INTO business_settings(id) VALUES(1);''')
        cols = {r[1] for r in db.execute('PRAGMA table_info(customers)')}
        if 'status' not in cols: db.execute("ALTER TABLE customers ADD COLUMN status TEXT NOT NULL DEFAULT 'Enquiry'")
        db.commit()
    @contextmanager
    def connection():
        with closing(sqlite3.connect(db_path)) as db:
            db.row_factory=sqlite3.Row
            with db: yield db
    def login_required(fn):
        @wraps(fn)
        def wrapped(*a, **kw):
            if session.get('workspace') != 'pedro': return redirect(url_for('login'))
            return fn(*a, **kw)
        return wrapped
    @app.before_request
    def csrf():
        session.setdefault('csrf',secrets.token_urlsafe(32))
        if request.method == 'POST' and not secrets.compare_digest(session['csrf'],request.form.get('csrf','')): abort(400)
    @app.after_request
    def headers(response):
        response.headers.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','X-Frame-Options':'DENY','Referrer-Policy':'same-origin','Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"})
        return response
    @app.context_processor
    def context():
        with connection() as db: business = dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
        return {'csrf_token':session.get('csrf',''), 'nav_page':request.endpoint, 'business':business}
    @app.route('/login',methods=['GET','POST'])
    def login():
        if request.method == 'POST':
            address=request.remote_addr or 'local'; now=time.time()
            with connection() as db:
                row=db.execute('SELECT * FROM login_attempts WHERE address=?',(address,)).fetchone()
                if row and now-row['since']<900 and row['failures']>=5:
                    return render_template('login.html',error='Too many attempts. Try again in 15 minutes.'),429
                valid=secrets.compare_digest(request.form.get('username',''),app.config['ADMIN_USER']) and check_password_hash(app.config['ADMIN_PASSWORD_HASH'],request.form.get('password',''))
                if valid:
                    db.execute('DELETE FROM login_attempts WHERE address=?',(address,))
                    session.clear(); session.update(workspace='pedro',csrf=secrets.token_urlsafe(32)); session.permanent=True
                    return redirect(url_for('dashboard'))
                count=row['failures']+1 if row and now-row['since']<900 else 1
                since=row['since'] if row and now-row['since']<900 else now
                db.execute('INSERT OR REPLACE INTO login_attempts VALUES(?,?,?)',(address,count,since))
            return render_template('login.html',error='Username or password was not recognised.'),401
        return render_template('login.html')
    @app.post('/logout')
    def logout(): session.clear(); return redirect(url_for('login'))
    @app.get('/')
    @login_required
    def dashboard(): return render_template('home_crm.html')
    @app.route('/customers', methods=['GET','POST'])
    @login_required
    def customers():
        if request.method == 'POST':
            name=request.form.get('name','').strip()[:200]
            if not name: abort(400)
            with connection() as db: db.execute('INSERT INTO customers(name,email,phone,notes) VALUES(?,?,?,?)',(name,request.form.get('email','')[:200],request.form.get('phone','')[:100],request.form.get('notes','')[:8000]))
            return redirect(url_for('customers'))
        query=request.args.get('q','').strip()[:200]
        with connection() as db:
            rows=[dict(r) for r in db.execute("SELECT * FROM customers WHERE name LIKE ? OR email LIKE ? OR phone LIKE ? OR notes LIKE ? ORDER BY name COLLATE NOCASE",tuple('%'+query+'%' for _ in range(4)))]
        return render_template('customers.html', rows=rows,query=query)
    @app.get('/jobs')
    @login_required
    def jobs():
        query=request.args.get('q','').strip()[:200]
        with connection() as db:
            rows=[dict(r) for r in db.execute("SELECT * FROM customers WHERE status IN ('Booked','Completed') AND (name LIKE ? OR email LIKE ? OR phone LIKE ? OR notes LIKE ?) ORDER BY CASE status WHEN 'Booked' THEN 0 ELSE 1 END, name COLLATE NOCASE",tuple('%'+query+'%' for _ in range(4)))]
        return render_template('jobs.html',rows=rows,query=query)
    @app.post('/customers/<int:customer_id>/mark-job')
    @login_required
    def mark_job(customer_id):
        status=request.form.get('status','')
        if status not in ('Booked','Completed'): abort(400)
        with connection() as db:
            result=db.execute('UPDATE customers SET status=? WHERE id=?',(status,customer_id))
            if not result.rowcount: abort(404)
        flash('Marked as '+status.lower()+'. The enquiry is still in your enquiry library.')
        return redirect(url_for('customers'))
    @app.route('/customers/<int:customer_id>',methods=['GET','POST'])
    @login_required
    def customer_detail(customer_id):
        with connection() as db:
            row=db.execute('SELECT * FROM customers WHERE id=?',(customer_id,)).fetchone()
            if not row: abort(404)
            if request.method=='POST':
                status=request.form.get('status','Enquiry')
                if status not in ('Enquiry','Contacted','Quoted','Booked','Completed','Closed'): abort(400)
                db.execute('UPDATE customers SET notes=?,status=? WHERE id=?',(request.form.get('notes','')[:8000],status,customer_id))
                return redirect(url_for('customer_detail',customer_id=customer_id))
        return render_template('customer_detail.html',customer=dict(row))
    @app.post('/customers/import-formspree')
    @login_required
    def import_customers():
        upload=request.files.get('export')
        if not upload or not upload.filename.lower().endswith('.csv'):
            flash('Choose a Formspree CSV export.'); return redirect(url_for('customers'))
        raw=upload.read(2000001)
        if len(raw)>2000000:
            flash('The file is too large.'); return redirect(url_for('customers'))
        try:
            decoded=raw.decode('utf-8-sig')
            header=csv.DictReader(io.StringIO(decoded,newline='')).fieldnames or []
            if 'name' not in header or not ({'email','phone'} & set(header)): raise ValueError('Invalid export')
            with tempfile.TemporaryDirectory() as folder:
                path=Path(folder)/'export.csv'; path.write_bytes(raw)
                result=import_formspree(db_path,path)
            flash(f"Imported {result['imported']} entries. Test entries: {result['test']}; possible duplicates: {result['possible_duplicates']}.")
        except (UnicodeDecodeError,csv.Error,ValueError):
            flash('The export could not be read. Please check it is a Formspree CSV file.')
        return redirect(url_for('customers'))
    @app.route('/business-settings',methods=['GET','POST'])
    @login_required
    def business_settings():
        fields=['business_name','owner_name','phone','business_email','copy_email','website','review_url']
        if request.method=='POST':
            values={key:request.form.get(key,'').strip()[:300] for key in fields}
            if not values['business_name']: flash('Please enter the business name.'); return redirect(url_for('business_settings'))
            with connection() as db:
                db.execute('UPDATE business_settings SET '+','.join(f'{k}=?' for k in fields)+' WHERE id=1',tuple(values[k] for k in fields))
            flash('Business details saved. Email delivery is not connected.')
            return redirect(url_for('business_settings'))
        return render_template('business_settings.html')
    return app
