from flask import Flask, request, jsonify, session, Response
from flask_socketio import SocketIO
import sqlite3, os
from datetime import datetime

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'exitpoll2026secret')
socketio = SocketIO(app, async_mode='threading', cors_allowed_origins='*',
                    logger=False, engineio_logger=False)

# ── DATABASE PATH ─────────────────────────────────────────
# Render free plan: /tmp is wiped on spin-down/restart.
# We use a ./data/ directory next to app.py which persists
# across spin-downs (but NOT across full redeploys).
# For full redeploy persistence, mount a Render Disk at /data
# and set env var DB_DIR=/data  — same code works for both.
_BASE   = os.path.dirname(os.path.abspath(__file__))
_DB_DIR = os.environ.get('DB_DIR', os.path.join(_BASE, 'data'))
os.makedirs(_DB_DIR, exist_ok=True)
DB_PATH = os.path.join(_DB_DIR, 'exitpoll.db')

def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA foreign_keys=ON')
    return conn

def init_db():
    with get_db() as conn:
        conn.executescript('''
            CREATE TABLE IF NOT EXISTS config (
                key TEXT PRIMARY KEY, value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS liste (
                id INTEGER PRIMARY KEY AUTOINCREMENT, nome TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS seggi (
                id INTEGER PRIMARY KEY AUTOINCREMENT, nome TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS candidati (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lista_id INTEGER NOT NULL, nome TEXT NOT NULL,
                FOREIGN KEY(lista_id) REFERENCES liste(id)
            );
            CREATE TABLE IF NOT EXISTS voti (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                seggio_id INTEGER NOT NULL,
                lista_id INTEGER,
                candidato_id INTEGER,
                tipo TEXT NOT NULL DEFAULT 'valida',
                note TEXT, operatore TEXT, creato_il TEXT NOT NULL
            );
        ''')
        conn.execute("INSERT OR IGNORE INTO config VALUES ('comune', 'Comune')")
        conn.execute("INSERT OR IGNORE INTO config VALUES ('setup_done', '0')")
        conn.commit()

init_db()

# ── PASSWORDS ─────────────────────────────────────────────
PASS_SUPER          = os.environ.get('PASS_SUPER',  '5633')
PASS_READER         = os.environ.get('PASS_READER', '')
PASS_RAPPRESENTANTE = os.environ.get('PASS_RAPP',   '')
VALID_ROLES = ('super', 'reader', 'rappresentante')

def chk_role(*roles):
    if session.get('role') not in roles:
        return jsonify({'ok': False, 'msg': 'Accesso negato'}), 403

def chk_auth():
    if 'role' not in session:
        return jsonify({'ok': False, 'msg': 'Non autenticato'}), 401

# ── PWA STATIC FILES ──────────────────────────────────────
@app.route('/manifest.json')
def manifest():
    return Response(open(os.path.join(_BASE, 'manifest.json')).read(),
                    mimetype='application/manifest+json')

@app.route('/sw.js')
def service_worker():
    return Response(open(os.path.join(_BASE, 'sw.js')).read(),
                    mimetype='application/javascript',
                    headers={'Service-Worker-Allowed': '/'})

# ── PUBLIC ────────────────────────────────────────────────
@app.route('/api/public/seggi')
def public_seggi():
    with get_db() as conn:
        cfg   = {r['key']: r['value'] for r in conn.execute('SELECT * FROM config').fetchall()}
        seggi = [dict(r) for r in conn.execute('SELECT * FROM seggi ORDER BY id').fetchall()]
    return jsonify({'setup_done': cfg.get('setup_done', '0'), 'seggi': seggi})

# ── AUTH ──────────────────────────────────────────────────
@app.route('/api/login', methods=['POST'])
def login():
    d    = request.get_json()
    role = d.get('role', '')
    pwd  = d.get('password', '')
    passes = {'super': PASS_SUPER, 'reader': PASS_READER, 'rappresentante': PASS_RAPPRESENTANTE}
    if role in VALID_ROLES and pwd == passes[role]:
        session['role']      = role
        session['seggio_id'] = d.get('seggio_id')
        return jsonify({'ok': True, 'role': role, 'seggio_id': session.get('seggio_id')})
    return jsonify({'ok': False, 'msg': 'Password errata'}), 401

