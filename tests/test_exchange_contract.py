"""Extra contract and edge coverage for the /exchange workflow.

The headline scenarios live in exchange_cases.py; these cases pin down the
HTTP error taxonomy (404/422/409), same-number continuation, restart recovery,
the candidate gate with existing formal hints, and practice-side stop/release
behaviour using the project's own HTTP harness.
"""
from concurrent.futures import ThreadPoolExecutor

from tests.support import ClassroomTest, post


class ExchangeContractTests(ClassroomTest):
    def setUp(self):
        super().setUp()
        self.start()
        self.issue_and_load(['abc', 'acd'])

    def prep(self, request_id='ex1', expect=200, **overrides):
        fields = {'action': 'prepare', 'attempt_id': 't1', 'request_id': request_id,
                  'offer_id': 'o1', 'stop_hint_id': 'acd', 'online_hint_id': 'ab'}
        fields.update(overrides)
        return self.t('/exchange', expect=expect, **fields)

    def act(self, action, request_id='ex1', expect=200, **overrides):
        fields = {'action': action, 'attempt_id': 't1', 'request_id': request_id}
        fields.update(overrides)
        return self.t('/exchange', expect=expect, **fields)

    # ---- error taxonomy -------------------------------------------------

    def test_unknown_references_are_404(self):
        self.act('status', request_id='never', expect=404)
        self.act('confirm', request_id='never', expect=404)
        self.act('cancel', request_id='never', expect=404)
        self.prep(request_id='ex1', expect=404, attempt_id='ghost')
        self.prep(request_id='ex1', expect=404, offer_id='o-missing')

    def test_invalid_fields_are_422(self):
        self.act('bogus', expect=422)
        self.t('/exchange', expect=422, action='prepare', attempt_id='t1',
               request_id='ex-missing-fields')
        self.t('/exchange', expect=422, action='status', attempt_id='t1',
               request_id='  ')
        self.act('status', expect=422, unexpected_field=1)
        self.prep(expect=422, stop_hint_id='abd')
        self.prep(expect=422, online_hint_id='zzz')

    def test_changed_parameters_on_same_number_are_409(self):
        self.assertEqual(self.prep()['status'], 'prepared')
        self.prep(expect=409, online_hint_id='ad')
        self.prep(expect=409, stop_hint_id='abc')
        # Same number and same parameters continue and return the stage.
        self.assertEqual(self.prep()['status'], 'prepared')

    def test_only_one_exchange_per_attempt(self):
        self.assertEqual(self.prep(request_id='ex1')['status'], 'prepared')
        self.prep(request_id='ex2', expect=409)
        self.act('status', request_id='ex2', expect=404)

    def test_prepare_after_first_answer_is_409(self):
        self.t('/answer', attempt_id='t1', answer_id='甲')
        self.prep(expect=409)

    # ---- gate arithmetic ------------------------------------------------

    def test_gate_counts_existing_formal_hints(self):
        issued = self.t('/hint', attempt_id='t1', request_id='formal-abd', hint_id='abd')
        self.assertEqual(issued['status'], 'issued')
        prepared = self.prep()
        self.assertEqual(prepared['status'], 'prepared')
        self.assertEqual(prepared['kept_hint_id'], 'abc')

    def test_gate_rejects_when_stop_combo_still_has_two(self):
        # stop abc with online abd keeps 甲、乙 together with abc -> two.
        self.prep(stop_hint_id='abc', online_hint_id='abd', expect=409)

    # ---- documents and lookup -------------------------------------------

    def test_status_document_and_lookup_share_the_number(self):
        doc = self.prep()
        self.assertEqual(doc, {
            'attempt_id': 't1', 'request_id': 'ex1', 'offer_id': 'o1',
            'stop_hint_id': 'acd', 'kept_hint_id': 'abc', 'online_hint_id': 'ab',
            'status': 'prepared'})
        status = self.act('status')
        self.assertEqual(status, doc)
        looked_up = self.t('/lookup', attempt_id='t1', request_id='ex1')
        self.assertEqual(looked_up, doc)

    # ---- lifecycle and restart recovery ---------------------------------

    def test_confirm_receipt_survives_restart_and_replays(self):
        self.assertEqual(self.prep()['status'], 'prepared')
        confirmed = self.act('confirm')
        self.assertEqual(confirmed['status'], 'confirmed')
        self.assertEqual(confirmed['receipt'], {
            'attempt_id': 't1', 'request_id': 'ex1', 'edition_id': 'touch-v1',
            'hint_id': 'ab', 'text': '左边线向内折。', 'candidates': ['甲', '乙']})
        self.restart()
        self.assertEqual(self.act('status')['receipt'], confirmed['receipt'])
        self.assertEqual(self.act('confirm')['receipt'], confirmed['receipt'])
        self.t('/lookup', attempt_id='t1', request_id='ex1')
        self.act('cancel', expect=409)

    def test_cancel_restores_stop_item_and_is_idempotent_across_restart(self):
        self.assertEqual(self.prep()['status'], 'prepared')
        self.assertEqual(self.act('cancel')['status'], 'cancelled')
        seen = self.p('/reveal', attempt_id='t1', offer_id='o1',
                      request_id='read-acd', hint_id='acd')
        self.assertEqual(seen['outcome']['kind'], 'revealed')
        self.assertEqual(seen['outcome']['hint']['id'], 'acd')
        self.restart()
        self.assertEqual(self.act('cancel')['status'], 'cancelled')
        # The restored item is fixed now; replay returns the original receipt.
        replay = self.p('/reveal', attempt_id='t1', offer_id='o1',
                        request_id='read-acd', hint_id='acd')
        self.assertEqual(replay, seen)
        self.assertEqual(self.t('/reconcile', attempt_id='t1', offer_id='o1'), seen)

    def test_pending_prepare_blocks_then_continues_after_restart(self):
        self.stop_practice()
        pending = self.prep()
        self.assertEqual(pending['status'], 'pending')
        self.assertNotIn('receipt', pending)
        self.t('/hint', expect=409, attempt_id='t1', request_id='h-blocked', hint_id='ab')
        self.t('/answer', expect=409, attempt_id='t1', answer_id='甲')
        self.restart()
        prepared = self.prep()
        self.assertEqual(prepared['status'], 'prepared')
        # Confirm while the desk is healthy signs the original receipt.
        confirmed = self.act('confirm')
        self.assertEqual(confirmed['status'], 'confirmed')
        self.assertEqual(confirmed['receipt']['hint_id'], 'ab')

    def test_confirm_while_unverified_returns_pending_then_succeeds(self):
        self.stop_practice()
        self.assertEqual(self.prep()['status'], 'pending')
        waiting = self.act('confirm')
        self.assertEqual(waiting['status'], 'pending')
        self.assertNotIn('receipt', waiting)
        self.restart()
        confirmed = self.act('confirm')
        self.assertEqual(confirmed['status'], 'confirmed')
        self.assertEqual(confirmed['receipt']['hint_id'], 'ab')

    # ---- practice desk stop endpoints -----------------------------------

    def test_practice_stop_and_release_endpoints(self):
        stopped = self.p('/exchange/stop', attempt_id='t1', offer_id='o1',
                         hint_id='acd', mode='temporary')
        self.assertEqual(stopped['status'], 'stopped')
        self.p('/reveal', expect=409, attempt_id='t1', offer_id='o1',
               request_id='r1', hint_id='acd')
        released = self.p('/exchange/release', attempt_id='t1', offer_id='o1',
                          hint_id='acd')
        self.assertEqual(released['status'], 'released')
        seen = self.p('/reveal', attempt_id='t1', offer_id='o1',
                      request_id='r1', hint_id='acd')
        self.assertEqual(seen['outcome']['hint']['id'], 'acd')
        # Releasing an absent mark is idempotent.
        self.assertEqual(self.p('/exchange/release', attempt_id='t1', offer_id='o1',
                                 hint_id='acd')['status'], 'released')

    # ---- disqualification after acceptance -----------------------------

    def test_stop_revealed_before_prepare_shows_conflict_and_blocks_continuation(self):
        seen = self.reveal_acd()
        self.prep(expect=409)
        status = self.act('status')
        self.assertEqual(status['status'], 'conflict')
        self.assertEqual(status['conflict']['reason'], 'stop_already_revealed')
        self.assertEqual(status['conflict']['outcome']['hint']['id'], 'acd')
        self.prep(expect=409)
        self.act('confirm', expect=409)
        self.act('cancel', expect=409)
        # The actual reveal original remains claimable and closes the lesson.
        self.assertEqual(self.p('/reveal', attempt_id='t1', offer_id='o1',
                                request_id='read1', hint_id='acd'), seen)
        self.assertEqual(self.t('/reconcile', attempt_id='t1', offer_id='o1'), seen)
        self.t('/answer', attempt_id='t1', answer_id='甲')
        sealed = self.t('/seal', attempt_id='t1', request_id='finish')
        self.assertEqual(sealed['status'], 'sealed')
        self.assertEqual([h['source'] for h in sealed['summary']['hints']], ['offline'])
        self.assertEqual(sealed['summary']['hints'][0]['receipt'], seen['outcome'])

    def test_stop_reveal_racing_stop_install_is_disqualified_after_reconcile(self):
        fields = {'action': 'prepare', 'attempt_id': 't1', 'request_id': 'ex-race',
                  'offer_id': 'o1', 'stop_hint_id': 'acd', 'online_hint_id': 'ab'}
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.relay.hold('/exchange/stop') as held:
                future = pool.submit(post, self.teacher.port, '/exchange', **fields)
                self.assertTrue(held.arrived.wait(5))
                # The stop mark is still held at the relay: the original ticket
                # can still first-reveal the stopped option on the practice desk.
                seen = self.p('/reveal', attempt_id='t1', offer_id='o1',
                              request_id='late-acd', hint_id='acd')
                self.assertEqual(seen['outcome']['kind'], 'revealed')
            status_code, _doc = future.result(timeout=15)
            self.assertIn(status_code, (200, 409))
        reconciled = self.t('/reconcile', attempt_id='t1', offer_id='o1')
        self.assertEqual(reconciled, seen)
        status = self.act('status', request_id='ex-race')
        self.assertEqual(status['status'], 'conflict')
        self.assertEqual(status['conflict']['reason'], 'stop_already_revealed')
        self.act('confirm', request_id='ex-race', expect=409)
        self.prep(request_id='ex-race', expect=409)
        self.t('/answer', attempt_id='t1', answer_id='甲')
        sealed = self.t('/seal', attempt_id='t1', request_id='finish-race')
        self.assertEqual(sealed['status'], 'sealed')
        self.assertEqual([h['source'] for h in sealed['summary']['hints']], ['offline'])

    def reveal_acd(self):
        return self.p('/reveal', attempt_id='t1', offer_id='o1',
                      request_id='read1', hint_id='acd')


