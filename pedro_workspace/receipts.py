"""Private expense records and receipt export for the Appolo workspace."""
import io
import shutil
import tempfile
import time
import zipfile
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from flask import abort, flash, redirect, render_template, request, send_file, url_for
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from werkzeug.utils import secure_filename

CATEGORIES = ('Cleaning products', 'Equipment and repairs', 'Fuel and vehicle',
              'Insurance', 'Marketing and advertising', 'Office and software',
              'Telephone and internet', 'Training', 'Travel and parking', 'Other')
MAX_FILE = 10 * 1024 * 1024
MAX_RECEIPTS = 200 * 1024 * 1024
DISK_RESERVE = 150 * 1024 * 1024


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
        if request.method == 'POST':
            try:
                fields = _clean_form(request.form)
                uploaded = _upload(request.files.get('receipt'))
                if not uploaded: raise ValueError('Choose a photo or PDF of the receipt.')
                with connection() as db:
                    db.execute('BEGIN IMMEDIATE')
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
        where, args = _filters(query, category, start, end)
        with connection() as db:
            rows = [dict(r) for r in db.execute('SELECT id,expense_date,supplier,description,category,amount_pence,original_name FROM expense_receipts WHERE ' + where + ' ORDER BY expense_date DESC,id DESC', args)]
            used_bytes = db.execute('SELECT COALESCE(SUM(length(file_data)),0) FROM expense_receipts').fetchone()[0]
        return render_template('receipts.html', rows=rows, categories=CATEGORIES, query=query, selected_category=category, start=start, end=end, total_pence=sum(r['amount_pence'] for r in rows), used_mb=used_bytes / (1024 * 1024), form_data=request.form if request.method == 'POST' else {})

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
        return render_template('receipt_edit.html', receipt=data, categories=CATEGORIES)

    @app.get('/receipts/<int:receipt_id>/file')
    @login_required
    def receipt_file(receipt_id):
        with connection() as db:
            row = db.execute('SELECT original_name,file_mime,file_data FROM expense_receipts WHERE id=?', (receipt_id,)).fetchone()
        if row is None: abort(404)
        return send_file(io.BytesIO(row['file_data']), mimetype=row['file_mime'], as_attachment=True, download_name=row['original_name'])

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
        where, args = _filters(request.args.get('q', '').strip()[:200], request.args.get('category', ''), request.args.get('start', ''), request.args.get('end', ''))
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
                    for row in rows:
                        filename = f"Receipts/receipt-{row['id']}.{row['file_extension']}"
                        output.writestr(filename, row['file_data'])
                        sheet.append([row['expense_date'], _safe_cell(row['supplier']), _safe_cell(row['category']), _safe_cell(row['description']), row['amount_pence'] / 100, filename])
                        sheet.cell(sheet.max_row, 5).number_format = '£#,##0.00'
                        sheet.cell(sheet.max_row, 6).hyperlink = filename
                        sheet.cell(sheet.max_row, 6).style = 'Hyperlink'
                sheet.auto_filter.ref = f'A1:F{sheet.max_row}'
                spreadsheet = io.BytesIO(); book.save(spreadsheet)
                output.writestr('Expenses.xlsx', spreadsheet.getvalue())
            archive.seek(0)
            response = send_file(archive, mimetype='application/zip', as_attachment=True, download_name='Appolo-receipts-and-expenses.zip')
            response.call_on_close(archive.close)
            return response
        except Exception:
            archive.close()
            raise


def _filters(query, category, start, end):
    filters = ['1=1']; args = []
    if query:
        filters.append('(supplier LIKE ? OR description LIKE ? OR original_name LIKE ?)')
        args.extend(['%' + query + '%'] * 3)
    if category:
        if category not in CATEGORIES: abort(400)
        filters.append('category=?'); args.append(category)
    for value, operator in ((start, '>='), (end, '<=')):
        if value:
            try:
                if date.fromisoformat(value).isoformat() != value: raise ValueError()
            except ValueError: abort(400)
            filters.append('expense_date ' + operator + ' ?'); args.append(value)
    return ' AND '.join(filters), args
