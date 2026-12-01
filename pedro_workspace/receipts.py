"""Private expense records and receipt export for the Appolo workspace."""
import io
import shutil
import tempfile
import time
import zipfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import abort, flash, jsonify, redirect, render_template, request, send_file, url_for
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.utils import secure_filename

CATEGORIES = ('Fuel and vehicle', 'Cleaning products', 'Equipment and repairs',
              'Protective clothing and PPE', 'Insurance', 'Marketing and advertising', 'Office and software',
              'Telephone and internet', 'Training', 'Travel and parking', 'Other')
DESCRIPTION_CHOICES = (
    ('Fuel', 'Fuel and vehicle'),
    ('Cleaning chemicals and materials', 'Cleaning products'),
    ('PPE and protective clothing', 'Protective clothing and PPE'),
    ('Cleaning equipment', 'Equipment and repairs'),
    ('Equipment repairs and servicing', 'Equipment and repairs'),
    ('Vehicle repairs and servicing', 'Fuel and vehicle'),
    ('Vehicle insurance', 'Insurance'),
    ('Parking and tolls', 'Travel and parking'),
    ('Other travel expenses', 'Travel and parking'),
    ('Business insurance', 'Insurance'),
    ('Advertising and marketing', 'Marketing and advertising'),
    ('Office supplies and software', 'Office and software'),
    ('Phone and internet', 'Telephone and internet'),
    ('Training and courses', 'Training'),
    ('Laundry and workwear cleaning', 'Other'),
)
MAX_FILE = 10 * 1024 * 1024
MAX_RECEIPTS = 200 * 1024 * 1024
DISK_RESERVE = 150 * 1024 * 1024
REMINDER_INTERVAL = 14 * 24 * 60 * 60
DEFAULT_CATEGORY = 'Fuel and vehicle'
CATEGORY_LABELS = {'Fuel and vehicle': 'Travel expenses – fuel'}


def backup_reminder_due(db, now=None):
    first = db.execute('SELECT MIN(created_at) FROM expense_receipts').fetchone()[0]
    if first is None: return False
    record = db.execute('SELECT remind_after FROM receipt_backup_reminders WHERE id=1').fetchone()
    due = record[0] if record and record[0] else first + REMINDER_INTERVAL
    return (time.time() if now is None else now) >= due


def _supplier_suggestions(db, category):
    if category not in CATEGORIES: return []
    return [row[0] for row in db.execute('''SELECT supplier FROM expense_receipts WHERE category=? AND trim(supplier)<>''
        GROUP BY supplier COLLATE NOCASE ORDER BY COUNT(*) DESC, MAX(created_at) DESC, supplier COLLATE NOCASE LIMIT 20''', (category,))]


def _duplicate(db, fields):
    expense_date, supplier, _, _, pence = fields
    return db.execute('SELECT id FROM expense_receipts WHERE expense_date=? AND trim(supplier)=? COLLATE NOCASE AND amount_pence=? LIMIT 1', (expense_date, supplier, pence)).fetchone()


def _file_info(data):
    if data.startswith(b'%PDF-'): return ('pdf', 'application/pdf')
    if data.startswith(b'\xff\xd8\xff'): return ('jpg', 'image/jpeg')
    if data.startswith(b'\x89PNG\r\n\x1a\n'): return ('png', 'image/png')
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP': return ('webp', 'image/webp')
    if len(data) >= 12 and data[4:8] == b'ftyp' and data[8:12] in (b'heic', b'heix', b'hevc', b'hevx', b'mif1', b'msf1'):
        return ('heic', 'image/heic')
    return None


def _safe_cell(value):
    value = str(value or '')
    return "'" + value if value.lstrip().startswith(('=', '+', '-', '@', '\t', '\r')) else value


