"""Recorded income and customer payment receipts for the Appolo workspace."""
import io
import time
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo
from xml.sax.saxutils import escape

from flask import abort, flash, redirect, render_template, request, send_file, url_for
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

METHODS = ('Bank transfer', 'Cash', 'Card', 'Other', 'Not specified')
SAMPLE = 'SAMPLE ONLY — NO PAYMENT DUE'


def today():
    return datetime.now(ZoneInfo('Europe/London')).date().isoformat()


def readable_date(value):
    d=date.fromisoformat(value)
    return f'{d.day} {d.strftime("%b %Y")}'


def payment_fields(form):
    try:
        received=form.get('received_date','').strip()
        if date.fromisoformat(received).isoformat()!=received: raise ValueError()
    except ValueError:
        raise ValueError('Enter a valid payment date.')
    try:
        amount=Decimal(form.get('amount','').strip())
        if not amount.is_finite() or amount <= 0 or amount > Decimal('10000000') or amount.as_tuple().exponent < -2: raise ValueError()
        pence=int(amount*100)
    except (ValueError,InvalidOperation):
        raise ValueError('Enter an amount greater than zero, with up to two decimal places.')
    method=form.get('method','Not specified')
    if method not in METHODS: raise ValueError('Choose a payment method.')
    return received,pence,method


