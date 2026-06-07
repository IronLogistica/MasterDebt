from flask import Flask, render_template, request, redirect, url_for, jsonify, flash
import sqlite3
import os
import csv
import io
from datetime import datetime, date
from dateutil.relativedelta import relativedelta

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'masterdebt-2025-dev')

DB_PATH = os.environ.get('DB_PATH', 'masterdebt.db')

# ── DB ──────────────────────────────────────────────────────────────────────

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.executescript('''
        CREATE TABLE IF NOT EXISTS aziende (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL UNIQUE,
            note TEXT
        );

        CREATE TABLE IF NOT EXISTS cartelle (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            azienda_id INTEGER NOT NULL REFERENCES aziende(id),
            numero_cartella TEXT NOT NULL,
            ente_creditore TEXT NOT NULL,
            data_notifica TEXT,
            scadenza_cartella TEXT,
            debito_iniziale REAL NOT NULL DEFAULT 0,
            debito_da_pagare REAL NOT NULL DEFAULT 0,
            tipo_rateizzazione TEXT DEFAULT 'Manuale',
            stato TEXT DEFAULT 'Da Rateizzare',
            note TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS rateizzazioni (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cartella_id INTEGER NOT NULL REFERENCES cartelle(id) ON DELETE CASCADE,
            numero_rate INTEGER NOT NULL,
            importo_rata REAL NOT NULL,
            data_prima_rata TEXT NOT NULL,
            piano_id TEXT,
            protocollo TEXT,
            decadenza TEXT,
            stato TEXT DEFAULT 'PIANO OK',
            note TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS rate (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rateizzazione_id INTEGER NOT NULL REFERENCES rateizzazioni(id) ON DELETE CASCADE,
            numero_rata INTEGER NOT NULL,
            scadenza TEXT NOT NULL,
            importo_rata REAL NOT NULL,
            importo_pagato REAL DEFAULT 0,
            data_pagamento TEXT,
            interessi_costo REAL DEFAULT 0,
            interessi_capitale REAL DEFAULT 0,
            inps_debito REAL DEFAULT 0,
            inps_sanzioni REAL DEFAULT 0,
            stato TEXT DEFAULT 'Da Pagare'
        );

        CREATE TABLE IF NOT EXISTS tributi_cartella (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cartella_id INTEGER NOT NULL REFERENCES cartelle(id) ON DELETE CASCADE,
            tributo TEXT NOT NULL,
            percentuale REAL DEFAULT 0,
            capitale REAL DEFAULT 0,
            sanzioni REAL DEFAULT 0,
            totale REAL DEFAULT 0
        );
        ''')

# ── HELPERS ─────────────────────────────────────────────────────────────────

def fmt_eur(val):
    if val is None: return '0,00 €'
    return f'{val:,.2f} €'.replace(',', 'X').replace('.', ',').replace('X', '.')

app.jinja_env.filters['eur'] = fmt_eur

def calcola_rate(rateizzazione_id):
    """Ricalcola stato rate e stato rateizzazione."""
    with get_db() as conn:
        rate = conn.execute(
            'SELECT * FROM rate WHERE rateizzazione_id=? ORDER BY numero_rata',
            (rateizzazione_id,)
        ).fetchall()
        oggi = date.today().isoformat()
        scadute_non_pagate = 0
        for r in rate:
            if r['importo_pagato'] >= r['importo_rata']:
                stato = 'Pagata'
            elif r['scadenza'] < oggi:
                stato = 'Scaduta'
                scadute_non_pagate += 1
            else:
                stato = 'Da Pagare'
            conn.execute('UPDATE rate SET stato=? WHERE id=?', (stato, r['id']))

        # Decadenza se 5+ rate scadute non pagate (regola INPS/AdER standard)
        stato_rat = 'DECADUTO' if scadute_non_pagate >= 5 else 'PIANO OK'
        conn.execute('UPDATE rateizzazioni SET stato=? WHERE id=?', (stato_rat, rateizzazione_id))
        conn.commit()

