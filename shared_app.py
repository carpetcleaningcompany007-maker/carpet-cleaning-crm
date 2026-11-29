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

# Pedro runs as a separate Flask application and database, only when configured.
if os.environ.get('PEDRO_WORKSPACE_ENABLED') == '1':
    from werkzeug.middleware.dispatcher import DispatcherMiddleware
    try:
        from pedro_workspace.app import create_app as create_pedro_app
        pedro_app = create_pedro_app()
    except Exception:
        app.logger.exception('Pedro workspace could not be started; the primary CRM remains available')
    else:
        app.wsgi_app = DispatcherMiddleware(app.wsgi_app, {'/pedro': pedro_app})