def register_income(app, connection, login_required, send_message, email_html):
    def invoice(db, document_id):
        row=db.execute('''SELECT d.*,c.name,c.email FROM documents d JOIN customers c ON c.id=d.customer_id
                         WHERE d.id=? AND d.kind='invoice' AND d.deleted_at IS NULL''',(document_id,)).fetchone()
        if not row: abort(404)
        return dict(row)

    def entry(db, payment_id):
        row=db.execute('''SELECT i.*,d.customer_id,d.deleted_at AS invoice_deleted,c.email
                          FROM income_entries i LEFT JOIN documents d ON d.id=i.invoice_id
                          LEFT JOIN customers c ON c.id=d.customer_id
                          WHERE i.id=? AND i.deleted_at IS NULL''',(payment_id,)).fetchone()
        if not row: abort(404)
        return dict(row)

    @app.post('/documents/invoice/<int:document_id>/accept')
    @login_required
    def income_accept_invoice(document_id):
        with connection() as db:
            item=invoice(db,document_id)
            if item['reference']==SAMPLE or item['status']=='Sending':
                flash('This sample or in-progress invoice cannot be added to income.')
            else:
                db.execute("UPDATE documents SET income_accepted_date=? WHERE id=? AND income_accepted_date='' AND deleted_at IS NULL",(today(),document_id))
                flash('Invoice marked accepted. It appears separately from payments received.')
        return redirect(url_for('document_preview',kind='invoice',document_id=document_id))

    @app.post('/documents/invoice/<int:document_id>/unaccept')
    @login_required
    def income_unaccept_invoice(document_id):
        with connection() as db:
            db.execute('BEGIN IMMEDIATE')
            invoice(db,document_id)
            if db.execute('SELECT 1 FROM income_entries WHERE invoice_id=? AND deleted_at IS NULL',(document_id,)).fetchone():
                flash('Remove the recorded payments before changing the accepted invoice.')
            else:
                db.execute("UPDATE documents SET income_accepted_date='' WHERE id=? AND deleted_at IS NULL",(document_id,))
                flash('Invoice removed from accepted income.')
        return redirect(url_for('document_preview',kind='invoice',document_id=document_id))

    @app.route('/income/new',methods=['GET','POST'])
    @app.route('/documents/invoice/<int:document_id>/payment',methods=['GET','POST'])
    @login_required
    def income_record(document_id=None):
        item=None; remaining=None
        with connection() as db:
            if document_id is not None:
                item=invoice(db,document_id)
                if item['reference']==SAMPLE or item['status']=='Sending':
                    flash('This sample or in-progress invoice cannot be recorded as income.')
                    return redirect(url_for('document_preview',kind='invoice',document_id=document_id))
                paid=db.execute('SELECT COALESCE(SUM(amount_pence),0) FROM income_entries WHERE invoice_id=? AND deleted_at IS NULL',(document_id,)).fetchone()[0]
                remaining=item['total_pence']-paid
            if request.method=='POST':
                try:
                    received,pence,method=payment_fields(request.form)
                    payer=(item['name'] if item else request.form.get('payer','').strip()[:200])
                    description=(request.form.get('description','').strip()[:300] or ('Invoice INV-%04d'%document_id if item else ''))
                    if not payer: raise ValueError('Enter who paid you.')
                    if not description: raise ValueError('Enter what this income was for.')
                    db.execute('BEGIN IMMEDIATE')
                    if item:
                        item=invoice(db,document_id)
                        if item['reference']==SAMPLE or item['status']=='Sending': raise ValueError('This invoice is not available for payment.')
                        paid=db.execute('SELECT COALESCE(SUM(amount_pence),0) FROM income_entries WHERE invoice_id=? AND deleted_at IS NULL',(document_id,)).fetchone()[0]
                        if pence > item['total_pence']-paid: raise ValueError('The amount is more than the balance remaining on this invoice.')
                        db.execute("UPDATE documents SET income_accepted_date=? WHERE id=? AND income_accepted_date=''",(received,document_id))
                    payment_id=db.execute('''INSERT INTO income_entries(invoice_id,payer,description,received_date,amount_pence,method,created_at)
                                             VALUES(?,?,?,?,?,?,?)''',(document_id,payer,description,received,pence,method,int(time.time()))).lastrowid
                    flash('Payment recorded in income.' if item else 'Income recorded.')
                    return redirect(url_for('income_receipt',payment_id=payment_id) if item else url_for('performance_money'))
                except ValueError as exc:
                    flash(str(exc))
        return render_template('income_record.html',item=item,remaining=remaining,methods=METHODS,today=today())

    @app.post('/income/<int:payment_id>/remove')
    @login_required
    def income_remove(payment_id):
        with connection() as db:
            payment=entry(db,payment_id)
            if payment['email_status']=='Sending':
                flash('The receipt is being sent. Try again later.')
            else:
                db.execute('UPDATE income_entries SET deleted_at=? WHERE id=? AND deleted_at IS NULL AND email_status!=?',(int(time.time()),payment_id,'Sending'))
                flash('Income entry removed from the figures.')
        return redirect(url_for('performance_money'))

    def make_receipt(payment,business):
        stream=io.BytesIO();styles=getSampleStyleSheet();body=styles['BodyText']
        body.fontName='Helvetica';body.fontSize=10;body.leading=15;body.spaceAfter=0
        title=body.clone('ReceiptTitle');title.fontName='Helvetica-Bold';title.fontSize=19;title.leading=24;title.alignment=TA_RIGHT
        def p(value,style=body,bold=False):
            value=escape(str(value or '')).replace('\n','<br/>')
            return Paragraph('<b>'+value+'</b>' if bold else value,style)
        with connection() as brand_db:
            brand_row=brand_db.execute('SELECT logo_data FROM workspace_brand WHERE id=1').fetchone()
        logo_source=io.BytesIO(brand_row['logo_data']) if brand_row and brand_row['logo_data'] else str(Path(__file__).parent/'static'/'appolo-skyline-logo.png')
        logo=Image(logo_source,width=23*mm,height=24.56*mm,kind='proportional',mask='auto')
        plain=TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),0)])
        number='INV-%04d'%payment['invoice_id']
        story=[Table([[logo,p('Payment receipt',title)]],colWidths=[40*mm,150*mm],style=plain),Spacer(1,10*mm),
               p(business.get('business_name',''),bold=True),p('\n'.join(v for v in (business.get('address'),business.get('phone'),business.get('business_email')) if v)),Spacer(1,8*mm),
               p('Received from',bold=True),p(payment['payer']),Spacer(1,8*mm)]
        rows=[[p('Invoice'),p(number)],[p('Payment date'),p(readable_date(payment['received_date']))],
              [p('Payment method'),p(payment['method'] or 'Not specified')],[p('Amount received',bold=True),p('£%.2f'%(payment['amount_pence']/100),bold=True)]]
        table=Table(rows,colWidths=[70*mm,120*mm],style=TableStyle([('LINEBELOW',(0,0),(-1,-1),0.4,colors.HexColor('#cdd4da')),('TOPPADDING',(0,0),(-1,-1),8),('BOTTOMPADDING',(0,0),(-1,-1),8),('LEFTPADDING',(0,0),(-1,-1),0)]))
        story.extend([table,Spacer(1,10*mm),p('Thank you for your payment.')])
        SimpleDocTemplate(stream,pagesize=A4,leftMargin=10*mm,rightMargin=10*mm,topMargin=10*mm,bottomMargin=18*mm).build(story)
        return stream.getvalue()

    @app.get('/income/<int:payment_id>/receipt')
    @login_required
    def income_receipt(payment_id):
        with connection() as db:
            payment=entry(db,payment_id)
        if payment['invoice_id'] is None: abort(404)
        return render_template('income_receipt.html',payment=payment)

    @app.get('/income/<int:payment_id>/receipt.pdf')
    @login_required
    def income_receipt_pdf(payment_id):
        with connection() as db:
            payment=entry(db,payment_id);business=dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
        if payment['invoice_id'] is None: abort(404)
        pdf=payment['receipt_snapshot'] or make_receipt(payment,business)
        return send_file(io.BytesIO(pdf),mimetype='application/pdf',download_name=f'payment-receipt-{payment_id}.pdf',as_attachment=False)

    @app.route('/income/<int:payment_id>/email',methods=['GET','POST'])
    @login_required
    def income_receipt_email(payment_id):
        with connection() as db:
            payment=entry(db,payment_id);business=dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
        if payment['invoice_id'] is None: abort(404)
        name=payment['payer'].strip().split()[0] if payment['payer'].strip() else 'there'
        subject=request.form.get('subject',f"Your payment receipt | {business['business_name']}").strip()
        body=request.form.get('body',f"Hi {name},\n\nThank you for your payment of £{payment['amount_pence']/100:.2f} for invoice INV-{payment['invoice_id']:04d}. Please find your receipt attached.\n\nKind regards,\n{business['business_name']}").strip()
        action=request.form.get('action','edit')
        if payment['email_status']:
            return render_template('income_receipt_email.html',payment=payment,subject=payment['sent_subject'],body=payment['sent_body'],email=payment['sent_html'],mode='sent')
        if not subject or len(subject)>200 or '\n' in subject or '\r' in subject or not body or len(body)>10000:
            flash('Enter a subject and message.');action='edit'
        rendered=email_html(body,business)
        if request.method=='POST' and action=='send':
            if not payment['email'] or not business['business_email'] or not business['copy_email']:
                flash('Add the customer email, Felix’s email and Paul’s copy email before sending.')
                return render_template('income_receipt_email.html',payment=payment,subject=subject,body=body,email=rendered,mode='preview')
            pdf=make_receipt(payment,business)
            with connection() as db:
                claim=db.execute("UPDATE income_entries SET email_status='Sending',sent_recipient=?,sent_subject=?,sent_body=?,sent_html=?,receipt_snapshot=? WHERE id=? AND deleted_at IS NULL AND email_status=''",(payment['email'],subject,body,rendered,pdf,payment_id))
                if not claim.rowcount:
                    flash('This receipt has already been sent or is being processed.');return redirect(url_for('income_receipt',payment_id=payment_id))
            try:
                send_message(payment['email'],subject,body,business,copy=True,attachment=(f'payment-receipt-{payment_id}.pdf',pdf),html_override=rendered)
            except Exception:
                with connection() as db: db.execute("UPDATE income_entries SET email_status='Delivery needs checking' WHERE id=?",(payment_id,))
                flash('Delivery could not be confirmed. Check the email account before trying again.')
            else:
                with connection() as db: db.execute("UPDATE income_entries SET email_status='Sent' WHERE id=?",(payment_id,))
                flash('Payment receipt email sent.')
            return redirect(url_for('income_receipt',payment_id=payment_id))
        return render_template('income_receipt_email.html',payment=payment,subject=subject,body=body,email=rendered,mode='preview' if request.method=='POST' and action=='preview' else 'edit')
