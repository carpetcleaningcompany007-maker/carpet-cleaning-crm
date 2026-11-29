"""Pedro's isolated workspace, mounted beneath the existing CRM service."""
import csv, io, os, secrets, sqlite3, tempfile, time, hashlib, threading, smtplib, ssl, re, html
from email.message import EmailMessage
from email.utils import formataddr
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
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
        INSERT OR IGNORE INTO business_settings(id) VALUES(1);
        CREATE TABLE IF NOT EXISTS booking_requests (id INTEGER PRIMARY KEY,customer_id INTEGER NOT NULL,token_hash TEXT NOT NULL UNIQUE,appointment_date TEXT NOT NULL,appointment_time TEXT NOT NULL,expires_at INTEGER NOT NULL,submitted_at INTEGER, address TEXT NOT NULL DEFAULT '',postcode TEXT NOT NULL DEFAULT '', form_email_status TEXT NOT NULL DEFAULT 'pending',created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS message_queue (id INTEGER PRIMARY KEY,booking_id INTEGER NOT NULL,kind TEXT NOT NULL, due_at INTEGER NOT NULL,status TEXT NOT NULL DEFAULT 'pending',error TEXT NOT NULL DEFAULT '', UNIQUE(booking_id,kind));''')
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
    def dashboard():
        today=datetime.now(ZoneInfo('Europe/London')).date()
        with connection() as db:
            totals=dict(db.execute("SELECT COUNT(*) AS enquiries, COALESCE(SUM(status='Booked'),0) AS booked, COALESCE(SUM(status='Completed'),0) AS completed FROM customers").fetchone())
            today_jobs=[dict(r) for r in db.execute('''SELECT c.id,c.name,c.status,b.appointment_time,b.address,b.postcode
                FROM customers c JOIN booking_requests b ON b.id=(SELECT id FROM booking_requests WHERE customer_id=c.id AND submitted_at IS NOT NULL ORDER BY id DESC LIMIT 1)
                WHERE c.status IN ('Booked','Completed') AND b.appointment_date=? ORDER BY b.appointment_time,c.name COLLATE NOCASE''',(today.isoformat(),))]
        return render_template('home_crm.html',totals=totals,today_jobs=today_jobs,today=today)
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
                name=request.form.get('name',row['name']).strip()[:200]
                email=request.form.get('email',row['email']).strip()[:200]
                phone=request.form.get('phone',row['phone']).strip()[:100]
                if not name: abort(400)
                db.execute('UPDATE customers SET name=?,email=?,phone=?,notes=?,status=? WHERE id=?',(name,email,phone,request.form.get('notes','')[:8000],status,customer_id))
                return redirect(url_for('customer_detail',customer_id=customer_id))
            bookings=[dict(r) for r in db.execute('SELECT id,appointment_date,appointment_time,submitted_at,form_email_status FROM booking_requests WHERE customer_id=? ORDER BY id DESC LIMIT 5',(customer_id,))]
            for booking in bookings:
                booking['messages']=[dict(m) for m in db.execute('SELECT kind,status,error FROM message_queue WHERE booking_id=? ORDER BY id',(booking['id'],))]
        return render_template('customer_detail.html',customer=dict(row),bookings=bookings)
    @app.post('/customers/<int:customer_id>/appointment')
    @login_required
    def save_appointment(customer_id):
        try:
            appointment=datetime.strptime(request.form.get('date','')+' '+request.form.get('time',''),'%Y-%m-%d %H:%M').replace(tzinfo=ZoneInfo('Europe/London'))
        except ValueError:
            flash('Please enter an appointment date and arrival time.'); return redirect(url_for('customer_detail',customer_id=customer_id))
        now=int(time.time())
        with connection() as db:
            customer=db.execute('SELECT id,status FROM customers WHERE id=?',(customer_id,)).fetchone()
            if not customer: abort(404)
            pending=db.execute('SELECT id FROM booking_requests WHERE customer_id=? AND submitted_at IS NULL AND expires_at>? AND form_email_status IN (?,?) ORDER BY id DESC LIMIT 1',(customer_id,now,'pending','sent')).fetchone()
            if pending:
                flash('A customer form is still awaiting completion. Wait for it or send a new form with the revised time.'); return redirect(url_for('customer_detail',customer_id=customer_id))
            booking=db.execute('SELECT id FROM booking_requests WHERE customer_id=? AND submitted_at IS NOT NULL ORDER BY id DESC LIMIT 1',(customer_id,)).fetchone()
            if booking:
                db.execute('UPDATE booking_requests SET appointment_date=?,appointment_time=? WHERE id=?',(appointment.strftime('%Y-%m-%d'),appointment.strftime('%H:%M'),booking['id']))
                review_due=max(appointment.replace(hour=19,minute=0),appointment+timedelta(hours=2))
                if int(review_due.timestamp()) <= now:
                    db.execute("UPDATE message_queue SET status='cancelled',error='Appointment moved to a past date or time' WHERE booking_id=? AND kind='review' AND status='pending'",(booking['id'],))
                else:
                    db.execute("UPDATE message_queue SET due_at=? WHERE booking_id=? AND kind='review' AND status='pending'",(int(review_due.timestamp()),booking['id']))
            else:
                # Manual booking has no customer form link and triggers no messages.
                db.execute("INSERT INTO booking_requests(customer_id,token_hash,appointment_date,appointment_time,expires_at,submitted_at,form_email_status,created_at) VALUES(?,?,?,?,?,?,?,?)",(customer_id,hashlib.sha256(secrets.token_bytes(32)).hexdigest(),appointment.strftime('%Y-%m-%d'),appointment.strftime('%H:%M'),now-1,now,'manual',now))
            if customer['status']!='Completed': db.execute("UPDATE customers SET status='Booked' WHERE id=?",(customer_id,))
        flash('Appointment saved. No email was sent; tell the customer separately if the time changed.')
        return redirect(url_for('customer_detail',customer_id=customer_id))

    def send_message(recipient,subject,body,business,copy=False):
        # Use the existing mail account; replies go to Pedro, never pretend his address is the sender.
        if app.config.get('MAIL_SENDER'):
            return app.config['MAIL_SENDER'](recipient,subject,body,business,copy)
        sender=os.environ.get('SMTP_FROM') or os.environ.get('SMTP_USER','')
        user=os.environ.get('SMTP_USER',''); password=os.environ.get('SMTP_PASSWORD','').replace(' ','')
        if not sender or not user or not password or not business['business_email']:
            raise ValueError('Set Pedro’s email and configure the existing email service before sending.')
        mail=EmailMessage(); mail['Subject']=subject
        mail['From']=formataddr((business['business_name'],sender)); mail['Reply-To']=business['business_email']; mail['To']=recipient
        recipients=[recipient]
        if copy:
            for value in (business['business_email'],business['copy_email']):
                if value and value.lower() not in [r.lower() for r in recipients]: recipients.append(value)
        mail.set_content(body)
        # Keep links concise and visible on phones while preserving a plain-text alternative.
        parts=[]
        for block in body.split('\n\n'):
            if re.fullmatch(r'https?://[^\s]+',block):
                url=html.escape(block,quote=True)
                parts.append(f'<p style="margin:24px 0"><a href="{url}" style="display:inline-block;background:#167c70;color:white;text-decoration:none;padding:14px 20px;border-radius:8px;font-weight:bold">Open customer form</a></p>')
            else:
                safe=html.escape(block).replace('\n','<br>')
                safe=re.sub(r'(https?://[^\s<]+)',r'<a href="\1">\1</a>',safe)
                parts.append(f'<p style="line-height:1.6">{safe}</p>')
        brand=html.escape(business['business_name'])
        mail.add_alternative('<!doctype html><html><body style="background:#f3f6fa;padding:20px;font-family:Arial,sans-serif;color:#1d2c44"><div style="max-width:600px;margin:auto;background:white;border-radius:14px;padding:28px"><div style="color:#167c70;font-weight:bold">'+brand+'</div>'+''.join(parts)+'</div></body></html>',subtype='html')
        host=os.environ.get('SMTP_HOST','smtp.gmail.com'); port=int(os.environ.get('SMTP_PORT','465'))
        if port==465:
            with smtplib.SMTP_SSL(host,port,context=ssl.create_default_context(),timeout=20) as smtp:
                smtp.login(user,password); refused=smtp.send_message(mail,from_addr=sender,to_addrs=recipients)
                if refused: raise RuntimeError("Some recipients were refused")
        else:
            with smtplib.SMTP(host,port,timeout=20) as smtp:
                smtp.starttls(context=ssl.create_default_context()); smtp.login(user,password); refused=smtp.send_message(mail,from_addr=sender,to_addrs=recipients)
                if refused: raise RuntimeError("Some recipients were refused")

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
                flash('Before sending, add the customer email, Pedro’s email, Paul’s copy email and Pedro’s Google review link.'); return redirect(url_for('customer_detail',customer_id=customer_id))
            token=secrets.token_urlsafe(32); digest=hashlib.sha256(token.encode()).hexdigest(); now=int(time.time())
            # Invalidate older unused links, while keeping booked records intact.
            db.execute('UPDATE booking_requests SET expires_at=? WHERE customer_id=? AND submitted_at IS NULL',(now-1,customer_id))
            row=db.execute('INSERT INTO booking_requests(customer_id,token_hash,appointment_date,appointment_time,expires_at,created_at) VALUES(?,?,?,?,?,?)',(customer_id,digest,appointment.strftime('%Y-%m-%d'),appointment.strftime('%H:%M'),min(now+30*86400,int(appointment.timestamp())),now))
            booking_id=row.lastrowid
        link='https://carpet-cleaning-crm.onrender.com'+url_for('public_booking',token=token)
        body=f"Hi {c['name']},\n\nPlease fill in your contact and address details for your appointment with {b['business_name']} on {appointment:%d %B %Y} at {appointment:%H:%M}:\n\n{link}\n\nOnce you submit the form, your booking will be confirmed.\n\nThank you,\n{b['owner_name']}\n{b['business_name']}"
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
                phone=request.form.get('phone','').strip()[:100]; address=request.form.get('address','').strip()[:500]; postcode=request.form.get('postcode','').strip()[:30]
                if not all([name,email,phone,address,postcode]) or '@' not in email:
                    return render_template('public_booking.html',booking=dict(row),error='Please complete all the fields.'),400
                updated=db.execute('UPDATE booking_requests SET submitted_at=?,address=?,postcode=? WHERE id=? AND submitted_at IS NULL AND expires_at>=?',(now,address,postcode,row['id'],now))
                if updated.rowcount:
                    db.execute("UPDATE customers SET name=?,email=?,phone=?,status='Booked' WHERE id=?",(name,email,phone,row['customer_id']))
                    appointment=datetime.strptime(row['appointment_date']+' '+row['appointment_time'],'%Y-%m-%d %H:%M').replace(tzinfo=ZoneInfo('Europe/London'))
                    review_due=max(appointment.replace(hour=19,minute=0),appointment+timedelta(hours=2))
                    db.execute("INSERT OR IGNORE INTO message_queue(booking_id,kind,due_at) VALUES(?,'confirmation',?)",(row['id'],now))
                    db.execute("INSERT OR IGNORE INTO message_queue(booking_id,kind,due_at) VALUES(?,'review',?)",(row['id'],int(review_due.timestamp())))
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
    @app.post('/bookings/<int:booking_id>/cancel-review')
    @login_required
    def cancel_review(booking_id):
        with connection() as db:
            booking=db.execute('SELECT customer_id FROM booking_requests WHERE id=?',(booking_id,)).fetchone()
            if not booking: abort(404)
            result=db.execute("UPDATE message_queue SET status='cancelled',error='Cancelled by user' WHERE booking_id=? AND kind='review' AND status='pending'",(booking_id,))
        flash('Review request cancelled.' if result.rowcount else 'The review request was not waiting to be sent.')
        return redirect(url_for('customer_detail',customer_id=booking['customer_id']))

    def process_messages():
        # Claim each item before delivery so overlapping workers do not send duplicates.
        while True:
            now=int(time.time())
            with connection() as db:
                db.execute('BEGIN IMMEDIATE')
                item=db.execute("SELECT q.id,q.kind,q.booking_id,b.appointment_date,b.appointment_time,b.address,b.postcode,c.name,c.email,c.status FROM message_queue q JOIN booking_requests b ON b.id=q.booking_id JOIN customers c ON c.id=b.customer_id WHERE q.status='pending' AND q.due_at<=? ORDER BY q.due_at LIMIT 1",(now,)).fetchone()
                if not item: return
                business=dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
                if item['status'] not in ('Booked','Completed'):
                    db.execute("UPDATE message_queue SET status='cancelled',error='Job no longer booked' WHERE id=?",(item['id'],)); continue
                if item['kind']=='review' and (not business['review_url'] or not business['review_url'].startswith(('https://','http://'))):
                    db.execute("UPDATE message_queue SET status='failed',error='Google review link missing' WHERE id=?",(item['id'],)); continue
                db.execute("UPDATE message_queue SET status='sending' WHERE id=?",(item['id'],))
            date=datetime.strptime(item['appointment_date'],'%Y-%m-%d').strftime('%d %B %Y')
            if item['kind']=='confirmation':
                subject='Your cleaning appointment is confirmed'
                body=(f"Hi {item['name']},\n\nThank you for sending your details. You are booked in with {business['business_name']}.\n\nDate: {date}\nArrival: {item['appointment_time']}\nAddress: {item['address']}, {item['postcode']}\n\nBefore we arrive, please save parking close to the entrance, clear small items and move any small furniture you would like cleaned underneath. Please keep pets away from the working area.\n\nIf anything changes, please get in touch. We look forward to seeing you.\n\nThank you,\n{business['owner_name']}\n{business['business_name']}")
            else:
                subject='Thank you for choosing '+business['business_name']
                body=(f"Hi {item['name']},\n\nThank you for choosing {business['business_name']}. We hope you are happy with your clean.\n\nIf you have a moment, we would really appreciate a Google review: {business['review_url']}\n\nThank you,\n{business['owner_name']}\n{business['business_name']}")
            try:
                send_message(item['email'],subject,body,business,copy=True)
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

    @app.route('/business-settings',methods=['GET','POST'])
    @login_required
    def business_settings():
        fields=['business_name','owner_name','phone','business_email','copy_email','website','review_url']
        if request.method=='POST':
            values={key:request.form.get(key,'').strip()[:300] for key in fields}
            if not values['business_name']: flash('Please enter the business name.'); return redirect(url_for('business_settings'))
            with connection() as db:
                db.execute('UPDATE business_settings SET '+','.join(f'{k}=?' for k in fields)+' WHERE id=1',tuple(values[k] for k in fields))
            flash('Business details saved.')
            return redirect(url_for('business_settings'))
        return render_template('business_settings.html')
    return app