# ── ROUTES ──────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    with get_db() as conn:
        aziende = conn.execute('''
            SELECT a.*, 
                COUNT(DISTINCT c.id) as n_cartelle,
                COALESCE(SUM(c.debito_da_pagare),0) as totale_debito,
                COALESCE(SUM(r.importo_rata),0) as rata_mensile
            FROM aziende a
            LEFT JOIN cartelle c ON c.azienda_id=a.id
            LEFT JOIN rateizzazioni r ON r.cartella_id=c.id AND r.stato='PIANO OK'
            GROUP BY a.id ORDER BY a.nome
        ''').fetchall()

        totali = conn.execute('''
            SELECT 
                COALESCE(SUM(c.debito_da_pagare),0) as totale_debito,
                COALESCE(SUM(r.importo_rata),0) as rata_mensile,
                COUNT(DISTINCT c.id) as n_cartelle,
                COUNT(DISTINCT CASE WHEN r.stato='DECADUTO' THEN r.id END) as n_decaduti
            FROM cartelle c
            LEFT JOIN rateizzazioni r ON r.cartella_id=c.id
        ''').fetchone()

    return render_template('index.html', aziende=aziende, totali=totali)

@app.route('/riepilogo')
def riepilogo():
    with get_db() as conn:
        rows = conn.execute('''
            SELECT 
                a.nome as azienda,
                c.numero_cartella,
                c.ente_creditore,
                c.tipo_rateizzazione,
                r.numero_rate,
                r.importo_rata,
                (SELECT COUNT(*) FROM rate ra WHERE ra.rateizzazione_id=r.id AND ra.scadenza<=date('now')) as rate_scadute,
                (SELECT COUNT(*) FROM rate ra WHERE ra.rateizzazione_id=r.id AND ra.stato='Pagata') as rate_pagate,
                (SELECT COUNT(*) FROM rate ra WHERE ra.rateizzazione_id=r.id) as rate_totali,
                c.debito_da_pagare as residuo,
                r.stato,
                r.decadenza,
                r.id as rat_id,
                c.id as cart_id
            FROM rateizzazioni r
            JOIN cartelle c ON c.id=r.cartella_id
            JOIN aziende a ON a.id=c.azienda_id
            ORDER BY a.nome, c.ente_creditore
        ''').fetchall()

        totali = conn.execute('''
            SELECT 
                COALESCE(SUM(c.debito_da_pagare),0) as totale_residuo,
                COALESCE(SUM(r.importo_rata),0) as totale_rata
            FROM rateizzazioni r
            JOIN cartelle c ON c.id=r.cartella_id
        ''').fetchone()

    return render_template('riepilogo.html', rows=rows, totali=totali)

@app.route('/azienda/<int:aid>')
def azienda(aid):
    with get_db() as conn:
        az = conn.execute('SELECT * FROM aziende WHERE id=?', (aid,)).fetchone()
        cartelle = conn.execute('''
            SELECT c.*, r.id as rat_id, r.stato as rat_stato, r.importo_rata, r.numero_rate
            FROM cartelle c
            LEFT JOIN rateizzazioni r ON r.cartella_id=c.id
            WHERE c.azienda_id=?
            ORDER BY c.ente_creditore, c.numero_cartella
        ''', (aid,)).fetchall()
    return render_template('azienda.html', az=az, cartelle=cartelle)

@app.route('/cartella/<int:cid>')
def cartella_detail(cid):
    with get_db() as conn:
        c = conn.execute('''
            SELECT c.*, a.nome as azienda_nome FROM cartelle c
            JOIN aziende a ON a.id=c.azienda_id WHERE c.id=?
        ''', (cid,)).fetchone()
        rat = conn.execute('SELECT * FROM rateizzazioni WHERE cartella_id=?', (cid,)).fetchone()
        rate = []
        tributi = []
        if rat:
            calcola_rate(rat['id'])
            rate = conn.execute(
                'SELECT * FROM rate WHERE rateizzazione_id=? ORDER BY numero_rata',
                (rat['id'],)
            ).fetchall()
            tributi = conn.execute(
                'SELECT * FROM tributi_cartella WHERE cartella_id=?', (cid,)
            ).fetchall()
    return render_template('cartella.html', c=c, rat=rat, rate=rate, tributi=tributi)

@app.route('/cartella/new', methods=['GET', 'POST'])
def cartella_new():
    with get_db() as conn:
        aziende = conn.execute('SELECT * FROM aziende ORDER BY nome').fetchall()

    if request.method == 'POST':
        f = request.form
        with get_db() as conn:
            # crea azienda se nuova
            az_nome = f['azienda_nome'].strip()
            az = conn.execute('SELECT id FROM aziende WHERE nome=?', (az_nome,)).fetchone()
            if not az:
                conn.execute('INSERT INTO aziende (nome) VALUES (?)', (az_nome,))
                conn.commit()
                az = conn.execute('SELECT id FROM aziende WHERE nome=?', (az_nome,)).fetchone()
            aid = az['id']

            cid = conn.execute('''
                INSERT INTO cartelle (azienda_id, numero_cartella, ente_creditore,
                    data_notifica, scadenza_cartella, debito_iniziale, debito_da_pagare, stato)
                VALUES (?,?,?,?,?,?,?,?)
            ''', (aid, f['numero_cartella'], f['ente_creditore'],
                  f.get('data_notifica',''), f.get('scadenza_cartella',''),
                  float(f.get('debito_iniziale',0) or 0),
                  float(f.get('debito_da_pagare',0) or 0),
                  f.get('stato','Da Rateizzare'))
            ).lastrowid
            conn.commit()
        flash('Cartella inserita.', 'success')
        return redirect(url_for('cartella_detail', cid=cid))

    return render_template('cartella_form.html', aziende=aziende, cartella=None)