def _clean_form(form):
    expense_date = form.get('expense_date', '').strip()
    try:
        if date.fromisoformat(expense_date).isoformat() != expense_date: raise ValueError()
    except ValueError:
        raise ValueError('Enter a valid receipt date.')
    supplier = form.get('supplier', '').strip()[:200]
    description = form.get('description', '').strip()[:1000]
    if description == '__other__':
        description = form.get('description_other', '').strip()[:1000]
        if not description: raise ValueError('Enter what the receipt was for.')
    category = form.get('category', '')
    if not supplier: raise ValueError('Enter the supplier or business name.')
    if category not in CATEGORIES: raise ValueError('Choose a category.')
    try:
        amount = Decimal(form.get('amount', '').strip())
        if not amount.is_finite() or amount <= 0 or amount > Decimal('10000000') or amount.as_tuple().exponent < -2:
            raise ValueError()
        pence = int(amount * 100)
    except (InvalidOperation, ValueError):
        raise ValueError('Enter a valid amount greater than zero, with up to two decimal places.')
    return expense_date, supplier, description, category, pence


def _upload(file):
    if not file or not file.filename: return None
    raw = file.stream.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE: raise ValueError('Each receipt must be 10 MB or smaller.')
    file_type = _file_info(raw)
    if not file_type: raise ValueError('Upload a PDF, JPEG, PNG, WebP or HEIC receipt.')
    name = secure_filename(file.filename.replace('\\', '/').split('/')[-1])[:200] or 'receipt.' + file_type[0]
    return name, file_type[0], file_type[1], raw


