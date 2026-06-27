import os
import uuid
from functools import wraps
from flask import (Flask, render_template, request, redirect,
                   url_for, session, flash, g)
from markupsafe import Markup
from werkzeug.security import check_password_hash
import db as database

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'swdms-secret-2026')

# ── DB ────────────────────────────────────────────────────────────────────────

def get_db():
    if 'db' not in g:
        g.db = database.get_db()
    return g.db


@app.teardown_appcontext
def close_db(_):
    db = g.pop('db', None)
    if db:
        db.close()

# ── Template helpers ──────────────────────────────────────────────────────────

_BADGE = {
    'Pending':     'badge-pending',
    'Assigned':    'badge-assigned',
    'In Progress': 'badge-progress',
    'Validated':   'badge-validated',
    'Packed':      'badge-packed',
    'In Transit':  'badge-transit',
    'Delivered':   'badge-delivered',
    'Completed':   'badge-completed',
}


@app.template_filter('badge')
def badge_filter(status):
    cls = _BADGE.get(status, 'badge-pending')
    return Markup(f'<span class="badge {cls}">{status}</span>')

# ── Auth helpers ──────────────────────────────────────────────────────────────

def login_required(f):
    @wraps(f)
    def wrapped(*a, **kw):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        return f(*a, **kw)
    return wrapped


def role_required(*roles):
    def decorator(f):
        @wraps(f)
        def wrapped(*a, **kw):
            if 'user_id' not in session:
                return redirect(url_for('login'))
            if session.get('role') not in roles:
                flash('Access denied.', 'error')
                return redirect(url_for('index'))
            return f(*a, **kw)
        return wrapped
    return decorator


def get_notifs(user_id, db):
    return db.execute(
        'SELECT * FROM notifications WHERE user_id = ? AND is_read = 0 '
        'ORDER BY created_at DESC LIMIT 5',
        [user_id],
    ).fetchall()

# ── Index / Auth ──────────────────────────────────────────────────────────────

@app.route('/')
def index():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    dest = {
        'customer': 'customer_products',
        'manager':  'manager_dashboard',
        'worker':   'worker_tasks',
        'driver':   'driver_deliveries',
    }.get(session['role'], 'login')
    return redirect(url_for(dest))


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email    = request.form.get('email', '').strip()
        password = request.form.get('password', '')
        db   = get_db()
        user = db.execute('SELECT * FROM users WHERE email = ?', [email]).fetchone()
        if user and check_password_hash(user['password'], password):
            session.clear()
            session['user_id'] = user['id']
            session['name']    = user['name']
            session['role']    = user['role']
            return redirect(url_for('index'))
        flash('Invalid email or password.', 'error')
    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

# ── Customer ──────────────────────────────────────────────────────────────────

@app.route('/customer/products')
@role_required('customer')
def customer_products():
    db       = get_db()
    category = request.args.get('category', '')
    if category:
        products = db.execute(
            'SELECT * FROM products WHERE category = ? ORDER BY name', [category]
        ).fetchall()
    else:
        products = db.execute(
            'SELECT * FROM products ORDER BY category, name'
        ).fetchall()
    categories = [r['category'] for r in db.execute(
        'SELECT DISTINCT category FROM products ORDER BY category'
    ).fetchall()]
    cart = session.get('cart', {})
    return render_template('customer/products.html',
        products=products, categories=categories,
        selected_category=category, cart=cart,
        notifs=get_notifs(session['user_id'], db))


@app.route('/customer/cart/add', methods=['POST'])
@role_required('customer')
def customer_add_to_cart():
    pid  = str(request.form.get('product_id'))
    qty  = max(1, int(request.form.get('quantity', 1)))
    cart = session.get('cart', {})
    cart[pid] = cart.get(pid, 0) + qty
    session['cart'] = cart
    flash('Item added to cart.', 'success')
    return redirect(url_for('customer_products',
                            category=request.form.get('category', '')))


@app.route('/customer/cart/remove', methods=['POST'])
@role_required('customer')
def customer_remove_from_cart():
    pid  = str(request.form.get('product_id'))
    cart = session.get('cart', {})
    cart.pop(pid, None)
    session['cart'] = cart
    return redirect(url_for('customer_checkout'))