@app.route('/api/logout', methods=['POST'])
def logout():
    session.clear()
    return jsonify({'ok': True})

# ── CONFIG ────────────────────────────────────────────────
@app.route('/api/config', methods=['GET'])
def api_get_config():
    err = chk_auth()
    if err: return err
    with get_db() as conn:
        cfg   = {r['key']: r['value'] for r in conn.execute('SELECT * FROM config').fetchall()}
        liste = [dict(r) for r in conn.execute('SELECT * FROM liste ORDER BY id').fetchall()]
        seggi = [dict(r) for r in conn.execute('SELECT * FROM seggi ORDER BY id').fetchall()]
        cands = [dict(r) for r in conn.execute('SELECT * FROM candidati ORDER BY lista_id, id').fetchall()]
    return jsonify({'comune': cfg.get('comune', ''), 'setup_done': cfg.get('setup_done', '0'),
                    'liste': liste, 'seggi': seggi, 'candidati': cands})

@app.route('/api/setup', methods=['POST'])
def api_setup():
    err = chk_role('super')
    if err: return err
    d         = request.get_json()
    comune    = d.get('comune', 'Comune').strip()
    liste     = d.get('liste', [])
    seggi     = d.get('seggi', [])
    candidati = d.get('candidati', [])
    if not liste or not seggi:
        return jsonify({'ok': False, 'msg': 'Inserire almeno una lista e un seggio'}), 400
    with get_db() as conn:
        conn.execute('DELETE FROM voti')
        conn.execute('DELETE FROM candidati')
        conn.execute('DELETE FROM liste')
        conn.execute('DELETE FROM seggi')
        conn.execute("UPDATE config SET value=? WHERE key='comune'", (comune,))
        lista_ids = []
        for l in liste:
            cur = conn.execute('INSERT INTO liste (nome) VALUES (?)', (l['nome'].strip(),))
            lista_ids.append(cur.lastrowid)
        for s in seggi:
            conn.execute('INSERT INTO seggi (nome) VALUES (?)', (s['nome'].strip(),))
        for c in candidati:
            idx = c.get('lista_idx', 0)
            if 0 <= idx < len(lista_ids):
                conn.execute('INSERT INTO candidati (lista_id, nome) VALUES (?,?)',
                             (lista_ids[idx], c['nome'].strip()))
        conn.execute("UPDATE config SET value='1' WHERE key='setup_done'")
        conn.commit()
    with get_db() as conn:
        cfg_out   = {r['key']: r['value'] for r in conn.execute('SELECT * FROM config').fetchall()}
        liste_out = [dict(r) for r in conn.execute('SELECT * FROM liste ORDER BY id').fetchall()]
        seggi_out = [dict(r) for r in conn.execute('SELECT * FROM seggi ORDER BY id').fetchall()]
        cands_out = [dict(r) for r in conn.execute('SELECT * FROM candidati ORDER BY lista_id, id').fetchall()]
    payload = {'comune': cfg_out.get('comune', ''), 'setup_done': '1',
               'liste': liste_out, 'seggi': seggi_out, 'candidati': cands_out}
    socketio.emit('config_updated', payload)
    return jsonify({'ok': True})

@app.route('/api/reset_voti', methods=['POST'])
def api_reset_voti():
    err = chk_role('super')
    if err: return err
    with get_db() as conn:
        conn.execute('DELETE FROM voti')
        conn.commit()
    socketio.emit('voti_reset', {})
    return jsonify({'ok': True})

@app.route('/api/reset_completo', methods=['POST'])
def api_reset_completo():
    err = chk_role('super')
    if err: return err
    with get_db() as conn:
        conn.execute('DELETE FROM voti')
        conn.execute('DELETE FROM candidati')
        conn.execute('DELETE FROM liste')
        conn.execute('DELETE FROM seggi')
        conn.execute("UPDATE config SET value='0' WHERE key='setup_done'")
        conn.execute("UPDATE config SET value='Comune' WHERE key='comune'")
        conn.commit()
    socketio.emit('reset_completo', {})
    return jsonify({'ok': True})

