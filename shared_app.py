"""Both CRM views on the existing service, database and automation runner."""
import os
from flask import request, session, redirect, url_for
from unified_app import app, login_required

# The shared deployment keeps the existing dashboard and full CRM as default.
app.config['SIMPLE_CRM_HOME'] = False
app.config['SIMPLE_PACKAGE_ENABLED'] = False
app.config['SIMPLE_SHARED_ENDPOINTS'] = ['full_crm_mode']

@app.before_request
def remember_crm_view():
    if session.get('logged_in') and request.path.startswith('/simple'):
        session['simple_mode'] = True

@app.route('/full')
@login_required
def full_crm_mode():
    session.pop('simple_mode', None)
    return redirect(url_for('dashboard'))

# Pedro's app is enabled only after a distinct password is configured.
if os.environ.get('PEDRO_PASSWORD') or os.environ.get('PEDRO_PASSWORD_HASH'):
    try:
        import hashlib, hmac
        from werkzeug.middleware.dispatcher import DispatcherMiddleware
        from pedro_workspace.app import create_app as create_pedro_app
        root_secret = os.environ.get('CRM_SECRET_KEY')
        if not root_secret:
            raise RuntimeError('Existing CRM secret is not configured')
        pedro_secret = hmac.new(root_secret.encode(), b'pedro-workspace-session-v1', hashlib.sha256).hexdigest()
        pedro_app = create_pedro_app({'SECRET_KEY': pedro_secret, 'DATABASE': '/data/pedro/pedro.sqlite3'})
    except Exception:
        app.logger.exception('Pedro workspace could not be started; the primary CRM remains available')
    else:
        app.wsgi_app = DispatcherMiddleware(app.wsgi_app, {'/pedro': pedro_app})