@app.route('/customer/checkout', methods=['GET', 'POST'])
@role_required('customer')
def customer_checkout():
    db   = get_db()
    cart = session.get('cart', {})

    if request.method == 'POST':
        addr = request.form.get('shipping_address', '').strip()
        if not cart:
            flash('Your cart is empty.', 'error')
            return redirect(url_for('customer_products'))
        if not addr:
            flash('Shipping address is required.', 'error')
            return redirect(url_for('customer_checkout'))

        total = 0
        items = []
        for pid, qty in cart.items():
            p = db.execute('SELECT * FROM products WHERE id = ?', [int(pid)]).fetchone()
            if p:
                if p['stock'] < qty:
                    flash(f'Not enough stock for {p["name"]}.', 'error')
                    return redirect(url_for('customer_checkout'))
                total += p['price'] * qty
                items.append((p, qty))

        cur = db.execute(
            'INSERT INTO orders (customer_id, shipping_address, total_amount) VALUES (?, ?, ?)',
            [session['user_id'], addr, total],
        )
        order_id = cur.lastrowid
        for p, qty in items:
            db.execute(
                'INSERT INTO order_items (order_id, product_id, quantity, unit_price) VALUES (?, ?, ?, ?)',
                [order_id, p['id'], qty, p['price']],
            )
            db.execute('UPDATE products SET stock = stock - ? WHERE id = ?', [qty, p['id']])
        db.execute('INSERT INTO pick_tasks (order_id) VALUES (?)', [order_id])
        db.commit()
        session['cart'] = {}
        flash(f'Order #{order_id} placed!', 'success')
        return redirect(url_for('customer_orders'))

    cart_items, total = [], 0
    for pid, qty in cart.items():
        p = db.execute('SELECT * FROM products WHERE id = ?', [int(pid)]).fetchone()
        if p:
            sub   = p['price'] * qty
            total += sub
            cart_items.append({'product': p, 'qty': qty, 'subtotal': sub})
    return render_template('customer/checkout.html',
        cart_items=cart_items, total=total,
        notifs=get_notifs(session['user_id'], db))


@app.route('/customer/orders')
@role_required('customer')
def customer_orders():
    db = get_db()
    orders = db.execute('''
        SELECT o.*,
            (SELECT COUNT(*) FROM order_items WHERE order_id = o.id) AS item_count
        FROM orders o WHERE o.customer_id = ?
        ORDER BY o.created_at DESC
    ''', [session['user_id']]).fetchall()
    return render_template('customer/orders.html', orders=orders,
        notifs=get_notifs(session['user_id'], db))

# ── Manager ───────────────────────────────────────────────────────────────────

@app.route('/manager/dashboard')
@role_required('manager')
def manager_dashboard():
    db = get_db()
    stats = {
        'pending_orders':    db.execute("SELECT COUNT(*) FROM orders WHERE status='Pending'").fetchone()[0],
        'active_tasks':      db.execute("SELECT COUNT(*) FROM pick_tasks WHERE status IN ('Assigned','In Progress')").fetchone()[0],
        'pending_shipments': db.execute("SELECT COUNT(*) FROM shipments WHERE status='Pending'").fetchone()[0],
        'total_products':    db.execute('SELECT COUNT(*) FROM products').fetchone()[0],
        'low_stock':         db.execute('SELECT COUNT(*) FROM products WHERE stock < 5').fetchone()[0],
    }
    recent = db.execute('''
        SELECT o.*, u.name AS customer_name FROM orders o
        JOIN users u ON o.customer_id = u.id
        ORDER BY o.created_at DESC LIMIT 5
    ''').fetchall()
    return render_template('manager/dashboard.html', stats=stats, recent=recent,
        notifs=get_notifs(session['user_id'], db))


@app.route('/manager/orders')
@role_required('manager')
def manager_orders():
    db = get_db()
    orders = db.execute('''
        SELECT o.*, u.name AS customer_name,
            (SELECT COUNT(*) FROM order_items WHERE order_id = o.id) AS item_count,
            (SELECT id FROM pick_tasks WHERE order_id = o.id LIMIT 1) AS task_id
        FROM orders o JOIN users u ON o.customer_id = u.id
        ORDER BY o.created_at DESC
    ''').fetchall()
    return render_template('manager/orders.html', orders=orders,
        notifs=get_notifs(session['user_id'], db))


