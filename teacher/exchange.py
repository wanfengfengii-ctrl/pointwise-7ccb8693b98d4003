"""Single-option exchange workflow for the teacher desk (``POST /exchange``).

Adjudication ownership and cutoff points (published in README.md):

* The teacher desk owns the exchange verdict.  The ``prepare`` / ``confirm`` /
  ``cancel`` stage transitions, the candidate gate and the signing of the
  formal online original receipt are all committed in the teacher database.
* ``confirm`` cuts off at the teacher transaction that sets the stage to
  ``confirmed`` and writes the issued online request receipt.  A later
  ``cancel`` (or a confirm arriving after a committed ``cancel``) is a 409 and
  never signs.  A lost confirm reply is recovered with the same number and
  parameters via ``status`` / ``confirm``, which return the same receipt.
* ``cancel`` cuts off at the teacher transaction that sets the stage to
  ``cancelled``.  Afterwards the teacher asks the practice desk to remove the
  temporary stop mark; replaying ``cancel`` repeats that propagation.  The
  original offer row and its fixed outcome are never resurrected.
* The practice desk owns local facts (loaded ticket, first reveal, unsealed
  return and the stop mark).  A stop mark committed before the first reveal
  makes ``/reveal`` of that option fail with 409; a reveal committed first is
  the actual original receipt and disqualifies the exchange.
"""
import json
import sqlite3
from dataclasses import asdict

from learners.attempts import get_attempt
from learners.progress import read_progress
from lessons.candidates import intersect_candidates
from lessons.catalog import get_edition
from teacher.exchange_store import (
    ACTIONS, ACTIVE_STAGES, CANCELLED, CONFIRMED, CONFLICT, PENDING, PREPARED,
    ExchangeRecord, get_attempt_exchange, get_exchange, init_exchanges,
    insert_exchange, update_stage,
)
from teacher.online import OnlineReceipt, formal_candidate_groups
from teacher.status import fetch_offer, reserve_number


__all__ = ['exchange', 'init_exchanges', 'refresh_exchange_after_outcome']


def _document(record):
    return record.document()


def _gate(db, edition, attempt_id, offer, stop_hint_id, kept_hint_id, online_hint_id):
    """The replacement arithmetic from EXCHANGE.md.

    With all already-formal hints counted, the proposed online hint together
    with the stopped option must leave fewer than two candidates, while the
    proposed hint together with the kept option must leave at least two.
    Candidate order follows the fixed edition answers.
    """
    formal_groups = formal_candidate_groups(db, attempt_id)
    online_definition = edition.hints[online_hint_id]
    options_by_id = {option['id']: option for option in offer.options}
    stop_option = options_by_id[stop_hint_id]
    kept_option = options_by_id[kept_hint_id]
    stop_result = intersect_candidates(
        edition.answers,
        formal_groups + [online_definition['candidates'], stop_option['candidates']])
    kept_result = intersect_candidates(
        edition.answers,
        formal_groups + [online_definition['candidates'], kept_option['candidates']])
    if stop_result.count >= 2:
        raise FileExistsError('exchange_stop_combination_not_shrunk')
    if kept_result.count < 2:
        raise FileExistsError('exchange_kept_combination_unsafe')
    return stop_result, kept_result


def _persist_conflict(db, record, reason, outcome=None):
    conflict = {'reason': reason}
    if outcome is not None:
        conflict['outcome'] = asdict(outcome) if hasattr(outcome, '__dataclass_fields__') else outcome
    text = json.dumps(conflict, ensure_ascii=False)
    with db:
        db.execute('BEGIN IMMEDIATE')
        current = get_exchange(db, record.attempt_id, record.request_id)
        if current is not None and current.stage in ACTIVE_STAGES:
            update_stage(db, record.attempt_id, record.request_id, CONFLICT,
                         conflict_text=text)
    refreshed = get_exchange(db, record.attempt_id, record.request_id)
    return refreshed or ExchangeRecord(
        record.attempt_id, record.request_id, record.offer_id,
        record.stop_hint_id, record.kept_hint_id, record.online_hint_id,
        CONFLICT, None, conflict)


def refresh_exchange_after_outcome(db, attempt_id, offer_id, outcome):
    """Called after the teacher adopts a matching practice outcome.

    A reconciled first reveal of the stopped option is a disqualifying
    terminal fact even if the exchange row was still pending/prepared.
    """
    record = get_attempt_exchange(db, attempt_id)
    if record is None or record.stage not in ACTIVE_STAGES:
        return
    if (outcome is not None and getattr(outcome, 'kind', None) == 'revealed'
            and getattr(outcome, 'hint', None) is not None
            and outcome.hint.get('id') == record.stop_hint_id):
        _persist_conflict(db, record, 'stop_already_revealed', outcome)