# ── VOTI ──────────────────────────────────────────────────
@app.route('/api/voti', methods=['GET'])
def get_voti():
    err = chk_auth()
    if err: return err
    with get_db() as conn:
        rows = conn.execute('''
            SELECT v.*, l.nome as lista_nome, c.nome as candidato_nome, s.nome as seggio_nome
            FROM voti v
            LEFT JOIN liste l ON v.lista_id = l.id
            LEFT JOIN candidati c ON v.candidato_id = c.id
            LEFT JOIN seggi s ON v.seggio_id = s.id
            ORDER BY v.seggio_id, v.id
        ''').fetchall()
    return jsonify([dict(r) for r in rows])

@app.route('/api/voti', methods=['POST'])
def add_voto():
    err = chk_role('super', 'rappresentante')
    if err: return err
    d   = request.get_json()
    now = datetime.now().strftime('%H:%M:%S')
    op  = session.get('role', '?')
    with get_db() as conn:
        cur = conn.execute(
            'INSERT INTO voti (seggio_id,lista_id,candidato_id,tipo,note,operatore,creato_il) VALUES (?,?,?,?,?,?,?)',
            (d['seggio_id'], d.get('lista_id') or None, d.get('candidato_id') or None,
             d.get('tipo', 'valida'), d.get('note', ''), op, now))
        conn.commit()
        row = conn.execute('''
            SELECT v.*, l.nome as lista_nome, c.nome as candidato_nome, s.nome as seggio_nome
            FROM voti v LEFT JOIN liste l ON v.lista_id=l.id
            LEFT JOIN candidati c ON v.candidato_id=c.id
            LEFT JOIN seggi s ON v.seggio_id=s.id WHERE v.id=?''', (cur.lastrowid,)).fetchone()
    voto = dict(row)
    socketio.emit('voto_aggiunto', voto)
    return jsonify(voto), 201

@app.route('/api/voti/<int:vid>', methods=['PUT'])
def update_voto(vid):
    err = chk_role('super', 'rappresentante')
    if err: return err
    d = request.get_json()
    with get_db() as conn:
        conn.execute('UPDATE voti SET lista_id=?,candidato_id=?,tipo=?,note=? WHERE id=?',
            (d.get('lista_id') or None, d.get('candidato_id') or None,
             d.get('tipo', 'valida'), d.get('note', ''), vid))
        conn.commit()
        row = conn.execute('''
            SELECT v.*, l.nome as lista_nome, c.nome as candidato_nome, s.nome as seggio_nome
            FROM voti v LEFT JOIN liste l ON v.lista_id=l.id
            LEFT JOIN candidati c ON v.candidato_id=c.id
            LEFT JOIN seggi s ON v.seggio_id=s.id WHERE v.id=?''', (vid,)).fetchone()
    voto = dict(row)
    socketio.emit('voto_aggiornato', voto)
    return jsonify(voto)

@app.route('/api/voti/<int:vid>', methods=['DELETE'])
def delete_voto(vid):
    err = chk_role('super', 'rappresentante')
    if err: return err
    with get_db() as conn:
        conn.execute('DELETE FROM voti WHERE id=?', (vid,))
        conn.commit()
    socketio.emit('voto_eliminato', {'id': vid})
    return jsonify({'ok': True})

# ── MISC ──────────────────────────────────────────────────
@app.route('/ping')
def ping():
    return 'pong', 200

def serve_html(filename):
    return Response(open(os.path.join(_BASE, filename)).read(), mimetype='text/html')

@app.route('/')
def index():
    return serve_html('index.html')

@app.route('/Training_Osservatore.html')
def training_osservatore():
    return serve_html('Training_Osservatore.html')

@app.route('/Training_Rappresentante.html')
def training_rappresentante():
    return serve_html('Training_Rappresentante.html')

@app.route('/Training_Supervisore.html')
def training_supervisore():
    return serve_html('Training_Supervisore.html')

if __name__ == '__main__':
    socketio.run(app, host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