@app.route('/manager/orders/<int:order_id>/validate', methods=['POST'])
@role_required('manager')
def manager_validate_order(order_id):
    db    = get_db()
    order = db.execute('SELECT * FROM orders WHERE id = ?', [order_id]).fetchone()
    if not order:
        flash('Order not found.', 'error')
        return redirect(url_for('manager_orders'))

    required = {r['barcode'] for r in db.execute('''
        SELECT p.barcode FROM order_items oi
        JOIN products p ON oi.product_id = p.id WHERE oi.order_id = ?
    ''', [order_id]).fetchall()}

    scanned = {r['barcode'] for r in db.execute('''
        SELECT bs.barcode FROM barcode_scans bs
        JOIN pick_tasks pt ON bs.pick_task_id = pt.id
        WHERE pt.order_id = ? AND bs.is_valid = 1
    ''', [order_id]).fetchall()}

    missing = required - scanned
    if missing:
        flash(f'Validation failed: {len(missing)} item(s) not yet scanned.', 'error')
        return redirect(url_for('manager_orders'))

    tracking = f'TRK-{uuid.uuid4().hex[:8].upper()}'
    db.execute("UPDATE orders SET status = 'Validated' WHERE id = ?", [order_id])
    db.execute('''
        INSERT INTO shipments (order_id, status, tracking_number, delivery_address)
        VALUES (?, 'Pending', ?, ?)
    ''', [order_id, tracking, order['shipping_address']])
    db.commit()
    flash(f'Order #{order_id} validated. Shipment created — tracking: {tracking}.', 'success')
    return redirect(url_for('manager_orders'))


@app.route('/manager/orders/<int:order_id>/status', methods=['POST'])
@role_required('manager')
def manager_order_status(order_id):
    status = request.form.get('status')
    db = get_db()
    db.execute('UPDATE orders SET status = ? WHERE id = ?', [status, order_id])
    db.commit()
    flash(f'Order #{order_id} → {status}.', 'success')
    return redirect(url_for('manager_orders'))


@app.route('/manager/tasks')
@role_required('manager')
def manager_tasks():
    db = get_db()
    tasks = db.execute('''
        SELECT pt.*, u.name AS worker_name,
            (SELECT COUNT(*) FROM order_items WHERE order_id = pt.order_id) AS item_count
        FROM pick_tasks pt
        LEFT JOIN users u ON pt.worker_id = u.id
        ORDER BY pt.created_at DESC
    ''').fetchall()
    workers = db.execute('''
        SELECT u.id, u.name,
            (SELECT COUNT(*) FROM pick_tasks
             WHERE worker_id = u.id AND status IN ('Assigned','In Progress')) AS active
        FROM users u WHERE u.role = 'worker'
    ''').fetchall()
    return render_template('manager/tasks.html', tasks=tasks, workers=workers,
        notifs=get_notifs(session['user_id'], db))


@app.route('/manager/tasks/<int:task_id>/assign', methods=['POST'])
@role_required('manager')
def manager_assign_task(task_id):
    worker_id = request.form.get('worker_id')
    if not worker_id:
        flash('Select a worker.', 'error')
        return redirect(url_for('manager_tasks'))
    db   = get_db()
    task = db.execute('SELECT * FROM pick_tasks WHERE id = ?', [task_id]).fetchone()
    if not task:
        flash('Task not found.', 'error')
        return redirect(url_for('manager_tasks'))
    db.execute('''
        UPDATE pick_tasks SET worker_id = ?, status = 'Assigned',
        assigned_at = CURRENT_TIMESTAMP WHERE id = ?
    ''', [worker_id, task_id])
    db.execute(
        'INSERT INTO notifications (user_id, message, type) VALUES (?, ?, ?)',
        [worker_id,
         f'New picking task #{task_id} assigned for order #{task["order_id"]}',
         'picking_task'],
    )
    db.commit()
    flash(f'Task #{task_id} assigned.', 'success')
    return redirect(url_for('manager_tasks'))


