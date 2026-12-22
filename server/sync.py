"""Opaque, versioned storage for the 格物译丛 reader. Run behind the HTTPS proxy."""
import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import closing

DB = os.environ.get('GEWU_DB', '/var/lib/gewu-sync/reader.db')
ORIGIN = 'https://xiaooai.github.io'
LIMITS = {'notes': 6 * 1024**2, 'progress': 256 * 1024}
MAX_STORAGE = 512 * 1024**2


def initialize():
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('''CREATE TABLE IF NOT EXISTS documents (
            owner BLOB NOT NULL, kind TEXT NOT NULL, revision INTEGER NOT NULL,
            payload BLOB NOT NULL, updated INTEGER NOT NULL,
            PRIMARY KEY(owner,kind)) WITHOUT ROWID''')


def application(env, start):
    headers = [('Cache-Control', 'no-store'), ('Vary', 'Origin'),
               ('X-Content-Type-Options', 'nosniff'), ('Content-Type', 'application/json')]

    def reply(status, **values):
        start(status, headers)
        return [b'' if status.startswith('204') else json.dumps(values, separators=(',', ':')).encode()]

    if env.get('HTTP_ORIGIN') != ORIGIN:
        return reply('403 Forbidden')
    headers.extend([('Access-Control-Allow-Origin', ORIGIN),
                    ('Access-Control-Allow-Methods', 'POST, OPTIONS'),
                    ('Access-Control-Allow-Headers', 'Authorization, Content-Type'),
                    ('Access-Control-Max-Age', '3600')])
    if env['PATH_INFO'] != '/gewu-sync/v1':
        return reply('404 Not Found')
    if env['REQUEST_METHOD'] == 'OPTIONS':
        return reply('204 No Content')
    if env['REQUEST_METHOD'] != 'POST':
        return reply('405 Method Not Allowed')
    auth = re.fullmatch(r'Bearer ([0-9a-f]{64})', env.get('HTTP_AUTHORIZATION', ''))
    if not auth:
        return reply('401 Unauthorized')
    owner = hashlib.sha256(auth[1].encode()).digest()
    if env.get('CONTENT_TYPE') != 'application/json':
        return reply('415 Unsupported Media Type')
    try:
        size = int(env.get('CONTENT_LENGTH') or 0)
        if not 0 < size <= LIMITS['notes'] + 1024:
            return reply('413 Payload Too Large')
        data = json.loads(env['wsgi.input'].read(size).decode())
        if not isinstance(data, dict):
            raise ValueError
        op, kind, ver = data.get('op'), data.get('kind'), data.get('version')
        if op not in ('create', 'read', 'write', 'erase'):
            raise ValueError
        if op in ('read', 'write'):
            if kind not in LIMITS or type(ver) != int or not -1 <= ver < 2**53:
                raise ValueError
        if op == 'write':
            blob = data['payload'].encode('ascii')
            if len(blob) > LIMITS[kind]:
                return reply('413 Payload Too Large')
            if not re.fullmatch(rb'[A-Za-z0-9+/]{38,}={0,2}', blob):
                raise ValueError
    except (KeyError, AttributeError, ValueError, TypeError, RecursionError):
        return reply('400 Bad Request')

    with closing(sqlite3.connect(DB, timeout=4)) as db, db:
        db.execute('BEGIN' if op == 'read' else 'BEGIN IMMEDIATE')
        if op == 'create':
            if db.execute('SELECT 1 FROM documents WHERE owner=?', (owner,)).fetchone():
                return reply('409 Conflict')
            if db.execute('SELECT count(*) FROM documents').fetchone()[0] >= 4096:
                return reply('507 Insufficient Storage')
            db.executemany('INSERT INTO documents VALUES(?,?,0,?,?)',
                           [(owner, k, b'', int(time.time())) for k in LIMITS])
            return reply('201 Created')
        if op == 'erase':
            db.execute('DELETE FROM documents WHERE owner=?', (owner,))
            return reply('200 OK')
        row = db.execute('SELECT revision,length(payload) FROM documents WHERE owner=? AND kind=?',
                         (owner, kind)).fetchone()
        if not row:
            return reply('404 Not Found')
        revision, old_size = row
        if op == 'read':
            if revision == ver:
                return reply('200 OK', version=revision)
            payload = db.execute('SELECT payload FROM documents WHERE owner=? AND kind=?',
                                 (owner, kind)).fetchone()[0]
            return reply('200 OK', version=revision, payload=payload.decode())
        if revision != ver:
            return reply('409 Conflict')
        used = db.execute('SELECT sum(length(payload)) FROM documents').fetchone()[0]
        if used + len(blob) - old_size > MAX_STORAGE:
            return reply('507 Insufficient Storage')
        db.execute('UPDATE documents SET revision=?,payload=?,updated=? WHERE owner=? AND kind=?',
                   (ver + 1, blob, int(time.time()), owner, kind))
        return reply('200 OK', version=ver + 1)


if __name__ == '__main__':
    from waitress import serve
    initialize()
    serve(application, host='127.0.0.1', port=18766, threads=4, expose_tracebacks=False,
          max_request_body_size=7*1024**2, max_request_header_size=16384, channel_timeout=30)
