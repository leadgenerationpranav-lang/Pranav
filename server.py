# server.py
from flask import Flask, request, jsonify
from datetime import datetime, timedelta
import sqlite3
import os
import hashlib

app = Flask(__name__)
DB_FILE = 'harvester_backend.db'
ADMIN_KEY = "SUPER_SECRET_ADMIN_PASSWORD_123"

def get_db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password_hash TEXT,
            expiry_date TIMESTAMP,
            is_active INTEGER DEFAULT 0
        )''')
        # New table to track precise payments
        conn.execute('''CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT,
            plan_days INTEGER,
            amount INTEGER,
            utr_number TEXT,
            status TEXT DEFAULT 'PENDING',
            timestamp TIMESTAMP
        )''')
init_db()

# --- PUBLIC ENDPOINTS ---

@app.route('/api/check_user', methods=['POST'])
def check_user():
    username = request.json.get('username')
    with get_db() as conn:
        user = conn.execute("SELECT is_active FROM users WHERE username=?", (username,)).fetchone()
        return jsonify({"success": True, "exists": bool(user)})

@app.route('/api/submit_payment', methods=['POST'])
def submit_payment():
    data = request.json
    username = data.get('username')
    password = data.get('password')
    plan_days = int(data.get('plan_days', 30))
    amount = int(data.get('amount', 0))
    utr = data.get('utr_number')

    with get_db() as conn:
        user = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        
        # If user doesn't exist, create them as INACTIVE (Pending)
        if not user:
            pw_hash = hashlib.sha256(password.encode()).hexdigest()
            # Set expiry to past so they can't login until approved
            conn.execute("INSERT INTO users (username, password_hash, expiry_date, is_active) VALUES (?, ?, ?, 0)",
                         (username, pw_hash, str(datetime.now() - timedelta(days=1))))
        
        # Log the transaction
        conn.execute("INSERT INTO transactions (username, plan_days, amount, utr_number, timestamp) VALUES (?, ?, ?, ?, ?)",
                     (username, plan_days, amount, utr, datetime.now()))
        
        return jsonify({"success": True, "msg": "Payment submitted. Waiting for Admin Approval..."})

@app.route('/api/login', methods=['POST'])
def login():
    data = request.json
    username = data.get('username')
    password = data.get('password')
    
    pw_hash = hashlib.sha256(password.encode()).hexdigest()
    with get_db() as conn:
        user = conn.execute("SELECT * FROM users WHERE username=? AND password_hash=?", (username, pw_hash)).fetchone()
        
        if not user: return jsonify({"success": False, "msg": "Invalid credentials"}), 401
        if user['is_active'] == 0: return jsonify({"success": False, "msg": "Account pending payment approval."}), 403
            
        expiry = datetime.strptime(user['expiry_date'][:19], '%Y-%m-%d %H:%M:%S')
        if datetime.now() > expiry: return jsonify({"success": False, "msg": "Subscription expired."}), 403
            
        return jsonify({"success": True, "msg": "Login successful", "expiry": str(expiry.date())})

# --- ADMIN ENDPOINTS ---

@app.route('/api/admin/pending_payments', methods=['POST'])
def get_pending():
    if request.json.get('admin_key') != ADMIN_KEY: return jsonify({"success": False}), 401
    with get_db() as conn:
        txs = conn.execute("SELECT * FROM transactions WHERE status='PENDING' ORDER BY id ASC").fetchall()
        return jsonify({"success": True, "transactions":[dict(t) for t in txs]})

@app.route('/api/admin/approve_payment', methods=['POST'])
def approve_payment():
    data = request.json
    if data.get('admin_key') != ADMIN_KEY: return jsonify({"success": False}), 401
    tx_id = data.get('tx_id')
    
    with get_db() as conn:
        tx = conn.execute("SELECT * FROM transactions WHERE id=?", (tx_id,)).fetchone()
        if not tx: return jsonify({"success": False, "msg": "Transaction not found."})
        
        username = tx['username']
        days = tx['plan_days']
        
        # Get user
        user = conn.execute("SELECT expiry_date FROM users WHERE username=?", (username,)).fetchone()
        current_expiry = datetime.strptime(user['expiry_date'][:19], '%Y-%m-%d %H:%M:%S')
        new_expiry = max(current_expiry, datetime.now()) + timedelta(days=days)
        
        # Update user and transaction
        conn.execute("UPDATE users SET is_active=1, expiry_date=? WHERE username=?", (str(new_expiry), username))
        conn.execute("UPDATE transactions SET status='APPROVED' WHERE id=?", (tx_id,))
        
        return jsonify({"success": True, "msg": f"Approved {username} for {days} days."})

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)