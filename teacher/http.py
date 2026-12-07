import argparse
import json
from dataclasses import asdict
from functools import partial
from http.client import HTTPException
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from closeout.retrieve import lookup
from closeout.seal import init_summaries, seal
from learners.answers import answer, init_answers
from learners.attempts import init_attempts, start
from learners.history import read_attempt_history
from lessons.catalog import get_edition, init_editions
from lessons.drafts import get_draft, init_drafts, save_draft
from lessons.publication import publish
from lessons.seed import seed_lessons
from lessons.validation import check_publication
from practice.http import JsonRequestHandler, open_database
from teacher.exchange import exchange
from teacher.exchange_store import init_exchanges
from teacher.issue import issue
from teacher.online import hint, init_online_requests
from teacher.returns import init_returns, reconcile_offer, return_offer
from teacher.status import fetch_offer, init_offers, offer_status


class PracticeClient:
    def __init__(self, desk_id, port, timeout=3):
        self.desk_id = desk_id
        self.base = f'http://127.0.0.1:{port}'
        self.timeout = timeout

    def _post(self, path, body):
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        request = Request(self.base + path, data=data,
                          headers={'Content-Type': 'application/json'})
        opener = build_opener(ProxyHandler({}))
        try:
            with opener.open(request, timeout=self.timeout) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            try:
                return exc.code, json.load(exc)
            except (ValueError, RecursionError):
                return exc.code, None
        except (OSError, HTTPException, ValueError, RecursionError):
            return None, None

    def _consult(self, path, offer):
        if offer.desk_id != self.desk_id:
            return None
        status, result = self._post(path, {'attempt_id': offer.attempt_id,
                                           'offer_id': offer.offer_id})
        if status == 200 and isinstance(result, dict) and result.get('status') == 'resolved':
            return result.get('outcome')
        return None

    def result(self, offer):
        return self._consult('/result', offer)

    def surrender(self, offer):
        return self._consult('/surrender', offer)

    def exchange_probe(self, attempt_id, offer_id):
        """Return ('open', None), ('result', outcome), ('missing', None)
        or ('unknown', None) when the practice desk cannot be reached."""
        status, document = self._post('/result',
                                      {'attempt_id': attempt_id, 'offer_id': offer_id})
        if status == 200 and isinstance(document, dict):
            if document.get('status') == 'resolved':
                return 'result', document.get('outcome')
            return 'open', None
        if status == 404:
            return 'missing', None
        return 'unknown', None

    def exchange_stop(self, attempt_id, offer_id, hint_id, mode='temporary'):
        status, _ = self._post('/exchange/stop', {
            'attempt_id': attempt_id, 'offer_id': offer_id,
            'hint_id': hint_id, 'mode': mode})
        return status == 200

    def exchange_release(self, attempt_id, offer_id, hint_id):
        status, _ = self._post('/exchange/release', {
            'attempt_id': attempt_id, 'offer_id': offer_id, 'hint_id': hint_id})
        return status == 200


def _document(operation, *args, **kwargs):
    return asdict(operation(*args, **kwargs))


def _as_document(operation):
    def apply(*args, **kwargs):
        return _document(operation, *args, **kwargs)

    from functools import update_wrapper
    return update_wrapper(apply, operation)


class TeacherRequestHandler(JsonRequestHandler):
    def operations(self, db):
        practice = self.server.practice

        def issue_at_desk(attempt_id, offer_id, desk_id, options):
            if desk_id != practice.desk_id:
                raise ValueError('unregistered_desk')
            return issue(db, attempt_id, offer_id, desk_id, options)

        def proof(draft_id):
            return asdict(check_publication(get_draft(db, draft_id)))

        def read_offer(attempt_id, offer_id):
            _, outcome = fetch_offer(db, attempt_id, offer_id)
            return offer_status(outcome)

        def reconcile(attempt_id, offer_id):
            return reconcile_offer(db, attempt_id, offer_id, practice.result)

        def surrender(attempt_id, offer_id, request_id):
            return return_offer(db, attempt_id, offer_id, request_id, practice.surrender)

        def exchange_route(action, attempt_id, request_id, offer_id=None,
                           stop_hint_id=None, online_hint_id=None):
            return exchange(db, action, attempt_id, request_id,
                           offer_id=offer_id, stop_hint_id=stop_hint_id,
                           online_hint_id=online_hint_id, practice=practice)

        return {
            '/seed': partial(seed_lessons, db),
            '/draft/save': _as_document(partial(save_draft, db)),
            '/draft/read': _as_document(partial(get_draft, db)),
            '/proof': proof,
            '/publish': partial(publish, db),
            '/edition': _as_document(partial(get_edition, db)),
            '/start': _as_document(partial(start, db)),
            '/history': _as_document(partial(read_attempt_history, db)),
            '/issue': issue_at_desk,
            '/hint': partial(hint, db),
            '/offer': read_offer,
            '/reconcile': reconcile,
            '/return': surrender,
            '/answer': _as_document(partial(answer, db)),
            '/seal': partial(seal, db),
            '/lookup': partial(lookup, db),
            '/exchange': exchange_route,
        }


def serve_teacher(db_path, practice, port=8080):
    with open_database(db_path) as db:
        init_drafts(db)
        init_editions(db)
        init_attempts(db)
        init_answers(db)
        init_offers(db)
        init_online_requests(db)
        init_returns(db)
        init_summaries(db)
        init_exchanges(db)
    server = ThreadingHTTPServer(('127.0.0.1', port), TeacherRequestHandler)
    server.db_path = db_path
    server.practice = practice
    return server


def main():
    parser = argparse.ArgumentParser(description='Run the classroom teacher desk')
    parser.add_argument('--db', required=True)
    parser.add_argument('--desk', default='desk-a')
    parser.add_argument('--practice-port', type=int, default=8081)
    parser.add_argument('--port', type=int, default=8080)
    args = parser.parse_args()
    practice = PracticeClient(args.desk, args.practice_port)
    with serve_teacher(args.db, practice, args.port) as server:
        print(f'Teacher desk: http://127.0.0.1:{server.server_port}', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
