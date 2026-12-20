"""Pedro's isolated workspace, mounted beneath the existing CRM service."""
import csv, io, json, os, secrets, sqlite3, tempfile, time, hashlib, threading, smtplib, ssl, re, html, calendar
from email.message import EmailMessage
from email.utils import formataddr
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from contextlib import closing, contextmanager
from datetime import timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps
from pathlib import Path
from urllib.parse import urlparse
from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for, send_file
from werkzeug.security import check_password_hash, generate_password_hash
from PIL import Image as PillowImage, UnidentifiedImageError
from .import_formspree import import_formspree
from .import_whatconverts import import_leads
from .performance_reports import build_reports
from .website_sync import import_website_submission, marketing_source, authorized_google_identity, is_test_submission
from .receipts import register_receipts, backup_reminder_due, CATEGORY_LABELS
ROOT = Path(__file__).resolve().parent
NAVIGATION = (
    ('dashboard', 'Dashboard'), ('customers', 'Customer library'), ('jobs', 'Jobs'),
    ('performance', 'Performance'), ('performance_planner', 'Profit planner'), ('prospect_search', 'Business growth'),
    ('review_card', 'Google review QR'), ('customer_emails', 'Customer emails'), ('documents', 'Quotes & invoices'), ('performance_money', 'Income & expenses'),
    ('receipts', 'Add a receipt'), ('enquiry_text_settings', 'Enquiry texts'), ('business_settings', 'Business settings'),
)

ENQUIRY_TEXT_DEFAULT = ("Hi {name}, thank you for your enquiry. I've received your details. "
    "If you haven't already, would you mind sending over some photos of what you'd like cleaning, please? "
    "If there are any problem areas, I'd be very grateful if you could include some close-up photos too.\n\n"
    "You can send them by text or WhatsApp to {phone}. Once I've had a look, I'll be back in touch shortly.\n\n"
    "Kind regards,\nHiago\nAppolo Cleaning Services")

def whatconverts_details(raw):
    """Extract useful form answers without changing the saved original export."""
    try:
        fields = dict(json.loads(raw))
    except (TypeError, ValueError):
        return []
    labels = [('rooms', 'Rooms'), ('building type', 'Building type'),
              ('furniture', 'Furniture'), ('seats', 'Seats'), ('stains', 'Stains'),
              ('extras required', 'Extras'), ('Notes', 'Notes'),
              ('Preferred Way To Receive Your Quote? *', 'Preferred contact')]
    return [(label, fields[key]) for key, label in labels if fields.get(key)]

