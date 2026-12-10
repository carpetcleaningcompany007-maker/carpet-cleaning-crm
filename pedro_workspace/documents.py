"""Pedro's standalone quote and invoice drafts; no Xero integration."""
import io, json, time, os
from xml.sax.saxutils import escape
from datetime import date, datetime
from zoneinfo import ZoneInfo
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from flask import abort, flash, redirect, render_template, request, url_for, send_file
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
from pathlib import Path


def display_date(value):
    if not value:
        return ''
    try:
        day = date.fromisoformat(value)
        return f'{day.day} {day.strftime("%b %Y")}'
    except (TypeError, ValueError):
        return value


def register_documents(app, connection, login_required, send_message, email_html, invoice_sent_completion):
    app.jinja_env.filters['document_date'] = display_date
    def kind_label(kind):
        if kind not in ('quote','invoice'): abort(404)
        return 'Quote' if kind=='quote' else 'Invoice'

    @app.get('/documents/<kind>')
    @login_required
    def documents(kind):
        label=kind_label(kind)
        deleted = request.args.get('deleted') == '1'
        with connection() as db:
            condition = 'IS NOT NULL' if deleted else 'IS NULL'
            rows=[dict(r) for r in db.execute(f'SELECT d.*,c.name FROM documents d JOIN customers c ON c.id=d.customer_id WHERE d.kind=? AND d.deleted_at {condition} ORDER BY d.id DESC',(kind,))]
        return render_template('documents.html',kind=kind,label=label,rows=rows,deleted=deleted)

    @app.post('/documents/<kind>/<int:document_id>/delete')
    @login_required
    def document_delete(kind, document_id):
        label=kind_label(kind)
        with connection() as db:
            changed=db.execute("UPDATE documents SET deleted_at=? WHERE id=? AND kind=? AND deleted_at IS NULL AND status!='Sending'",(int(time.time()),document_id,kind)).rowcount
        if not changed:
            flash('This document is unavailable or is being sent. Please try again later.')
        else:
            flash(label+' moved to deleted documents. You can restore it if needed.')
        return redirect(url_for('documents',kind=kind))

    @app.post('/documents/<kind>/<int:document_id>/restore')
    @login_required
    def document_restore(kind, document_id):
        label=kind_label(kind)
        with connection() as db:
            changed=db.execute('UPDATE documents SET deleted_at=NULL WHERE id=? AND kind=? AND deleted_at IS NOT NULL',(document_id,kind)).rowcount
        if not changed: abort(404)
        flash(label+' restored.')
        return redirect(url_for('documents',kind=kind,deleted=1))

    @app.route('/documents/<kind>/new',methods=['GET','POST'])
    @app.route('/documents/<kind>/<int:document_id>/edit',methods=['GET','POST'])
    @login_required
    def document_edit(kind,document_id=None):
        label=kind_label(kind)
        with connection() as db:
            customers=[dict(r) for r in db.execute('SELECT id,name,email FROM customers ORDER BY name COLLATE NOCASE')]
            current=db.execute('SELECT * FROM documents WHERE id=? AND kind=? AND deleted_at IS NULL',(document_id,kind)).fetchone() if document_id else None
            if document_id and not current: abort(404)
            if current and (current['status'] != 'Draft' or current['income_accepted_date'] or current['quote_accepted_date']) and request.method=='POST':
                flash('This document has been sent, accepted or is being processed. Create a new draft for changes.'); return redirect(url_for('document_preview',kind=kind,document_id=document_id))
            if request.method=='POST':
                try:
                    customer_id=int(request.form.get('customer_id',''))
                    if not any(c['id']==customer_id for c in customers): raise ValueError('Choose a customer.')
                    document_date=date.fromisoformat(request.form.get('document_date','')).isoformat()
                    due_date=request.form.get('due_date','').strip()
                    if due_date: due_date=date.fromisoformat(due_date).isoformat()
                    names=request.form.getlist('description'); quantities=request.form.getlist('quantity'); prices=request.form.getlist('unit_price')
                    if not (len(names)==len(quantities)==len(prices)) or len(names)>20: raise ValueError('Please check the cleaning list.')
                    lines=[]; total=0
                    for name,quantity,price in zip(names,quantities,prices):
                        name=name.strip()[:300]
                        if not name and not price.strip(): continue
                        q=Decimal(quantity or '1'); unit=Decimal(price)
                        if not name or not q.is_finite() or not unit.is_finite() or q<=0 or unit<0 or q>10000 or unit>100000 or q.as_tuple().exponent < -2 or unit.as_tuple().exponent < -2: raise ValueError('Enter a description, quantity and price with up to two decimal places.')
                        amount=int((q*unit*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP)); total+=amount
                        lines.append({'description':name,'quantity':str(q),'unit_pence':int((unit*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP)),'total_pence':amount})
                    if not lines: raise ValueError('Add at least one service and price.')
                    reference=request.form.get('reference','').strip()[:255]; address=request.form.get('address','').strip()[:1000]; notes=request.form.get('notes','').strip()[:3000]
                    values=(customer_id,document_date,due_date,reference,address,notes,json.dumps(lines,ensure_ascii=False),total)
                    if current:
                        updated=db.execute("UPDATE documents SET customer_id=?,document_date=?,due_date=?,reference=?,address=?,notes=?,lines_json=?,total_pence=? WHERE id=? AND kind=? AND status='Draft' AND deleted_at IS NULL AND income_accepted_date='' AND quote_accepted_date=''",values+(document_id,kind))
                        if not updated.rowcount: abort(409)
                    else:
                        document_id=db.execute('INSERT INTO documents(customer_id,document_date,due_date,reference,address,notes,lines_json,total_pence,kind,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)',values+(kind,int(time.time()))).lastrowid
                    flash(label+' saved as a draft.')
                    return redirect(url_for('document_preview',kind=kind,document_id=document_id))
                except (ValueError,InvalidOperation,OverflowError) as exc:
                    flash(str(exc) or 'Please check the date, quantity and price.')
            data=dict(current) if current else {'customer_id':request.args.get('customer_id',''),'document_date':datetime.now(ZoneInfo('Europe/London')).date().isoformat(),'due_date':'','reference':'','address':'','notes':'','lines_json':'[]'}
            if not current and data['customer_id']:
                address=db.execute('SELECT address,postcode FROM booking_requests WHERE customer_id=? AND submitted_at IS NOT NULL ORDER BY id DESC LIMIT 1',(data['customer_id'],)).fetchone()
                if address: data['address']=', '.join(x for x in (address['address'],address['postcode']) if x)
            lines=json.loads(data['lines_json'])
            if request.method=='POST':
                for key in ('customer_id','document_date','due_date','reference','address','notes'):
                    data[key]=request.form.get(key,'')
                lines=[{'description':n,'quantity':q,'unit_display':v} for n,q,v in zip(request.form.getlist('description'),request.form.getlist('quantity'),request.form.getlist('unit_price'))][:20]
        return render_template('document_edit.html',kind=kind,label=label,customers=customers,document=data,lines=lines,document_id=document_id)

    @app.get('/documents/<kind>/<int:document_id>')
    @login_required
    def document_preview(kind,document_id):
        label=kind_label(kind)
        with connection() as db:
            row=db.execute('SELECT d.*,c.name,c.email,c.phone FROM documents d JOIN customers c ON c.id=d.customer_id WHERE d.id=? AND d.kind=? AND d.deleted_at IS NULL',(document_id,kind)).fetchone()
            payments=[dict(r) for r in db.execute('SELECT * FROM income_entries WHERE invoice_id=? AND deleted_at IS NULL ORDER BY received_date DESC,id DESC',(document_id,))] if kind=='invoice' else []
            linked_invoice=db.execute("SELECT id,deleted_at FROM documents WHERE kind='invoice' AND source_quote_id=?",(document_id,)).fetchone() if kind=='quote' else None
        if not row: abort(404)
        item=dict(row); item['lines']=json.loads(item['lines_json'])
        return render_template('document_preview.html',kind=kind,label=label,document=item,payments=payments,paid_pence=sum(p['amount_pence'] for p in payments),linked_invoice=dict(linked_invoice) if linked_invoice else None)

    @app.post('/documents/quote/<int:document_id>/accept')
    @login_required
    def quote_accept(document_id):
        today=datetime.now(ZoneInfo('Europe/London')).date().isoformat()
        with connection() as db:
            result=db.execute("UPDATE documents SET quote_accepted_date=? WHERE id=? AND kind='quote' AND deleted_at IS NULL AND status NOT IN ('Sending','Delivery needs checking') AND quote_accepted_date=''",(today,document_id))
        flash('Quote marked as accepted.' if result.rowcount else 'This quote is unavailable, already accepted or its delivery needs checking.')
        return redirect(url_for('document_preview',kind='quote',document_id=document_id))

    @app.post('/documents/quote/<int:document_id>/unaccept')
    @login_required
    def quote_unaccept(document_id):
        with connection() as db:
            result=db.execute("UPDATE documents SET quote_accepted_date='' WHERE id=? AND kind='quote' AND deleted_at IS NULL AND status!='Sending' AND NOT EXISTS (SELECT 1 FROM documents i WHERE i.source_quote_id=documents.id)",(document_id,))
        flash('Quote acceptance removed.' if result.rowcount else 'Acceptance cannot be removed once an invoice has been created.')
        return redirect(url_for('document_preview',kind='quote',document_id=document_id))

    @app.post('/documents/quote/<int:document_id>/create-invoice')
    @login_required
    def quote_create_invoice(document_id):
        with connection() as db:
            db.execute('BEGIN IMMEDIATE')
            quote=db.execute("SELECT * FROM documents WHERE id=? AND kind='quote' AND deleted_at IS NULL",(document_id,)).fetchone()
            if not quote: abort(404)
            if not quote['quote_accepted_date'] or quote['status'] in ('Sending','Delivery needs checking'):
                flash('Mark the quote accepted before creating an invoice.')
                return redirect(url_for('document_preview',kind='quote',document_id=document_id))
            existing=db.execute("SELECT id,deleted_at FROM documents WHERE kind='invoice' AND source_quote_id=?",(document_id,)).fetchone()
            if existing:
                if existing['deleted_at']:
                    flash('An invoice has already been created from this quote. Restore it from deleted invoices if needed.')
                    return redirect(url_for('documents',kind='invoice',deleted=1))
                flash('An invoice has already been created from this quote.')
                return redirect(url_for('document_preview',kind='invoice',document_id=existing['id']))
            today=datetime.now(ZoneInfo('Europe/London')).date().isoformat()
            new_id=db.execute("INSERT INTO documents(kind,customer_id,document_date,due_date,reference,address,notes,lines_json,total_pence,created_at,source_quote_id) VALUES('invoice',?,?, '',?,?,?,?,?,?,?)",(quote['customer_id'],today,quote['reference'],quote['address'],quote['notes'],quote['lines_json'],quote['total_pence'],int(time.time()),document_id)).lastrowid
        flash('Invoice created as a draft from the accepted quote. Check the details before sending.')
        return redirect(url_for('document_preview',kind='invoice',document_id=new_id))

    def find_document(db,kind,document_id):
        row=db.execute('SELECT d.*,c.name,c.email,c.phone FROM documents d JOIN customers c ON c.id=d.customer_id WHERE d.id=? AND d.kind=? AND d.deleted_at IS NULL',(document_id,kind)).fetchone()
        if not row: abort(404)
        item=dict(row);item['lines']=json.loads(item['lines_json']);return item

    def make_pdf(item,kind,business,preview_only=False):
        label=kind_label(kind); stream=io.BytesIO()
        styles=getSampleStyleSheet(); normal=styles['BodyText']
        normal.fontName='Helvetica'; normal.fontSize=9; normal.leading=13; normal.spaceBefore=0; normal.spaceAfter=0; normal.textColor=colors.black
        right=normal.clone('BusinessRight'); right.alignment=TA_RIGHT; right.wordWrap='CJK'
        heading=normal.clone('DocumentHeading'); heading.fontName='Helvetica-Bold'; heading.fontSize=18; heading.leading=22; heading.alignment=TA_RIGHT
        small=normal.clone('MetadataLabel'); small.fontSize=8; small.leading=11
        strong=normal.clone('MetadataValue'); strong.fontName='Helvetica-Bold'; strong.fontSize=10; strong.leading=13; strong.wordWrap='CJK'
        def para(value, style=normal, bold=False):
            text=escape(str(value or '')).replace('\n','<br/>')
            return Paragraph('<b>'+text+'</b>' if bold else text,style)
        def bold(value): return para(value,bold=True)
        number=('Q' if kind=='quote' else 'INV')+'-'+str(item['id']).zfill(4)
        with connection() as brand_db:
            brand_row=brand_db.execute('SELECT logo_data FROM workspace_brand WHERE id=1').fetchone()
        logo_source=io.BytesIO(brand_row['logo_data']) if brand_row and brand_row['logo_data'] else str(Path(__file__).parent/'static'/'appolo-skyline-logo.png')
        logo=Image(logo_source,width=23*mm,height=24.56*mm,kind='proportional',mask='auto')
        plain=[('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),0)]
        story=[Table([[logo,para(label,heading)]],colWidths=[40*mm,150*mm],style=TableStyle(plain)),Spacer(1,7*mm)]
        customer=[bold('Bill to' if kind=='invoice' else 'Prepared for'),para(item['name']),para(item['address'])]
        details=[para(business['business_name'],right)]
        details += [para(x,right) for x in (business['address'],business['phone'],business['business_email'],business['website']) if x]
        story += [Table([[customer,details]],colWidths=[95*mm,95*mm],style=TableStyle(plain)),Spacer(1,8*mm)]
        fields=[('Total', '£%.2f'%(item['total_pence']/100))]
        if kind=='invoice': fields.append(('Due date',display_date(item['due_date']) or '-'))
        fields += [('Issue date',display_date(item['document_date'])),(label+' number',number)]
        fields.append(('Reference',item['reference'] or '-'))
        widths=([27,35,28,32,68] if kind=='invoice' else [37,40,45,68])
        metadata=Table([[[para(key,small),para(value,strong)] for key,value in fields]],colWidths=[w*mm for w in widths],style=TableStyle(plain+[('RIGHTPADDING',(0,0),(-2,-1),8),('BOTTOMPADDING',(0,0),(-1,-1),12),('LINEBELOW',(0,0),(-1,-1),0.8,colors.HexColor('#263548'))]))
        story.extend([metadata,Spacer(1,3*mm)])
        rows=[[para('Service description'),para('Quantity',right),para('Price',right),para('Amount',right)]]
        for line in item['lines']:
            rows.append([para(line['description']),para(line['quantity'],right),para('%.2f'%(line['unit_pence']/100),right),para('%.2f'%(line['total_pence']/100),right)])
        table=Table(rows,colWidths=[130*mm,17*mm,21*mm,22*mm],repeatRows=1)
        table.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('LINEBELOW',(0,0),(-1,-1),0.35,colors.HexColor('#c6ccd3')),('TOPPADDING',(0,0),(-1,-1),7),('BOTTOMPADDING',(0,0),(-1,-1),7),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),4)]));story.append(table)
        payment=[]
        if kind=='invoice' and item['reference']!='SAMPLE ONLY — NO PAYMENT DUE' and all(business.get(k) for k in ('bank_account_name','bank_sort_code','bank_account_number')):
            payment=[Spacer(1,7*mm),para('Bank transfer: '+business['bank_account_name']+'\nSort code: '+business['bank_sort_code']+' | Account number: '+business['bank_account_number']+'\nPlease use your invoice number as the payment reference.')]
        total_table=Table([[para('Subtotal'),para('%.2f'%(item['total_pence']/100),right)],[bold('Total'),para('%.2f'%(item['total_pence']/100),right,True)]],colWidths=[28*mm,27*mm],style=TableStyle([('LINEBELOW',(0,0),(-1,0),0.35,colors.HexColor('#c6ccd3')),('TOPPADDING',(0,0),(-1,-1),8),('BOTTOMPADDING',(0,0),(-1,-1),8),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),0)]))
        story.extend([Spacer(1,2*mm),Table([[payment,total_table]],colWidths=[135*mm,55*mm],style=TableStyle(plain)),Spacer(1,8*mm)])
        if item['notes']: story.extend([bold('Notes'),Spacer(1,2*mm),para(item['notes']),Spacer(1,5*mm)])
        story.append(para('No VAT has been added.'))
        def mark_preview(canvas, doc):
            if preview_only:
                canvas.saveState(); canvas.setFont('Helvetica',8); canvas.setFillColor(colors.HexColor('#9a3540'))
                canvas.drawString(10*mm,10*mm,'LAYOUT PREVIEW - NOT THE ORIGINAL SENT DOCUMENT'); canvas.restoreState()
        SimpleDocTemplate(stream,pagesize=A4,leftMargin=10*mm,rightMargin=10*mm,topMargin=10*mm,bottomMargin=18*mm).build(story,onFirstPage=mark_preview,onLaterPages=mark_preview)
        return stream.getvalue()

    def email_body(item,kind,business):
        if kind == 'invoice':
            name = item['name'].strip().split()[0] if item['name'].strip() else 'there'
            number = 'INV-' + str(item['id']).zfill(4)
            due = (' Payment is due by ' + datetime.strptime(item['due_date'], '%Y-%m-%d').strftime('%d %B %Y') + '.') if item['due_date'] else ''
            footer = '\n'.join(x for x in (business['owner_name'], business['business_name'], business['phone'], business['business_email'], business['website']) if x)
            return (f"Hi {name},\n\nThank you for choosing {business['business_name']}.\n\nPlease find your invoice {number} attached. The total is £{item['total_pence']/100:.2f}.{due}\n\nIf you have any questions about your invoice or the cleaning, please get in touch.\n\nKind regards,\n{footer}")
        return (f"Hi {item['name']},\n\nPlease find your {kind} from {business['business_name']} attached.\n\nTotal: £{item['total_pence']/100:.2f}\n\nIf you have any questions, please get in touch.\n\nThank you,\n{business['owner_name']}\n{business['business_name']}")

    def invoice_email_html(item,business,body):
        esc=lambda value: escape(str(value or ''), {'"':'&quot;', "'":'&#39;'})
        number='INV-'+str(item['id']).zfill(4)
        due=('<p style="margin:8px 0;color:#596579">Due '+esc(datetime.strptime(item['due_date'],'%Y-%m-%d').strftime('%d %B %Y'))+'</p>') if item['due_date'] else ''
        blocks=''.join('<p style="margin:0 0 18px;line-height:1.6">'+esc(part).replace('\n','<br>')+'</p>' for part in body.split('\n\n'))
        rows=''.join('<tr><td style="padding:12px 0;border-bottom:1px solid #d9dfe5">'+esc(line['description'])+'</td><td style="padding:12px 0;border-bottom:1px solid #d9dfe5;text-align:center">£'+format(line['total_pence']/100,'.2f')+'</td></tr>' for line in item['lines'])
        logo='https://carpet-cleaning-crm.onrender.com/pedro/business-logo'
        return f'''<!doctype html><html><body style="margin:0;background:#f2f3f4;font-family:Arial,sans-serif;color:#1c2d42;padding:20px 12px"><div style="max-width:600px;margin:auto;background:white;border-radius:8px;overflow:hidden"><div style="background:#ffffff;text-align:center;padding:18px 20px;border-bottom:1px solid #e5eaf0"><img src="{logo}" alt="{esc(business['business_name'])}" width="68" style="display:block;width:68px;max-width:68px;height:auto;margin:0 auto;border:0"></div><div style="padding:28px"><div style="text-align:center"><p style="margin:0;color:#556275;font-size:14px">{esc(business['business_name'])}</p><p style="margin:10px 0 0;font-size:30px;font-weight:bold">£{item['total_pence']/100:.2f} <span style="font-size:14px;font-weight:normal">GBP</span></p>{due}<p style="margin:8px 0 26px;color:#596579">Invoice #: {number}</p></div>{blocks}<p style="color:#596579;font-size:13px">Your invoice PDF is attached to this email.</p><table style="border-collapse:collapse;width:100%;font-size:14px"><tr style="border-bottom:1px solid #8c9bab"><th style="padding:10px 0;text-align:left">Description</th><th style="padding:10px 0;text-align:center">Amount</th></tr>{rows}<tr><td style="padding:14px 0;font-weight:bold">Total</td><td style="padding:14px 0;font-weight:bold;text-align:center">£{item['total_pence']/100:.2f}</td></tr></table></div></div></body></html>'''

    @app.get('/documents/<kind>/<int:document_id>/pdf')
    @login_required
    def document_pdf(kind,document_id):
        kind_label(kind)
        with connection() as db:
            item=find_document(db,kind,document_id);business=dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
        pdf=item['pdf_snapshot'] or make_pdf(item,kind,business)
        return send_file(io.BytesIO(pdf),mimetype='application/pdf',download_name=f'{kind}-{document_id}.pdf',as_attachment=False)

    @app.get('/documents/<kind>/<int:document_id>/layout-preview')
    @login_required
    def document_layout_preview(kind,document_id):
        kind_label(kind)
        with connection() as db:
            item=find_document(db,kind,document_id);business=dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
        pdf=make_pdf(item,kind,business,preview_only=True)
        return send_file(io.BytesIO(pdf),mimetype='application/pdf',download_name=f'{kind}-{document_id}-layout-preview.pdf',as_attachment=False)

    @app.route('/documents/<kind>/<int:document_id>/email',methods=['GET','POST'])
    @login_required
    def document_email(kind,document_id):
        label=kind_label(kind)
        with connection() as db:
            item=find_document(db,kind,document_id);business=dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
        default_subject=(f'Your invoice INV-{item["id"]:04d} | {business["business_name"]}' if kind=='invoice' else f'Your {kind} from {business["business_name"]}')
        subject=request.form.get('subject',default_subject).strip()
        body=request.form.get('body',email_body(item,kind,business)).strip()
        action=request.form.get('action','edit')
        if item['sent_recipient']:
            item['email']=item['sent_recipient']; subject=item['sent_subject']; body=item['sent_body']
            return render_template('document_email.html',kind=kind,label=label,document=item,subject=subject,body=body,email=item['sent_html'],mode='sent')
        if not subject or len(subject)>200 or '\n' in subject or '\r' in subject or not body or len(body)>10000:
            flash('Please enter an email subject and message.'); action='edit'
        rendered=invoice_email_html(item,business,body) if kind=='invoice' else email_html(body,business)
        if request.method=='POST' and action in ('send','test'):
            test_only=action=='test' and item['reference']=='SAMPLE ONLY — NO PAYMENT DUE'
            if action=='test' and not test_only: abort(400)
            if not item['email'] or (not test_only and (not business['business_email'] or not business['copy_email'])):
                flash('Add the customer email, Felix’s email and Paul’s copy email before sending.')
                return render_template('document_email.html',kind=kind,label=label,document=item,subject=subject,body=body,email=rendered,mode='preview')
            if test_only and not business['business_email']:
                business['business_email']=os.environ.get('SMTP_FROM') or os.environ.get('SMTP_USER','')
            pdf=make_pdf(item,kind,business)
            with connection() as db:
                claim=db.execute("UPDATE documents SET status='Sending',pdf_snapshot=?,sent_recipient=?,sent_subject=?,sent_body=?,sent_html=? WHERE id=? AND kind=? AND status='Draft' AND deleted_at IS NULL",(pdf,item['email'],subject,body,rendered,document_id,kind))
                if not claim.rowcount:
                    flash('This document has already been sent or is being processed.');return redirect(url_for('document_preview',kind=kind,document_id=document_id))
            try:
                send_message(item['email'],subject,body,business,copy=not test_only,attachment=(f'{kind}-{document_id}.pdf',pdf),html_override=rendered)
            except Exception:
                with connection() as db:db.execute("UPDATE documents SET status='Delivery needs checking' WHERE id=?",(document_id,))
                flash('Delivery could not be confirmed. Check the email account before attempting to send again.')
            else:
                with connection() as db:db.execute("UPDATE documents SET status='Sent' WHERE id=?",(document_id,))
                flash(label+' email sent.')
                if kind=='invoice' and not test_only and item['reference']!='SAMPLE ONLY — NO PAYMENT DUE':
                    try:
                        with connection() as db:
                            review_scheduled=invoice_sent_completion(db,item['customer_id'])
                        flash('Job marked completed; review request scheduled for 5:30 pm or as soon as possible afterwards.' if review_scheduled else 'Job marked completed. Check the customer record for the review request status.')
                    except Exception:
                        app.logger.exception('Invoice sent but job completion could not be recorded')
                        flash('Invoice sent, but the job could not be marked completed automatically. Please check the customer record.')
            return redirect(url_for('document_preview',kind=kind,document_id=document_id))
        mode='edit' if request.method=='POST' and action=='edit' else 'preview'
        return render_template('document_email.html',kind=kind,label=label,document=item,subject=subject,body=body,email=rendered,mode=mode)