def register_receipts(app, connection, login_required):
    def check_storage(db, data, replaced_size=0):
        used = db.execute('SELECT COALESCE(SUM(length(file_data)),0) FROM expense_receipts').fetchone()[0]
        if used - replaced_size + len(data) > MAX_RECEIPTS:
            raise ValueError('The receipts storage limit is reached. Download the records and contact Paul before adding more.')
        free = shutil.disk_usage(Path(app.config['DATABASE']).resolve().parent).free
        if free < DISK_RESERVE + len(data) * 2:
            raise ValueError('There is not enough storage available to save this receipt safely. Please contact Paul.')

    @app.route('/receipts', methods=['GET', 'POST'])
    @login_required
    def receipts():
        duplicate_warning = False
        if request.method == 'POST':
            try:
                fields = _clean_form(request.form)
                uploaded = _upload(request.files.get('receipt'))
                if not uploaded: raise ValueError('Choose a photo or PDF of the receipt.')
                with connection() as db:
                    db.execute('BEGIN IMMEDIATE')
                    if _duplicate(db, fields) and request.form.get('duplicate_confirmed') != '1':
                        duplicate_warning = True
                        raise ValueError('A receipt with this supplier, date and amount already exists. If this is a different purchase, select the file again and confirm below.')
                    check_storage(db, uploaded[3])
                    db.execute('INSERT INTO expense_receipts(expense_date,supplier,description,category,amount_pence,original_name,file_extension,file_mime,file_data,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)', (*fields, *uploaded, int(time.time())))
                flash('Receipt saved.')
                return redirect(url_for('receipts'))
            except ValueError as exc:
                flash(str(exc))
        query = request.args.get('q', '').strip()[:200]
        category = request.args.get('category', '')
        start = request.args.get('start', '')
        end = request.args.get('end', '')
        supplier = request.args.get('supplier', '').strip()[:200]
        month = request.args.get('month', '')
        tax_year = request.args.get('tax_year', '')
        where, args = _filters(query, category, start, end, supplier, month, tax_year)
        with connection() as db:
            rows = [dict(r) for r in db.execute('SELECT id,expense_date,supplier,description,category,amount_pence,original_name,file_mime FROM expense_receipts WHERE ' + where + ' ORDER BY expense_date DESC,id DESC', args)]
            used_bytes = db.execute('SELECT COALESCE(SUM(length(file_data)),0) FROM expense_receipts').fetchone()[0]
            reminder_due = backup_reminder_due(db)
            suggestions = _supplier_suggestions(db, request.form.get('category', DEFAULT_CATEGORY) if request.method == 'POST' else DEFAULT_CATEGORY)
            suppliers = [r[0] for r in db.execute("SELECT supplier FROM expense_receipts GROUP BY supplier COLLATE NOCASE ORDER BY supplier COLLATE NOCASE")]
        current_date = datetime.now(ZoneInfo('Europe/London')).date()
        today = current_date.isoformat()
        year = current_date.year if (current_date.month, current_date.day) >= (4, 6) else current_date.year - 1
        years = range(year, year - 11, -1)
        form_data = request.form if request.method == 'POST' else {}
        description = form_data.get('description', 'Fuel')
        other_selected = description == '__other__' or (description and description not in dict(DESCRIPTION_CHOICES))
        other_description = form_data.get('description_other', '') if description == '__other__' else (description if other_selected else '')
        return render_template('receipts.html', rows=rows, categories=CATEGORIES, category_labels=CATEGORY_LABELS, description_choices=DESCRIPTION_CHOICES, description=description, other_selected=other_selected, other_description=other_description, default_category=DEFAULT_CATEGORY, today=today, suggestions=suggestions, reminder_due=reminder_due, query=query, selected_category=category, start=start, end=end, supplier=supplier, suppliers=suppliers, month=month, tax_year=tax_year, years=years, duplicate_warning=duplicate_warning, total_pence=sum(r['amount_pence'] for r in rows), used_mb=used_bytes / (1024 * 1024), form_data=form_data)

    @app.get('/receipts/supplier-category')
    @login_required
    def receipt_supplier_category():
        supplier = request.args.get('supplier', '').strip()[:200]
        with connection() as db:
            row = db.execute('SELECT category FROM expense_receipts WHERE trim(supplier)=? COLLATE NOCASE GROUP BY category ORDER BY COUNT(*) DESC, MAX(created_at) DESC LIMIT 1', (supplier,)).fetchone() if supplier else None
        return jsonify(category=row[0] if row else None, label=CATEGORY_LABELS.get(row[0], row[0]) if row else None)

    @app.get('/receipts/duplicates')
    @login_required
    def receipt_duplicates():
        try:
            fields = _clean_form({'expense_date':request.args.get('expense_date',''), 'supplier':request.args.get('supplier',''), 'amount':request.args.get('amount',''), 'category':DEFAULT_CATEGORY})
        except ValueError:
            return jsonify(duplicate=False)
        with connection() as db:
            row = _duplicate(db, fields)
        return jsonify(duplicate=bool(row), receipt_url=url_for('receipt_preview', receipt_id=row[0]) if row else None)

    @app.get('/receipts/suppliers')
    @login_required
    def receipt_suppliers():
        if request.args.get('all') == '1':
            query = request.args.get('q', '').strip()[:200]
            with connection() as db:
                suggestions = [row[0] for row in db.execute("""SELECT trim(supplier) AS name FROM expense_receipts
                    WHERE trim(supplier)<>'' AND instr(lower(supplier),lower(?))>0
                    GROUP BY trim(supplier) COLLATE NOCASE ORDER BY COUNT(*) DESC,MAX(created_at) DESC,name COLLATE NOCASE LIMIT 20""", (query,))]
            return jsonify(suggestions)
        category = request.args.get('category', '')
        if category not in CATEGORIES: abort(400)
        with connection() as db: suggestions = _supplier_suggestions(db, category)
        return jsonify(suggestions)

    @app.post('/receipts/remind-later')
    @login_required
    def receipt_remind_later():
        with connection() as db:
            db.execute('INSERT OR REPLACE INTO receipt_backup_reminders(id,remind_after) VALUES(1,?)', (int(time.time()) + REMINDER_INTERVAL,))
        flash('We will remind you again in two weeks.')
        return redirect(url_for('receipts'))

    @app.route('/receipts/<int:receipt_id>/edit', methods=['GET', 'POST'])
    @login_required
    def edit_receipt(receipt_id):
        with connection() as db:
            row = db.execute('SELECT id,expense_date,supplier,description,category,amount_pence,original_name FROM expense_receipts WHERE id=?', (receipt_id,)).fetchone()
        if row is None: abort(404)
        if request.method == 'POST':
            try:
                fields = _clean_form(request.form)
                uploaded = _upload(request.files.get('receipt'))
                with connection() as db:
                    db.execute('BEGIN IMMEDIATE')
                    if uploaded:
                        replaced_size = db.execute('SELECT length(file_data) FROM expense_receipts WHERE id=?', (receipt_id,)).fetchone()[0]
                        check_storage(db, uploaded[3], replaced_size)
                    db.execute('UPDATE expense_receipts SET expense_date=?,supplier=?,description=?,category=?,amount_pence=? WHERE id=?', (*fields, receipt_id))
                    if uploaded:
                        db.execute('UPDATE expense_receipts SET original_name=?,file_extension=?,file_mime=?,file_data=? WHERE id=?', (*uploaded, receipt_id))
                flash('Receipt updated.')
                return redirect(url_for('receipts'))
            except ValueError as exc: flash(str(exc))
        data = dict(row)
        data['amount'] = f"{data['amount_pence'] / 100:.2f}"
        if request.method == 'POST': data.update(request.form)
        return render_template('receipt_edit.html', receipt=data, categories=CATEGORIES, category_labels=CATEGORY_LABELS)

    @app.get('/receipts/<int:receipt_id>/file')
    @login_required
    def receipt_file(receipt_id):
        with connection() as db:
            row = db.execute('SELECT original_name,file_mime,file_data FROM expense_receipts WHERE id=?', (receipt_id,)).fetchone()
        if row is None: abort(404)
        return send_file(io.BytesIO(row['file_data']), mimetype=row['file_mime'], as_attachment=True, download_name=row['original_name'])

    @app.get('/receipts/<int:receipt_id>/preview')
    @login_required
    def receipt_preview(receipt_id):
        with connection() as db:
            row = db.execute('SELECT original_name,file_mime,file_data FROM expense_receipts WHERE id=?', (receipt_id,)).fetchone()
        if row is None: abort(404)
        return send_file(io.BytesIO(row['file_data']), mimetype=row['file_mime'], as_attachment=row['file_mime']=='image/heic', download_name=row['original_name'])

    @app.get('/receipts/<int:receipt_id>/thumbnail')
    @login_required
    def receipt_thumbnail(receipt_id):
        with connection() as db:
            row = db.execute('SELECT file_mime,file_data FROM expense_receipts WHERE id=?', (receipt_id,)).fetchone()
        if row is None or row['file_mime'] not in ('image/jpeg','image/png','image/webp'): abort(404)
        try:
            with Image.open(io.BytesIO(row['file_data'])) as photo:
                if photo.width * photo.height > 30000000: abort(404)
                photo = ImageOps.exif_transpose(photo)
                photo.thumbnail((240, 240))
                output=io.BytesIO(); photo.convert('RGB').save(output, 'JPEG', quality=76)
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError): abort(404)
        output.seek(0)
        return send_file(output, mimetype='image/jpeg')

    @app.route('/receipts/<int:receipt_id>/delete', methods=['GET', 'POST'])
    @login_required
    def delete_receipt(receipt_id):
        with connection() as db:
            row = db.execute('SELECT id,expense_date,supplier,amount_pence FROM expense_receipts WHERE id=?', (receipt_id,)).fetchone()
            if row is None: abort(404)
            if request.method == 'POST':
                db.execute('DELETE FROM expense_receipts WHERE id=?', (receipt_id,))
                flash('Receipt removed.')
                return redirect(url_for('receipts'))
        return render_template('receipt_delete.html', receipt=dict(row))

    @app.get('/receipts/export')
    @login_required
    def export_receipts():
        query=request.args.get('q', '').strip()[:200]; category=request.args.get('category', ''); start=request.args.get('start', ''); end=request.args.get('end', '')
        supplier=request.args.get('supplier', '').strip()[:200]; month=request.args.get('month', ''); tax_year=request.args.get('tax_year', '')
        where, args = _filters(query, category, start, end, supplier, month, tax_year)
        archive = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode='w+b')
        book = Workbook(); sheet = book.active; sheet.title = 'Expenses'
        sheet.append(['Date', 'Supplier', 'Category', 'Description', 'Amount (£)', 'Receipt file'])
        sheet.freeze_panes = 'A2'; sheet.auto_filter.ref = 'A1:F1'
        for cell in sheet[1]: cell.font = Font(bold=True, color='FFFFFF'); cell.fill = PatternFill('solid', fgColor='17304D')
        for col, width in {'A': 15, 'B': 28, 'C': 25, 'D': 45, 'E': 16, 'F': 42}.items(): sheet.column_dimensions[col].width = width
        try:
            with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, allowZip64=True) as output:
                with connection() as db:
                    rows = db.execute('SELECT id,expense_date,supplier,category,description,amount_pence,file_extension,file_data FROM expense_receipts WHERE ' + where + ' ORDER BY expense_date,id', args)
                    count=0
                    for row in rows:
                        count+=1
                        filename = f"Receipts/receipt-{row['id']}.{row['file_extension']}"
                        output.writestr(filename, row['file_data'])
                        sheet.append([row['expense_date'], _safe_cell(row['supplier']), _safe_cell(CATEGORY_LABELS.get(row['category'], row['category'])), _safe_cell(row['description']), row['amount_pence'] / 100, filename])
                        sheet.cell(sheet.max_row, 5).number_format = '£#,##0.00'
                        sheet.cell(sheet.max_row, 6).hyperlink = filename
                        sheet.cell(sheet.max_row, 6).style = 'Hyperlink'
                sheet.auto_filter.ref = f'A1:F{sheet.max_row}'
                spreadsheet = io.BytesIO(); book.save(spreadsheet)
                output.writestr('Expenses.xlsx', spreadsheet.getvalue())
            archive.seek(0)
            if count and not any((query,category,start,end,supplier,month,tax_year)):
                with connection() as db:
                    db.execute('INSERT OR REPLACE INTO receipt_backup_reminders(id,remind_after) VALUES(1,?)', (int(time.time()) + REMINDER_INTERVAL,))
            response = send_file(archive, mimetype='application/zip', as_attachment=True, download_name='Appolo-receipts-and-expenses.zip')
            response.call_on_close(archive.close)
            return response
        except Exception:
            archive.close()
            raise


