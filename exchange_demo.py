"""Standalone end-to-end demo for the single-option exchange.

Runs two real SQLite-backed HTTP services (teacher and practice, each with its
own database) on 127.0.0.1 ephemeral ports, drives the headline exchange and
the cancel-and-restore branch, and prints POINTWISE_SCENARIO lines whose
``actual`` values are taken from the real HTTP responses.

Run from the repository root:  python3 -B exchange_demo.py
"""
import json
import tempfile
from pathlib import Path

from practice.http import serve_practice
from teacher.http import PracticeClient, serve_teacher
from tests.support import RunningServer, post


def call(port, path, expect=200, **params):
    status, document = post(port, path, **params)
    if expect is not None:
        assert status == expect, (path, status, document)
    return status, document


def start_stack(directory):
    practice_path = str(Path(directory) / 'practice.sqlite')
    teacher_path = str(Path(directory) / 'teacher.sqlite')
    practice = RunningServer(serve_practice(practice_path, 'desk-a', 0))
    client = PracticeClient('desk-a', practice.port)
    teacher = RunningServer(serve_teacher(teacher_path, client, 0))
    return teacher, practice


def stop_stack(teacher, practice):
    teacher.close()
    practice.close()


def headline(directory):
    teacher, practice = start_stack(directory)
    try:
        call(teacher.port, '/seed')
        call(teacher.port, '/start', attempt_id='t1', learner_id='learner-1',
             edition_id='touch-v1')
        _status, issued = call(teacher.port, '/issue', attempt_id='t1', offer_id='o1',
                                desk_id='desk-a', options=['abc', 'acd'])
        ticket = issued['ticket']
        call(practice.port, '/load', ticket=ticket)

        prepare_body = {'action': 'prepare', 'attempt_id': 't1',
                        'request_id': 'exchange1', 'offer_id': 'o1',
                        'stop_hint_id': 'acd', 'online_hint_id': 'ab'}
        _st, prepared = call(teacher.port, '/exchange', **prepare_body)
        assert prepared['status'] == 'prepared', prepared

        # The stopped item cannot be first-revealed under the temporary stop.
        stop_status, stopped = call(practice.port, '/reveal', expect=409,
                                    attempt_id='t1', offer_id='o1',
                                    request_id='read-stop', hint_id='acd')
        assert stopped['error'] == 'exchange_stop_active', stopped

        # The kept option is still first-revealable on the original ticket.
        _st, seen = call(practice.port, '/reveal', attempt_id='t1', offer_id='o1',
                         request_id='read-kept', hint_id='abc')
        _st, reconciled = call(teacher.port, '/reconcile', attempt_id='t1', offer_id='o1')
        assert reconciled == seen

        _st, confirmed = call(teacher.port, '/exchange', action='confirm',
                             attempt_id='t1', request_id='exchange1')
        assert confirmed['status'] == 'confirmed', confirmed
        assert confirmed['receipt']['hint_id'] == 'ab'

        call(teacher.port, '/answer', attempt_id='t1', answer_id='甲')
        _st, sealed = call(teacher.port, '/seal', attempt_id='t1', request_id='finish')
        assert sealed['status'] == 'sealed', sealed

        # Restart both desks on the same two databases and reclaim originals.
        stop_stack(teacher, practice)
        teacher, practice = start_stack(directory)
        _st, status_doc = call(teacher.port, '/exchange', action='status',
                               attempt_id='t1', request_id='exchange1')
        assert status_doc['receipt'] == confirmed['receipt']
        _st, confirm_replay = call(teacher.port, '/exchange', action='confirm',
                                   attempt_id='t1', request_id='exchange1')
        assert confirm_replay['receipt'] == confirmed['receipt']
        _st, lookup = call(teacher.port, '/lookup', attempt_id='t1', request_id='finish')
        assert lookup == sealed

        record = {
            'case_id': 'ex-headline',
            'input': {'prepare': prepare_body, 'offer_options': ticket['options'],
                      'reveal_kept': 'abc', 'answer': '甲'},
            'expected': {'prepare_status': 'prepared', 'stopped_reveal': 409,
                         'confirm_status': 'confirmed', 'closeout_sources': ['online', 'offline']},
            'actual': {'prepare_status': prepared['status'],
                       'stopped_reveal_status': stop_status,
                       'stopped_error': stopped['error'],
                       'confirm_status': confirmed['status'],
                       'receipt': confirmed['receipt'],
                       'closeout_hints': sealed['summary']['hints'],
                       'restart_status': status_doc['status'],
                       'replay_receipt_equal': confirm_replay['receipt'] == confirmed['receipt']},
            'downstream_expected': {'online': confirmed['receipt'],
                                    'offline': seen['outcome']},
            'downstream_actual': {'online': sealed['summary']['hints'][0]['receipt'],
                                  'offline': sealed['summary']['hints'][1]['receipt']},
            'code_paths': ['teacher/exchange.py', 'teacher/exchange_store.py',
                           'teacher/online.py', 'practice/exchange_stop.py',
                           'practice/reveal.py', 'closeout/seal.py'],
            'oracle': 'abc 与 acd 两支，拟签 ab 与停换项 acd 合看只留甲（少于二），'
                      '与保留项 abc 合看留甲乙（至少二）；临停挡住 acd 首揭，abc 原单实揭；'
                      '确认签出线上 ab 原执并永久停用 acd，收课列线上 ab 与现场 abc 原执。',
        }
        print('POINTWISE_SCENARIO ' + json.dumps(record, ensure_ascii=False, separators=(',', ':')),
              flush=True)
        return sealed
    finally:
        stop_stack(teacher, practice)


