"""_ToolCallAccumulator: merging streamed OpenAI tool-call deltas."""
from __future__ import annotations

from types import SimpleNamespace

from engines.llm import _ToolCallAccumulator


def delta(idx=0, id=None, name=None, args=None):
    fn = None
    if name is not None or args is not None:
        fn = SimpleNamespace(name=name, arguments=args)
    return SimpleNamespace(index=idx, id=id, function=fn)


def test_single_call_streamed_in_fragments():
    acc = _ToolCallAccumulator()
    acc.add(delta(id="call_1", name="lookup_user"))
    acc.add(delta(args='{"full_'))
    acc.add(delta(args='name": "John Doe"}'))
    calls = acc.calls()
    assert calls == [
        {"id": "call_1", "name": "lookup_user", "arguments": {"full_name": "John Doe"}}
    ]


def test_two_parallel_calls_indexed():
    acc = _ToolCallAccumulator()
    acc.add(delta(idx=0, id="a", name="lookup_user", args='{"full_name": "'))
    acc.add(delta(idx=1, id="b", name="end_call", args='{"summary": '))
    acc.add(delta(idx=0, args='John Doe"}'))
    acc.add(delta(idx=1, args='"bye"}'))
    calls = acc.calls()
    assert len(calls) == 2
    assert calls[0]["id"] == "a" and calls[0]["arguments"] == {"full_name": "John Doe"}
    assert calls[1]["id"] == "b" and calls[1]["name"] == "end_call"


def test_malformed_json_arguments_degrade_gracefully():
    acc = _ToolCallAccumulator()
    acc.add(delta(id="c1", name="lookup_user"))
    acc.add(delta(args='{"full_name": "unclosed'))
    calls = acc.calls()
    assert calls[0]["arguments"] == {"_raw": '{"full_name": "unclosed'}


def test_empty_arguments_become_empty_dict():
    acc = _ToolCallAccumulator()
    acc.add(delta(id="c1", name="get_account_info"))
    assert acc.calls()[0]["arguments"] == {}


def test_name_resends_do_not_duplicate():
    acc = _ToolCallAccumulator()
    acc.add(delta(id="c1", name="lookup_user"))
    acc.add(delta(name="lookup_user"))  # some servers resend the full name
    acc.add(delta(args="{}"))
    assert acc.calls() == [
        {"id": "c1", "name": "lookup_user", "arguments": {}}
    ]


def test_shorter_name_resend_is_ignored():
    acc = _ToolCallAccumulator()
    acc.add(delta(id="c1", name="lookup_user"))
    acc.add(delta(name="lookup"))  # a shorter echo must not replace the real name
    assert acc.calls()[0]["name"] == "lookup_user"


def test_missing_index_defaults_to_zero():
    acc = _ToolCallAccumulator()
    acc.add(delta(id=None, name="end_call", args='{"summary":"x"}'))
    calls = acc.calls()
    assert calls[0]["id"] == "call_0"  # synthesized id when the server sent none


def test_call_without_name_is_skipped():
    acc = _ToolCallAccumulator()
    acc.add(delta(args="{}"))  # arguments but no name yet -> nothing finalizable
    assert acc.calls() == []
