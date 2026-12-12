import json

import pytest

from conftest import fence
from llm_output_extract.cli import main


@pytest.fixture
def reply(tmp_path):
    p = tmp_path / "reply.txt"
    p.write_text("Here you go:\n" + fence("{\n  name: 'Ada',\n  \"age\": 36,\n}") + "\nDone.", encoding="utf-8")
    return str(p)


def test_extract_from_file(reply, capsys):
    assert main([reply]) == 0
    assert json.loads(capsys.readouterr().out) == {"name": "Ada", "age": 36}


def test_extract_from_stdin(reply, capsys, monkeypatch):
    import io
    data = open(reply, "rb").read()
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(data)))
    assert main([]) == 0
    assert json.loads(capsys.readouterr().out) == {"name": "Ada", "age": 36}


def test_report(reply, capsys):
    assert main([reply, "--report", "--compact"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["source"] == "fence"
    assert set(rep["repairs"]) == {"unquoted-keys", "single-quotes", "trailing-comma"}


def test_strict_exit_code(reply, capsys):
    assert main([reply, "--strict"]) == 3
    assert "needed repairs" in capsys.readouterr().err


def test_no_repair(reply, capsys):
    assert main([reply, "--no-repair"]) == 1


def test_nothing_found(tmp_path, capsys):
    p = tmp_path / "x.txt"
    p.write_text("plain text only", encoding="utf-8")
    assert main([str(p)]) == 1
    assert "no JSON" in capsys.readouterr().err


def test_schema_pass_and_fail(reply, tmp_path, capsys):
    ok = tmp_path / "ok.json"
    ok.write_text(json.dumps({"type": "object", "required": ["name", "age"]}), encoding="utf-8")
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"type": "object", "properties": {"age": {"type": "string"}}}), encoding="utf-8")
    assert main([reply, "--schema", str(ok), "--compact"]) == 0
    assert capsys.readouterr().out.strip() == '{"name":"Ada","age":36}'
    assert main([reply, "--schema", str(bad)]) == 3
    err = capsys.readouterr().err
    assert "does not match the schema" in err and "$.age" in err


def test_schema_errors(reply, tmp_path, capsys):
    assert main([reply, "--schema", str(tmp_path / "missing.json")]) == 2
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert main([reply, "--schema", str(broken)]) == 2
    remote = tmp_path / "remote.json"
    remote.write_text(json.dumps({"$ref": "https://example.com/s.json"}), encoding="utf-8")
    assert main([reply, "--schema", str(remote)]) == 2


def test_missing_file(capsys):
    assert main(["/nonexistent/reply.txt"]) == 2


def test_all_and_report_all(tmp_path, capsys):
    p = tmp_path / "r.txt"
    p.write_text('{"a": 1}\n' + fence('{"b": 2}'), encoding="utf-8")
    assert main([str(p), "--all"]) == 0
    assert json.loads(capsys.readouterr().out) == [{"b": 2}, {"a": 1}]
    assert main([str(p), "--all", "--report"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert [r["value"] for r in rep] == [{"b": 2}, {"a": 1}]


def test_tag(tmp_path, capsys):
    p = tmp_path / "r.txt"
    p.write_text("<answer>one</answer><answer>two</answer>", encoding="utf-8")
    assert main([str(p), "--tag", "answer"]) == 0
    assert capsys.readouterr().out.strip() == "two"
    assert main([str(p), "--tag", "answer", "--all"]) == 0
    assert capsys.readouterr().out.strip() == "one\ntwo"
    assert main([str(p), "--tag", "nope"]) == 1


def test_check_prints_nothing(reply, capsys):
    assert main([reply, "--check"]) == 0
    assert capsys.readouterr().out == ""


def test_unicode_output(tmp_path, capsys):
    p = tmp_path / "r.txt"
    p.write_text('{"city": "Pune", "note": "caf\u00e9 \u0928\u092e\u0938\u094d\u0924\u0947"}', encoding="utf-8")
    assert main([str(p), "--compact"]) == 0
    assert "caf\u00e9" in capsys.readouterr().out


def test_version(capsys):
    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0
    assert "0.1.0" in capsys.readouterr().out


@pytest.mark.parametrize("text", ['{"a": 1, "a": 2}', '{a: 1, a: 2,}'])
def test_strict_rejects_duplicate_keys(text, tmp_path, capsys):
    p = tmp_path / "duplicate.json"
    p.write_text(text, encoding="utf-8")
    assert main([str(p), "--report", "--strict"]) == 3
    captured = capsys.readouterr()
    assert "duplicate-keys" in captured.err
    report = json.loads(captured.out)
    assert report["value"] == {"a": 2}
    assert report["repairs"].count("duplicate-keys") == 1