@app.route('/manager/deliveries')
@role_required('manager')
def manager_deliveries():
    db = get_db()
    shipments = db.execute('''
        SELECT s.*, o.shipping_address, o.status AS order_status,
            d.name AS driver_name
        FROM shipments s
        JOIN orders o ON s.order_id = o.id
        LEFT JOIN users d ON s.driver_id = d.id
        ORDER BY s.created_at DESC
    ''').fetchall()
    drivers = db.execute('''
        SELECT u.id, u.name,
            (SELECT COUNT(*) FROM shipments
             WHERE driver_id = u.id AND status = 'In Transit') AS active
        FROM users u WHERE u.role = 'driver'
    ''').fetchall()
    return render_template('manager/deliveries.html', shipments=shipments, drivers=drivers,
        notifs=get_notifs(session['user_id'], db))


@app.route('/manager/deliveries/<int:shipment_id>/assign-driver', methods=['POST'])
@role_required('manager')
def manager_assign_driver(shipment_id):
    driver_id = request.form.get('driver_id')
    if not driver_id:
        flash('Select a driver.', 'error')
        return redirect(url_for('manager_deliveries'))
    db = get_db()
    db.execute('''
        UPDATE shipments SET driver_id = ?, status = 'In Transit',
        dispatched_at = CURRENT_TIMESTAMP WHERE id = ?
    ''', [driver_id, shipment_id])
    db.execute(
        'INSERT INTO notifications (user_id, message, type) VALUES (?, ?, ?)',
        [driver_id, f'New delivery assigned: shipment #{shipment_id}', 'delivery_assignment'],
    )
    db.commit()
    flash(f'Driver assigned to shipment #{shipment_id}.', 'success')
    return redirect(url_for('manager_deliveries'))


@app.route('/manager/deliveries/<int:shipment_id>/generate-label', methods=['POST'])
@role_required('manager')
def manager_generate_label(shipment_id):
    db       = get_db()
    shipment = db.execute('SELECT * FROM shipments WHERE id = ?', [shipment_id]).fetchone()
    if not shipment:
        flash('Shipment not found.', 'error')
        return redirect(url_for('manager_deliveries'))
    label = f'/labels/{shipment["tracking_number"]}.pdf'
    db.execute('UPDATE shipments SET shipping_label_url = ? WHERE id = ?', [label, shipment_id])
    db.execute("UPDATE orders SET status = 'Packed' WHERE id = ?", [shipment['order_id']])
    db.commit()
    flash(f'Label generated — tracking: {shipment["tracking_number"]}.', 'success')
    return redirect(url_for('manager_deliveries'))


@app.route('/manager/shipments', methods=['GET', 'POST'])
@role_required('manager')
def manager_shipments():
    db = get_db()
    if request.method == 'POST':
        supplier   = request.form.get('supplier_name', '').strip() or 'Unknown'
        product_id = request.form.get('product_id')
        quantity   = request.form.get('quantity')
        if not product_id or not quantity:
            flash('Product and quantity are required.', 'error')
        else:
            db.execute(
                'INSERT INTO incoming_shipments (supplier_name, product_id, quantity, registered_by) VALUES (?, ?, ?, ?)',
                [supplier, int(product_id), int(quantity), session['user_id']],
            )
            db.execute('UPDATE products SET stock = stock + ? WHERE id = ?',
                       [int(quantity), int(product_id)])
            db.commit()
            flash('Incoming shipment registered.', 'success')
        return redirect(url_for('manager_shipments'))

    products = db.execute('SELECT * FROM products ORDER BY category, name').fetchall()
    incoming = db.execute('''
        SELECT ins.*, p.name AS product_name, u.name AS by_name
        FROM incoming_shipments ins
        JOIN products p ON ins.product_id = p.id
        LEFT JOIN users u ON ins.registered_by = u.id
        ORDER BY ins.received_at DESC LIMIT 20
    ''').fetchall()
    return render_template('manager/shipments.html', products=products, incoming=incoming,
        notifs=get_notifs(session['user_id'], db))

# ── Worker ────────────────────────────────────────────────────────────────────