def _refresh_conflict_from_offer(db, record):
    if record.stage not in ACTIVE_STAGES:
        return record
    try:
        _, outcome = fetch_offer(db, record.attempt_id, record.offer_id)
    except KeyError:
        return record
    if (outcome is not None and outcome.kind == 'revealed' and outcome.hint is not None
            and outcome.hint.get('id') == record.stop_hint_id):
        return _persist_conflict(db, record, 'stop_already_revealed', outcome)
    return record


def _advance_prepare(db, record, practice):
    """Verify the selected original offer at the practice desk and install
    the temporary stop.  Returns the current record; the response status may
    stay ``pending`` when cross-desk facts are still unknown."""
    record = _refresh_conflict_from_offer(db, record)
    if record.stage == CONFLICT:
        raise FileExistsError('exchange_disqualified')
    if record.stage != PENDING:
        return record
    if practice is None:
        return record
    state, payload = practice.exchange_probe(record.attempt_id, record.offer_id)
    if state == 'result':
        outcome = payload if isinstance(payload, dict) else None
        if (outcome is not None and outcome.get('kind') == 'revealed'
                and isinstance(outcome.get('hint'), dict)
                and outcome['hint'].get('id') == record.stop_hint_id):
            _persist_conflict(db, record, 'stop_already_revealed', outcome)
            raise FileExistsError('exchange_stop_already_revealed')
        _persist_conflict(db, record, 'offer_already_resolved', outcome)
        raise FileExistsError('exchange_offer_already_resolved')
    if state == 'open':
        installed = practice.exchange_stop(record.attempt_id, record.offer_id,
                                           record.stop_hint_id, 'temporary')
        if installed:
            with db:
                db.execute('BEGIN IMMEDIATE')
                current = get_exchange(db, record.attempt_id, record.request_id)
                if current is not None and current.stage == PENDING:
                    update_stage(db, record.attempt_id, record.request_id, PREPARED)
            return get_exchange(db, record.attempt_id, record.request_id) or record
    # 'unknown' (practice unreachable) or 'missing' (ticket not loaded yet):
    # the exchange stays accepted but unverified; same parameters continue.
    return record


def _commit_confirm(db, record, practice):
    record = _refresh_conflict_from_offer(db, record)
    if record.stage == CONFIRMED:
        return record
    if record.stage == CANCELLED:
        raise FileExistsError('exchange_cancelled')
    if record.stage == CONFLICT:
        raise FileExistsError('exchange_disqualified')
    if record.stage == PENDING:
        record = _advance_prepare(db, record, practice)
        if record.stage == PENDING:
            # Still cannot verify the original offer: do not sign yet.
            return record
        if record.stage == CONFLICT:
            raise FileExistsError('exchange_disqualified')
    if record.stage != PREPARED:
        raise FileExistsError('exchange_stage_unavailable')

    attempt = get_attempt(db, record.attempt_id)
    edition = get_edition(db, attempt.edition_id)
    proposed = edition.hints[record.online_hint_id]
    receipt = OnlineReceipt(record.attempt_id, record.request_id, edition.edition_id,
                            record.online_hint_id, proposed['text'], proposed['candidates'])
    receipt_dict = asdict(receipt)
    receipt_text = json.dumps(receipt_dict, ensure_ascii=False)
    response_text = json.dumps({'status': 'issued', 'receipt': receipt_dict},
                               ensure_ascii=False)
    with db:
        db.execute('BEGIN IMMEDIATE')
        current = get_exchange(db, record.attempt_id, record.request_id)
        if current is None:
            raise KeyError('exchange_not_found')
        if current.stage == CONFIRMED:
            return current
        if current.stage == CANCELLED:
            raise FileExistsError('exchange_cancelled')
        if current.stage == CONFLICT:
            raise FileExistsError('exchange_disqualified')
        # Atomic cutoff: the formal online first receipt and the confirmed
        # exchange stage commit together.
        db.execute('''INSERT INTO online_requests (attempt_id, request_id, hint_id, response)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(attempt_id, request_id) DO UPDATE SET response = excluded.response''',
            (record.attempt_id, record.request_id, record.online_hint_id, response_text))
        update_stage(db, record.attempt_id, record.request_id, CONFIRMED,
                     receipt_text=receipt_text, clear_conflict=True)
    # Permanent stop propagation is idempotent; the temporary mark already
    # blocks first reveal even if this propagation is lost.
    if practice is not None:
        practice.exchange_stop(record.attempt_id, record.offer_id,
                               record.stop_hint_id, 'permanent')
    return get_exchange(db, record.attempt_id, record.request_id)


