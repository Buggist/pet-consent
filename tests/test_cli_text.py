"""petctl CLI: the reply text is the protocol, and exit codes stay stable."""

from __future__ import annotations

import time
from argparse import Namespace

import pytest

from app import cli


class FakeApi:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls: list[tuple] = []

    def __call__(self, method, path, body=None, timeout=5.0):
        self.calls.append((method, path, body))
        if not self.responses:
            raise AssertionError(f"unexpected call {method} {path}")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_identity_falls_back_to_the_dsh_session(monkeypatch):
    monkeypatch.setenv("DSH_SESSION_ID", "session-ac004ca4-1fdc-4f10-b066-fe93c2b1639c")
    assert cli._requester(Namespace(requester=None)) == "dsh:ac004ca4"


def test_explicit_requester_beats_the_session(monkeypatch):
    monkeypatch.setenv("DSH_SESSION_ID", "session-ac004ca4-1fdc-4f10-b066-fe93c2b1639c")
    assert cli._requester(Namespace(requester="agent-1")) == "agent-1"


def test_identity_without_a_session_stays_plain_dsh():
    assert cli._requester(Namespace(requester=None)) == "dsh"


def test_busy_reply_names_the_holder_and_exits_14(monkeypatch, capsys):
    fake = FakeApi(
        cli.ApiError(
            409,
            {
                "error": "busy",
                "active_request_id": "req_1",
                "active_requester": "agent-1",
                "active_state": "granted",
                "active_elapsed_seconds": 120,
            },
        )
    )
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["ask", "--reason", "整理文件"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_BUSY
    assert "agent-1" in out
    assert "别抢" in out


def test_granted_reply_tells_how_to_release(monkeypatch, capsys):
    fake = FakeApi(
        {"id": "req_1", "state": "pending"},
        {"state": "granted", "start_after": None},
        {"state": "granted", "start_after": None},
    )
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["ask", "--reason", "整理文件"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    assert "release" in out


def test_ask_sends_all_three_scopes_by_default(monkeypatch):
    fake = FakeApi({"id": "req_1", "state": "pending"}, {"state": "granted", "start_after": None},
                   {"state": "granted", "start_after": None})
    monkeypatch.setattr(cli, "_api", fake)
    cli.main(["ask", "--reason", "整理文件"])
    body = fake.calls[0][2]
    assert body["scopes"] == ["mouse", "keyboard", "foreground"]


def test_denied_reply_and_exit_code(monkeypatch, capsys):
    fake = FakeApi({"id": "req_1", "state": "pending"}, {"state": "denied"})
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["ask", "--reason", "整理文件"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_DENIED
    assert "不行" in out


def test_revoked_reply_and_exit_code(monkeypatch, capsys):
    fake = FakeApi({"id": "req_1", "state": "pending"}, {"state": "revoked"})
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["ask", "--reason", "整理文件"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_REVOKED
    assert "停手" in out


def test_release_without_id_refuses_another_agents_claim(monkeypatch, capsys):
    fake = FakeApi({"active": {"id": "req_9", "requester": "agent-1", "state": "granted"}})
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["release"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_BUSY
    assert "不是你的" in out


def test_release_without_id_returns_your_own_claim(monkeypatch, capsys):
    fake = FakeApi(
        {"active": {"id": "req_9", "requester": "dsh", "state": "granted"}},
        {"state": "released"},
    )
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["release"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    assert "已归还" in out
    assert fake.calls[-1][1] == "/v1/requests/req_9/release"


def test_release_reports_a_release_that_did_not_happen(monkeypatch, capsys):
    fake = FakeApi(
        {"active": {"id": "req_9", "requester": "dsh", "state": "pending"}},
        {"state": "granted"},  # server left it granted: must not claim success
    )
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["release"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    assert "没能归还" in out


def test_notice_question_tells_the_agent_to_wait(monkeypatch, capsys):
    fake = FakeApi({"ok": True, "kind": "question", "released": False})
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["notice", "--text", "要选哪个？", "--kind", "question"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    assert "等你回答" in out or "等她回话" in out
    method, path, body = fake.calls[0]
    assert (method, path) == ("POST", "/v1/notice")
    assert body["kind"] == "question"
    assert body["sound"] is True


def test_notice_action_says_hand_wait_do_not_do_it_for_her(monkeypatch, capsys):
    fake = FakeApi({"ok": True, "kind": "action", "released": False})
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["notice", "--text", "把窗口拖到左边"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    assert "需要你操作" in out
    assert fake.calls[0][2]["kind"] == "action"


def test_notice_silent_flag_reaches_the_server(monkeypatch):
    fake = FakeApi({"ok": True, "kind": "info", "released": False})
    monkeypatch.setattr(cli, "_api", fake)
    cli.main(["notice", "--text", "进度", "--kind", "info", "--silent"])
    assert fake.calls[0][2]["sound"] is False


def test_done_is_an_alias_of_notice_done(monkeypatch, capsys):
    fake = FakeApi({"ok": True, "kind": "done", "released": True})
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["done", "--text", "本轮完成"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    method, path, body = fake.calls[0]
    assert path == "/v1/notice"
    assert body["kind"] == "done"
    assert "这轮结束" in out


def test_notify_is_an_alias_of_quiet_info(monkeypatch):
    fake = FakeApi({"ok": True, "kind": "info", "released": False})
    monkeypatch.setattr(cli, "_api", fake)
    cli.main(["notify", "--text", "正在整理 3/12"])
    _method, path, body = fake.calls[0]
    assert path == "/v1/notice"
    assert body["kind"] == "info"
    assert body["sound"] is False


def test_notice_failure_says_do_not_continue_silently(monkeypatch, capsys):
    fake = FakeApi(cli.ApiError(0, {"error": "cannot reach desktop pet"}))
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["notice", "--text", "好了"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_ERROR
    assert "没送出去" in out


def test_pet_down_reply_when_api_unreachable(monkeypatch, capsys):
    fake = FakeApi(cli.ApiError(0, {"error": "cannot reach desktop pet"}))
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["ask", "--reason", "整理文件"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_ERROR
    assert "没在运行" in out


def test_check_says_keep_going_while_granted(monkeypatch, capsys):
    fake = FakeApi(
        {
            "active": {
                "id": "req_1",
                "requester": "dsh",
                "state": "granted",
                "elapsed_seconds": 125,
            }
        }
    )
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["check"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    assert "继续" in out
    assert "已 2 分钟" in out


def test_check_orders_a_stop_after_a_revoke(monkeypatch, capsys):
    fake = FakeApi(
        {"active": {"id": "req_1", "requester": "dsh", "state": "revoked"}}
    )
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["check"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_REVOKED
    assert "停手" in out


def test_check_explains_that_nothing_is_held(monkeypatch, capsys):
    fake = FakeApi({"active": None})
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["check"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_REVOKED
    assert "没有占用" in out
    assert "ask" in out


def test_check_refuses_another_agents_claim(monkeypatch, capsys):
    fake = FakeApi(
        {"active": {"id": "req_1", "requester": "agent-1", "state": "granted"}}
    )
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["check"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_BUSY
    assert "agent-1" in out


def test_watch_reports_the_revoke_and_exits_12(monkeypatch, capsys):
    fake = FakeApi(
        {"active": {"id": "req_7", "requester": "dsh", "state": "granted"}},
        {"state": "revoked", "long_poll_timed_out": False},
    )
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["watch"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_REVOKED
    assert "停手" in out
    assert fake.calls[-1][1] == "/v1/requests/req_7/wait?timeout=45"


def test_watch_keeps_polling_across_long_poll_timeouts(monkeypatch):
    fake = FakeApi(
        {"active": {"id": "req_7", "requester": "dsh", "state": "granted"}},
        {"state": "granted", "long_poll_timed_out": True},
        {"state": "granted", "long_poll_timed_out": True},
        {"state": "expired"},
    )
    monkeypatch.setattr(cli, "_api", fake)
    assert cli.main(["watch"]) == cli.EXIT_REVOKED
    waits = [call for call in fake.calls if "/wait" in call[1]]
    assert len(waits) == 3


def test_watch_gives_up_at_its_own_time_limit(monkeypatch, capsys):
    class SlowApi(FakeApi):
        def __call__(self, method, path, body=None, timeout=5.0):
            time.sleep(0.06)
            return super().__call__(method, path, body, timeout)

    fake = SlowApi(
        {"active": {"id": "req_7", "requester": "dsh", "state": "granted"}},
        {"state": "granted", "long_poll_timed_out": True},
    )
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["watch", "--timeout", "0.05"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_WAITING
    assert "watch" in out


def test_watch_on_a_pending_request_says_wait_for_the_answer(monkeypatch, capsys):
    fake = FakeApi(
        {"active": {"id": "req_7", "requester": "dsh", "state": "pending"}}
    )
    monkeypatch.setattr(cli, "_api", fake)
    code = cli.main(["watch"])
    out = capsys.readouterr().out
    assert code == cli.EXIT_REVOKED
    assert "还没批下来" in out
