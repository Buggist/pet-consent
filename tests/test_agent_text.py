"""petctl's replies are the only protocol an agent gets: they must be actionable."""

from __future__ import annotations

from app import agent_text


def test_granted_tells_how_to_release():
    text = agent_text.granted("dsh")
    assert "可以" in text
    assert "release" in text
    assert "dsh" in text


def test_denied_says_stop_and_do_not_bypass():
    text = agent_text.denied()
    assert "不行" in text
    assert "不要绕过" in text


def test_busy_names_the_holder_and_forbids_stealing():
    text = agent_text.busy(
        {
            "id": "req_1",
            "requester": "agent-1",
            "state": "granted",
            "elapsed_seconds": 120,
        }
    )
    assert "agent-1" in text
    assert "2 分钟" in text
    assert "别抢" in text
    assert "别人的请求" in text


def test_busy_on_your_own_claim_points_at_release():
    text = agent_text.busy(
        {"id": "req_9", "requester": "dsh", "state": "granted", "elapsed_seconds": 5},
        mine=True,
    )
    assert "本来就是你的" in text
    assert "req_9" in text
    assert "release" in text


def test_revoked_orders_an_immediate_stop():
    assert "停手" in agent_text.revoked()


def test_expired_says_reapply():
    assert "重新申请" in agent_text.revoked("expired")


def test_pet_down_points_at_the_background_plan():
    text = agent_text.pet_down("refused")
    assert "没在运行" in text
    assert "后台" in text


def test_not_yours_blocks_releasing_someone_else():
    text = agent_text.not_yours("agent-1")
    assert "agent-1" in text
    assert "不要" in text
