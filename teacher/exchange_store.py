"""Persistent exchange (single-option replacement) records on the teacher desk.

The teacher desk owns the adjudication of an exchange: its prepare / confirm /
cancel stage transitions and the signed online original receipt live in the
teacher database.  This module is a leaf persistence layer so the existing
hint / issue / answer entry points can ask whether an exchange is still
in flight without importing the exchange workflow module.
"""
import json
from dataclasses import dataclass


PENDING = 'pending'        # prepare accepted; cross-desk verification unfinished
PREPARED = 'prepared'      # gate passed and the practice stop is installed
CONFIRMED = 'confirmed'   # terminal: online original receipt signed, stop permanent
CANCELLED = 'cancelled'   # terminal: exchange revoked, temporary stop released
CONFLICT = 'conflict'     # terminal failure: accepted exchange later found disqualified

# Stages that suspend new hint signing, new offer issuance and first answer.
ACTIVE_STAGES = (PENDING, PREPARED)

TERMINAL_STAGES = (CONFIRMED, CANCELLED, CONFLICT)

ACTIONS = ('prepare', 'confirm', 'cancel', 'status')


@dataclass(frozen=True)
class ExchangeRecord:
    attempt_id: str
    request_id: str
    offer_id: str
    stop_hint_id: str
    kept_hint_id: str
    online_hint_id: str
    stage: str
    receipt: dict | None
    conflict: dict | None

    def document(self):
        document = {
            'attempt_id': self.attempt_id,
            'request_id': self.request_id,
            'offer_id': self.offer_id,
            'stop_hint_id': self.stop_hint_id,
            'kept_hint_id': self.kept_hint_id,
            'online_hint_id': self.online_hint_id,
            'status': self.stage,
        }
        if self.receipt is not None:
            document['receipt'] = self.receipt
        if self.conflict is not None:
            document['conflict'] = self.conflict
        return document


def init_exchanges(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS exchanges (
            attempt_id TEXT NOT NULL,
            request_id TEXT NOT NULL,
            offer_id TEXT NOT NULL,
            stop_hint_id TEXT NOT NULL,
            kept_hint_id TEXT NOT NULL,
            online_hint_id TEXT NOT NULL,
            stage TEXT NOT NULL,
            receipt TEXT,
            conflict TEXT,
            PRIMARY KEY (attempt_id, request_id),
            FOREIGN KEY (attempt_id, request_id) REFERENCES request_numbers(attempt_id, number),
            FOREIGN KEY (attempt_id, offer_id) REFERENCES offers(attempt_id, offer_id)
        );
        CREATE UNIQUE INDEX IF NOT EXISTS one_exchange_per_attempt
            ON exchanges(attempt_id);
    ''')


def _decode(row):
    (attempt_id, request_id, offer_id, stop_hint_id, kept_hint_id,
     online_hint_id, stage, receipt_text, conflict_text) = row
    receipt = json.loads(receipt_text) if receipt_text else None
    conflict = json.loads(conflict_text) if conflict_text else None
    return ExchangeRecord(attempt_id, request_id, offer_id, stop_hint_id,
                          kept_hint_id, online_hint_id, stage, receipt, conflict)


_COLUMNS = '''attempt_id, request_id, offer_id, stop_hint_id, kept_hint_id,
    online_hint_id, stage, receipt, conflict'''


def get_exchange(db, attempt_id, request_id):
    row = db.execute(f'''SELECT {_COLUMNS} FROM exchanges
        WHERE attempt_id = ? AND request_id = ?''',
        (attempt_id, request_id)).fetchone()
    return _decode(row) if row else None


def get_attempt_exchange(db, attempt_id):
    row = db.execute(f'''SELECT {_COLUMNS} FROM exchanges
        WHERE attempt_id = ? ORDER BY request_id''', (attempt_id,)).fetchone()
    return _decode(row) if row else None


def active_exchange(db, attempt_id):
    placeholders = ','.join('?' for _ in ACTIVE_STAGES)
    row = db.execute(f'''SELECT {_COLUMNS} FROM exchanges
        WHERE attempt_id = ? AND stage IN ({placeholders})''',
        (attempt_id, *ACTIVE_STAGES)).fetchone()
    return _decode(row) if row else None


def insert_exchange(db, record, receipt_text=None, conflict_text=None):
    db.execute('''INSERT INTO exchanges VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
               (record.attempt_id, record.request_id, record.offer_id,
                record.stop_hint_id, record.kept_hint_id, record.online_hint_id,
                record.stage, receipt_text, conflict_text))


def update_stage(db, attempt_id, request_id, stage, receipt_text=None,
                 conflict_text=None, clear_conflict=False):
    if clear_conflict:
        db.execute('''UPDATE exchanges SET stage = ?, receipt = ?, conflict = NULL
            WHERE attempt_id = ? AND request_id = ?''',
                   (stage, receipt_text, attempt_id, request_id))
    else:
        db.execute('''UPDATE exchanges SET stage = ?, receipt = ?, conflict = ?
            WHERE attempt_id = ? AND request_id = ?''',
                   (stage, receipt_text, conflict_text, attempt_id, request_id))


def get_exchange_document(db, attempt_id, request_id):
    record = get_exchange(db, attempt_id, request_id)
    return record.document() if record is not None else None