def create_app(test_config=None):
    app = Flask(__name__)
    visitor_mail_slots = threading.BoundedSemaphore(3)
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
        CREATE TABLE IF NOT EXISTS business_settings (id INTEGER PRIMARY KEY CHECK(id=1),business_name TEXT NOT NULL DEFAULT 'Appolo Cleaning Services',owner_name TEXT NOT NULL DEFAULT 'Felix',phone TEXT NOT NULL DEFAULT '',business_email TEXT NOT NULL DEFAULT '',copy_email TEXT NOT NULL DEFAULT '',website TEXT NOT NULL DEFAULT '',review_url TEXT NOT NULL DEFAULT '');
        INSERT OR IGNORE INTO business_settings(id) VALUES(1);
        CREATE TABLE IF NOT EXISTS workspace_brand (id INTEGER PRIMARY KEY CHECK(id=1), logo_data BLOB, logo_mime TEXT NOT NULL DEFAULT '');
        INSERT OR IGNORE INTO workspace_brand(id) VALUES(1);
        CREATE TABLE IF NOT EXISTS enquiry_text_settings (id INTEGER PRIMARY KEY CHECK(id=1), phone TEXT NOT NULL DEFAULT '', message TEXT NOT NULL DEFAULT '');
        INSERT OR IGNORE INTO enquiry_text_settings(id) VALUES(1);
        CREATE TABLE IF NOT EXISTS prospect_preferences (id INTEGER PRIMARY KEY CHECK(id=1), area TEXT NOT NULL DEFAULT 'Oxfordshire', frequency TEXT NOT NULL DEFAULT 'weekly', search_limit INTEGER NOT NULL DEFAULT 10, email_limit INTEGER NOT NULL DEFAULT 5, business_types TEXT NOT NULL DEFAULT 'Hotels, pubs, offices, care homes', search_reviews INTEGER NOT NULL DEFAULT 1, search_cqc INTEGER NOT NULL DEFAULT 1);
        INSERT OR IGNORE INTO prospect_preferences(id) VALUES(1);
        CREATE TABLE IF NOT EXISTS workspace_migrations (name TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS formspree_imports (source_key TEXT PRIMARY KEY, customer_id INTEGER, raw_json TEXT NOT NULL, flag TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS website_enquiry_alerts (id INTEGER PRIMARY KEY, source_key TEXT NOT NULL UNIQUE, created_at INTEGER NOT NULL, reviewed_at INTEGER);
        CREATE TABLE IF NOT EXISTS whatconverts_leads (lead_id TEXT PRIMARY KEY, customer_id INTEGER NOT NULL, lead_date TEXT NOT NULL DEFAULT '', lead_type TEXT NOT NULL DEFAULT '', marketing_source TEXT NOT NULL DEFAULT '', campaign TEXT NOT NULL DEFAULT '', keyword TEXT NOT NULL DEFAULT '', quote_value TEXT NOT NULL DEFAULT '', sales_value TEXT NOT NULL DEFAULT '', review_flag TEXT NOT NULL DEFAULT '', raw_json TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS expense_receipts (id INTEGER PRIMARY KEY, expense_date TEXT NOT NULL, supplier TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', category TEXT NOT NULL, amount_pence INTEGER NOT NULL, original_name TEXT NOT NULL, file_extension TEXT NOT NULL, file_mime TEXT NOT NULL, file_data BLOB NOT NULL, created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS receipt_backup_reminders (id INTEGER PRIMARY KEY CHECK(id=1), remind_after INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS workspace_preferences (id INTEGER PRIMARY KEY CHECK(id=1), navigation_order TEXT NOT NULL DEFAULT '[]');
        INSERT OR IGNORE INTO workspace_preferences(id) VALUES(1);
        CREATE TABLE IF NOT EXISTS ads_performance_snapshot (id INTEGER PRIMARY KEY CHECK(id=1), start_date TEXT NOT NULL, end_date TEXT NOT NULL, impressions INTEGER NOT NULL, clicks INTEGER NOT NULL, spend_pence INTEGER NOT NULL, enquiries INTEGER NOT NULL, assumed_ads_enquiries INTEGER NOT NULL, conversions TEXT NOT NULL, checked_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS enquiry_source_marks (source_key TEXT PRIMARY KEY, attribution TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS booking_requests (id INTEGER PRIMARY KEY,customer_id INTEGER NOT NULL,token_hash TEXT NOT NULL UNIQUE,appointment_date TEXT NOT NULL,appointment_time TEXT NOT NULL,expires_at INTEGER NOT NULL,submitted_at INTEGER, address TEXT NOT NULL DEFAULT '',postcode TEXT NOT NULL DEFAULT '', form_email_status TEXT NOT NULL DEFAULT 'pending',created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS message_queue (id INTEGER PRIMARY KEY,booking_id INTEGER NOT NULL,kind TEXT NOT NULL, due_at INTEGER NOT NULL,status TEXT NOT NULL DEFAULT 'pending',error TEXT NOT NULL DEFAULT '', UNIQUE(booking_id,kind));''')
        db.execute("CREATE TABLE IF NOT EXISTS standalone_review_queue (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL, trigger_date TEXT NOT NULL, due_at INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending', error TEXT NOT NULL DEFAULT '', UNIQUE(customer_id,trigger_date))")
        snapshot_cols={r[1] for r in db.execute('PRAGMA table_info(ads_performance_snapshot)')}
        text_cols = {r[1] for r in db.execute('PRAGMA table_info(enquiry_text_settings)')}
        for field, definition in [('delay_minutes', 'INTEGER NOT NULL DEFAULT 5'), ('send_from', "TEXT NOT NULL DEFAULT '08:00'"), ('send_until', "TEXT NOT NULL DEFAULT '20:00'")]:
            if field not in text_cols: db.execute(f'ALTER TABLE enquiry_text_settings ADD COLUMN {field} {definition}')
        if 'account_spend_pence' not in snapshot_cols: db.execute('ALTER TABLE ads_performance_snapshot ADD COLUMN account_spend_pence INTEGER')
        cols = {r[1] for r in db.execute('PRAGMA table_info(customers)')}
        if 'status' not in cols: db.execute("ALTER TABLE customers ADD COLUMN status TEXT NOT NULL DEFAULT 'Enquiry'")
        if 'repeat_reminder_days' not in cols: db.execute('ALTER TABLE customers ADD COLUMN repeat_reminder_days INTEGER NOT NULL DEFAULT 0')
        if 'booking_outcome' not in cols: db.execute("ALTER TABLE customers ADD COLUMN booking_outcome TEXT NOT NULL DEFAULT ''")
        if 'quoted_value_pence' not in cols: db.execute('ALTER TABLE customers ADD COLUMN quoted_value_pence INTEGER')
        if 'booked_value_pence' not in cols: db.execute('ALTER TABLE customers ADD COLUMN booked_value_pence INTEGER')
        if 'library_removed_at' not in cols: db.execute('ALTER TABLE customers ADD COLUMN library_removed_at INTEGER')
        if not db.execute("SELECT 1 FROM workspace_migrations WHERE name='manual_enquiry_attribution_v1'").fetchone():
            db.execute("INSERT OR IGNORE INTO enquiry_source_marks SELECT f.source_key,'website' FROM formspree_imports f JOIN customers c ON c.id=f.customer_id WHERE c.notes LIKE '%Paul%reporting classification: website enquiry%'")
            db.execute("INSERT OR IGNORE INTO enquiry_source_marks SELECT f.source_key,'google_ads' FROM formspree_imports f JOIN customers c ON c.id=f.customer_id WHERE c.notes LIKE '%Paul%reporting classification: Google Ads enquiry%'")
            db.execute("INSERT INTO workspace_migrations(name) VALUES('manual_enquiry_attribution_v1')")
        # Bring in recent existing website enquiries once, without reviving old imports.
        if not db.execute("SELECT 1 FROM workspace_migrations WHERE name='website_enquiry_alerts_v1'").fetchone():
            cutoff = datetime.now(timezone.utc) - timedelta(days=7)
            for source_key, raw in db.execute("SELECT source_key, raw_json FROM formspree_imports WHERE source_key LIKE 'website-sync:%'").fetchall():
                try:
                    fields = json.loads(raw)
                    value = str(fields.get('_date', '')).strip()
                    try: submitted = datetime.fromisoformat(value.replace('Z', '+00:00'))
                    except ValueError: submitted = datetime.strptime(value, '%Y-%m-%d %H:%M:%S')
                    if submitted.tzinfo is None: submitted = submitted.replace(tzinfo=ZoneInfo('Europe/London'))
                    if cutoff <= submitted.astimezone(timezone.utc) <= datetime.now(timezone.utc) and not is_test_submission(fields):
                        db.execute('INSERT OR IGNORE INTO website_enquiry_alerts(source_key,created_at) VALUES(?,?)', (source_key, int(submitted.timestamp())))
                except (ValueError, TypeError, AttributeError):
                    continue
            db.execute("INSERT INTO workspace_migrations(name) VALUES('website_enquiry_alerts_v1')")
        business_cols = {r[1] for r in db.execute('PRAGMA table_info(business_settings)')}
        if not db.execute("SELECT 1 FROM workspace_migrations WHERE name='felix_owner_and_sectors'").fetchone():
            db.execute("UPDATE business_settings SET owner_name='Felix' WHERE lower(trim(owner_name))='pedro'")
            db.execute("UPDATE prospect_preferences SET business_types=? WHERE business_types=?", ('Hotels, pubs, restaurants, cafés, offices, care homes, dental practices, medical centres, nurseries, schools, clubs, gyms, shops, factories and communal buildings','Hotels, pubs, offices, care homes'))
            db.execute("INSERT INTO workspace_migrations(name) VALUES('felix_owner_and_sectors')")
        for field in ('address','bank_account_name','bank_sort_code','bank_account_number','facebook_url','instagram_url'):
            if field not in business_cols: db.execute(f"ALTER TABLE business_settings ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
        booking_cols = {r[1] for r in db.execute('PRAGMA table_info(booking_requests)')}
        for field in ('what3words','access_info'):
            if field not in booking_cols: db.execute(f"ALTER TABLE booking_requests ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
        if not db.execute("SELECT 1 FROM workspace_migrations WHERE name='review_requires_completion_v1'").fetchone():
            db.execute("UPDATE message_queue SET status='cancelled',error='Old overdue request held for review' WHERE kind='review' AND status='pending' AND due_at<=?", (int(time.time()),))
            db.execute("INSERT INTO workspace_migrations(name) VALUES('review_requires_completion_v1')")
        if not db.execute("SELECT 1 FROM workspace_migrations WHERE name='review_time_1730_v1'").fetchone():
            for qid,day,clock in db.execute("SELECT q.id,b.appointment_date,b.appointment_time FROM message_queue q JOIN booking_requests b ON b.id=q.booking_id WHERE q.kind='review' AND q.status='pending'").fetchall():
                try:
                    appointment=datetime.strptime(day+' '+clock,'%Y-%m-%d %H:%M').replace(tzinfo=ZoneInfo('Europe/London'))
                    due=max(appointment,appointment.replace(hour=17,minute=30)).timestamp()
                except ValueError: continue
                if due>time.time(): db.execute('UPDATE message_queue SET due_at=? WHERE id=?',(int(due),qid))
            db.execute("INSERT INTO workspace_migrations(name) VALUES('review_time_1730_v1')")
        db.executescript('''CREATE TABLE IF NOT EXISTS documents (id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('quote','invoice')), customer_id INTEGER NOT NULL, document_date TEXT NOT NULL, due_date TEXT NOT NULL DEFAULT '', reference TEXT NOT NULL DEFAULT '', address TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '', lines_json TEXT NOT NULL, total_pence INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL);''')
        document_cols = {r[1] for r in db.execute('PRAGMA table_info(documents)')}
        if 'status' not in document_cols: db.execute("ALTER TABLE documents ADD COLUMN status TEXT NOT NULL DEFAULT 'Draft'")
        if 'pdf_snapshot' not in document_cols: db.execute('ALTER TABLE documents ADD COLUMN pdf_snapshot BLOB')
        if 'deleted_at' not in document_cols: db.execute('ALTER TABLE documents ADD COLUMN deleted_at INTEGER')
        if 'income_accepted_date' not in document_cols: db.execute("ALTER TABLE documents ADD COLUMN income_accepted_date TEXT NOT NULL DEFAULT ''")
        if 'quote_accepted_date' not in document_cols: db.execute("ALTER TABLE documents ADD COLUMN quote_accepted_date TEXT NOT NULL DEFAULT ''")
        if 'source_quote_id' not in document_cols: db.execute('ALTER TABLE documents ADD COLUMN source_quote_id INTEGER')
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS documents_source_quote_unique ON documents(source_quote_id) WHERE source_quote_id IS NOT NULL')
        for field in ('sent_recipient','sent_subject','sent_body','sent_html'):
            if field not in document_cols: db.execute(f"ALTER TABLE documents ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
        db.execute('''CREATE TABLE IF NOT EXISTS income_entries (
            id INTEGER PRIMARY KEY, invoice_id INTEGER, payer TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '', received_date TEXT NOT NULL,
            amount_pence INTEGER NOT NULL CHECK(amount_pence > 0), method TEXT NOT NULL DEFAULT '',
            created_at INTEGER NOT NULL, deleted_at INTEGER,
            email_status TEXT NOT NULL DEFAULT '', sent_recipient TEXT NOT NULL DEFAULT '',
            sent_subject TEXT NOT NULL DEFAULT '', sent_body TEXT NOT NULL DEFAULT '',
            sent_html TEXT NOT NULL DEFAULT '', receipt_snapshot BLOB)''')
        db.commit()
    @contextmanager
    def connection():
        with closing(sqlite3.connect(db_path)) as db:
            db.row_factory=sqlite3.Row
            with db: yield db
    def get_ads_snapshot(db):
        row=db.execute('SELECT * FROM ads_performance_snapshot WHERE id=1').fetchone()
        if not row: return None
        result=dict(row)
        seen={}
        for item in db.execute('''SELECT f.customer_id,f.raw_json,COALESCE(m.attribution,'unsure') AS attribution FROM formspree_imports f JOIN customers c ON c.id=f.customer_id LEFT JOIN enquiry_source_marks m ON m.source_key=f.source_key WHERE c.library_removed_at IS NULL'''):
            try:
                fields=json.loads(item['raw_json'])
                if not isinstance(fields,dict) or is_test_submission(fields) or re.search(r'\btest\b',str(fields.get('name','')),re.I): continue
                day=str(fields.get('_date',''))[:10]
                if result['start_date']<=day<=result['end_date']:
                    seen.setdefault(item['customer_id'],set()).add(item['attribution'])
            except (ValueError,TypeError): continue
        def best_source(values):
            explicit=values-{'unsure'}
            return next(iter(explicit)) if len(explicit)==1 else 'unsure'
        sources=[best_source(values) for values in seen.values()]
        result['enquiries']=len(seen)
        result['assumed_ads_enquiries']=sum(source!='website' and source!='other' for source in sources)
        result['unsure']=sum(source=='unsure' for source in sources)
        return result
    def login_required(fn):
        @wraps(fn)
        def wrapped(*a, **kw):
            if session.get('workspace') != 'pedro': return redirect(url_for('login'))
            return fn(*a, **kw)
        return wrapped
    register_receipts(app, connection, login_required)
    @app.before_request
    def csrf():
        if request.path.startswith('/receipts'):
            request.max_content_length = 11 * 1024 * 1024
        session.setdefault('csrf',secrets.token_urlsafe(32))
        if request.method == 'POST' and request.endpoint not in ('website_sync', 'visitor_alert') and not secrets.compare_digest(session['csrf'],request.form.get('csrf','')): abort(400)

    @app.post('/integrations/visitor-alert')
    def visitor_alert():
        # Anonymous page activity only: never accept customer-entered data here.
        if request.headers.get('Origin') != 'https://www.appolocleaningservices.co.uk': abort(403)
        if request.content_length is None or request.content_length > 512: abort(400)
        payload = request.get_json(force=True, silent=True)
        if not isinstance(payload, dict): abort(400)
        basic = {'event', 'visit_id'}
        extended = basic | {'browser_id', 'click_kind', 'click_ref', 'navigation'}
        if set(payload) not in (basic, extended): abort(400)
        details = ''
        if set(payload) == extended:
            browser_id = payload['browser_id']
            click_kind = payload['click_kind']
            click_ref = payload['click_ref']
            navigation = payload['navigation']
            if not isinstance(browser_id, str) or (browser_id and not re.fullmatch(r'[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}', browser_id)): abort(400)
            if click_kind not in ('none', 'gclid', 'gbraid', 'wbraid'): abort(400)
            if not isinstance(click_ref, str) or (click_ref and (click_kind == 'none' or not re.fullmatch(r'[a-f0-9]{64}', click_ref))): abort(400)
            if navigation not in ('navigate', 'reload', 'back_forward', 'prerender', 'unknown'): abort(400)
            details = ('\nBrowser reference (24h): ' + (browser_id or 'unavailable') +
                       '\nClick tag: ' + click_kind + '\nClick reference: ' + (click_ref or 'unavailable') +
                       '\nNavigation: ' + navigation + '\n')
        event, visit = payload['event'], payload['visit_id']
        if event not in ('visit', 'form_start') or not isinstance(visit,str) or not re.fullmatch(r'[a-f0-9-]{36}',visit): abort(400)
        recipient = os.environ.get('PEDRO_VISITOR_ALERT_EMAIL', '').strip()
        sender=os.environ.get('SMTP_FROM') or os.environ.get('SMTP_USER','')
        user=os.environ.get('SMTP_USER',''); password=os.environ.get('SMTP_PASSWORD','').replace(' ','')
        if not recipient or not sender or not user or not password: return '', 503
        now = int(time.time())
        with connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS visitor_alerts (visit_id TEXT, event TEXT, created_at INTEGER, PRIMARY KEY(visit_id,event))')
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM visitor_alerts WHERE created_at < ?', (now - 86400,))
            if db.execute('SELECT COUNT(*) FROM visitor_alerts').fetchone()[0] >= 200:
                return '', 429
            cur = db.execute('INSERT OR IGNORE INTO visitor_alerts VALUES(?,?,?)', (visit,event,now))
            if not cur.rowcount: return '', 204
        mail=EmailMessage(); mail['From']=sender; mail['To']=recipient
        mail['Subject']='Appolo: landing page visit' if event == 'visit' else 'Appolo: someone started the quote form'
        mail.set_content(('Someone opened Pedro’s Oxford landing page.' if event == 'visit' else 'Someone started filling in Pedro’s Oxford quote form.') + '\n\nPage reference: ' + visit + '\n' + details + '\nThis is pseudonymous activity, not a completed enquiry or proof of a charge. References can help compare activity, but do not identify a person.\n')
        if not visitor_mail_slots.acquire(blocking=False):
            with connection() as db:
                db.execute('DELETE FROM visitor_alerts WHERE visit_id=? AND event=?', (visit,event))
            return '', 503
        try:
            host=os.environ.get('SMTP_HOST','smtp.gmail.com'); port=int(os.environ.get('SMTP_PORT','465'))
            if port == 465:
                with smtplib.SMTP_SSL(host,port,context=ssl.create_default_context(),timeout=15) as smtp:
                    smtp.login(user,password); smtp.send_message(mail)
            else:
                with smtplib.SMTP(host,port,timeout=15) as smtp:
                    smtp.starttls(context=ssl.create_default_context()); smtp.login(user,password); smtp.send_message(mail)
        except Exception:
            app.logger.exception('Visitor alert email failed')
            with connection() as db:
                db.execute('DELETE FROM visitor_alerts WHERE visit_id=? AND event=?', (visit,event))
            return '', 503
        finally:
            visitor_mail_slots.release()
        return '', 204

    @app.post('/integrations/website-enquiry')
    def website_sync():
        expected = os.environ.get('PEDRO_WEBSITE_SYNC_KEY', '')
        supplied = request.headers.get('X-Website-Sync-Key', '')
        shared_key_ok = len(expected) >= 32 and secrets.compare_digest(expected, supplied)
        if not shared_key_ok and not authorized_google_identity(request.headers.get('Authorization', '')):
            abort(403)
        if not request.is_json:
            abort(400)
        try:
            with connection() as db:
                db.execute('BEGIN IMMEDIATE')
                result = import_website_submission(db, request.get_json())
        except (ValueError, TypeError):
            abort(400)
        return jsonify(status=result)
    @app.after_request
    def headers(response):
        response.headers.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','X-Frame-Options':'DENY','Referrer-Policy':'same-origin','Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"})
        if request.endpoint in ('document_email','preview_review','preview_confirmation','preview_form_email','example_customer_email','followup_email_preview'):
            # The email preview is sandboxed in srcdoc and must render the inline
            # styles that email clients use; scripts remain restricted to self.
            response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
        if request.endpoint == 'receipt_preview':
            response.headers['Content-Security-Policy'] = "default-src 'none'; sandbox"
        return response
    @app.errorhandler(413)
    def upload_too_large(error):
        if request.path.startswith('/receipts'):
            flash('That file is too large. Each receipt must be 10 MB or smaller.')
            return redirect(url_for('receipts'))
        return 'Upload too large', 413
    @app.template_filter('from_json')
    def from_json(value): return json.loads(value)
    @app.context_processor
    def context():
        with connection() as db:
            business = dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
            saved = db.execute('SELECT navigation_order FROM workspace_preferences WHERE id=1').fetchone()[0]
        try: order = json.loads(saved)
        except (ValueError, TypeError): order = []
        labels = dict(NAVIGATION)
        if not isinstance(order, list) or any(not isinstance(key, str) for key in order): order = []
        order = list(dict.fromkeys(key for key in order if key in labels))
        if 'performance_planner' not in order and 'performance' in order:
            order.insert(order.index('performance') + 1, 'performance_planner')
        order.extend(key for key in labels if key not in order)
        nav_page = request.endpoint
        if nav_page not in labels:
            path = request.path
            for prefix, parent in (('/customer-emails/', 'customer_emails'), ('/customers/', 'customers'),
                                   ('/documents/', 'documents'), ('/performance/money', 'performance_money'),
                                   ('/performance/planner', 'performance_planner'), ('/performance/', 'performance'),
                                   ('/receipts/', 'receipts'), ('/income/', 'performance_money'),
                                   ('/review-card/', 'review_card'), ('/prospect-search/', 'prospect_search')):
                if path.startswith(prefix):
                    nav_page = parent
                    break
        return {'csrf_token':session.get('csrf',''), 'nav_page':nav_page, 'business':business, 'navigation':[(key, labels[key]) for key in order]}

    @app.post('/navigation/order')
    @login_required
    def navigation_order():
        try:
            order = json.loads(request.form.get('order', ''))
        except (ValueError, TypeError):
            abort(400)
        valid = [key for key, _ in NAVIGATION]
        if not isinstance(order, list) or any(not isinstance(key, str) for key in order) or len(set(order)) != len(order): abort(400)
        for new_entry in ('performance_money','customer_emails','performance_planner','enquiry_text_settings'):
            if new_entry not in order: order.append(new_entry)
        if set(order) != set(valid): abort(400)
        with connection() as db:
            db.execute('UPDATE workspace_preferences SET navigation_order=? WHERE id=1', (json.dumps(order),))
        return jsonify(ok=True)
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
    def dashboard():
        today=datetime.now(ZoneInfo('Europe/London')).date()
        with connection() as db:
            totals=dict(db.execute("SELECT COUNT(*) AS enquiries, COALESCE(SUM(status='Booked'),0) AS booked, COALESCE(SUM(status='Completed'),0) AS completed FROM customers").fetchone())
            today_jobs=[dict(r) for r in db.execute('''SELECT c.id,c.name,c.status,b.appointment_time,b.address,b.postcode
                FROM customers c JOIN booking_requests b ON b.id=(SELECT id FROM booking_requests WHERE customer_id=c.id AND submitted_at IS NOT NULL ORDER BY id DESC LIMIT 1)
                WHERE c.status IN ('Booked','Completed') AND b.appointment_date=? ORDER BY b.appointment_time,c.name COLLATE NOCASE''',(today.isoformat(),))]
            receipts_backup_due=backup_reminder_due(db)
            alerts = [dict(r) for r in db.execute('''SELECT a.id, a.created_at, c.id AS customer_id, c.name, f.raw_json
                FROM website_enquiry_alerts a JOIN formspree_imports f ON f.source_key=a.source_key
                JOIN customers c ON c.id=f.customer_id WHERE a.reviewed_at IS NULL AND c.library_removed_at IS NULL
                ORDER BY a.created_at DESC, a.id DESC''')]
            for alert in alerts:
                try: alert['fields'] = json.loads(alert.pop('raw_json'))
                except (ValueError, TypeError): alert['fields'] = {}
        return render_template('home_crm.html',totals=totals,today_jobs=today_jobs,today=today,receipts_backup_due=receipts_backup_due,website_alerts=alerts)

    @app.post('/website-enquiries/<int:alert_id>/review')
    @login_required
    def review_website_enquiry(alert_id):
        with connection() as db:
            result = db.execute('UPDATE website_enquiry_alerts SET reviewed_at=? WHERE id=? AND reviewed_at IS NULL', (int(time.time()), alert_id))
            if not result.rowcount: abort(404)
        return redirect(url_for('dashboard'))

    @app.get('/performance')
    @login_required
    def performance():
        with connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS formspree_imports (source_key TEXT PRIMARY KEY, customer_id INTEGER, raw_json TEXT NOT NULL, flag TEXT NOT NULL)')
            counts=dict(db.execute("SELECT COUNT(*) AS customers, COALESCE(SUM(status='Booked'),0) AS booked, COALESCE(SUM(status='Completed'),0) AS completed FROM customers").fetchone())
            counts['whatconverts']=db.execute('SELECT COUNT(*) FROM whatconverts_leads').fetchone()[0]
            counts['website']=db.execute('SELECT COUNT(*) FROM formspree_imports').fetchone()[0]
            snapshot=get_ads_snapshot(db)
            booked_value=db.execute("SELECT COALESCE(SUM(booked_value_pence),0), COUNT(booked_value_pence) FROM customers WHERE status IN ('Booked','Completed') AND library_removed_at IS NULL").fetchone()
            website_dates=[]
            for row in db.execute('SELECT raw_json FROM formspree_imports'):
                try: website_dates.append(str(json.loads(row['raw_json']).get('_date','')))
                except (ValueError,TypeError,AttributeError): pass
            whatconverts_dates=[row['lead_date'] for row in db.execute('SELECT lead_date FROM whatconverts_leads')]
        today=datetime.now(ZoneInfo('Europe/London')).date()
        month_number=today.year*12+today.month-1
        months=[]
        for offset in range(5,-1,-1):
            number=month_number-offset
            year,month=divmod(number,12)
            key=f'{year:04d}-{month+1:02d}'
            months.append({'key':key,'label':datetime(year,month+1,1).strftime('%b'),
                           'website':sum(str(d).startswith(key) for d in website_dates),
                           'whatconverts':sum(str(d).startswith(key) for d in whatconverts_dates)})
        maximum=max([1]+[max(m['website'],m['whatconverts']) for m in months])
        for i,m in enumerate(months):
            m['x']=60+i*112
            m['website_y']=round(200-160*m['website']/maximum,2)
            m['whatconverts_y']=round(200-160*m['whatconverts']/maximum,2)
        return render_template('performance.html',counts=counts,months=months,maximum=maximum,snapshot=snapshot,booked_value=booked_value)

    @app.post('/performance/ads-snapshot')
    @login_required
    def save_ads_snapshot():
        try:
            start=request.form.get('start_date','').strip()
            end=request.form.get('end_date','').strip()
            start_day=datetime.strptime(start,'%Y-%m-%d').date()
            end_day=datetime.strptime(end,'%Y-%m-%d').date()
            if start_day.isoformat()!=start or end_day.isoformat()!=end or start_day>end_day or end_day>datetime.now(ZoneInfo('Europe/London')).date(): raise ValueError()
            def whole(key):
                value=request.form.get(key,'').strip()
                if not value.isascii() or not value.isdigit(): raise ValueError()
                number=int(value)
                if number>100000000: raise ValueError()
                return number
            impressions=whole('impressions'); clicks=whole('clicks')
            spend=Decimal(request.form.get('spend','').strip())
            conversions=Decimal(request.form.get('conversions','').strip())
            account_raw=request.form.get('account_spend','').strip()
            account_spend=Decimal(account_raw) if account_raw else None
            if not spend.is_finite() or spend<0 or spend>10000000 or spend.as_tuple().exponent < -2: raise ValueError()
            if not conversions.is_finite() or conversions<0 or conversions>100000000 or conversions.as_tuple().exponent < -2: raise ValueError()
            if account_spend is not None and (not account_spend.is_finite() or account_spend<spend or account_spend>10000000 or account_spend.as_tuple().exponent < -2): raise ValueError()
            spend_pence=int((spend*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
            account_spend_pence=int((account_spend*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP)) if account_spend is not None else None
        except (ValueError, InvalidOperation, OverflowError):
            flash('Please check the dates and numbers. Assumed Ads enquiries cannot exceed total enquiries.')
            return redirect(url_for('performance_report',report='ads'))
        checked=datetime.now(ZoneInfo('Europe/London')).strftime('%d %b %Y at %H:%M UK time')
        with connection() as db:
            db.execute('''INSERT INTO ads_performance_snapshot (id,start_date,end_date,impressions,clicks,spend_pence,enquiries,assumed_ads_enquiries,conversions,checked_at,account_spend_pence) VALUES(1,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET start_date=excluded.start_date,end_date=excluded.end_date,impressions=excluded.impressions,clicks=excluded.clicks,spend_pence=excluded.spend_pence,enquiries=excluded.enquiries,assumed_ads_enquiries=excluded.assumed_ads_enquiries,conversions=excluded.conversions,checked_at=excluded.checked_at,account_spend_pence=excluded.account_spend_pence''',
                (start,end,impressions,clicks,spend_pence,0,0,str(conversions),checked,account_spend_pence))
        flash('Performance figures saved.')
        return redirect(url_for('performance_report',report='ads'))

    @app.get('/performance/<report>')
    @login_required
    def performance_report(report):
        labels={'channels':'Marketing sources','keywords':'Keywords','pages':'Landing pages','ads':'Google Ads','calls':'Call tracking','handling':'Sales call handling'}
        if report not in labels: abort(404)
        period=request.args.get('period','all')
        origin=request.args.get('origin','all')
        if period not in ('30','90','180','365','all'): period='all'
        if origin not in ('all','website','whatconverts'): origin='all'
        with connection() as db:
            data=build_reports(db,period,origin,datetime.now(ZoneInfo('Europe/London')).date())
            snapshot=get_ads_snapshot(db)
            booked_value=db.execute("SELECT COALESCE(SUM(booked_value_pence),0), COUNT(booked_value_pence) FROM customers WHERE status IN ('Booked','Completed') AND library_removed_at IS NULL").fetchone()
        records=data['records']
        if report=='ads':
            paid=[r for r in records if r['source'].strip().lower()=='google' and r['medium'].strip().lower() in ('cpc','ppc','paid search','paidsearch')]
            from collections import Counter
            groups=Counter(r['campaign'] for r in paid)
        elif report in ('calls','handling'):
            groups=data['call_status']
        else:
            groups=data['groups'][{'channels':'source','keywords':'keyword','pages':'landing'}[report]]
        rows=sorted(groups.items(),key=lambda item:(-item[1],item[0].lower()))
        chart_records=paid if report=='ads' else (data['calls'] if report in ('calls','handling') else records)
        today=datetime.now(ZoneInfo('Europe/London')).date()
        month_number=today.year*12+today.month-1
        trend=[]
        for offset in range(5,-1,-1):
            year,month=divmod(month_number-offset,12)
            key=f'{year:04d}-{month+1:02d}'
            trend.append({'label':datetime(year,month+1,1).strftime('%b'), 'key':key,
                          'count':sum(r['date'] is not None and r['date'].strftime('%Y-%m')==key for r in chart_records)})
        trend_max=max([1]+[item['count'] for item in trend])
        for i,item in enumerate(trend):
            item['x']=60+i*112
            item['y']=round(196-150*item['count']/trend_max,2)
        return render_template('performance_report.html',report=report,title=labels[report],labels=labels,period=period,origin=origin,data=data,rows=rows,barmax=max([1]+[v for _,v in rows]),paid_count=len(paid) if report=='ads' else 0,trend=trend,trend_max=trend_max,trend_total=sum(item['count'] for item in trend),snapshot=snapshot,booked_value=booked_value)

    @app.get('/performance/money')
    @login_required
    def performance_money():
        today = datetime.now(ZoneInfo('Europe/London')).date()
        period = request.args.get('period', '2')
        if period not in ('1','2','3','6','12','all','custom'): abort(400)
        start, end = '', today.isoformat()
        if period == 'custom':
            start, end = request.args.get('start',''), request.args.get('end','')
            try:
                start_date = datetime.strptime(start, '%Y-%m-%d').date()
                end_date = datetime.strptime(end, '%Y-%m-%d').date()
                if start_date.isoformat() != start or end_date.isoformat() != end or start_date > end_date: raise ValueError()
            except (ValueError, TypeError):
                return render_template('performance_money.html', report='money', period=period, start=start, end=end, error='Please choose a valid start and end date.', data=None), 400
        elif period != 'all':
            month_index = today.year * 12 + today.month - 1 - int(period)
            year, month = divmod(month_index, 12)
            start = today.replace(year=year, month=month + 1, day=min(today.day, calendar.monthrange(year, month + 1)[1])).isoformat()
        def date_clause(field):
            clauses, args = [], []
            if start: clauses.append(field + '>=?'); args.append(start)
            if end: clauses.append(field + '<=?'); args.append(end)
            return (' AND '.join(clauses) if clauses else '1=1'), args
        expense_where, expense_args = date_clause('expense_date')
        invoice_where, invoice_args = date_clause('document_date')
        income_where, income_args = date_clause('received_date')
        accepted_where, accepted_args = date_clause('income_accepted_date')
        appointment_where, appointment_args = date_clause('b.appointment_date')
        with connection() as db:
            expense = dict(db.execute('SELECT COUNT(*) AS count, COALESCE(SUM(amount_pence),0) AS total FROM expense_receipts WHERE '+expense_where, expense_args).fetchone())
            invoices = dict(db.execute("SELECT COUNT(*) AS count, COALESCE(SUM(total_pence),0) AS total FROM documents WHERE kind='invoice' AND status='Sent' AND deleted_at IS NULL AND reference!='SAMPLE ONLY — NO PAYMENT DUE' AND "+invoice_where, invoice_args).fetchone())
            income = dict(db.execute('SELECT COUNT(*) AS count, COALESCE(SUM(amount_pence),0) AS total FROM income_entries WHERE deleted_at IS NULL AND '+income_where, income_args).fetchone())
            accepted = dict(db.execute("SELECT COUNT(*) AS count, COALESCE(SUM(total_pence),0) AS total FROM documents WHERE kind='invoice' AND deleted_at IS NULL AND income_accepted_date!='' AND reference!='SAMPLE ONLY — NO PAYMENT DUE' AND "+accepted_where, accepted_args).fetchone())
            income_rows = [dict(row) for row in db.execute('''SELECT i.*,d.deleted_at AS invoice_deleted FROM income_entries i LEFT JOIN documents d ON d.id=i.invoice_id WHERE i.deleted_at IS NULL AND '''+income_where+''' ORDER BY i.received_date DESC,i.id DESC''',income_args)]
            jobs = db.execute("SELECT COUNT(*) FROM booking_requests b JOIN customers c ON c.id=b.customer_id WHERE b.submitted_at IS NOT NULL AND c.status IN ('Booked','Completed') AND "+appointment_where, appointment_args).fetchone()[0]
            categories = [dict(row) for row in db.execute('SELECT category,COUNT(*) AS count,SUM(amount_pence) AS total FROM expense_receipts WHERE '+expense_where+' GROUP BY category ORDER BY total DESC,category', expense_args)]
            expense_months = list(db.execute("SELECT substr(expense_date,1,7) AS month,SUM(amount_pence) AS total FROM expense_receipts WHERE "+expense_where+" GROUP BY month ORDER BY month", expense_args))
            income_months = list(db.execute("SELECT substr(received_date,1,7) AS month,SUM(amount_pence) AS total FROM income_entries WHERE deleted_at IS NULL AND "+income_where+" GROUP BY month ORDER BY month", income_args))
        monthly = {}
        for row in expense_months: monthly.setdefault(row['month'], {'expense':0,'invoice':0})['expense'] = row['total']
        for row in income_months: monthly.setdefault(row['month'], {'expense':0,'invoice':0})['invoice'] = row['total']
        max_value = max([1] + [max(item['expense'],item['invoice']) for item in monthly.values()])
        chart = [{'month':key, 'expense':value['expense'], 'invoice':value['invoice'],
                  'expense_pct':round(value['expense']*100/max_value,2), 'invoice_pct':round(value['invoice']*100/max_value,2)}
                 for key,value in sorted(monthly.items(), reverse=True)]
        return render_template('performance_money.html', report='money', period=period, start=start, end=end,
            data={'expense':expense,'income':income,'accepted':accepted,'invoices':invoices,'jobs':jobs,'categories':categories,'chart':chart,'income_rows':income_rows},
            category_labels=CATEGORY_LABELS)

    @app.get('/performance/planner')
    @login_required
    def performance_planner():
        today = datetime.now(ZoneInfo('Europe/London')).date()
        start = (today - timedelta(days=29)).isoformat()
        end = today.isoformat()
        with connection() as db:
            income = db.execute('SELECT COUNT(*) AS count, COALESCE(SUM(amount_pence),0) AS total FROM income_entries WHERE deleted_at IS NULL AND received_date BETWEEN ? AND ?', (start, end)).fetchone()
            expenses = db.execute('SELECT COUNT(*) AS count, COALESCE(SUM(amount_pence),0) AS total FROM expense_receipts WHERE expense_date BETWEEN ? AND ?', (start, end)).fetchone()
        return render_template('performance_planner.html', report='planner', start=start, end=end,
            income_count=income['count'], income_pounds=income['total']/100,
            expenses_count=expenses['count'], expenses_pounds=expenses['total']/100,
            checked_at=datetime.now(ZoneInfo('Europe/London')).strftime('%d %b %Y at %H:%M'))

    @app.get('/terms-privacy')
    @login_required
    def terms_privacy():
        return render_template('terms_privacy.html')

    def resolve_review_link(saved):
        from urllib.parse import urlparse
        saved=(saved or '').strip()
        if saved:
            parsed=urlparse(saved)
            if parsed.scheme in ('https','http') and parsed.netloc: return saved
        return 'https://search.google.com/local/writereview?placeid=ChIJgWvD9cPBdkgRebRavtxPFVs'

    def review_link():
        with connection() as db:
            saved=db.execute('SELECT review_url FROM business_settings WHERE id=1').fetchone()['review_url']
        return resolve_review_link(saved)

    @app.get('/review-card')
    @login_required
    def review_card():
        return render_template('review_card.html',review_link=review_link())

    @app.get('/review-card/full-screen')
    @login_required
    def review_card_full_screen():
        return render_template('review_card_fullscreen.html',review_link=review_link())

    @app.get('/review-card/qr.png')
    @login_required
    def review_card_qr():
        import qrcode
        img=qrcode.make(review_link(),box_size=10,border=4)
        buffer=io.BytesIO();img.save(buffer,format='PNG');buffer.seek(0)
        return send_file(buffer,mimetype='image/png',download_name='appolo-google-review.png')
    @app.route('/customers', methods=['GET','POST'])
    @login_required
    def customers():
        if request.method == 'POST':
            name=request.form.get('name','').strip()[:200]
            if not name: abort(400)
            with connection() as db: db.execute('INSERT INTO customers(name,email,phone,notes) VALUES(?,?,?,?)',(name,request.form.get('email','')[:200],request.form.get('phone','')[:100],request.form.get('notes','')[:8000]))
            return redirect(url_for('customers'))
        query=request.args.get('q','').strip()[:200]
        source=request.args.get('source','all')
        if source not in ('all','whatconverts','website','google_ads','other'): source='all'
        origin_search=''.join(query.lower().split()) in ('whatconverts','transferredfromwhatconverts')
        text_query='' if origin_search else query
        with connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS formspree_imports (source_key TEXT PRIMARY KEY, customer_id INTEGER, raw_json TEXT NOT NULL, flag TEXT NOT NULL)')
            rows=[dict(r) for r in db.execute("""SELECT c.*, EXISTS(SELECT 1 FROM whatconverts_leads w WHERE w.customer_id=c.id) AS has_whatconverts,
                EXISTS(SELECT 1 FROM formspree_imports f WHERE f.customer_id=c.id) AS has_website FROM customers c
                WHERE c.library_removed_at IS NULL AND (c.name LIKE ? OR c.email LIKE ? OR c.phone LIKE ? OR c.notes LIKE ?) ORDER BY c.name COLLATE NOCASE""",tuple('%'+text_query+'%' for _ in range(4)))]
            by_id={r['id']:r for r in rows}
            for r in rows: r['whatconverts_summary']=[]
            for r in rows: r['google_ads']=False
            for lead in db.execute('SELECT customer_id,raw_json FROM formspree_imports'):
                try: fields=json.loads(lead['raw_json'])
                except (TypeError, ValueError): continue
                if lead['customer_id'] in by_id and isinstance(fields,dict) and marketing_source(fields)=='Google Ads':
                    by_id[lead['customer_id']]['google_ads']=True
            for lead in db.execute('SELECT customer_id,lead_date,lead_type,raw_json FROM whatconverts_leads ORDER BY lead_date DESC'):
                if lead['customer_id'] in by_id:
                    by_id[lead['customer_id']]['whatconverts_summary'].append({'date':lead['lead_date'], 'type':lead['lead_type'], 'details':whatconverts_details(lead['raw_json'])})
        if origin_search: rows=[r for r in rows if r['has_whatconverts']]
        if source=='whatconverts': rows=[r for r in rows if r['has_whatconverts']]
        elif source=='website': rows=[r for r in rows if r['has_website']]
        elif source=='google_ads': rows=[r for r in rows if r['google_ads']]
        elif source=='other': rows=[r for r in rows if not r['has_website'] and not r['has_whatconverts']]
        return render_template('customers.html', rows=rows,query=query,source=source)

    @app.route('/customers/<int:customer_id>/booking-outcome',methods=['GET','POST'])
    @login_required
    def customer_booking_outcome(customer_id):
        with connection() as db:
            customer=db.execute('SELECT * FROM customers WHERE id=? AND library_removed_at IS NULL',(customer_id,)).fetchone()
            if not customer: abort(404)
            choice=request.values.get('choice','')
            if choice not in ('yes','no'): abort(400)
            if request.method=='POST':
                if choice=='no':
                    db.execute("UPDATE customers SET booking_outcome='no',status='Closed' WHERE id=?",(customer_id,))
                    db.execute("UPDATE message_queue SET status='cancelled',error='Job marked not booked' WHERE status='pending' AND booking_id IN (SELECT id FROM booking_requests WHERE customer_id=?)",(customer_id,))
                    db.execute("UPDATE standalone_review_queue SET status='cancelled',error='Job marked not booked' WHERE status='pending' AND customer_id=?",(customer_id,))
                    return render_template('customer_not_booked.html',customer=dict(customer))
                try:
                    def amount(field):
                        raw=request.form.get(field,'').strip()
                        if not raw: return None
                        value=Decimal(raw)
                        if not value.is_finite() or value<0 or value>1000000 or value.as_tuple().exponent < -2: raise ValueError()
                        return int((value*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
                    quoted=amount('quoted_value'); booked=amount('booked_value')
                except (InvalidOperation, ValueError):
                    flash('Enter amounts in pounds, with up to two decimal places.')
                    return render_template('customer_booking_outcome.html',customer=dict(customer)),400
                db.execute("UPDATE customers SET booking_outcome='yes',status=CASE WHEN status='Completed' THEN status ELSE 'Booked' END,quoted_value_pence=?,booked_value_pence=? WHERE id=?",(quoted,booked,customer_id))
                flash('Job marked as booked. Values saved; payments are recorded separately.')
                return redirect(url_for('customers'))
        return render_template('customer_booking_outcome.html',customer=dict(customer))

    @app.post('/customers/<int:customer_id>/remove-from-library')
    @login_required
    def customer_remove_from_library(customer_id):
        with connection() as db:
            result=db.execute("UPDATE customers SET library_removed_at=? WHERE id=? AND booking_outcome='no' AND library_removed_at IS NULL",(int(time.time()),customer_id))
        if not result.rowcount: abort(404)
        flash('Record removed from the customer library. You can restore it from removed customers; invoices and payments are kept.')
        return redirect(url_for('customers'))

    @app.get('/customers/removed')
    @login_required
    def removed_customers():
        with connection() as db:
            rows=[dict(row) for row in db.execute('SELECT id,name,email,phone FROM customers WHERE library_removed_at IS NOT NULL ORDER BY library_removed_at DESC')]
        return render_template('customers_removed.html',rows=rows)

    @app.post('/customers/<int:customer_id>/restore-to-library')
    @login_required
    def restore_customer_to_library(customer_id):
        with connection() as db:
            result=db.execute('UPDATE customers SET library_removed_at=NULL WHERE id=? AND library_removed_at IS NOT NULL',(customer_id,))
        if not result.rowcount: abort(404)
        flash('Customer restored to the library.')
        return redirect(url_for('removed_customers'))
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
            result=db.execute("UPDATE customers SET status=?,booking_outcome='yes' WHERE id=?",(status,customer_id))
            if not result.rowcount: abort(404)
            review_scheduled = schedule_review(db,customer_id) if status=='Completed' else False
        flash('Marked as '+status.lower()+'. The enquiry is still in your enquiry library.')
        if status=='Completed':
            flash('Review request scheduled for the evening, provided email and review settings are complete.' if review_scheduled else 'No review request was scheduled. Check the appointment and its existing email status in the customer record.')
        return redirect(url_for('customers'))
    @app.post('/customers/<int:customer_id>/enquiry-source')
    @login_required
    def save_enquiry_source(customer_id):
        source=request.form.get('enquiry_attribution','')
        source_key=request.form.get('source_key','')
        if source not in ('unsure','website','google_ads','other'): abort(400)
        with connection() as db:
            if not db.execute('SELECT 1 FROM formspree_imports WHERE customer_id=? AND source_key=?',(customer_id,source_key)).fetchone(): abort(404)
            db.execute('INSERT INTO enquiry_source_marks(source_key,attribution) VALUES(?,?) ON CONFLICT(source_key) DO UPDATE SET attribution=excluded.attribution',(source_key,source))
        flash('Enquiry source saved. You can change it at any time.')
        return redirect(url_for('customer_detail',customer_id=customer_id))

    @app.route('/customers/<int:customer_id>',methods=['GET','POST'])
    @login_required
    def customer_detail(customer_id):
        with connection() as db:
            row=db.execute('SELECT * FROM customers WHERE id=?',(customer_id,)).fetchone()
            if not row: abort(404)
            if request.method=='POST':
                status=request.form.get('status','Enquiry')
                if status not in ('Enquiry','Contacted','Quoted','Booked','Completed','Closed'): abort(400)
                name=request.form.get('name',row['name']).strip()[:200]
                email=request.form.get('email',row['email']).strip()[:200]
                phone=request.form.get('phone',row['phone']).strip()[:100]
                try: reminder_days=int(request.form.get('repeat_reminder_days',row['repeat_reminder_days']))
                except (TypeError,ValueError): abort(400)
                if reminder_days not in (0,90,180,365): abort(400)
                if not name: abort(400)
                db.execute('UPDATE customers SET name=?,email=?,phone=?,notes=?,status=?,repeat_reminder_days=? WHERE id=?',(name,email,phone,request.form.get('notes','')[:8000],status,reminder_days,customer_id))
                if status in ('Booked','Completed'): db.execute("UPDATE customers SET booking_outcome='yes' WHERE id=?",(customer_id,))
                if not reminder_days:
                    db.execute("UPDATE message_queue SET status='cancelled',error='Repeat reminder switched off' WHERE kind='repeat' AND status='pending' AND booking_id IN (SELECT id FROM booking_requests WHERE customer_id=?)",(customer_id,))
                elif row['repeat_reminder_days'] and row['repeat_reminder_days'] != reminder_days:
                    db.execute("UPDATE message_queue SET due_at=due_at+? WHERE kind='repeat' AND status='pending' AND booking_id IN (SELECT id FROM booking_requests WHERE customer_id=?)",((reminder_days-row['repeat_reminder_days'])*86400,customer_id))
                if status=='Completed':
                    review_scheduled=schedule_review(db,customer_id)
                    flash('Review request scheduled for the evening, provided email and review settings are complete.' if review_scheduled else 'No review request was scheduled. Check the appointment and its existing email status below.')
                return redirect(url_for('customer_detail',customer_id=customer_id))
            website_leads=[]
            for item in db.execute("SELECT f.source_key,f.raw_json,f.flag,COALESCE(m.attribution,'unsure') AS attribution FROM formspree_imports f LEFT JOIN enquiry_source_marks m ON m.source_key=f.source_key WHERE f.customer_id=?",(customer_id,)):
                try:
                    content=json.loads(item['raw_json'])
                    if isinstance(content,dict): website_leads.append({'data':content,'flag':item['flag'],'marketing_source':marketing_source(content),'source_key':item['source_key'],'attribution':item['attribution']})
                except (TypeError,ValueError): pass
            imported_leads=[dict(r) for r in db.execute('SELECT lead_date,lead_type,marketing_source,campaign,keyword,quote_value,sales_value,review_flag,raw_json FROM whatconverts_leads WHERE customer_id=? ORDER BY lead_date DESC',(customer_id,))]
            for lead in imported_leads: lead['details']=whatconverts_details(lead['raw_json'])
            bookings=[dict(r) for r in db.execute('SELECT id,appointment_date,appointment_time,submitted_at,form_email_status,address,postcode,what3words,access_info FROM booking_requests WHERE customer_id=? ORDER BY id DESC LIMIT 5',(customer_id,))]
            for booking in bookings:
                booking['messages']=[dict(m) for m in db.execute('SELECT kind,status,error FROM message_queue WHERE booking_id=? ORDER BY id',(booking['id'],))]
            standalone_reviews=[dict(r) for r in db.execute('SELECT id,trigger_date,due_at,status,error FROM standalone_review_queue WHERE customer_id=? ORDER BY id DESC LIMIT 5',(customer_id,))]
        return render_template('customer_detail.html',customer=dict(row),bookings=bookings,standalone_reviews=standalone_reviews,imported_leads=imported_leads,website_leads=website_leads)
    @app.post('/customers/<int:customer_id>/appointment')
    @login_required
    def save_appointment(customer_id):
        try:
            appointment=datetime.strptime(request.form.get('date','')+' '+request.form.get('time',''),'%Y-%m-%d %H:%M').replace(tzinfo=ZoneInfo('Europe/London'))
        except ValueError:
            flash('Please enter an appointment date and arrival time.'); return redirect(url_for('customer_detail',customer_id=customer_id))
        now=int(time.time())
        with connection() as db:
            customer=db.execute('SELECT id,status,email FROM customers WHERE id=?',(customer_id,)).fetchone()
            if not customer: abort(404)
            pending=db.execute('SELECT id FROM booking_requests WHERE customer_id=? AND submitted_at IS NULL AND expires_at>? AND form_email_status IN (?,?) ORDER BY id DESC LIMIT 1',(customer_id,now,'pending','sent')).fetchone()
            if pending:
                flash('A customer form is still awaiting completion. Wait for it or send a new form with the revised time.'); return redirect(url_for('customer_detail',customer_id=customer_id))
            booking=db.execute('SELECT id FROM booking_requests WHERE customer_id=? AND submitted_at IS NOT NULL ORDER BY id DESC LIMIT 1',(customer_id,)).fetchone()
            if booking and customer['status']!='Completed':
                db.execute('UPDATE booking_requests SET appointment_date=?,appointment_time=? WHERE id=?',(appointment.strftime('%Y-%m-%d'),appointment.strftime('%H:%M'),booking['id']))
                review_due=max(appointment,appointment.replace(hour=17,minute=30))
                if int(review_due.timestamp()) <= now:
                    db.execute("UPDATE message_queue SET status='cancelled',error='Appointment moved to a past date or time' WHERE booking_id=? AND kind='review' AND status='pending'",(booking['id'],))
                else:
                    db.execute("UPDATE message_queue SET due_at=? WHERE booking_id=? AND kind='review' AND status='pending'",(int(review_due.timestamp()),booking['id']))
            else:
                added=db.execute("INSERT INTO booking_requests(customer_id,token_hash,appointment_date,appointment_time,expires_at,submitted_at,form_email_status,created_at) VALUES(?,?,?,?,?,?,?,?)",(customer_id,hashlib.sha256(secrets.token_bytes(32)).hexdigest(),appointment.strftime('%Y-%m-%d'),appointment.strftime('%H:%M'),now-1,now,'manual',now))
                db.execute("UPDATE standalone_review_queue SET status='cancelled',error='New appointment added' WHERE customer_id=? AND status='pending'",(customer_id,))
                if appointment.timestamp()>now and customer['email']:
                    db.execute("INSERT INTO message_queue(booking_id,kind,due_at) VALUES(?,'confirmation',?)",(added.lastrowid,now))
                    flash('Appointment saved. A booking confirmation has been queued for email.')
                else:
                    flash('Appointment saved. No confirmation email was queued: add an email address and a future appointment if needed.')
            db.execute("UPDATE customers SET status='Booked',booking_outcome='yes' WHERE id=?",(customer_id,))
        if booking and customer['status']!='Completed': flash('Appointment updated. Please tell the customer separately if the time changed.')
        return redirect(url_for('customer_detail',customer_id=customer_id))

    def schedule_review(db,customer_id):
        booking=db.execute('SELECT * FROM booking_requests WHERE customer_id=? AND submitted_at IS NOT NULL ORDER BY id DESC LIMIT 1',(customer_id,)).fetchone()
        if not booking:
            now=datetime.now(ZoneInfo('Europe/London'))
            due=max(now.replace(hour=17,minute=30,second=0,microsecond=0),now)
            day=now.date().isoformat()
            db.execute('INSERT OR IGNORE INTO standalone_review_queue(customer_id,trigger_date,due_at) VALUES(?,?,?)',(customer_id,day,int(due.timestamp())))
            queued=db.execute('SELECT status FROM standalone_review_queue WHERE customer_id=? AND trigger_date=?',(customer_id,day)).fetchone()
            return bool(queued and queued['status']=='pending')
        appointment=datetime.strptime(booking['appointment_date']+' '+booking['appointment_time'],'%Y-%m-%d %H:%M').replace(tzinfo=ZoneInfo('Europe/London'))
        due=max(appointment,appointment.replace(hour=17,minute=30),datetime.now(ZoneInfo('Europe/London')))
        db.execute("INSERT OR IGNORE INTO message_queue(booking_id,kind,due_at) VALUES(?,'review',?)",(booking['id'],int(due.timestamp())))
        days=db.execute('SELECT repeat_reminder_days FROM customers WHERE id=?',(customer_id,)).fetchone()['repeat_reminder_days']
        if days:
            db.execute("INSERT OR IGNORE INTO message_queue(booking_id,kind,due_at) VALUES(?,'repeat',?)",(booking['id'],int(time.time())+days*86400))
            db.execute("UPDATE message_queue SET status='pending',error='',due_at=? WHERE booking_id=? AND kind='repeat' AND status='cancelled' AND error='Repeat reminder switched off'",(int(time.time())+days*86400,booking['id']))
        queued=db.execute("SELECT status FROM message_queue WHERE booking_id=? AND kind='review'",(booking['id'],)).fetchone()
        return bool(queued and queued['status']=='pending')

    def invoice_sent_completion(db,customer_id):
        db.execute("UPDATE customers SET status='Completed',booking_outcome='yes' WHERE id=?",(customer_id,))
        return schedule_review(db,customer_id)

    def email_html(body,business):
        # Shared by delivery and preview, so customers see the same layout.
        parts=[]
        for block in body.split('\n\n'):
            if re.fullmatch(r'https?://[^\s]+',block):
                url=html.escape(block,quote=True)
                parts.append(f'<p style="margin:24px 0"><a href="{url}" style="display:inline-block;background:#167c70;color:white;text-decoration:none;padding:14px 24px;border-radius:8px;font-weight:bold">Complete your contact details</a></p>')
            else:
                safe=html.escape(block).replace('\n','<br>')
                safe=re.sub(r'(https?://[^\s<]+)',r'<a href="\1">\1</a>',safe)
                parts.append(f'<p style="line-height:1.6">{safe}</p>')
        brand=html.escape(business['business_name'])
        logo='https://carpet-cleaning-crm.onrender.com/pedro/business-logo'
        return '<!doctype html><html><body style="margin:0;background:#eef6ff;padding:20px;font-family:Arial,sans-serif;color:#1d2c44"><div style="max-width:620px;margin:auto;background:white;border-radius:14px;overflow:hidden"><header style="text-align:center;background:#0b2d54;padding:18px"><img src="'+logo+'" alt="'+brand+'" style="width:125px;max-width:100%;height:auto"></header><main style="padding:24px">'+''.join(parts)+'</main></div></body></html>'

    def form_email_body(customer,business,appointment,link):
        return f"Hi {customer['name']},\n\nPlease fill in your contact and address details for your appointment with {business['business_name']} on {appointment:%d %B %Y} at {appointment:%H:%M}:\n\n{link}\n\nOnce you submit the form, your booking will be confirmed.\n\nThank you,\n{business['owner_name']}\n{business['business_name']}"

    def confirmation_body(item,business):
        date=datetime.strptime(item['appointment_date'],'%Y-%m-%d').strftime('%d %B %Y')
        contact='\n'.join(value for value in (business.get('phone',''),business.get('website','')) if value)
        address=', '.join(value for value in (item['address'],item['postcode']) if value) or 'Please contact us to confirm the address.'
        return (f"Hi {item['name']},\n\nThank you for choosing us. You are booked in with {business['business_name']}.\n\nDate: {date}\nArrival: {item['appointment_time']}\nAddress: {address}\n\nBefore we arrive, please save parking close to the entrance, clear small items and move any small furniture you would like cleaned underneath. Please keep pets away from the working area.\n\nIf anything changes, please get in touch. We look forward to seeing you.\n\n{contact}\n\nThank you,\n{business['owner_name']}\n{business['business_name']}")

    def confirmation_html(item,business):
        data=dict(item)
        data['display_date']=datetime.strptime(data['appointment_date'],'%Y-%m-%d').strftime('%d %B %Y')
        data['display_address']=', '.join(part for part in (data['address'],data['postcode']) if part)
        data['first_name']=data['name'].strip().split()[0] if data['name'].strip() else 'there'
        data['display_total']='£'+format(data['booked_value_pence']/100,'.2f') if data.get('booked_value_pence') is not None else 'To be confirmed'
        data['service']='Cleaning as agreed'
        website_url=business.get('website','')
        if not website_url.startswith(('https://','http://')): website_url='https://www.appolocleaningservices.co.uk/'
        review_link=resolve_review_link(business.get('review_url',''))
        return app.jinja_env.get_template('booking_customer_email.html').render(customer=data,business=business,website_url=website_url,review_link=review_link)

    def review_body(item,business):
        name=item['name'].strip().split()[0] if item['name'].strip() else 'there'
        return (f"Hi {name},\n\nThank you for choosing {business['business_name']}. I really appreciate your business and hope you are pleased with the results.\n\nIf you have a couple of minutes, I would be grateful if you could leave a Google review. Your feedback helps other customers find us and makes a real difference to our local business.\n\n{resolve_review_link(business['review_url'])}\n\nThank you,\n{business['owner_name']}\n{business['business_name']}")

    def review_html(item,business):
        link=resolve_review_link(business['review_url'])
        name=item['name'].strip().split()[0] if item['name'].strip() else 'there'
        return app.jinja_env.get_template('review_customer_email.html').render(business=business,first_name=name,review_link=link)

    @app.get('/customer-emails')
    @login_required
    def customer_emails():
        return render_template('customer_emails.html')

    @app.get('/customer-emails/follow-up-preview')
    @login_required
    def followup_email_preview():
        kind = request.args.get('kind', 'carpet')
        brand = request.args.get('brand', 'appolo')
        months = request.args.get('months', '6')
        include_reminder = request.args.get('include_reminder') == 'yes'
        if kind not in ('carpet', 'upholstery', 'christmas', 'easter') or brand not in ('appolo', 'carpet-company') or months not in ('3', '6', '12'):
            abort(400)
        with connection() as db:
            business = dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
        name = (business.get('business_name') or 'Appolo Cleaning Services') if brand == 'appolo' else 'The Carpet Cleaning Company'
        is_appolo = brand == 'appolo' and name.strip().lower() == 'appolo cleaning services'
        signature = (business.get('owner_name') or ('Felix' if is_appolo else 'The team')) if brand == 'appolo' else 'Paul'
        def safe_link(value, fallback=''):
            parsed=urlparse(value or '')
            return value if parsed.scheme in ('http','https') and parsed.netloc else fallback
        website = safe_link(business.get('website'), 'https://www.appolocleaningservices.co.uk/' if is_appolo else '') if brand == 'appolo' else 'https://www.thecarpetcleaningcrew.co.uk/'
        phone = (business.get('phone') or ('07936 838502' if is_appolo else '')) if brand == 'appolo' else ''
        email = (business.get('business_email') or ('info@appolocleaningservices.co.uk' if is_appolo else '')) if brand == 'appolo' else ''
        facebook = safe_link(business.get('facebook_url'), 'https://www.facebook.com/share/18mUPTX3XH/?mibextid=wwXIfr' if is_appolo else '') if brand == 'appolo' else ''
        instagram = safe_link(business.get('instagram_url'), 'https://www.instagram.com/appolocleaningservices/' if is_appolo else '') if brand == 'appolo' else ''
        dial = re.sub(r'[^0-9+]', '', phone)
        logo = url_for('workspace_logo', _external=True, _scheme='https') if brand == 'appolo' else 'https://carpet-cleaning-crm.onrender.com/static/site/email-logo.png'
        subjects = {'carpet': 'A little refresh for your carpets?', 'upholstery': 'Time to freshen up your upholstery?',
                    'christmas': 'Wishing you a wonderful Christmas', 'easter': 'Wishing you a lovely Easter'}
        rendered = render_template('followup_email_design.html', kind=kind, business_name=name,
                                   signature=signature, website=website, months=months, logo=logo,
                                   phone=phone, dial=dial, email=email, facebook=facebook, instagram=instagram,
                                   include_reminder=include_reminder)
        return render_template('followup_email_preview.html', email=rendered, subject=subjects[kind],
                               kind=kind, brand=brand, months=months, include_reminder=include_reminder)

    @app.get('/customer-emails/christmas-audience')
    @login_required
    def christmas_audience():
        months = request.args.get('months', '6')
        if months not in ('3', '6', '12'): abort(400)
        today = datetime.now(ZoneInfo('Europe/London')).date()
        m = today.month - 1 - int(months)
        year, month = today.year + m // 12, m % 12 + 1
        cutoff = today.replace(year=year, month=month, day=min(today.day, calendar.monthrange(year, month)[1]))
        with connection() as db:
            rows = db.execute("""SELECT c.id,c.name,c.email,c.status,
                (SELECT MAX(b.appointment_date) FROM booking_requests b
                 WHERE b.customer_id=c.id AND b.submitted_at IS NOT NULL AND b.appointment_date<=?) AS last_date
                FROM customers c WHERE c.library_removed_at IS NULL ORDER BY c.name COLLATE NOCASE""", (today.isoformat(),)).fetchall()
        seen, duplicates, no_email, completed, other = set(), 0, 0, [], []
        # Completed records first, so a duplicate enquiry cannot mask a completed customer.
        rows = sorted(rows, key=lambda r: r['last_date'] or '', reverse=True)
        for row in sorted(rows, key=lambda r: r['status'] != 'Completed'):
            email = (row['email'] or '').strip()
            if not email or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
                no_email += 1
                continue
            key = email.casefold()
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)
            item = dict(row)
            try: job_date = datetime.strptime(item['last_date'], '%Y-%m-%d').date() if item['last_date'] else None
            except ValueError: job_date = None
            item['last_date'] = job_date.strftime('%d %b %Y') if job_date else ''
            item['older'] = bool(job_date and job_date < cutoff and item['status'] == 'Completed')
            (completed if item['status'] == 'Completed' else other).append(item)
        return render_template('christmas_audience.html', months=months, completed=completed, other=other,
                               duplicates=duplicates, no_email=no_email)

    @app.get('/customer-emails/<kind>/preview')
    @login_required
    def example_customer_email(kind):
        if kind not in ('confirmation','review'): abort(404)
        with connection() as db:
            business=dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
        example={'name':'Alex Taylor','appointment_date':'2027-01-15','appointment_time':'10:00','address':'1 Example Road','postcode':'OX1 1AA'}
        rendered=confirmation_html(example,business) if kind=='confirmation' else review_html(example,business)
        subject='Your cleaning appointment is confirmed' if kind=='confirmation' else 'Thank you for choosing '+business['business_name']
        return render_template('email_preview.html',subject=subject,recipient='Example customer',email=rendered,kind=kind,example=True,example_hub=True)

    @app.get('/customers/<int:customer_id>/preview-review')
    @login_required
    def preview_review(customer_id):
        with connection() as db:
            customer=db.execute('SELECT * FROM customers WHERE id=?',(customer_id,)).fetchone()
            business=dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
        if not customer: abort(404)
        return render_template('email_preview.html',subject='Thank you for choosing '+business['business_name'],recipient=customer['email'],email=review_html(customer,business),customer={'customer_id':customer_id},kind='review')

    def send_message(recipient,subject,body,business,copy=False,attachment=None,html_override=None):
        # Use the existing mail account; replies go to Pedro, never pretend his address is the sender.
        if app.config.get('MAIL_SENDER'):
            return app.config['MAIL_SENDER'](recipient,subject,body,business,copy,attachment,html_override) if html_override else (app.config['MAIL_SENDER'](recipient,subject,body,business,copy,attachment) if attachment else app.config['MAIL_SENDER'](recipient,subject,body,business,copy))
        sender=os.environ.get('SMTP_FROM') or os.environ.get('SMTP_USER','')
        user=os.environ.get('SMTP_USER',''); password=os.environ.get('SMTP_PASSWORD','').replace(' ','')
        if not sender or not user or not password or not business['business_email']:
            raise ValueError('Set Felix’s email and configure the existing email service before sending.')
        mail=EmailMessage(); mail['Subject']=subject
        mail['From']=formataddr((business['business_name'],sender)); mail['Reply-To']=business['business_email']; mail['To']=recipient
        recipients=[recipient]
        if copy:
            for value in (business['business_email'],business['copy_email']):
                if value and value.lower() not in [r.lower() for r in recipients]: recipients.append(value)
        mail.set_content(body)
        mail.add_alternative(html_override or email_html(body,business),subtype='html')
        if attachment:
            mail.add_attachment(attachment[1],maintype='application',subtype='pdf',filename=attachment[0])
        host=os.environ.get('SMTP_HOST','smtp.gmail.com'); port=int(os.environ.get('SMTP_PORT','465'))
        if port==465:
            with smtplib.SMTP_SSL(host,port,context=ssl.create_default_context(),timeout=20) as smtp:
                smtp.login(user,password); refused=smtp.send_message(mail,from_addr=sender,to_addrs=recipients)
                if refused: raise RuntimeError("Some recipients were refused")
        else:
            with smtplib.SMTP(host,port,timeout=20) as smtp:
                smtp.starttls(context=ssl.create_default_context()); smtp.login(user,password); refused=smtp.send_message(mail,from_addr=sender,to_addrs=recipients)
                if refused: raise RuntimeError("Some recipients were refused")

    @app.post('/customers/<int:customer_id>/preview-form-email')
    @login_required
    def preview_form_email(customer_id):
        try:
            appointment=datetime.strptime(request.form.get('date','')+' '+request.form.get('time',''),'%Y-%m-%d %H:%M').replace(tzinfo=ZoneInfo('Europe/London'))
            if appointment <= datetime.now(ZoneInfo('Europe/London')): raise ValueError()
        except ValueError:
            flash('Please enter a future appointment date and time.'); return redirect(url_for('customer_detail',customer_id=customer_id))
        with connection() as db:
            customer=db.execute('SELECT * FROM customers WHERE id=?',(customer_id,)).fetchone()
            business=dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
        if not customer: abort(404)
        preview_url='https://carpet-cleaning-crm.onrender.com'+url_for('customer_form_preview',customer_id=customer_id,date=appointment.strftime('%Y-%m-%d'),time=appointment.strftime('%H:%M'))
        body=form_email_body(customer,business,appointment,preview_url)
        return render_template('email_preview.html',subject='Please confirm your booking details',recipient=customer['email'],email=email_html(body,business),customer=dict(customer),appointment=appointment,kind='form',form_preview_url=preview_url)

    @app.get('/customers/<int:customer_id>/preview-customer-form')
    @login_required
    def customer_form_preview(customer_id):
        with connection() as db:
            customer=db.execute('SELECT * FROM customers WHERE id=?',(customer_id,)).fetchone()
        if not customer: abort(404)
        booking=dict(customer);booking['appointment_date']=request.args.get('date','Preview date');booking['appointment_time']=request.args.get('time','Preview time')
        return render_template('public_booking.html',booking=booking,preview=True)

    @app.get('/customers/<int:customer_id>/preview-confirmation')
    @login_required
    def preview_confirmation(customer_id):
        with connection() as db:
            row=db.execute('SELECT b.*,c.name,c.email,c.booked_value_pence FROM booking_requests b JOIN customers c ON c.id=b.customer_id WHERE c.id=? AND b.submitted_at IS NOT NULL ORDER BY b.id DESC LIMIT 1',(customer_id,)).fetchone()
            business=dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
        example=False
        if not row:
            with connection() as db:
                customer=db.execute('SELECT * FROM customers WHERE id=?',(customer_id,)).fetchone()
            if not customer: abort(404)
            row={'customer_id':customer_id,'name':customer['name'],'email':customer['email'],'appointment_date':'2027-01-15','appointment_time':'10:00','address':'Example address','postcode':''}
            example=True
        return render_template('email_preview.html',subject='Your cleaning appointment is confirmed',recipient=row['email'],email=confirmation_html(row,business),customer=dict(row),kind='confirmation',example=example)

    @app.post('/customers/<int:customer_id>/send-form')
    @login_required
    def send_form(customer_id):
        try:
            appointment=datetime.strptime(request.form.get('date','')+' '+request.form.get('time',''),'%Y-%m-%d %H:%M').replace(tzinfo=ZoneInfo('Europe/London'))
            if appointment <= datetime.now(ZoneInfo('Europe/London')): raise ValueError()
        except ValueError:
            flash('Please enter a future appointment date and time.'); return redirect(url_for('customer_detail',customer_id=customer_id))
        with connection() as db:
            c=db.execute('SELECT * FROM customers WHERE id=?',(customer_id,)).fetchone()
            b=dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
            if not c: abort(404)
            if not c['email'] or not b['business_email'] or not b['copy_email'] or not b['review_url']:
                flash('Before sending, add the customer email, Felix’s email, Paul’s copy email and the Google review link.'); return redirect(url_for('customer_detail',customer_id=customer_id))
            token=secrets.token_urlsafe(32); digest=hashlib.sha256(token.encode()).hexdigest(); now=int(time.time())
            # Invalidate older unused links, while keeping booked records intact.
            db.execute('UPDATE booking_requests SET expires_at=? WHERE customer_id=? AND submitted_at IS NULL',(now-1,customer_id))
            row=db.execute('INSERT INTO booking_requests(customer_id,token_hash,appointment_date,appointment_time,expires_at,created_at) VALUES(?,?,?,?,?,?)',(customer_id,digest,appointment.strftime('%Y-%m-%d'),appointment.strftime('%H:%M'),min(now+30*86400,int(appointment.timestamp())),now))
            booking_id=row.lastrowid
        link='https://carpet-cleaning-crm.onrender.com'+url_for('public_booking',token=token)
        body=form_email_body(c,b,appointment,link)
        try:
            send_message(c['email'],'Please confirm your booking details',body,b,copy=True)
        except Exception:
            with connection() as db: db.execute("UPDATE booking_requests SET form_email_status='failed',expires_at=? WHERE id=?",(int(time.time())-1,booking_id))
            flash('The form email could not be sent. Check the email setup before trying again.')
        else:
            with connection() as db:
                db.execute("UPDATE booking_requests SET form_email_status='sent' WHERE id=?",(booking_id,))
                db.execute("UPDATE message_queue SET status='cancelled',error='A new appointment form was sent' WHERE kind='review' AND status='pending' AND booking_id IN (SELECT id FROM booking_requests WHERE customer_id=? AND id<>?)",(customer_id,booking_id))
            flash('Customer details form sent. The job will be booked when the customer submits it.')
        return redirect(url_for('customer_detail',customer_id=customer_id))

    @app.route('/booking/<token>',methods=['GET','POST'])
    def public_booking(token):
        digest=hashlib.sha256(token.encode()).hexdigest(); now=int(time.time())
        with connection() as db:
            row=db.execute('SELECT b.*,c.name,c.email,c.phone FROM booking_requests b JOIN customers c ON c.id=b.customer_id WHERE b.token_hash=?',(digest,)).fetchone()
            if not row or row['expires_at']<now: return render_template('public_booking.html',invalid=True),410
            if row['submitted_at']: return render_template('public_booking.html',done=True,booking=dict(row))
            if request.method=='POST':
                name=request.form.get('name','').strip()[:200]; email=request.form.get('email','').strip()[:200]
                phone=request.form.get('phone','').strip()[:100]; address=request.form.get('address','').strip()[:500]; postcode=request.form.get('postcode','').strip()[:30]; what3words=request.form.get('what3words','').strip()[:200]; access_info=request.form.get('access_info','').strip()[:2000]
                if not all([name,email,phone,address,postcode]) or '@' not in email:
                    return render_template('public_booking.html',booking=dict(row),error='Please complete all the fields.'),400
                updated=db.execute('UPDATE booking_requests SET submitted_at=?,address=?,postcode=?,what3words=?,access_info=? WHERE id=? AND submitted_at IS NULL AND expires_at>=?',(now,address,postcode,what3words,access_info,row['id'],now))
                if updated.rowcount:
                    db.execute("UPDATE customers SET name=?,email=?,phone=?,status='Booked',booking_outcome='yes' WHERE id=?",(name,email,phone,row['customer_id']))
                    db.execute("UPDATE standalone_review_queue SET status='cancelled',error='New appointment added' WHERE customer_id=? AND status='pending'",(row['customer_id'],))
                    appointment=datetime.strptime(row['appointment_date']+' '+row['appointment_time'],'%Y-%m-%d %H:%M').replace(tzinfo=ZoneInfo('Europe/London'))
                    db.execute("INSERT OR IGNORE INTO message_queue(booking_id,kind,due_at) VALUES(?,'confirmation',?)",(row['id'],now))
                return render_template('public_booking.html',done=True,booking=dict(row))
        return render_template('public_booking.html',booking=dict(row))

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
    @app.post('/customers/import-whatconverts')
    @login_required
    def import_whatconverts():
        upload=request.files.get('export')
        if not upload or not upload.filename.lower().endswith('.csv'):
            flash('Choose a WhatConverts CSV export.'); return redirect(url_for('customers'))
        raw=upload.read(2000001)
        if len(raw)>2000000:
            flash('The file is too large.'); return redirect(url_for('customers'))
        try:
            result=import_leads(db_path,raw)
            flash(f"Imported {result['imported']} WhatConverts leads; matched {result['matched']} to existing customers; {result['review']} need duplicate review; {result['skipped']} already imported.")
        except (UnicodeDecodeError,csv.Error,ValueError):
            flash('The export could not be read. Please choose a WhatConverts CSV export.')
        return redirect(url_for('customers'))
    @app.post('/bookings/<int:booking_id>/cancel-review')
    @login_required
    def cancel_review(booking_id):
        with connection() as db:
            booking=db.execute('SELECT customer_id FROM booking_requests WHERE id=?',(booking_id,)).fetchone()
            if not booking: abort(404)
            result=db.execute("UPDATE message_queue SET status='cancelled',error='Cancelled by user' WHERE booking_id=? AND kind='review' AND status='pending'",(booking_id,))
        flash('Review request cancelled.' if result.rowcount else 'The review request was not waiting to be sent.')
        return redirect(url_for('customer_detail',customer_id=booking['customer_id']))

    @app.post('/bookings/<int:booking_id>/retry-review')
    @login_required
    def retry_review(booking_id):
        with connection() as db:
            booking=db.execute('SELECT customer_id FROM booking_requests WHERE id=?',(booking_id,)).fetchone()
            if not booking: abort(404)
            result=db.execute("UPDATE message_queue SET status='pending',error='' WHERE booking_id=? AND kind='review' AND status='failed' AND error IN ('Google review link missing','Customer or business email address missing')",(booking_id,))
        flash('Review request is queued again; check the customer and business settings are complete.' if result.rowcount else 'This request cannot be retried automatically. Check its delivery status first.')
        return redirect(url_for('customer_detail',customer_id=booking['customer_id']))

    @app.post('/reviews/<int:review_id>/cancel')
    @login_required
    def cancel_standalone_review(review_id):
        with connection() as db:
            review=db.execute('SELECT customer_id FROM standalone_review_queue WHERE id=?',(review_id,)).fetchone()
            if not review: abort(404)
            result=db.execute("UPDATE standalone_review_queue SET status='cancelled',error='Cancelled by user' WHERE id=? AND status='pending'",(review_id,))
        flash('Review request cancelled.' if result.rowcount else 'The review request was not waiting to be sent.')
        return redirect(url_for('customer_detail',customer_id=review['customer_id']))

    @app.post('/reviews/<int:review_id>/retry')
    @login_required
    def retry_standalone_review(review_id):
        with connection() as db:
            review=db.execute('SELECT customer_id FROM standalone_review_queue WHERE id=?',(review_id,)).fetchone()
            if not review: abort(404)
            result=db.execute("UPDATE standalone_review_queue SET status='pending',error='' WHERE id=? AND status='failed' AND error IN ('Google review link missing','Customer or business email address missing')",(review_id,))
        flash('Review request is queued again; check email and review settings.' if result.rowcount else 'Check delivery status before trying again.')
        return redirect(url_for('customer_detail',customer_id=review['customer_id']))

    def process_standalone_reviews():
        while True:
            with connection() as db:
                db.execute('BEGIN IMMEDIATE')
                item=db.execute("SELECT q.id,c.name,c.email,c.status FROM standalone_review_queue q JOIN customers c ON c.id=q.customer_id WHERE q.status='pending' AND q.due_at<=? AND c.status='Completed' ORDER BY q.due_at LIMIT 1",(int(time.time()),)).fetchone()
                if not item: return
                business=dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
                if not business['review_url'].startswith(('https://','http://')):
                    db.execute("UPDATE standalone_review_queue SET status='failed',error='Google review link missing' WHERE id=?",(item['id'],)); continue
                if not item['email'] or not business['business_email'] or not business['copy_email']:
                    db.execute("UPDATE standalone_review_queue SET status='failed',error='Customer or business email address missing' WHERE id=?",(item['id'],)); continue
                db.execute("UPDATE standalone_review_queue SET status='sending' WHERE id=?",(item['id'],))
            body=review_body(item,business)
            try:
                send_message(item['email'],'Thank you for choosing '+business['business_name'],body,business,copy=True,html_override=review_html(item,business))
            except Exception:
                with connection() as db: db.execute("UPDATE standalone_review_queue SET status='failed',error='Delivery failed; check email setup' WHERE id=?",(item['id'],))
            else:
                with connection() as db: db.execute("UPDATE standalone_review_queue SET status='sent' WHERE id=?",(item['id'],))

    def process_messages():
        # Claim each item before delivery so overlapping workers do not send duplicates.
        while True:
            now=int(time.time())
            with connection() as db:
                db.execute('BEGIN IMMEDIATE')
                item=db.execute("SELECT q.id,q.kind,q.booking_id,b.appointment_date,b.appointment_time,b.address,b.postcode,c.name,c.email,c.status,c.repeat_reminder_days,c.booked_value_pence FROM message_queue q JOIN booking_requests b ON b.id=q.booking_id JOIN customers c ON c.id=b.customer_id WHERE q.status='pending' AND q.due_at<=? AND (q.kind NOT IN ('review','repeat') OR (c.status='Completed' AND b.id=(SELECT MAX(b2.id) FROM booking_requests b2 WHERE b2.customer_id=c.id AND b2.submitted_at IS NOT NULL))) ORDER BY q.due_at LIMIT 1",(now,)).fetchone()
                if not item:
                    db.commit()  # Release the claim lock before checking the separate queue.
                    process_standalone_reviews()
                    return
                business=dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
                if item['status'] not in ('Booked','Completed'):
                    db.execute("UPDATE message_queue SET status='cancelled',error='Job no longer booked' WHERE id=?",(item['id'],)); continue
                if item['kind']=='review' and (not business['review_url'] or not business['review_url'].startswith(('https://','http://'))):
                    db.execute("UPDATE message_queue SET status='failed',error='Google review link missing' WHERE id=?",(item['id'],)); continue
                if item['kind']=='repeat' and not item['repeat_reminder_days']:
                    db.execute("UPDATE message_queue SET status='cancelled',error='Repeat reminder switched off' WHERE id=?",(item['id'],)); continue
                if not item['email'] or not business['business_email'] or not business['copy_email']:
                    db.execute("UPDATE message_queue SET status='failed',error='Customer or business email address missing' WHERE id=?",(item['id'],)); continue
                db.execute("UPDATE message_queue SET status='sending' WHERE id=?",(item['id'],))
            date=datetime.strptime(item['appointment_date'],'%Y-%m-%d').strftime('%d %B %Y')
            if item['kind']=='confirmation':
                subject='Your cleaning appointment is confirmed'
                body=confirmation_body(item,business)
            elif item['kind']=='review':
                subject='Thank you for choosing '+business['business_name']
                body=review_body(item,business)
            else:
                subject='Time to freshen up your carpets?'
                body=(f"Hi {item['name']},\n\nThank you again for choosing {business['business_name']}. If you would like another carpet or upholstery clean, just reply to this email and we will be happy to help.\n\nIf you would prefer not to receive reminders, please reply and let us know.\n\nThank you,\n{business['owner_name']}\n{business['business_name']}")
            try:
                rendered=confirmation_html(item,business) if item['kind']=='confirmation' else review_html(item,business) if item['kind']=='review' else email_html(body,business)
                send_message(item['email'],subject,body,business,copy=True,html_override=rendered)
            except Exception:
                with connection() as db: db.execute("UPDATE message_queue SET status='failed',error='Delivery failed; check email setup' WHERE id=?",(item['id'],))
            else:
                with connection() as db: db.execute("UPDATE message_queue SET status='sent' WHERE id=?",(item['id'],))
    app.extensions['pedro_process_messages']=process_messages
    def run_messages():
        while True:
            try: process_messages()
            except Exception: app.logger.exception('Pedro message queue worker failed')
            time.sleep(30)
    if not app.testing and os.environ.get('DISABLE_PEDRO_WORKER','').lower() not in ('1','true','yes'):
        threading.Thread(target=run_messages,name='pedro-message-worker',daemon=True).start()

    @app.route('/enquiry-texts', methods=['GET','POST'])
    @login_required
    def enquiry_text_settings():
        if request.method == 'POST':
            phone = request.form.get('phone', '').strip()[:40]
            message = request.form.get('message', '').strip()[:3000]
            delay = request.form.get('delay_minutes', '5')
            send_from = request.form.get('send_from', '08:00')
            send_until = request.form.get('send_until', '20:00')
            if not phone or not message or '{name}' not in message or '{phone}' not in message:
                flash('Enter the phone number and message, keeping both {name} and {phone} in the message.')
            elif (delay not in ('5', '10', '15', '20') or
                  not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', send_from) or
                  not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', send_until) or send_from >= send_until):
                flash('Choose a valid delay and a start time earlier than the stop time. No changes were saved.')
            else:
                with connection() as db:
                    db.execute('UPDATE enquiry_text_settings SET phone=?,message=?,delay_minutes=?,send_from=?,send_until=? WHERE id=1', (phone, message, int(delay), send_from, send_until))
                flash('Your enquiry text and timing have been saved. Automatic sending is still off.')
                return redirect(url_for('enquiry_text_settings'))
        with connection() as db:
            settings = dict(db.execute('SELECT phone,message,delay_minutes,send_from,send_until FROM enquiry_text_settings WHERE id=1').fetchone())
        settings['phone'] = settings['phone'] or '07936 838502'
        settings['message'] = settings['message'] or ENQUIRY_TEXT_DEFAULT
        preview = settings['message'].replace('{name}', 'Alex').replace('{phone}', settings['phone'])
        return render_template('enquiry_text_settings.html', settings=settings, preview=preview)

    @app.get('/business-logo')
    def workspace_logo():
        # Logo images are public so email clients can display them; no customer data is served here.
        with connection() as db:
            row = db.execute('SELECT logo_data,logo_mime FROM workspace_brand WHERE id=1').fetchone()
        if row['logo_data']:
            return send_file(io.BytesIO(row['logo_data']), mimetype=row['logo_mime'], max_age=0)
        return send_file(ROOT / 'static' / 'appolo-skyline-logo.png', mimetype='image/png', max_age=0)

    @app.post('/business-settings/logo')
    @login_required
    def save_business_logo():
        upload = request.files.get('logo')
        data = upload.read(1500001) if upload and upload.filename else b''
        if not data or len(data) > 1500000:
            flash('Choose a PNG, JPEG or WebP logo under 1.5 MB. No changes were saved.')
            return redirect(url_for('business_settings')+'#business-logo')
        try:
            with PillowImage.open(io.BytesIO(data)) as img:
                formats = {'PNG':'image/png', 'JPEG':'image/jpeg', 'WEBP':'image/webp'}
                mime = formats.get(img.format)
                if not mime or img.width * img.height > 16000000 or getattr(img,'n_frames',1) != 1:
                    raise ValueError('Unsupported image')
                img.verify()
        except (UnidentifiedImageError, ValueError, OSError, PillowImage.DecompressionBombError):
            flash('That file is not a supported logo image. Please use a PNG, JPEG or WebP.')
            return redirect(url_for('business_settings')+'#business-logo')
        with connection() as db:
            db.execute('UPDATE workspace_brand SET logo_data=?,logo_mime=? WHERE id=1',(data,mime))
        flash('Business logo saved. New previews and documents use this logo.')
        return redirect(url_for('business_settings')+'#business-logo')

    @app.route('/business-settings',methods=['GET','POST'])
    @login_required
    def business_settings():
        fields=['business_name','owner_name','phone','business_email','copy_email','website','review_url','address','bank_account_name','bank_sort_code','bank_account_number','facebook_url','instagram_url']
        if request.method=='POST':
            values={key:request.form.get(key,'').strip()[:300] for key in fields}
            if not values['business_name']: flash('Please enter the business name.'); return redirect(url_for('business_settings'))
            for key in ('website','review_url','facebook_url','instagram_url'):
                if values[key]:
                    parsed=urlparse(values[key])
                    if parsed.scheme not in ('http','https') or not parsed.netloc:
                        flash('Enter complete website and social links starting with https://. No changes were saved.')
                        return redirect(url_for('business_settings'))
            bank_fields=('bank_account_name','bank_sort_code','bank_account_number')
            if any(values[k] for k in bank_fields):
                sort_code=re.sub(r'[ -]','',values['bank_sort_code'])
                account_number=re.sub(r'[ -]','',values['bank_account_number'])
                if not values['bank_account_name'] or not re.fullmatch(r'[0-9]{6}',sort_code) or not re.fullmatch(r'[0-9]{8}',account_number):
                    flash('Please enter the account name, a six-digit sort code and an eight-digit account number. No changes were saved.'); return redirect(url_for('business_settings')+'#payment-details')
                values['bank_sort_code']='-'.join(sort_code[i:i+2] for i in (0,2,4))
                values['bank_account_number']=account_number
            with connection() as db:
                db.execute('UPDATE business_settings SET '+','.join(f'{k}=?' for k in fields)+' WHERE id=1',tuple(values[k] for k in fields))
            flash('Business details saved.')
            return redirect(url_for('business_settings'))
        return render_template('business_settings.html')

    @app.route('/prospect-search', methods=['GET','POST'])
    @login_required
    def prospect_search():
        if request.method == 'POST':
            area=request.form.get('area','').strip()[:200]
            types=request.form.get('business_types','').strip()[:400]
            frequency=request.form.get('frequency','')
            try:
                searches=int(request.form.get('search_limit',''))
                emails=int(request.form.get('email_limit',''))
            except ValueError:
                searches=emails=-1
            if not area or not types or frequency not in ('daily','weekdays','weekly','monthly') or not (1 <= searches <= 100) or not (0 <= emails <= 100):
                flash('Please enter an area, business types and search and email limits between 0 and 100. Searches must be at least 1.')
                return redirect(url_for('prospect_search'))
            with connection() as db:
                db.execute('UPDATE prospect_preferences SET area=?,frequency=?,search_limit=?,email_limit=?,business_types=? WHERE id=1',
                    (area,frequency,searches,emails,types))
            flash('Preferences saved. Searches and emails are not connected or scheduled yet.')
            return redirect(url_for('prospect_search'))
        with connection() as db:
            preferences=dict(db.execute('SELECT * FROM prospect_preferences WHERE id=1').fetchone())
        return render_template('prospect_search.html', preferences=preferences)
    from .documents import register_documents
    register_documents(app, connection, login_required, send_message, email_html, invoice_sent_completion)
    from .income import register_income
    register_income(app, connection, login_required, send_message, email_html)
    return app
