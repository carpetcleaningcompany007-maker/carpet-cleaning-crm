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
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
from pathlib import Path


def register_documents(app, connection, login_required, send_message, email_html):
    def kind_label(kind):
        if kind not in ('quote','invoice'): abort(404)
        return 'Quote' if kind=='quote' else 'Invoice'

    @app.get('/documents/<kind>')
    @login_required
    def documents(kind):
        label=kind_label(kind)
        with connection() as db:
            rows=[dict(r) for r in db.execute('SELECT d.*,c.name FROM documents d JOIN customers c ON c.id=d.customer_id WHERE d.kind=? ORDER BY d.id DESC',(kind,))]
        return render_template('documents.html',kind=kind,label=label,rows=rows)

    @app.route('/documents/<kind>/new',methods=['GET','POST'])
    @app.route('/documents/<kind>/<int:document_id>/edit',methods=['GET','POST'])
    @login_required
    def document_edit(kind,document_id=None):
        label=kind_label(kind)
        with connection() as db:
            customers=[dict(r) for r in db.execute('SELECT id,name,email FROM customers ORDER BY name COLLATE NOCASE')]
            current=db.execute('SELECT * FROM documents WHERE id=? AND kind=?',(document_id,kind)).fetchone() if document_id else None
            if document_id and not current: abort(404)
            if current and current['status'] != 'Draft' and request.method=='POST':
                flash('This document was already sent or is being processed. Create a new draft for changes.'); return redirect(url_for('document_preview',kind=kind,document_id=document_id))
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
                        db.execute('UPDATE documents SET customer_id=?,document_date=?,due_date=?,reference=?,address=?,notes=?,lines_json=?,total_pence=? WHERE id=? AND kind=?',values+(document_id,kind))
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
            row=db.execute('SELECT d.*,c.name,c.email,c.phone FROM documents d JOIN customers c ON c.id=d.customer_id WHERE d.id=? AND d.kind=?',(document_id,kind)).fetchone()
        if not row: abort(404)
        item=dict(row); item['lines']=json.loads(item['lines_json'])
        return render_template('document_preview.html',kind=kind,label=label,document=item)

    def find_document(db,kind,document_id):
        row=db.execute('SELECT d.*,c.name,c.email,c.phone FROM documents d JOIN customers c ON c.id=d.customer_id WHERE d.id=? AND d.kind=?',(document_id,kind)).fetchone()
        if not row: abort(404)
        item=dict(row);item['lines']=json.loads(item['lines_json']);return item

    def make_pdf(item,kind,business):
        label=kind_label(kind); stream=io.BytesIO()
        styles=getSampleStyleSheet(); normal=styles['BodyText']
        normal.fontName='Helvetica'; normal.fontSize=9; normal.leading=14; normal.textColor=colors.HexColor('#263548')
        def para(value): return Paragraph(escape(str(value or '')).replace('\n','<br/>'),normal)
        def bold(value): return Paragraph('<b>'+escape(str(value or ''))+'</b>',normal)
        centered=styles['BodyText'].clone('CenteredPrice'); centered.alignment=TA_CENTER
        def middle(value, strong=False):
            text=escape(str(value or ''))
            return Paragraph('<b>'+text+'</b>' if strong else text,centered)
        def field(name,value): return [bold(name),para(value),Spacer(1,3*mm)]
        number=('Q' if kind=='quote' else 'INV')+'-'+str(item['id']).zfill(4)
        title=styles['Title'];title.fontName='Helvetica';title.fontSize=24;title.leading=28;title.alignment=0;title.textColor=colors.HexColor('#1d2b3e')
        left=[Paragraph(label.upper(),title),Spacer(1,3*mm),bold(item['name']),para(item['address'])]
        meta=field(label+' date',item['document_date'])+field(label+' number',number)
        if item['due_date']: meta+=field('Due date',item['due_date'])
        if item['reference']: meta+=field('Reference',item['reference'])
        logo=Image(str(Path(__file__).parent/'static'/'appolo-skyline-logo.png'),width=25*mm,height=26.7*mm,mask='auto')
        details=[logo,Spacer(1,2*mm),bold(business['business_name']),para('\n'.join(x for x in (business['address'],business['phone'],business['business_email'],business['website']) if x))]
        story=[Table([[left,meta,details]],colWidths=[65*mm,52*mm,58*mm],style=TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),8)])),Spacer(1,12*mm)]
        rows=[[bold('Description'),middle('Qty',True),middle('Unit price',True),middle('Total',True)]]
        for line in item['lines']:
            rows.append([para(line['description']),middle(line['quantity']),middle('£%.2f'%(line['unit_pence']/100)),middle('£%.2f'%(line['total_pence']/100))])
        table=Table(rows,colWidths=[90*mm,17*mm,34*mm,34*mm],repeatRows=1)
        table.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('LINEBELOW',(0,0),(-1,0),0.8,colors.HexColor('#2c3846')),('LINEBELOW',(0,1),(-1,-1),0.3,colors.HexColor('#d8dde2')),('TOPPADDING',(0,0),(-1,-1),9),('BOTTOMPADDING',(0,0),(-1,-1),9)]));story.append(table)
        total_table=Table([[bold('TOTAL GBP'),bold('£%.2f'%(item['total_pence']/100))]],colWidths=[40*mm,35*mm],hAlign='RIGHT',style=TableStyle([('LINEABOVE',(0,0),(-1,0),0.8,colors.HexColor('#2c3846')),('TOPPADDING',(0,0),(-1,-1),10),('BOTTOMPADDING',(0,0),(-1,-1),10)]))
        story.extend([Spacer(1,5*mm),total_table,Spacer(1,5*mm)])
        if item['notes']: story.extend([bold('Notes'),Spacer(1,2*mm),para(item['notes']),Spacer(1,5*mm)])
        if kind=='invoice' and item['reference']!='SAMPLE ONLY — NO PAYMENT DUE' and all(business.get(k) for k in ('bank_account_name','bank_sort_code','bank_account_number')):
            story.extend([bold('How to pay'),Spacer(1,2*mm),para('Bank transfer\nAccount name: '+business['bank_account_name']+'\nSort code: '+business['bank_sort_code']+'\nAccount number: '+business['bank_account_number']+'\nReference: '+number),Spacer(1,5*mm)])
        story.append(para('No VAT has been added.'))
        SimpleDocTemplate(stream,pagesize=A4,leftMargin=17*mm,rightMargin=17*mm,topMargin=20*mm,bottomMargin=18*mm).build(story)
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
        logo='https://carpet-cleaning-crm.onrender.com/pedro/static/appolo-skyline-logo.png'
        return f'''<!doctype html><html><body style="margin:0;background:#f2f3f4;font-family:Arial,sans-serif;color:#1c2d42;padding:20px 12px"><div style="max-width:600px;margin:auto;background:white;border-radius:8px;overflow:hidden"><div style="background:#0b2d54;text-align:center;padding:16px"><img src="{logo}" alt="{esc(business['business_name'])}" style="width:105px;height:auto"></div><div style="padding:28px"><div style="text-align:center"><p style="margin:0;color:#556275;font-size:14px">{esc(business['business_name'])}</p><p style="margin:10px 0 0;font-size:30px;font-weight:bold">£{item['total_pence']/100:.2f} <span style="font-size:14px;font-weight:normal">GBP</span></p>{due}<p style="margin:8px 0 26px;color:#596579">Invoice #: {number}</p></div>{blocks}<p style="color:#596579;font-size:13px">Your invoice PDF is attached to this email.</p><table style="border-collapse:collapse;width:100%;font-size:14px"><tr style="border-bottom:1px solid #8c9bab"><th style="padding:10px 0;text-align:left">Description</th><th style="padding:10px 0;text-align:center">Amount</th></tr>{rows}<tr><td style="padding:14px 0;font-weight:bold">Total</td><td style="padding:14px 0;font-weight:bold;text-align:center">£{item['total_pence']/100:.2f}</td></tr></table></div></div></body></html>'''

    @app.get('/documents/<kind>/<int:document_id>/pdf')
    @login_required
    def document_pdf(kind,document_id):
        kind_label(kind)
        with connection() as db:
            item=find_document(db,kind,document_id);business=dict(db.execute('SELECT * FROM business_settings WHERE id=1').fetchone())
        pdf=item['pdf_snapshot'] or make_pdf(item,kind,business)
        return send_file(io.BytesIO(pdf),mimetype='application/pdf',download_name=f'{kind}-{document_id}.pdf',as_attachment=False)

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
                claim=db.execute("UPDATE documents SET status='Sending',pdf_snapshot=?,sent_recipient=?,sent_subject=?,sent_body=?,sent_html=? WHERE id=? AND kind=? AND status='Draft'",(pdf,item['email'],subject,body,rendered,document_id,kind))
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
            return redirect(url_for('document_preview',kind=kind,document_id=document_id))
        mode='preview' if request.method=='POST' and action=='preview' else 'edit'
        return render_template('document_email.html',kind=kind,label=label,document=item,subject=subject,body=body,email=rendered,mode=mode)