def _filters(query, category, start, end, supplier='', month='', tax_year=''):
    filters = ['1=1']; args = []
    if query:
        filters.append('(supplier LIKE ? OR description LIKE ? OR original_name LIKE ?)')
        args.extend(['%' + query + '%'] * 3)
    if category:
        if category not in CATEGORIES: abort(400)
        filters.append('category=?'); args.append(category)
    if supplier:
        filters.append('trim(supplier)=? COLLATE NOCASE'); args.append(supplier)
    if month:
        try:
            if len(month) != 7 or date.fromisoformat(month + '-01').strftime('%Y-%m') != month: raise ValueError()
        except ValueError: abort(400)
        filters.append('substr(expense_date,1,7)=?'); args.append(month)
    if tax_year:
        if len(tax_year) != 4 or not tax_year.isascii() or not tax_year.isdigit() or not 1900 <= int(tax_year) <= 9998: abort(400)
        filters.append('expense_date>=? AND expense_date<=?'); args.extend([tax_year + '-04-06', str(int(tax_year)+1) + '-04-05'])
    for value, operator in ((start, '>='), (end, '<=')):
        if value:
            try:
                if date.fromisoformat(value).isoformat() != value: raise ValueError()
            except ValueError: abort(400)
            filters.append('expense_date ' + operator + ' ?'); args.append(value)
    return ' AND '.join(filters), args