@app.route('/worker/tasks')
@role_required('worker')
def worker_tasks():
    db = get_db()
    tasks = db.execute('''
        SELECT pt.*,
            (SELECT COUNT(*) FROM order_items WHERE order_id = pt.order_id) AS item_count,
            o.shipping_address
        FROM pick_tasks pt JOIN orders o ON pt.order_id = o.id
        WHERE pt.worker_id = ?
        ORDER BY pt.assigned_at DESC
    ''', [session['user_id']]).fetchall()
    return render_template('worker/tasks.html', tasks=tasks,
        notifs=get_notifs(session['user_id'], db))


@app.route('/worker/tasks/<int:task_id>/scan', methods=['GET', 'POST'])
@role_required('worker')
def worker_scan(task_id):
    db   = get_db()
    task = db.execute('''
        SELECT pt.*, o.shipping_address FROM pick_tasks pt
        JOIN orders o ON pt.order_id = o.id
        WHERE pt.id = ? AND pt.worker_id = ?
    ''', [task_id, session['user_id']]).fetchone()
    if not task:
        flash('Task not found.', 'error')
        return redirect(url_for('worker_tasks'))

    if request.method == 'POST':
        barcode = request.form.get('barcode', '').strip()
        if not barcode:
            flash('Enter a barcode.', 'error')
            return redirect(url_for('worker_scan', task_id=task_id))

        product    = db.execute('SELECT * FROM products WHERE barcode = ?', [barcode]).fetchone()
        is_valid   = 0
        product_id = None
        if product:
            in_order = db.execute(
                'SELECT 1 FROM order_items WHERE order_id = ? AND product_id = ?',
                [task['order_id'], product['id']],
            ).fetchone()
            if in_order:
                is_valid   = 1
                product_id = product['id']

        db.execute(
            'INSERT INTO barcode_scans (pick_task_id, product_id, barcode, is_valid) VALUES (?, ?, ?, ?)',
            [task_id, product_id, barcode, is_valid],
        )

        if task['status'] == 'Assigned':
            db.execute("UPDATE pick_tasks SET status = 'In Progress' WHERE id = ?", [task_id])

        # Check completion
        required = {r['barcode'] for r in db.execute('''
            SELECT p.barcode FROM order_items oi
            JOIN products p ON oi.product_id = p.id WHERE oi.order_id = ?
        ''', [task['order_id']]).fetchall()}
        scanned = {r['barcode'] for r in db.execute(
            'SELECT barcode FROM barcode_scans WHERE pick_task_id = ? AND is_valid = 1',
            [task_id],
        ).fetchall()}
        if required and required.issubset(scanned):
            db.execute('''
                UPDATE pick_tasks SET status = 'Completed',
                completed_at = CURRENT_TIMESTAMP WHERE id = ?
            ''', [task_id])

        db.commit()
        flash(f'{"Valid" if is_valid else "Invalid"} scan: {barcode}.', 'success' if is_valid else 'error')
        return redirect(url_for('worker_scan', task_id=task_id))

    order_items = db.execute('''
        SELECT oi.*, p.name, p.barcode, p.category, p.size, p.color,
            CASE p.category
                WHEN 'Shirts'  THEN 'Zone A'
                WHEN 'Pants'   THEN 'Zone B'
                WHEN 'Dresses' THEN 'Zone C'
                WHEN 'Shoes'   THEN 'Zone D'
                WHEN 'Jackets' THEN 'Zone E'
                ELSE 'Zone F'
            END AS warehouse_zone
        FROM order_items oi JOIN products p ON oi.product_id = p.id
        WHERE oi.order_id = ? ORDER BY p.category
    ''', [task['order_id']]).fetchall()

    scanned = {r['barcode'] for r in db.execute(
        'SELECT barcode FROM barcode_scans WHERE pick_task_id = ? AND is_valid = 1',
        [task_id],
    ).fetchall()}

    history = db.execute('''
        SELECT bs.*, p.name AS product_name FROM barcode_scans bs
        LEFT JOIN products p ON bs.product_id = p.id
        WHERE bs.pick_task_id = ? ORDER BY bs.scanned_at DESC LIMIT 10
    ''', [task_id]).fetchall()

    return render_template('worker/scan.html',
        task=task, order_items=order_items,
        scanned=scanned, history=history,
        notifs=get_notifs(session['user_id'], db))


