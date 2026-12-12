import pytest

from llm_output_extract import loads_lenient
from llm_output_extract._lenient import parse_at


@pytest.mark.parametrize("text,expected", [
    ('{"a": 1}', {"a": 1}),
    ('[1, 2.5, "x", true, false, null]', [1, 2.5, "x", True, False, None]),
    ('"just a string"', "just a string"),
    ('{"u": "\\u00e9\\n"}', {"u": "\u00e9\n"}),
    ('{"nested": {"a": [1, {"b": null}]}}', {"nested": {"a": [1, {"b": None}]}}),
])
def test_strict_json_is_unchanged_and_unrepaired(text, expected):
    value, repairs = loads_lenient(text)
    assert value == expected
    assert repairs == []


@pytest.mark.parametrize("text,expected,repair", [
    ('{"a": 1,}', {"a": 1}, "trailing-comma"),
    ('[1, 2, 3,]', [1, 2, 3], "trailing-comma"),
    ("{'a': 'b'}", {"a": "b"}, "single-quotes"),
    ('{a: 1, b_2: 2}', {"a": 1, "b_2": 2}, "unquoted-keys"),
    ('{"a": True, "b": False, "c": None}', {"a": True, "b": False, "c": None}, "python-literal"),
    ('// note\n{"a": 1}', {"a": 1}, "comments"),
    ('{"a": 1 /* inline */}', {"a": 1}, "comments"),
    ('{"a": 1, "b": 2,, }', {"a": 1, "b": 2}, "extra-comma"),
    ('{"a": 1 "b": 2}', {"a": 1, "b": 2}, "missing-comma"),
    ('[1 2 3]', [1, 2, 3], "missing-comma"),
    ('{a = 1}', {"a": 1}, "equals-separator"),
    ('{"a": .5, "b": 2.}', {"a": 0.5, "b": 2.0}, "number-format"),
    ('{"a": +3}', {"a": 3}, "leading-plus"),
    ('{"a": NaN, "b": Infinity}', {"a": None, "b": None}, "nan-as-null"),
    ('{"a": undefined}', {"a": None}, "undefined-as-null"),
    ('{"a": \u201csmart\u201d}', {"a": "smart"}, "smart-quotes"),
    ('{"a": "x\\qy"}', {"a": "xqy"}, "invalid-escape"),
    ('{a: hello world}', {"a": "hello world"}, "unquoted-value"),
    ('\ufeff{"a": 1}', {"a": 1}, "bom"),
])
def test_repairs(text, expected, repair):
    value, repairs = loads_lenient(text)
    assert value == expected
    assert repair in repairs


def test_strings_keep_comment_markers_and_commas():
    value, repairs = loads_lenient('{"url": "http://x.y//z", "s": "a,}b", "q": "it\'s"}')
    assert value == {"url": "http://x.y//z", "s": "a,}b", "q": "it's"}
    assert repairs == []


def test_apostrophe_inside_single_quoted_string():
    value, _ = loads_lenient("{'msg': 'it\\'s fine'}")
    assert value == {"msg": "it's fine"}


def test_newline_inside_string_is_kept():
    value, repairs = loads_lenient('{"a": "line1\nline2"}')
    assert value == {"a": "line1\nline2"}
    assert "newline-in-string" in repairs


@pytest.mark.parametrize("text,expected", [
    ('{"partial": [1, 2', {"partial": [1, 2]}),
    ('{"a": 1, "b": "untermin', {"a": 1, "b": "untermin"}),
    ('{"a": {"b": [1, 2], "c":', {"a": {"b": [1, 2]}}),
    ('[1, 2, {"x": "y', [1, 2, {"x": "y"}]),
    ('{"a": 1, "b":', {"a": 1}),
    ('{"a": 1, "bc"', {"a": 1}),
    ('{"items": [{"id": 1}, {"id": 2}, {"id"', {"items": [{"id": 1}, {"id": 2}, {}]}),
    ('{"a": 1, "ok": fa', {"a": 1, "ok": False}),
    ('{"a": [1, nul', {"a": [1, None]}),
])
def test_truncated_json_is_closed(text, expected):
    p = parse_at(text, 0)
    assert p is not None
    assert p.value == expected
    assert "truncated" in p.repairs


@pytest.mark.parametrize("text", ['{"a": [1, 2}', 'hello', '', '[}', '{"a"}', '{"a": }'])
def test_unparseable(text):
    with pytest.raises(ValueError):
        loads_lenient(text)


def test_lone_brace_is_completed_as_truncated():
    assert loads_lenient("{") == ({}, ["truncated"])


def test_trailing_text_rejected_by_loads_lenient():
    with pytest.raises(ValueError):
        loads_lenient('{"a": 1} extra')


def test_deep_nesting_does_not_crash():
    assert parse_at("[" * 5000, 0) is None or True
    assert loads_lenient("[" * 50 + "]" * 50)[0] is not None


@pytest.mark.parametrize("text,expected,other_repairs", [
    ('{"a": 1, "a": 2}', {"a": 2}, []),
    ('{"a": 1, "\\u0061": 2}', {"a": 2}, []),
    ('{"outer": [{"a": 1, "a": 2}, {"a": 3}], "b": 1, "b": 2}', {"outer": [{"a": 2}, {"a": 3}], "b": 2}, []),
    ("{a: 1, 'a': 2,}", {"a": 2}, ["unquoted-keys", "single-quotes", "trailing-comma"]),
    ('{"a": 1, "a": 2', {"a": 2}, ["truncated"]),
])
def test_duplicate_keys_are_reported(text, expected, other_repairs):
    value, repairs = loads_lenient(text)
    assert value == expected
    assert repairs.count("duplicate-keys") == 1
    assert set(repairs) == {"duplicate-keys", *other_repairs}


def test_keys_in_separate_objects_are_not_duplicates():
    value, repairs = loads_lenient('[{"a": 1}, {"a": 2}]')
    assert value == [{"a": 1}, {"a": 2}]
    assert repairs == []