def _commit_cancel(db, record, practice):
    if record.stage == CANCELLED:
        if practice is not None:
            practice.exchange_release(record.attempt_id, record.offer_id,
                                      record.stop_hint_id)
        return record
    if record.stage == CONFIRMED:
        raise FileExistsError('exchange_confirmed')
    if record.stage == CONFLICT:
        raise FileExistsError('exchange_disqualified')
    with db:
        db.execute('BEGIN IMMEDIATE')
        current = get_exchange(db, record.attempt_id, record.request_id)
        if current is None:
            raise KeyError('exchange_not_found')
        if current.stage == CANCELLED:
            record = current
        elif current.stage == CONFIRMED:
            raise FileExistsError('exchange_confirmed')
        elif current.stage == CONFLICT:
            raise FileExistsError('exchange_disqualified')
        else:
            update_stage(db, record.attempt_id, record.request_id, CANCELLED)
            record = current
    # Lift the practice temporary stop so the still-open original item can be
    # first revealed again.  A settled (returned/revealed) local result keeps
    # governing the original ticket; cancellation never revives it.
    if practice is not None:
        practice.exchange_release(record.attempt_id, record.offer_id,
                                  record.stop_hint_id)
    return get_exchange(db, record.attempt_id, record.request_id) or record


def _prepare(db, params, practice):
    action = params['action']
    attempt_id = params['attempt_id']
    request_id = params['request_id']
    offer_id = params.get('offer_id')
    stop_hint_id = params.get('stop_hint_id')
    online_hint_id = params.get('online_hint_id')
    if not all(isinstance(value, str) and value.strip()
               for value in (offer_id, stop_hint_id, online_hint_id)):
        raise ValueError('exchange_prepare_fields_required')
    # Exchanges are only handled for attempts that have not submitted an answer.
    progress = read_progress(db, attempt_id)
    if progress.answered:
        raise FileExistsError('attempt_answered')
    # Unknown attempt/offer references are 404; bad hint selection is 422.
    attempt = progress.attempt
    offer, _offer_outcome = fetch_offer(db, attempt_id, offer_id)
    edition = get_edition(db, attempt.edition_id)
    option_ids = [option['id'] for option in offer.options]
    if stop_hint_id not in option_ids:
        raise ValueError('stop_hint_not_on_original_offer')
    if online_hint_id not in edition.hints:
        raise ValueError('unknown_online_hint')
    kept_hint_id = next(option_id for option_id in option_ids
                        if option_id != stop_hint_id)
    _gate(db, edition, attempt_id, offer, stop_hint_id, kept_hint_id, online_hint_id)

    existing = get_exchange(db, attempt_id, request_id)
    sibling = get_attempt_exchange(db, attempt_id)
    if existing is None and sibling is not None and sibling.request_id != request_id:
        raise FileExistsError('exchange_already_exists')
    if existing is not None:
        if (existing.offer_id != offer_id or existing.stop_hint_id != stop_hint_id
                or existing.kept_hint_id != kept_hint_id
                or existing.online_hint_id != online_hint_id):
            raise FileExistsError('exchange_arguments_changed')
        if existing.stage == CONFLICT:
            raise FileExistsError('exchange_disqualified')
        if existing.stage == PENDING:
            record = _advance_prepare(db, existing, practice)
            if record.stage == CONFLICT:
                raise FileExistsError('exchange_disqualified')
            return _document(record)
        return _document(existing)

    record = ExchangeRecord(attempt_id, request_id, offer_id, stop_hint_id,
                            kept_hint_id, online_hint_id, PENDING, None, None)
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            reserve_number(db, attempt_id, request_id, 'exchange')
            insert_exchange(db, record)
    except sqlite3.IntegrityError as exc:
        # A concurrent prepare won the same number or the one-exchange slot.
        raise FileExistsError('exchange_already_exists') from exc
    record = _advance_prepare(db, record, practice)
    if record.stage == CONFLICT:
        raise FileExistsError('exchange_disqualified')
    return _document(record)


def exchange(db, action, attempt_id, request_id, offer_id=None,
             stop_hint_id=None, online_hint_id=None, practice=None):
    if action not in ACTIONS:
        raise ValueError('unknown_exchange_action')
    if not isinstance(attempt_id, str) or not attempt_id.strip():
        raise ValueError('invalid_identifier:attempt_id')
    if not isinstance(request_id, str) or not request_id.strip():
        raise ValueError('invalid_identifier:request_id')
    params = {'action': action, 'attempt_id': attempt_id, 'request_id': request_id,
              'offer_id': offer_id, 'stop_hint_id': stop_hint_id,
              'online_hint_id': online_hint_id}
    if action == 'prepare':
        return _prepare(db, params, practice)

    record = get_exchange(db, attempt_id, request_id)
    if record is None:
        raise KeyError('exchange_not_found')
    if action == 'status':
        record = _refresh_conflict_from_offer(db, record)
        return _document(record)
    if action == 'confirm':
        return _document(_commit_confirm(db, record, practice))
    if action == 'cancel':
        return _document(_commit_cancel(db, record, practice))
    raise ValueError('unknown_exchange_action')