@app.route('/worker/warehouse')
@role_required('worker')
def worker_warehouse():
    db = get_db()
    zones = db.execute('''
        SELECT category, COUNT(*) AS item_types, SUM(stock) AS total_stock,
            CASE category
                WHEN 'Shirts'  THEN 'Zone A'
                WHEN 'Pants'   THEN 'Zone B'
                WHEN 'Dresses' THEN 'Zone C'
                WHEN 'Shoes'   THEN 'Zone D'
                WHEN 'Jackets' THEN 'Zone E'
                ELSE 'Zone F'
            END AS zone
        FROM products GROUP BY category ORDER BY category
    ''').fetchall()
    products = db.execute('SELECT * FROM products ORDER BY category, name').fetchall()
    return render_template('worker/warehouse.html', zones=zones, products=products,
        notifs=get_notifs(session['user_id'], db))

# ── Driver ────────────────────────────────────────────────────────────────────

@app.route('/driver/deliveries')
@role_required('driver')
def driver_deliveries():
    db = get_db()
    shipments = db.execute('''
        SELECT s.*, o.shipping_address, o.total_amount
        FROM shipments s JOIN orders o ON s.order_id = o.id
        WHERE s.driver_id = ? ORDER BY s.dispatched_at DESC
    ''', [session['user_id']]).fetchall()
    return render_template('driver/deliveries.html', shipments=shipments,
        notifs=get_notifs(session['user_id'], db))


@app.route('/driver/deliveries/<int:shipment_id>/route')
@role_required('driver')
def driver_route(shipment_id):
    db       = get_db()
    shipment = db.execute('''
        SELECT s.*, o.shipping_address FROM shipments s
        JOIN orders o ON s.order_id = o.id
        WHERE s.id = ? AND s.driver_id = ?
    ''', [shipment_id, session['user_id']]).fetchone()
    if not shipment:
        flash('Shipment not found.', 'error')
        return redirect(url_for('driver_deliveries'))
    dest = shipment['delivery_address'] or shipment['shipping_address']
    stops = [
        {'step': 1, 'location': 'Warehouse — Loading Bay',  'action': 'Pick up package'},
        {'step': 2, 'location': 'Main Road Junction',       'action': 'Head north on Route 2'},
        {'step': 3, 'location': dest,                       'action': 'Deliver package & confirm'},
    ]
    return render_template('driver/route.html', shipment=shipment, stops=stops)


@app.route('/driver/deliveries/<int:shipment_id>/confirm', methods=['GET', 'POST'])
@role_required('driver')
def driver_confirm(shipment_id):
    db       = get_db()
    shipment = db.execute('''
        SELECT s.*, o.customer_id FROM shipments s
        JOIN orders o ON s.order_id = o.id
        WHERE s.id = ? AND s.driver_id = ?
    ''', [shipment_id, session['user_id']]).fetchone()
    if not shipment:
        flash('Shipment not found.', 'error')
        return redirect(url_for('driver_deliveries'))

    if request.method == 'POST':
        barcode = request.form.get('barcode', '').strip()
        if shipment['tracking_number'] != barcode:
            flash(f'Wrong barcode. Expected: {shipment["tracking_number"]}.', 'error')
            return redirect(url_for('driver_confirm', shipment_id=shipment_id))
        db.execute('''
            UPDATE shipments SET status = 'Delivered',
            delivered_at = CURRENT_TIMESTAMP WHERE id = ?
        ''', [shipment_id])
        db.execute("UPDATE orders SET status = 'Delivered' WHERE id = ?", [shipment['order_id']])
        db.execute(
            'INSERT INTO notifications (user_id, message, type) VALUES (?, ?, ?)',
            [shipment['customer_id'],
             f'Your order #{shipment["order_id"]} has been delivered! '
             f'Tracking: {shipment["tracking_number"]}',
             'delivery_confirmed'],
        )
        db.commit()
        flash('Delivery confirmed. Customer notified.', 'success')
        return redirect(url_for('driver_deliveries'))

    return render_template('driver/confirm.html', shipment=shipment)

# ── Run ───────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    database.init_db()
    app.run(debug=True, port=5000)
