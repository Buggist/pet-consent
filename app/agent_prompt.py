"""The copy-pasteable "how to use the pet" text for agents.

Generated from code, never hand-edited: the tray menu copies it and
``petctl prompt`` prints it. Deliberately short — the detailed rules live in
petctl's own replies (see ``agent_text``), so an agent does not have to
memorise a protocol before it can act.
"""

from __future__ import annotations

from .config import ROOT


def build_prompt() -> str:
    """Return the agent-facing protocol text (ready to paste)."""
    return f"""\
桌宠协议（给 agent）

要用我的电脑（鼠标/键盘/前台）之前，先申请，别自己动界面：
    cd {ROOT}
    .\\petctl.bat ask --reason "要做什么"

不用占用前台、但需要我知情/回答/动手的时候，走同一个通知接口（会响提示音）：
    .\\petctl.bat notice --text "要跟我说的话" --kind done|question|action

它会用中文告诉你结果和下一步，照着做；被拒绝或被收回就停手，不要绕过。

只想看屏幕：.\\petctl.bat shot（返回 PNG 路径，不需要申请）。

如果你不是本工作区的 DSH，可以在命令后加 --requester 你的名字，方便区分多个 agent。
"""