@app.route('/rateizzazione/new/<int:cid>', methods=['GET','POST'])
def rateizzazione_new(cid):
    with get_db() as conn:
        c = conn.execute('SELECT * FROM cartelle WHERE id=?', (cid,)).fetchone()

    if request.method == 'POST':
        f = request.form
        n_rate = int(f['numero_rate'])
        importo_rata = float(f['importo_rata'])
        prima_rata = f['data_prima_rata']

        with get_db() as conn:
            rid = conn.execute('''
                INSERT INTO rateizzazioni (cartella_id, numero_rate, importo_rata,
                    data_prima_rata, piano_id, protocollo, decadenza, stato, note)
                VALUES (?,?,?,?,?,?,?,?,?)
            ''', (cid, n_rate, importo_rata, prima_rata,
                  f.get('piano_id',''), f.get('protocollo',''),
                  f.get('decadenza',''), 'PIANO OK',
                  f.get('note',''))
            ).lastrowid

            # Genera rate
            dt = datetime.strptime(prima_rata, '%Y-%m-%d')
            for i in range(1, n_rate + 1):
                scad = (dt + relativedelta(months=i-1)).strftime('%Y-%m-%d')
                conn.execute('''
                    INSERT INTO rate (rateizzazione_id, numero_rata, scadenza, importo_rata, stato)
                    VALUES (?,?,?,?,?)
                ''', (rid, i, scad, importo_rata, 'Da Pagare'))

            # Aggiorna stato cartella
            conn.execute("UPDATE cartelle SET stato='Rateizzata' WHERE id=?", (cid,))
            conn.commit()

        calcola_rate(rid)
        flash('Rateizzazione creata con piano rate.', 'success')
        return redirect(url_for('cartella_detail', cid=cid))

    return render_template('rateizzazione_form.html', c=c)

@app.route('/rata/paga/<int:rata_id>', methods=['POST'])
def paga_rata(rata_id):
    f = request.form
    with get_db() as conn:
        r = conn.execute('SELECT * FROM rate WHERE id=?', (rata_id,)).fetchone()
        conn.execute('''
            UPDATE rate SET importo_pagato=?, data_pagamento=?, stato='Pagata'
            WHERE id=?
        ''', (r['importo_rata'], f.get('data_pagamento', date.today().isoformat()), rata_id))
        conn.commit()
        rat = conn.execute('SELECT rateizzazione_id FROM rate WHERE id=?', (rata_id,)).fetchone()
    calcola_rate(rat['rateizzazione_id'])
    return redirect(request.referrer or '/')

# ── IMPORT CSV ───────────────────────────────────────────────────────────────

