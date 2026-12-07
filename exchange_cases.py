"""Request scenarios for the old classroom and for single-option exchange."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException

from tests.support import ClassroomTest, Relay, post


class ExchangeInputs(ClassroomTest):
    def setUp(self):
        super().setUp()
        self.start()
        self.issue_and_load(["abc", "acd"])

    def ask(self, hint_id="ab", request_id="h1", expect=200):
        return self.t("/hint", expect=expect, attempt_id="t1", request_id=request_id, hint_id=hint_id)

    def reveal(self, hint_id, expect=200):
        return self.p("/reveal", expect=expect, attempt_id="t1", offer_id="o1",
                      request_id="read1", hint_id=hint_id)

    def reconcile(self):
        return self.t("/reconcile", attempt_id="t1", offer_id="o1")

    def close_lesson(self):
        self.t("/answer", attempt_id="t1", answer_id="甲")
        result = self.t("/seal", attempt_id="t1", request_id="finish")
        self.assertEqual(result["status"], "sealed")
        self.restart()
        self.assertEqual(self.t("/lookup", attempt_id="t1", request_id="finish"), result)
        return result["summary"]["hints"]


class V1Cases(ExchangeInputs):
    def test_safe_original_option_without_return(self):
        first = self.ask()
        self.assertEqual(first["status"], "pending")
        self.assertEqual([(b["option"], b["candidates"]) for b in first["branches"]],
                         [("abc", ["甲", "乙"]), ("acd", ["甲"])])
        self.stop_teacher()
        seen = self.reveal("abc")
        self.open_teacher()
        self.assertEqual(self.ask(), first)
        self.assertEqual(self.reconcile(), seen)
        self.assertEqual(self.ask()["status"], "issued")

    def test_whole_return_loses_same_offer(self):
        result = self.t("/return", attempt_id="t1", offer_id="o1", request_id="return1")
        self.assertEqual(result["outcome"]["kind"], "returned")
        self.assertEqual(self.ask()["status"], "issued")
        self.assertEqual(self.reveal("abc", expect=409)["error"], "offer_already_returned")


class ExchangeCases(ExchangeInputs):
    def fields(self, action):
        fields = {"action": action, "attempt_id": "t1", "request_id": "exchange1"}
        if action == "prepare":
            fields.update(offer_id="o1", stop_hint_id="acd", online_hint_id="ab")
        return fields

    def exchange(self, action, expect=200, **overrides):
        return self.t("/exchange", expect=expect, **(self.fields(action) | overrides))

    def teacher_relay(self):
        relay = Relay(self.teacher.port)
        self.addCleanup(relay.running.close)
        return relay

    def test_kept_option_and_lost_confirmation(self):
        self.stop_practice()
        self.assertEqual(self.exchange("prepare")["status"], "pending")
        self.ask(expect=409)
        self.t("/answer", expect=409, attempt_id="t1", answer_id="甲")
        self.restart()
        prepared = self.exchange("prepare")
        self.assertEqual(prepared["status"], "prepared")
        self.assertEqual((prepared["offer_id"], prepared["stop_hint_id"], prepared["kept_hint_id"]),
                         ("o1", "acd", "abc"))
        self.exchange("prepare", expect=409, online_hint_id="ad")
        self.stop_teacher()
        self.reveal("acd", expect=409)
        seen = self.reveal("abc")
        self.open_teacher()
        self.assertEqual(self.reconcile(), seen)
        self.t("/issue", expect=409, attempt_id="t1", offer_id="o2",
               desk_id=self.desk, options=["abc", "acd"])
        relay = self.teacher_relay()
        dropped = relay.drop_next("/exchange")
        with self.assertRaises((OSError, HTTPException)):
            post(relay.port, "/exchange", **self.fields("confirm"))
        first = self.dropped_document(dropped)
        self.assertEqual(first["status"], "confirmed")
        self.assertEqual(first["receipt"]["hint_id"], "ab")
        self.restart()
        self.assertEqual(self.exchange("status")["receipt"], first["receipt"])
        self.assertEqual(self.exchange("confirm")["receipt"], first["receipt"])
        self.exchange("cancel", expect=409)
        self.assertEqual(self.close_lesson(), [
            {"source": "online", "receipt": first["receipt"]},
            {"source": "offline", "receipt": seen["outcome"]},
        ])

    def test_confirm_keeps_unsettled_offer_and_updates_eligibility(self):
        self.assertEqual(self.exchange("prepare")["status"], "prepared")
        self.assertEqual(self.exchange("confirm")["status"], "confirmed")
        self.assertEqual(self.t("/offer", attempt_id="t1", offer_id="o1")["status"], "pending")
        self.reveal("acd", expect=409)
        next_hint = self.ask("abd", "h2")
        self.assertEqual(next_hint["status"], "issued")
        self.assertEqual([b["candidates"] for b in next_hint["branches"]], [["甲", "乙"]])

    def test_late_confirm_cannot_follow_cancel(self):
        self.assertEqual(self.exchange("prepare")["status"], "prepared")
        relay = self.teacher_relay()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with relay.hold("/exchange") as held:
                future = pool.submit(post, relay.port, "/exchange", **self.fields("confirm"))
                self.assertTrue(held.arrived.wait(5))
                self.assertEqual(self.exchange("cancel")["status"], "cancelled")
            self.assertEqual(future.result(timeout=15)[0], 409)
        self.restart()
        self.assertEqual(self.exchange("cancel")["status"], "cancelled")
        self.stop_teacher()
        seen = self.reveal("acd")
        self.open_teacher()
        self.assertEqual(self.reconcile(), seen)
        self.assertEqual(self.close_lesson(), [{"source": "offline", "receipt": seen["outcome"]}])

    def test_acd_already_revealed_at_practice(self):
        seen = self.reveal("acd")
        self.exchange("prepare", expect=409)
        self.assertEqual(self.reveal("acd"), seen)
        self.assertEqual(self.reconcile(), seen)
        self.assertEqual(self.close_lesson(), [{"source": "offline", "receipt": seen["outcome"]}])

    def test_cancel_cannot_restore_returned_offer(self):
        self.assertEqual(self.exchange("prepare")["status"], "prepared")
        result = self.t("/return", attempt_id="t1", offer_id="o1", request_id="return1")
        self.assertEqual(result["outcome"]["kind"], "returned")
        self.assertEqual(self.exchange("cancel")["status"], "cancelled")
        self.restart()
        self.reveal("acd", expect=409)
        self.reveal("abc", expect=409)
        self.assertEqual(self.close_lesson(), [])