def cancel_branch(directory):
    teacher, practice = start_stack(directory)
    try:
        call(teacher.port, '/seed')
        call(teacher.port, '/start', attempt_id='t2', learner_id='learner-2',
             edition_id='touch-v1')
        _st, issued = call(teacher.port, '/issue', attempt_id='t2', offer_id='o1',
                           desk_id='desk-a', options=['abc', 'acd'])
        call(practice.port, '/load', ticket=issued['ticket'])
        _st, prepared = call(teacher.port, '/exchange', action='prepare',
                             attempt_id='t2', request_id='ex-cancel', offer_id='o1',
                             stop_hint_id='acd', online_hint_id='ab')
        assert prepared['status'] == 'prepared'
        _st, cancelled = call(teacher.port, '/exchange', action='cancel',
                               attempt_id='t2', request_id='ex-cancel')
        assert cancelled['status'] == 'cancelled'
        _st, seen = call(practice.port, '/reveal', attempt_id='t2', offer_id='o1',
                         request_id='read-acd', hint_id='acd')
        assert seen['outcome']['kind'] == 'revealed'
        _st, reconciled = call(teacher.port, '/reconcile', attempt_id='t2', offer_id='o1')
        assert reconciled == seen
        call(teacher.port, '/answer', attempt_id='t2', answer_id='甲')
        _st, sealed = call(teacher.port, '/seal', attempt_id='t2', request_id='finish2')
        assert sealed['status'] == 'sealed'
        record = {
            'case_id': 'ex-cancel-restore',
            'input': {'prepare': {'stop_hint_id': 'acd', 'online_hint_id': 'ab'},
                      'action': 'cancel', 'reveal_after_cancel': 'acd'},
            'expected': {'cancel_status': 'cancelled', 'acd_reveal_after_cancel': 200,
                         'closeout_sources': ['offline']},
            'actual': {'cancel_status': cancelled['status'],
                       'acd_reveal_hint': seen['outcome']['hint']['id'],
                       'closeout_hints': sealed['summary']['hints']},
            'code_paths': ['teacher/exchange.py', 'practice/exchange_stop.py',
                           'practice/reveal.py'],
            'oracle': '撤销裁决提交即截止并删除练习台临停标记；未结原单的 acd 恢复可首揭，'
                      '本次线上 ab 从未签出，收课只有现场 acd 原执。',
        }
        print('POINTWISE_SCENARIO ' + json.dumps(record, ensure_ascii=False, separators=(',', ':')),
              flush=True)
    finally:
        stop_stack(teacher, practice)


def main():
    with tempfile.TemporaryDirectory(prefix='qingting-exchange-demo-') as directory:
        headline(directory)
        cancel_branch(directory)


if __name__ == '__main__':
    main()
