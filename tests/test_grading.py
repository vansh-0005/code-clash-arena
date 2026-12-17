from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from utils import grading


@pytest.fixture(autouse=True)
def fake_secrets(monkeypatch):
    monkeypatch.setattr(
        grading, "st",
        SimpleNamespace(secrets={"jdoodle_client_id": "id", "jdoodle_client_secret": "secret"}),
    )


def mock_jdoodle(monkeypatch, body):
    resp = MagicMock()
    resp.json.return_value = body
    post = MagicMock(return_value=resp)
    monkeypatch.setattr(grading.requests, "post", post)
    return post, resp


# ---------- run_code_jdoodle ----------

def test_unsupported_language_raises():
    with pytest.raises(ValueError):
        grading.run_code_jdoodle("print(1)", "RUBY", "")


def test_successful_run(monkeypatch):
    mock_jdoodle(monkeypatch, {"output": " 42\n", "isCompiled": True,
                               "isExecutionSuccess": True, "cpuTime": "0.01", "memory": "9000"})
    r = grading.run_code_jdoodle("print(42)", "PY", "")
    assert r["status"] == "Accepted"
    assert r["stdout"] == "42"
    assert r["stderr"] == ""
    assert r["time_sec"] == pytest.approx(0.01)
    assert r["memory_kb"] == "9000"


def test_compile_error(monkeypatch):
    mock_jdoodle(monkeypatch, {"output": "error: expected ';'", "isCompiled": False,
                               "isExecutionSuccess": False})
    r = grading.run_code_jdoodle("int main(", "C++", "")
    assert r["status"] == "Error"
    assert "expected" in r["compile_output"]
    assert r["stdout"] == ""


def test_runtime_error(monkeypatch):
    mock_jdoodle(monkeypatch, {"output": "ZeroDivisionError", "isCompiled": True,
                               "isExecutionSuccess": False})
    r = grading.run_code_jdoodle("1/0", "PY", "")
    assert r["status"] == "Error"
    assert r["stderr"] == "ZeroDivisionError"
    assert r["compile_output"] == ""


def test_missing_cpu_time_gives_none(monkeypatch):
    mock_jdoodle(monkeypatch, {"output": "x", "cpuTime": None})
    assert grading.run_code_jdoodle("x", "PY", "")["time_sec"] is None


def test_rate_limit_raises_runtime_error(monkeypatch):
    mock_jdoodle(monkeypatch, {"statusCode": 429})
    with pytest.raises(RuntimeError, match="credit limit"):
        grading.run_code_jdoodle("print(1)", "PY", "")


def test_http_error_propagates(monkeypatch):
    _, resp = mock_jdoodle(monkeypatch, {})
    resp.raise_for_status.side_effect = grading.requests.HTTPError("500")
    with pytest.raises(grading.requests.HTTPError):
        grading.run_code_jdoodle("print(1)", "PY", "")


def test_payload_uses_language_config_and_stdin(monkeypatch):
    post, _ = mock_jdoodle(monkeypatch, {"output": "ok"})
    grading.run_code_jdoodle("code", "JAVA", "5 3")
    payload = post.call_args.kwargs["json"]
    assert payload["language"] == "java"
    assert payload["versionIndex"] == "4"
    assert payload["stdin"] == "5 3"
    assert payload["script"] == "code"
    assert payload["clientId"] == "id"


@pytest.mark.parametrize("lang", ["PY", "C++", "JAVA", "JS"])
def test_all_supported_languages_have_config(lang):
    assert {"language", "versionIndex"} <= set(grading.LANG_CONFIG[lang])


# ---------- run_sample_tests / grade_coding / grade_debug ----------

def fake_runner(outputs):
    it = iter(outputs)
    return lambda code, language, stdin: {"stdout": next(it), "status": "Accepted"}


def test_sample_tests_pass_and_fail(monkeypatch):
    monkeypatch.setattr(grading, "run_code_jdoodle", fake_runner(["3", "wrong"]))
    cases = [{"input": "1 2", "expected": "3"}, {"input": "2 2", "expected": "4"}]
    results = grading.run_sample_tests("code", "PY", cases)
    assert [r["passed"] for r in results] == [True, False]
    assert results[0]["input"] == "1 2"
    assert results[1]["expected"] == "4"


def test_expected_output_whitespace_is_stripped(monkeypatch):
    monkeypatch.setattr(grading, "run_code_jdoodle", fake_runner(["3"]))
    results = grading.run_sample_tests("code", "PY", [{"input": "", "expected": "3\n"}])
    assert results[0]["passed"] is True


def test_grade_debug_uses_same_path_as_coding(monkeypatch):
    monkeypatch.setattr(grading, "run_code_jdoodle", fake_runner(["ok"]))
    res = grading.grade_debug("fixed", "PY", [{"input": "", "expected": "ok"}])
    assert res[0]["passed"] is True


# ---------- aptitude / dispatch ----------

def test_grade_aptitude_correct_and_wrong():
    assert grading.grade_aptitude(2, 2) == [{"passed": True}]
    assert grading.grade_aptitude(1, 2) == [{"passed": False}]


def test_dispatch_aptitude():
    assert grading.grade("aptitude", selected_index=0, correct_index=0) == [{"passed": True}]


def test_dispatch_logic_has_no_deterministic_check():
    assert grading.grade("logic") == []


def test_dispatch_coding(monkeypatch):
    monkeypatch.setattr(grading, "run_code_jdoodle", fake_runner(["1"]))
    res = grading.grade("coding", code="c", language="PY", test_cases=[{"input": "", "expected": "1"}])
    assert res[0]["passed"] is True


def test_dispatch_unknown_type_raises():
    with pytest.raises(KeyError):
        grading.grade("trivia")


# ---------- pass_ratio ----------

def test_pass_ratio_empty_is_zero():
    assert grading.pass_ratio([]) == 0.0


def test_pass_ratio_partial():
    assert grading.pass_ratio([{"passed": True}, {"passed": False}, {"passed": True}, {"passed": False}]) == 0.5


def test_pass_ratio_all_and_none():
    assert grading.pass_ratio([{"passed": True}] * 3) == 1.0
    assert grading.pass_ratio([{"passed": False}] * 3) == 0.0


def test_pass_ratio_missing_key_counts_as_fail():
    assert grading.pass_ratio([{}, {"passed": True}]) == 0.5
