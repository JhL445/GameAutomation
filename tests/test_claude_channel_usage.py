"""Accounting must stay offline and separate other turns from channel traffic."""

import json
from unittest import TestCase

from scripts.claude_channel_usage import FIELDS, measure


class UsageTests(TestCase):
    def setUp(self):
        self.ref = "GA-CH-0123456789AB"
        self.reply = {
            "ref": self.ref,
            "choice": "wait",
            "scene": "ENTRY",
            "reason": "等待",
        }
        self.receipts = {self.ref: {"session": "bound", "response": self.reply}}
        event = json.dumps({"ref": self.ref, "game": "nte", "kind": "review", "mode": "replay"})
        self.request = self.entry("user", '<channel source="ga_control">' + event + "</channel>")
        self.call = self.entry(
            "assistant",
            [
                {
                    "type": "tool_use",
                    "name": "mcp__ga_control__current_frame",
                    "input": {"ref": self.ref},
                }
            ],
        )
        self.answer = self.entry(
            "assistant", [{"type": "text", "text": json.dumps(self.reply)}], "final"
        )

    @staticmethod
    def entry(role, content, key="req", **extra):
        return json.dumps(
            {
                "sessionId": "bound",
                "type": role,
                "requestId": key,
                "message": {
                    "content": content,
                    "id": key,
                    "stop_reason": "end_turn",
                    "model": "sample",
                    "usage": dict(zip(FIELDS, (1, 2, 3, 4), strict=True)),
                },
                **extra,
            }
        )

    def test_counts_model_calls_not_content_blocks(self):
        lines = [
            self.request,
            self.entry("assistant", [{"type": "thinking"}]),
            self.call,
            self.entry("user", [{"type": "tool_result", "is_error": True}]),
            self.entry("assistant", [], "side", isSidechain=True),
            self.answer,
        ]
        result = measure(lines, "bound", self.receipts)[self.ref]
        self.assertEqual([result[k] for k in FIELDS], [2, 4, 6, 8])
        self.assertEqual(result["new_input"], 6)
        self.assertEqual((result["calls"], result["reads"], result["errors"]), (2, 1, 1))
        self.assertNotIn("reason", str(result))

    def test_pair_is_one_tool_call(self):
        data = {"frame_source": {"frame_id": 2, "captured_ns": 1}}
        event = {
            "ref": self.ref,
            "game": "zzz",
            "kind": "plan",
            "mode": "replay",
            "data": data,
        }
        prompt = self.entry(
            "user", '<channel source="ga_control">' + json.dumps(event) + "</channel>"
        )
        packet = json.loads(self.call)
        args = packet["message"]["content"][0]["input"]
        args.update(view="pair", frame_id=2)
        stats = measure([prompt, json.dumps(packet), self.answer], "bound", self.receipts)
        self.assertEqual(stats[self.ref]["reads"], 1)
        args["frame_id"] = 1
        with self.assertRaises(ValueError):
            measure([prompt, json.dumps(packet), self.answer], "bound", self.receipts)

    def test_research_counts_only_bound_results_without_exporting_contents(self):
        use = self.entry(
            "assistant",
            [
                {
                    "type": "tool_use",
                    "name": "WebSearch",
                    "id": "one",
                    "input": {"query": "private"},
                },
                {
                    "type": "tool_use",
                    "name": "Read",
                    "id": "two",
                    "input": {"file_path": "private"},
                },
            ],
        )
        result = self.entry(
            "user",
            [
                {"type": "tool_result", "tool_use_id": "one", "content": "private"},
                {"type": "tool_result", "tool_use_id": "two", "is_error": True},
            ],
        )
        row = measure([self.request, use, result, self.answer], "bound", self.receipts)[self.ref]
        self.assertEqual(row["research_tools"], {"WebSearch": 1})
        self.assertEqual(row["errors"], 1)
        self.assertNotIn("private", str(row))
        with self.assertRaises(ValueError):
            measure([self.request, use, self.answer], "bound", self.receipts)

    def test_citation_must_match_successful_web_result_in_this_request(self):
        url = "https://example.org/123"
        use = self.entry(
            "assistant",
            [
                {
                    "type": "tool_use",
                    "name": "WebSearch",
                    "id": "query",
                    "input": {"query": "private"},
                },
            ],
        )
        for text, error, expected in [
            (url, True, False),
            (url + "4", False, False),
            ("[" + url + "]", False, True),
        ]:
            result = self.entry(
                "user",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": "query",
                        "content": text,
                        "is_error": error,
                    }
                ],
            )
            row = measure(
                [self.request, use, result, self.answer],
                "bound",
                self.receipts,
                citations={self.ref: url},
            )[self.ref]
            self.assertEqual(row["source_matched"], expected)
            self.assertNotIn(url, str(row))

    def test_only_correlated_native_tool_announcement_is_not_an_interruption(self):
        request = json.dumps(dict(json.loads(self.request), promptId="p"))
        search = self.entry(
            "assistant",
            [
                {"type": "tool_use", "name": "ToolSearch", "id": "lookup", "input": {}},
            ],
        )
        found = self.entry(
            "user",
            [
                {"type": "tool_result", "tool_use_id": "lookup", "content": "Read"},
            ],
            promptId="p",
            uuid="found",
        )
        msg = (
            "<system-reminder>\nBeing added to this conversation: Read. "
            "The announcement after this result says how to call it.\n</system-reminder>"
        )
        tags = {"parentUuid": "found", "isMeta": True, "turnCompanion": True, "promptId": "p"}
        notice = self.entry("user", msg, **tags)
        prefix = [request, search, found]
        good = measure([*prefix, notice, self.answer], "bound", self.receipts)
        self.assertEqual(good[self.ref]["research_tools"], {"ToolSearch": 1})
        for other in (
            {"isMeta": False},
            {"promptId": "bad"},
            {"parentUuid": "bad"},
            {"turnCompanion": False},
        ):
            fake = self.entry("user", msg, **{**tags, **other})
            with self.assertRaises(ValueError):
                measure([*prefix, fake, self.answer], "bound", self.receipts)
        for lines in (
            [*prefix, notice, notice],
            [request, notice],
            [*prefix, self.entry("user", msg + "extra", **tags)],
        ):
            with self.assertRaises(ValueError):
                measure([*lines, self.answer], "bound", self.receipts)

    def test_partial_or_unrelated_turn_is_not_a_success(self):
        for lines in (
            [self.request],
            [self.request, self.entry("user", "other"), self.answer],
            [self.request, self.answer.replace("wait", "hold")],
        ):
            with self.assertRaises(ValueError):
                measure(lines, "bound", self.receipts)
        with self.assertRaises(ValueError):
            measure([self.request, self.answer], "another", self.receipts)