class ExchangeGateShapeTests(ClassroomTest):
    """Candidate-gate shape cases on a non-default offer pair."""

    def setUp(self):
        super().setUp()
        self.start()
        self.issue_and_load(['acd', 'ad'])

    def exchange_prepare(self, stop_hint_id, online_hint_id, expect=200):
        return self.t('/exchange', expect=expect, action='prepare', attempt_id='t1',
                      request_id='ex-gate', offer_id='o1',
                      stop_hint_id=stop_hint_id, online_hint_id=online_hint_id)

    def test_kept_combination_must_keep_two_candidates(self):
        # online ab ∩ stop acd = {甲} (<2) but ab ∩ kept ad = {甲} (<2):
        # the kept option cannot support the replacement, so prepare is 409
        # and no exchange number is bound.
        self.exchange_prepare('acd', 'ab', expect=409)
        self.t('/exchange', expect=404, action='status', attempt_id='t1',
               request_id='ex-gate')

    def test_valid_pair_with_ad_kept(self):
        # Stop ad against online abc leaves {甲} (<2); keep acd:
        # abc ∩ acd = {甲, 丙} -> two candidates, prepare accepted.
        doc = self.exchange_prepare('ad', 'abc')
        self.assertEqual(doc['status'], 'prepared')
        self.assertEqual(doc['kept_hint_id'], 'acd')
