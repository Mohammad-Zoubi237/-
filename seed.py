import os
from werkzeug.security import generate_password_hash
import db as database

DB_PATH = database.DB_PATH


def seed():
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    database.init_db()
    conn = database.get_db()

    users = [
        ('Sarah Cohen',   'customer@swdms.com', generate_password_hash('password123'), 'customer'),
        ('David Levi',    'manager@swdms.com',  generate_password_hash('password123'), 'manager'),
        ('Marcus Azulay', 'worker@swdms.com',   generate_password_hash('password123'), 'worker'),
        ('Elena Katz',    'driver@swdms.com',   generate_password_hash('password123'), 'driver'),
    ]
    conn.executemany(
        'INSERT OR IGNORE INTO users (name, email, password, role) VALUES (?, ?, ?, ?)',
        users,
    )

    products = [
        ('Classic White Shirt',  'Shirts',  'BC-SHIRT-001',  25, 89.90,  'M',  'White'),
        ('Blue Denim Jeans',     'Pants',   'BC-JEANS-002',  15, 149.90, '32', 'Blue'),
        ('Black Evening Dress',  'Dresses', 'BC-DRESS-003',  10, 229.90, 'S',  'Black'),
        ('White Sneakers',       'Shoes',   'BC-SHOES-004',  30, 199.90, '42', 'White'),
        ('Grey Hoodie',          'Shirts',  'BC-HOOD-005',   20, 119.90, 'L',  'Grey'),
        ('Red Polo Shirt',       'Shirts',  'BC-POLO-006',   18, 79.90,  'XL', 'Red'),
        ('Khaki Chinos',         'Pants',   'BC-CHINO-007',  12, 129.90, '34', 'Khaki'),
        ('Floral Summer Dress',  'Dresses', 'BC-FLORAL-008', 8,  179.90, 'M',  'Multicolor'),
        ('Black Leather Boots',  'Shoes',   'BC-BOOTS-009',  14, 349.90, '40', 'Black'),
        ('Navy Blazer',          'Jackets', 'BC-BLAZ-010',   7,  299.90, 'L',  'Navy'),
        ('Green Cargo Pants',    'Pants',   'BC-CARGO-011',  22, 139.90, '32', 'Green'),
        ('Striped T-Shirt',      'Shirts',  'BC-TSHIRT-012', 35, 59.90,  'M',  'Blue/White'),
    ]
    conn.executemany(
        'INSERT OR IGNORE INTO products (name, category, barcode, stock, price, size, color) VALUES (?, ?, ?, ?, ?, ?, ?)',
        products,
    )
    conn.commit()
    conn.close()
    print('Database seeded successfully.')
    print('  customer@swdms.com / password123')
    print('  manager@swdms.com  / password123')
    print('  worker@swdms.com   / password123')
    print('  driver@swdms.com   / password123')


if __name__ == '__main__':
    seed()
