# 开发者笔记

面向想改这个项目的人。用户向的说明在 [README](../README.md)。

## 目录

```
app/
  main.py          # 组装窗口、托盘、热键、事件循环（100ms tick），把状态机事件映射成 UI
  state_machine.py # 纯逻辑、无 Qt、线程安全：请求/授权/收回/暂停/长轮询/通知
  protocol.py      # 本地 HTTP API（127.0.0.1 + Bearer token），ThreadingHTTPServer
  cli.py           # petctl：ask / check / watch / notice / release / done / shot / status ...
  agent_text.py    # petctl 的中文回复（agent 读的就是这些字符串）
  agent_prompt.py  # 「使用协议」提示词，托盘菜单和 petctl prompt 共用
  pet_window.py    # 桌宠窗口：动画、拖动、位置记忆、占用缩放
  bubble.py        # 请求气泡（同意 / 等我一下 / 现在不行）与倒计时环
  badge.py         # 头顶状态牌与通知卡片
  toast.py         # 轻量提示条
  hover.py         # 光标轮询的 hover 检测（气泡 / 状态牌 / 提示条共用）
  sound.py         # QSoundEffect 封装
  win32.py         # ctypes：置顶/穿透/热键/低级钩子/单实例互斥体/窗口查询
  shot/            # 内置截图：抓屏、遮罩选区、标注、落盘
tests/             # pytest，offscreen 平台，无需真实桌面
tools/             # 素材与图标生成、开发自检脚本
assets/            # 动画帧、图标、提示音（CC BY-NC-SA，见 assets/LICENSE）
```

## 三条设计不变量

1. **回复即协议**：`petctl` 每次调用的中文回复都要自带「结论 + 下一步」，
   agent 不需要提前背文档。新增命令时先想清楚它的回复教 agent 干什么。
2. **占用前台只有一条路**（`ask`），其余一切（干完了 / 要人回答 / 要人动手）都走
   `notice` 的四种 kind。不要新增第三条“小通知”路径。
3. **不是安全边界**：不做输入拦截，不做权限校验，不假设 agent 有恶意。
   要加“硬刹车”之类的强约束，先和用户确认定位是否变了。

## 状态机

`pending → waiting → granted → paused`，终态 `denied / revoked / expired / released`。
默认**无租约**（`lease_seconds=0`）：授权不会自己过期，只能被 `release` / `revoke` /
人类接管结束。`tick(user_idle_seconds)` 负责超时自动同意与空闲判断。

多 agent 时同一时刻只有一个持有者（409 busy + 退出码 14），`done` / `release` /
`check` / `watch` 只作用于调用者自己的请求（按 `requester` 或 `request_id` 判定）。
身份默认取 `--requester` > `DSHPET_AGENT` > `DSH_SESSION_ID`（截成 `dsh:xxxxxxxx`）> `dsh`。

## 长轮询

`GET /v1/requests/{id}/wait?timeout=45` 阻塞到状态离开 `granted`。
`StateMachine` 用 `threading.Condition` 包住自己的 `RLock`，`_emit()` 与
`_finish_locked()` 都会 `notify_all()`——**新增改状态的代码必须经过这两处之一**，
否则 `watch` 只能等 1 秒兜底，撤回通知会变慢。

## 测试与打包

```powershell
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q          # offscreen，不需要真实桌面
python -m compileall -q app
.\build.bat                  # PyInstaller onedir → dist\DSHPetConsent\
```

测试要点：`tests/conftest.py` 给整个 session 一个 offscreen `QApplication`（否则字体
数据库退出时 fail-fast），并清掉会改自身身份的 `DSH_*` 环境变量。
`tests/test_bat_files.py` 要求所有 `.bat` 纯 ASCII。

## 素材管线

- 动画：`tools/prepare_assets.py`，需要 ffmpeg。**必须**用 `-c:v libvpx-vp9` 解码，
  默认 vp9 解码器会丢 alpha；`assets/animations/<key>/0001..0120.png` + `manifest.json`。
- 图标：`tools/make_tray_icons.py`（`--preview` 生成对比图）。托盘图标铺满整格的底片，
  状态用边框色 + 右下角泡泡表示。`PLATE` 常量为 `light` / `dark`。
- 提示音：`tools/make_sounds.py`，纯 Python 合成 16bit WAV。

## 踩过的坑（改代码前值得看一眼）

1. **`.bat` 必须纯 ASCII + LF**：中文注释会被 cmd 按 OEM 码页解码，`rem` 行和后续命令
   粘连执行，报 `'ick' 不是内部或外部命令` 这类怪错。git 用 `.gitattributes` 强制 LF。
2. **顶层窗口用 `Qt.Tool | WindowDoesNotAcceptFocus` + `WS_EX_NOACTIVATE`**，否则一点桌宠
   就把焦点从用户窗口抢走；占用中必须开启鼠标穿透。
3. **`WDA_EXCLUDEFROMCAPTURE` 对 layered 窗口无效**（错误码 8），所以抓图前隐藏自己
   45ms；选区期间要保持隐藏到结束。
4. **`setMouseTracking(True)` 的桌宠会收到“鼠标只是经过”的 move 事件**：拖动必须要求
   “按下确实落在自己身上且还新鲜”，否则别的窗口从它身上拖过去就会把它拖走。
5. **位置记忆**：`_home` 是唯一权威位置，占用前持久化，交回后二次复位
   （`QTimer.singleShot(0/120ms)`）——窗口贴屏幕底边放大时平台会把它往上推。
6. **单实例别只靠 `QLocalServer.listen()`**：实测两次都能返回成功，要用命名互斥体；
   端口绑定也一样，Windows 的 `SO_REUSEADDR` 允许两个进程绑同一端口，需要先 `connect_ex` 探一下。
7. **别让桌宠成为宿主工具的子孙进程**：很多 agent 工具会把命令放进 Windows Job Object，
   关闭时整棵子树被收走。用 `explorer.exe <exe>` 启动可以脱离（`IsProcessInJob` 验证）。
8. **Qt 点击过滤**：气泡按钮忽略 `LLMHF_INJECTED` 的注入点击，这是防误触而非安全措施。
9. **个别安全软件会拦截未知 exe 写 `%LOCALAPPDATA%`**：数据目录探测失败会自动回退到
   项目/exe 旁边的 `data\`，日志写入失败也不致命。
10. **不要靠 enter/leave 判断 hover**：提示条是点击穿透窗口，根本收不到 enter/leave；工具
    窗口还可能在光标正下方弹出，只收到 Enter 收不到 Leave。`app/hover.py` 用 80ms 轮询
    `QCursor.pos()`。又因为截图路径会直接 `hide()`/`show()` 我们的窗口
    （`shot/controller.py::_restore_own`），轮询必须在 `showEvent` 里重新启动，
    别只写在 `_show()` 里——否则截一次图，悬停展开就永久失效。
11. **展开时保持底边不动**：气泡、状态牌、提示条都是「向上长」，锚点（指向桌宠的箭头、
    提示条的下沿）停在原地；这样触发展开的那只光标不会因为窗口移动掉到外面，来回抖动。
