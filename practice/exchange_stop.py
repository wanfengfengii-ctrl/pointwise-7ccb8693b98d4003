"""Practice-desk local stop marks for a teacher-adjudicated exchange.

The practice desk keeps its own database.  A temporary stop is installed when
the teacher accepts a ``prepare`` and is lifted by ``cancel``; a confirmed
exchange upgrades the same mark to ``permanent``.  The mark only blocks the
*first reveal* of the stopped option: an already fixed local result still
replays through the original ``/reveal`` and ``/result`` entries.
"""
import json
from dataclasses import dataclass


@dataclass(frozen=True)
class ExchangeStop:
    attempt_id: str
    offer_id: str
    hint_id: str
    mode: str  # 'temporary' | 'permanent'


def init_exchange_stops(db):
    db.execute('''CREATE TABLE IF NOT EXISTS exchange_stops (
        attempt_id TEXT NOT NULL,
        offer_id TEXT NOT NULL,
        hint_id TEXT NOT NULL,
        mode TEXT NOT NULL CHECK(mode IN ('temporary', 'permanent')),
        PRIMARY KEY (attempt_id, offer_id, hint_id)
    )''')


def get_exchange_stop(db, attempt_id, offer_id, hint_id):
    row = db.execute('''SELECT mode FROM exchange_stops
        WHERE attempt_id = ? AND offer_id = ? AND hint_id = ?''',
        (attempt_id, offer_id, hint_id)).fetchone()
    return row[0] if row else None


def list_exchange_stops(db, attempt_id, offer_id):
    rows = db.execute('''SELECT hint_id, mode FROM exchange_stops
        WHERE attempt_id = ? AND offer_id = ? ORDER BY hint_id''',
        (attempt_id, offer_id)).fetchall()
    return [{'hint_id': hint_id, 'mode': mode} for hint_id, mode in rows]


def install_stop(db, attempt_id, offer_id, hint_id, mode='temporary'):
    if mode not in ('temporary', 'permanent'):
        raise ValueError('invalid_stop_mode')
    with db:
        db.execute('BEGIN IMMEDIATE')
        # The mark can only exist for a ticket actually loaded on this desk.
        from practice.intake import get_loaded_offer
        get_loaded_offer(db, attempt_id, offer_id)
        existing = get_exchange_stop(db, attempt_id, offer_id, hint_id)
        if existing is None:
            db.execute('''INSERT INTO exchange_stops VALUES (?, ?, ?, ?)''',
                       (attempt_id, offer_id, hint_id, mode))
        elif existing == 'temporary' and mode == 'permanent':
            db.execute('''UPDATE exchange_stops SET mode = ?
                WHERE attempt_id = ? AND offer_id = ? AND hint_id = ?''',
                       (mode, attempt_id, offer_id, hint_id))
        # Re-installing the same mode (including permanent) is idempotent;
        # a permanent mark is never downgraded by a late temporary call.
    return {'status': 'stopped', 'attempt_id': attempt_id, 'offer_id': offer_id,
            'hint_id': hint_id, 'mode': mode}


def release_stop(db, attempt_id, offer_id, hint_id):
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''DELETE FROM exchange_stops
            WHERE attempt_id = ? AND offer_id = ? AND hint_id = ?''',
            (attempt_id, offer_id, hint_id))
    return {'status': 'released', 'attempt_id': attempt_id, 'offer_id': offer_id,
            'hint_id': hint_id}