@app.route('/import', methods=['GET','POST'])
def import_csv():
    if request.method == 'POST':
        file = request.files.get('csvfile')
        if not file:
            flash('Nessun file selezionato.', 'danger')
            return redirect(url_for('import_csv'))

        content = file.read().decode('utf-8-sig')
        reader = csv.DictReader(io.StringIO(content), delimiter=';')
        imported = 0
        errors = []

        with get_db() as conn:
            for i, row in enumerate(reader, 1):
                try:
                    az_nome = row.get('Azienda','').strip()
                    if not az_nome:
                        continue

                    az = conn.execute('SELECT id FROM aziende WHERE nome=?', (az_nome,)).fetchone()
                    if not az:
                        conn.execute('INSERT INTO aziende (nome) VALUES (?)', (az_nome,))
                        conn.commit()
                        az = conn.execute('SELECT id FROM aziende WHERE nome=?', (az_nome,)).fetchone()
                    aid = az['id']

                    def parse_eur(s):
                        if not s: return 0.0
                        return float(s.replace('.','').replace(',','.').replace('€','').replace(' ','').strip() or 0)

                    num_cart = row.get('N. Cartello / avviso','').strip()
                    ente = row.get('Ente Creditore','').strip()
                    if not num_cart or not ente:
                        errors.append(f'Riga {i}: cartella o ente mancante')
                        continue

                    # Controlla duplicati
                    existing = conn.execute(
                        'SELECT id FROM cartelle WHERE numero_cartella=? AND azienda_id=?',
                        (num_cart, aid)
                    ).fetchone()
                    if existing:
                        errors.append(f'Riga {i}: {num_cart} già presente, saltata')
                        continue

                    debito_ini = parse_eur(row.get('Debito Iniziale',''))
                    debito_pag = parse_eur(row.get('Debito da Pagare', row.get('Debito Iniziale','')))
                    stato = 'Da Rateizzare'
                    rat_val = row.get('Rateizzazione','').strip().upper()
                    if rat_val not in ('', 'NO'):
                        stato = 'Rateizzata'

                    cid = conn.execute('''
                        INSERT INTO cartelle (azienda_id, numero_cartella, ente_creditore,
                            data_notifica, scadenza_cartella, debito_iniziale, debito_da_pagare, stato)
                        VALUES (?,?,?,?,?,?,?,?)
                    ''', (aid, num_cart, ente,
                          row.get('Data Notifica','').strip(),
                          row.get('Scadenza Cartella','').strip(),
                          debito_ini, debito_pag, stato)
                    ).lastrowid

                    # Se ha dati rateizzazione nel CSV
                    n_rate_str = row.get('N. Rate','').strip()
                    imp_rata_str = row.get('Importo Rata','').strip()
                    prima_rata_str = row.get('Prima Rata','').strip()

                    if n_rate_str and imp_rata_str and prima_rata_str:
                        try:
                            n_rate = int(n_rate_str)
                            importo_rata = parse_eur(imp_rata_str)
                            dt = datetime.strptime(prima_rata_str, '%d/%m/%Y')
                            prima_rata = dt.strftime('%Y-%m-%d')

                            rid = conn.execute('''
                                INSERT INTO rateizzazioni (cartella_id, numero_rate, importo_rata,
                                    data_prima_rata, piano_id, decadenza, stato)
                                VALUES (?,?,?,?,?,?,?)
                            ''', (cid, n_rate, importo_rata, prima_rata,
                                  row.get('Piano ID',''),
                                  row.get('Decadenza',''), 'PIANO OK')
                            ).lastrowid

                            for j in range(1, n_rate + 1):
                                scad = (dt + relativedelta(months=j-1)).strftime('%Y-%m-%d')
                                conn.execute('''
                                    INSERT INTO rate (rateizzazione_id, numero_rata, scadenza, importo_rata, stato)
                                    VALUES (?,?,?,?,?)
                                ''', (rid, j, scad, importo_rata, 'Da Pagare'))

                            conn.execute("UPDATE cartelle SET stato='Rateizzata' WHERE id=?", (cid,))
                        except Exception as e:
                            errors.append(f'Riga {i}: rateizzazione non importata ({e})')

                    conn.commit()
                    imported += 1

                except Exception as e:
                    errors.append(f'Riga {i}: errore generico — {e}')

        flash(f'Importate {imported} cartelle.', 'success')
        for e in errors:
            flash(e, 'warning')
        return redirect(url_for('index'))

    return render_template('import.html')

@app.route('/azienda/new', methods=['POST'])
def azienda_new():
    nome = request.form.get('nome','').strip()
    if nome:
        with get_db() as conn:
            conn.execute('INSERT OR IGNORE INTO aziende (nome) VALUES (?)', (nome,))
            conn.commit()
    return redirect(url_for('index'))

@app.route('/api/stats')
def api_stats():
    with get_db() as conn:
        stats = conn.execute('''
            SELECT 
                COUNT(DISTINCT c.id) as n_cartelle,
                COUNT(DISTINCT CASE WHEN c.stato='Da Rateizzare' THEN c.id END) as da_rateizzare,
                COUNT(DISTINCT r.id) as n_rateizzazioni,
                COUNT(DISTINCT CASE WHEN r.stato='DECADUTO' THEN r.id END) as decaduti,
                COALESCE(SUM(c.debito_da_pagare),0) as totale_residuo,
                COALESCE(SUM(r.importo_rata),0) as rata_mensile
            FROM cartelle c
            LEFT JOIN rateizzazioni r ON r.cartella_id=c.id
        ''').fetchone()
    return jsonify(dict(stats))

if __name__ == '__main__':
    init_db()
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=os.environ.get('DEBUG','false').lower()=='true')
