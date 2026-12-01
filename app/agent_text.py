"""Short Chinese replies for petctl.

These strings are read by *agents*, not humans: they are the only place that
explains "what do I do now". So every reply ends with the next step, and none
of them depend on the agent having memorised a protocol beforehand.

Keep them to 2-3 short lines — they land in the agent's context on every call.
"""

from __future__ import annotations

STATUS_TEXT = {
    "pending": "正在等我确认",
    "waiting": "等待交接",
    "granted": "占用中",
    "paused": "已暂停",
}


def _elapsed(seconds) -> str:
    try:
        value = float(seconds)
    except (TypeError, ValueError):
        return ""
    if value < 10:
        return ""
    if value >= 60:
        return f"已 {int(value // 60)} 分钟"
    return f"已 {int(value)} 秒"


def granted(requester: str = "") -> str:
    who = f"（{requester}）" if requester else ""
    return (
        f"✅ 可以了{who}：电脑借给你，现在可以操作界面。\n"
        "   开工前先挂个后台：.\\petctl.bat watch（我收回它会立刻返回）\n"
        "   全部干完跑：.\\petctl.bat release"
    )


def released() -> str:
    return "✅ 已归还，电脑还给你了。"


def release_failed(state: str) -> str:
    return (
        f"⚠️ 没能归还：请求现在还是 {state}。\n"
        "   别重复调用；这可能是桌宠状态异常，先告诉用户。"
    )


def denied() -> str:
    return (
        "⛔ 这次不行：我选了「现在不行」。\n"
        "   先做不需要界面的部分，过一会儿再申请；不要绕过。"
    )


def busy(active: dict, mine: bool = False) -> str:
    request_id = str(active.get("id") or "")
    if mine:
        age = _elapsed(active.get("elapsed_seconds"))
        tail = f"，{age}" if age else ""
        return (
            f"⏸ 这笔占用本来就是你的（{request_id}{tail}）。\n"
            "   要继续用就别重复申请；要重新来，先跑：.\\petctl.bat release"
        )
    holder = str(active.get("requester") or "某个 agent")
    state = STATUS_TEXT.get(str(active.get("state") or ""), "占用中")
    age = _elapsed(active.get("elapsed_seconds"))
    tail = f"，{age}" if age else ""
    return (
        f"⏳ 现在借不了：{holder} 正占着（{state}{tail}）。\n"
        "   等对方释放后再申请；别抢，也不要 cancel / release 别人的请求。"
    )


def revoked(reason: str = "revoked") -> str:
    if reason == "expired":
        return "⌛ 这次占用已经过期。要接着做，重新申请一次。"
    return (
        "✋ 我已经把电脑收回去了（按了 Ctrl+Alt+Q，或我在用电脑）。\n"
        "   立刻停手，不要再操作界面；要继续就重新申请。"
    )


def paused() -> str:
    """The human is using the PC right now; the grant is frozen, not gone."""
    return (
        "⏸ 我现在在用电脑，你先别动界面。\n"
        "   等我让出；watch 会自己回来告诉你，不用反复查。"
    )


def check_ok(elapsed_seconds=None) -> str:
    age = _elapsed(elapsed_seconds)
    tail = f"（{age}）" if age else ""
    return f"✅ 授权还在{tail}，继续。"


def check_idle(requester: str = "") -> str:
    who = f"（{requester}）" if requester else ""
    return (
        f"ℹ️ 你现在没有占用{who}，也就没有授权。\n"
        '   要操作界面就先：.\\petctl.bat ask --reason "要做什么"'
    )


def not_yet() -> str:
    """The request exists but the human has not answered yet."""
    return (
        "⏳ 还没批下来：申请还在等我确认，先别动界面。\n"
        "   获批之后再挂 .\\petctl.bat watch。"
    )


def watch_timeout() -> str:
    return (
        "⌛ watch 到时间上限就结束了，授权本身可能还在。\n"
        "   要接着用就再挂一次 watch。"
    )


def waiting_timeout(request_id: str = "") -> str:
    tail = f"（{request_id}）" if request_id else ""
    return f"⌛ 等太久，这次申请已经取消{tail}。需要的话重新申请。"


def dnd() -> str:
    return "⏸ 我在勿扰模式，现在不处理占用申请。稍后再来，或先做不需要界面的部分。"


def pet_down(detail: str = "") -> str:
    tail = f"：{detail}" if detail else ""
    return (
        f"💤 桌宠没在运行或本地接口不可用{tail}。\n"
        "   改用后台方案，不要绕过授权。"
    )


def generic_error(detail: str = "") -> str:
    tail = f"：{detail}" if detail else ""
    return f"⚠️ 出错了{tail}。停手，不要绕过桌宠。"


def notice_sent(kind: str = "action", released: bool = False) -> str:
    """Reply for the unified "tell the human" call (notice/done/notify)."""
    tail = "（顺手归还了你自己的占用）" if released else ""
    if kind == "done":
        return f"✅ 已告诉她这轮结束{tail}，她头顶会亮一张「本轮完成 · 查看」的卡。"
    if kind == "question":
        return (
            f"📣 已通知她「需要你回答」{tail}，并响了提示音。\n"
            "   停下来等她回话，别自己猜；她在 DSH 里回你。"
        )
    if kind == "info":
        return "📣 已提示她（安静模式，不占前台、不出卡片）。"
    return (
        f"📣 已通知她「需要你操作」{tail}，并响了提示音。\n"
        "   等她做完再继续；别自己替她做。"
    )


def notice_failed(detail: str = "") -> str:
    tail = f"：{detail}" if detail else ""
    return (
        f"⚠️ 通知没送出去{tail}。\n"
        "   先当她已经知道这件事，别静默继续；必要时直接写在回答里。"
    )


def not_holding(requester: str = "") -> str:
    who = f"（{requester}）" if requester else ""
    return f"ℹ️ 你现在没有占用{who}，没什么可归还的。"


def not_yours(holder: str) -> str:
    return (
        f"⛔ 这笔占用不是你的（持有者：{holder}）。\n"
        "   不要 release / cancel 别人的请求；等它自己释放。"
    )
