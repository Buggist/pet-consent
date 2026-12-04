# pet-consent · 电脑占用授权桌宠

[![tests](https://github.com/Buggist/pet-consent/actions/workflows/tests.yml/badge.svg)](https://github.com/Buggist/pet-consent/actions/workflows/tests.yml)

![桌宠与请求气泡](docs/images/hero.png)

一个 Windows 桌宠，把「AI 要抢鼠标 / 键盘 / 前台窗口」变成一次**显式、可撤回的交接**。

只要你的 agent 能跑命令，就能用它：它提供 `petctl` 命令行和本地 HTTP 接口，
agent 借用电脑前先问一句，你同意后才动手，你随时可以收回。

桌宠形象是社区二创的 DeepSeek 娘（蓝色大肥鱼），动画来自开源项目
[dsh-pet](https://github.com/PC2005-cloud/dsh-pet)（CC BY-NC-SA 4.0）。
代码是 MIT，素材另授权，详见 [许可](#许可)。

> 这是一个粉丝作品，与 DeepSeek 官方无关（Fan-made, not affiliated with DeepSeek）。

它现在的定位是**沟通效率工具**，不是安全边界：不假设 agent 有恶意，也不靠严苛的
计时器限制它。它只负责把「你现在能不能用电脑」这件事说清楚。

## 它解决什么

- agent 需要移动鼠标、敲键盘、切换前台窗口时，不能悄悄动手；
- 你点「同意」→ agent 获得授权，桌宠缩到角落，**头顶状态牌**显示「AI 占用中」；
- 你点「等我一下」→ agent 挂起，头顶显示「AI 在等你」；你处理完点「我已让出」；
- 你点「现在不行」→ 这次不占用，agent 收到 denied；
- 15 秒没回应 → 默认视为你不在，自动开始（`timeout_always_grant` 可改）。因为悬停能暂停
  倒计时，这 15 秒只用来判断「你还在不在」；以前是 20 秒，那是倒计时还不能暂停时定的；
- 鼠标停在气泡上 → 倒计时暂停：环变成琥珀色**虚线环**，环下方出现「已暂停 · 移开继续」
  小牌，气泡边缘亮起**会呼吸的琥珀光晕**（内侧渐变 + 外侧一圈）；移开后从剩余秒数继续；
- 这条因果只用环旁那块小牌解释；脚注不重复规则，只保留热键提示，气泡更清爽；
- 你一直没让出、且已经离开电脑 60 秒 → 15 分钟后自动视为同意，agent 开始；
- 你占用中接管电脑 → 先给一句警告「你在用电脑 / 继续操作我就收回」；你真继续操作 5 秒，
  agent 就被收回（`user_input_action=warn_revoke`，可以改回 `pause` 或 `ignore`）；
- 误触不算：警告后你停手，占用照旧，不会打断 agent；
- 按 `Ctrl+Alt+Q`，或点头顶状态牌的「收回」，agent 立即停手；
- agent 开工前会挂一个后台 `watch`，所以收回是**毫秒级**传过去的，不用等它下次试探；
- **没有租约倒计时**：agent 不需要续租、不需要预估任务耗时；干完 `release` 即可；
- agent 每轮结束调用 `petctl done` → 头顶出现常驻的「本轮完成 14:32 · 查看」，
  点击直接打开 DSH；如果它忘了 release，`done` 也会顺手释放残留占用。
- 托盘图标使用你提供的头像：16/20px 用脸部裁切，24px 以上用全头；外环颜色表示状态。

## 状态机

```
IDLE ──请求──> PENDING
PENDING ──同意──> GRANTED
PENDING ──15 秒超时──> GRANTED(自动, 3 秒宽限)
PENDING ──等我一下──> WAITING ──我已让出──> GRANTED
WAITING ──15 分钟 + 你已离开 60 秒──> GRANTED(自动)
PENDING ──现在不行──> DENIED ──> IDLE
GRANTED ──release / done──> RELEASED ──> IDLE
GRANTED ──热键 / 收回──> REVOKED ──> IDLE
GRANTED ──你真在操作（警告 5 秒后仍在）──> REVOKED ──> IDLE
GRANTED ──真实输入（pause 策略）──> PAUSED ──继续──> GRANTED
PAUSED ──5 分钟 + 你已离开 60 秒──> GRANTED(自动)
PAUSED ──结束──> REVOKED ──> IDLE
```

默认没有 `EXPIRED` 这条边：授权不会因为时间到了而自行消失。只有把
`auto_grant_waiting` / `auto_resume_paused` 关掉，或显式设置 `lease_seconds > 0`
时，才会回到旧的超时释放行为。

## 快速开始

**最快：下载 Release 里的 `DSHPetConsent-<版本>-win64.zip`**，解压后双击 `start-pet.bat`
（源码目录里另有中文名的 `启动桌宠.bat`，作用相同；它会优先跑打包版、否则退回源码）。
只支持 Windows 10/11；exe 未签名，首次运行 SmartScreen 会提示，
选「更多信息 → 仍要运行」。

从源码跑：

```powershell
cd pet-consent        # 你 clone 下来的目录

# 1. 虚拟环境
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. 素材已经生成在 assets/animations；如需重建（需要 ffmpeg）：
#    python tools/prepare_assets.py

# 3. 启动桌宠
python -m app
# 或者双击 启动桌宠.bat（优先跑打包版 dist\…\DSHPetConsent.exe）
# 或者双击 run.bat（用 pythonw 无控制台跑源码）
```

> `启动桌宠.bat` 通过 `explorer.exe` 启动桌宠，所以桌宠不是调用它的程序（DSH）的子进程：
> DSH 会把自己启动的命令放进一个 Windows Job Object，关掉 DSH 时整棵子树会被一起收走，
> 桌宠若直接 `start` 就会跟着退出。走 Explorer 后它独立存活。

> 不要运行 `build\DSHPetConsent\DSHPetConsent.exe`——那是 PyInstaller 的中间产物，
> 没有 `_internal`，启动会报 “Failed to load Python DLL”。

首次启动会在 `%LOCALAPPDATA%\DSHPetConsent\` 下生成（可用环境变量
`DSHPET_DATA_DIR` 改到别处；源码版和打包版共用这一份数据，所以 `petctl` 能和
任意一种启动方式通信）。如果这个目录写不进去（安全软件拦截、文件被占用），
会自动退到 `<项目>\data`（打包版是 exe 旁边的 `data\`），`petctl` 会自己找到它：

- `config.json`：配置
- `token`：本地 API 令牌（只监听 127.0.0.1）
- `runtime.json`：实际端口
- `pet.log`：运行日志

## 给 agent 用：petctl

```powershell
# 请求占用；阻塞等待你的选择，granted 时退出码 0
.\.venv\Scripts\python.exe -m app.cli ask `
  --reason "整理下载文件夹，需要移动鼠标" `
  --scope mouse,keyboard --eta 120

# 授权还在吗？（0=还在，12=已经没了，停手）
.\.venv\Scripts\python.exe -m app.cli check

# 挂着等收回：我一按 Ctrl+Alt+Q 它立刻返回 12（建议当后台任务跑）
.\.venv\Scripts\python.exe -m app.cli watch

# 归还（不传 --id 就归还你自己那笔）
.\.venv\Scripts\python.exe -m app.cli release

# 通知我（唯一入口，不占前台，会响提示音）：干完了 / 要我回答 / 要我动手
.\.venv\Scripts\python.exe -m app.cli notice --text "整理好了 12 个文件" --kind done
.\.venv\Scripts\python.exe -m app.cli notice --text "这两个方案选哪个？" --kind question
.\.venv\Scripts\python.exe -m app.cli notice --text "请把窗口拖到左边" --kind action
# done == notice --kind done（旧名字，保留）；notify == notice --kind info（安静播报）

# renew 仍然可用，但只是兼容旧调用；不续租也不会过期
.\.venv\Scripts\python.exe -m app.cli renew --id req_xxxxxxxxxx

# 只创建请求，不等待（调试用）
.\.venv\Scripts\python.exe -m app.cli ask --no-wait --reason "..."

# 查看状态 / 勿扰 / 安静播报进度
.\.venv\Scripts\python.exe -m app.cli status
.\.venv\Scripts\python.exe -m app.cli dnd --minutes 30
.\.venv\Scripts\python.exe -m app.cli notify --text "正在整理 3/12"

# 打印「桌宠使用协议」提示词，整段粘给任意 agent 即可
.\.venv\Scripts\python.exe -m app.cli prompt
```

> 托盘右键里也有「复制桌宠使用协议提示词」，效果相同；两者都从
> `app/agent_prompt.py` 生成，不会和真实参数漂移。协议文本自带「唯一权威版本」声明，
> 别的文档（包括 `AGENTS.md`）里过时的说法一律以它为准。

退出码：

| 码 | 含义 |
|---|---|
| 0 | granted（含超时 / 等待超时自动 granted）；`check` 表示还持有 |
| 10 | denied |
| 11 | CLI 等待超时（请求会被取消，避免僵尸）；`watch` 表示到了自己的 `--timeout` |
| 12 | revoked / expired / released / paused；`check`/`watch` 表示授权没了 |
| 13 | 桌宠未运行、API 错误 |
| 14 | busy / 勿扰 |

**agent 契约**：只在确实需要前台时 `ask`；granted 后直接干活，**不需要 renew**；
开工前挂个后台 `watch`，人类收回时它立刻返回（毫秒级，服务端长轮询，不是客户端轮询）；
做完 `release`；每轮结束 `done`。收到 12 立即停止一切前台操作（不要“再点一下”）；
denied / waiting 时不要偷偷操作 GUI；桌宠没运行就退回后台方案，不要绕过授权。

多个 agent 同时跑时，身份默认按 `--requester` > `DSHPET_AGENT` > `DSH_SESSION_ID`
（截成 `dsh:ac004ca4`）> `dsh` 取，所以两个 DSH 会话不会互相当成自己；
`release` / `done` / `check` / `watch` 都只认自己的占用。

## 截图

截图工具做在桌宠里，不用再挂第二个常驻软件。两条路径互不干扰：

**你手动截（剪贴板里同时有图片和文件，不用保存对话框）**

- `Ctrl+Alt+A` 呼出选区（注册失败时自动退到 `Ctrl+Alt+S` 并 toast 提示）
- 拖动选一块；不想拖就直接**单击某个窗口**，截整个窗口
- 鼠标是自绘的亮绿色十字准心（带深色描边），不是系统那根灰线；放大镜里的红点也是加深过的
- 选区期间桌宠会一直藏着，选完/取消才浮回来，不会挡你的框
- 松手进入标注：`R` 矩形、`A` 箭头、`N` 序号、`Ctrl+Z` 撤销
- `Enter` / 双击 / 右键 = 完成；`Esc` 取消

> 完成时剪贴板里**同时**放了图片和这份 PNG 文件：粘到聊天框是一张图，粘到资源管理器里就是
> 文件（`Ctrl+V` 直接落在你正打开的那个文件夹，不用走保存对话框）。因为 Windows 的文件
> 剪贴板必须指向真实文件，每次截图都会存进 `%LOCALAPPDATA%\DSHPetConsent\shots\日期\`，
> 与 agent 截图共用「保留最近 200 张」的修剪。
- 方向键微调 1px（按住 `Shift` 10px）；`Ctrl+A` 整屏
- 截图瞬间桌宠会自己隐藏约 45ms，所以不会把自己拍进来
- 托盘菜单还有「截取整屏」，不进标注、直接复制

**agent 自己截（PNG 落盘，不需要授权、不弹窗）**

```powershell
$png = .\petctl.bat shot                      # 整屏，stdout 只有路径
.\petctl.bat shot --mode window               # 前台窗口
.\petctl.bat shot --region 100,100,800,600 --max-width 1600
```

默认落在 `%LOCALAPPDATA%\DSHPetConsent\shots\日期\`，保留最近 200 张。
桌宠没运行返回退出码 13，agent 应换别的截图手段，而不是绕路。

## 多 agent 同时使用

同一时间只允许一个 agent 持有前台，第二个 agent 的 `ask` 会被直接拒绝（HTTP 409，退出码 14），
**回复里会写明是谁占着**，例如：

```text
⏳ 现在借不了：agent-1 正占着（占用中，已 2 分钟）。
   等对方释放后再申请；别抢，也不要 cancel / release 别人的请求。
```

`release` 不传 `--id` 时只会归还**自己**那笔（按 `--requester` 判断），别人的会拒绝：

```text
⛔ 这笔占用不是你的（持有者：agent-1）。
   不要 release / cancel 别人的请求；等它自己释放。
```

`done` 同理，只清理自己残留的占用；两者都不传 requester 时才是「一键清空」，留给人用。

> 默认输出都是这种中文短句（结论 + 下一步），机器解析请加 `--json`。

## 本地 HTTP 协议

只监听 `127.0.0.1`，所有请求带 `Authorization: Bearer <token>`（token 在
`%LOCALAPPDATA%\DSHPetConsent\token`）。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/v1/requests` | 创建请求 `{requester, reason, scopes, eta_seconds, timeout_seconds?}` |
| GET | `/v1/requests/{id}` | 查询状态 |
| GET | `/v1/requests/{id}/wait?timeout=45` | 长轮询：状态一离开 granted 立刻返回（上限 120 秒） |
| POST | `/v1/requests/{id}/renew` | 兼容旧调用；默认无租约，不续期 |
| POST | `/v1/requests/{id}/release` | 归还 |
| POST | `/v1/requests/{id}/cancel` | 取消 |
| POST | `/v1/requests/{id}/revoke` | 收回 |
| GET | `/v1/state` | 当前状态 / 活动请求 |
| POST | `/v1/notice` | **唯一的通知用户入口**：`{text, kind: done\|question\|action\|info, title?, duration?, sound?, requester?, request_id?, at?}`；`done` 还会释放自己那笔占用 |
| POST | `/v1/turn-complete` | 旧名字，等价 `notice(kind="done")` |
| POST | `/v1/messages` | 旧名字，等价 `notice(kind="info", sound=false)` |
| POST | `/v1/dnd` | 勿扰 N 分钟 |
| POST | `/v1/shot` | 截屏 `{mode: full\|window\|region, region?, out?, max_width?}` → `{path,width,height}`（无需授权） |

`scopes` 取值：`screen`（只读屏幕）、`mouse`、`keyboard`、`foreground`（切换前台）。

**通知的四种 kind**（“要占用前台”只有 `ask` 一条路，其余一律走这里，而且都会响提示音）：

**一条消息只出现一次**：有卡片的 kind 不再额外弹提示条，所以不会出现「两个气泡说同一句话」。
卡片文字放不下时显示一行加「…」，把鼠标停上去就展开全文（卡片同时变宽），移开还原。

| kind | 什么情况 | 我会看到 | 声音 |
|---|---|---|---|
| `done` | 这轮干完了 | 头顶「本轮完成 · 查看」常驻卡，点开 DSH | 完成音 |
| `question` | agent 要我回答 | 「需要你回答」卡（点「去回答」打开 DSH） | 招呼音 |
| `action` | agent 要我动手 | 「需要你操作」卡（点「知道了」收起） | 通知音 |
| `info` | 纯进度播报 | 只有一条提示条，不出卡 | 默认静音（`--silent` 可显式关） |

`--duration 8` 让卡片 8 秒后自己消失，不给就常驻到点掉；`--silent` 单次静音。

> 开发调试：以 `DSHPET_DEBUG=1` 启动时，会额外开放 `POST /v1/debug/decision`
> （`accept/defer/deny/pause/resume/release/revoke`），仅用于自动化 UI 测试；
> 默认关闭。生产环境不要设置这个环境变量。

## 配置（`%LOCALAPPDATA%\DSHPetConsent\config.json`）

| 键 | 默认 | 说明 |
|---|---|---|
| `timeout_seconds` | 15 | 请求气泡等待秒数（悬停会暂停倒计时） |
| `grace_seconds` | 3 | 同意/超时后给用户的宽限 |
| `lease_seconds` | 0 | 0=不设到期时间；正数则保留旧租约 |
| `max_lease_seconds` | 0 | 旧租约硬上限；0=不限制 |
| `waiting_max_seconds` | 900 | 「等我一下」最多等多久 |
| `paused_max_seconds` | 300 | 暂停多久后考虑自动继续 |
| `auto_grant_waiting` | true | waiting 超时后，若你已离开 60 秒则自动同意 |
| `auto_resume_paused` | true | paused 超时后，若你已离开 60 秒则自动继续 |
| `auto_grant_idle_seconds` | 60 | 自动同意前要求你连续空闲多久 |
| `waiting_retry_seconds` | 60 | 你还在操作时，多久后再检查一次 |
| `timeout_always_grant` | true | 倒计时到点是否直接视为同意 |
| `idle_gate_seconds` | 60 | `timeout_always_grant=false` 时的空闲阈值 |
| `pause_on_user_input` | true | 总开关：占用中是否理会真实人类输入 |
| `user_input_action` | warn_revoke | 真实输入时：`warn_revoke` 警告后仍继续就收回 / `pause` 立即暂停 / `ignore` 不管 |
| `user_input_warn_seconds` | 5.0 | 警告后多久内仍有输入就收回 |
| `pause_countdown_on_hover` | true | 鼠标停在请求气泡上时暂停倒计时 |
| `sound` / `volume` | true / 0.6 | 提示音 |
| `pet_width` | 240 | 桌宠宽度 |
| `occupied_scale` | 0.62 | 占用中缩小比例 |
| `hotkey_revoke` | Ctrl+Alt+Q | 全局收回 |
| `hotkey_panic` | Ctrl+Alt+X | 收回 + 勿扰 10 分钟 |
| `exclude_from_capture` | true | 截图/录屏时排除桌宠窗口 |
| `pet_x` / `pet_y` | null | 拖动后记住的位置 |

## 交互设计（不是安全边界）

- **真实输入检测**：占用中如果检测到你（非注入）在鼠标/键盘上真的动手，先警告一句；
  你继续操作 5 秒就把电脑收回去，停手就当作误触、不打断 agent。
  这不是防你，是为了让交接不互相打断。
- **随时收回**：全局热键 + 头顶状态牌按钮；收回后 agent 的后台 `watch` 立刻返回 revoked。
- **无租约倒计时**：agent 不需要续租或预估工时；干完 `release`，每轮结束 `done` 兜底。
  如果 agent 崩溃且没有 `done`，状态牌会一直显示已用时间，你按热键或点“收回”即可。
- **按钮保留一个轻量的注入点击过滤**：避免误触；正常人工点击不受影响。
  如果你用自动化工具点“同意”，告诉我，可以去掉。
- **长文字一定能读完**：气泡、头顶卡片、提示条放不下时只显示一行/几行加「…」；把鼠标停在
  它上面就展开成完整内容（气泡向上长、卡片向上长并变宽、提示条铺开），移开鼠标恢复原样；
  提示条在鼠标停着的时候**不会自动消失**。
- **本地回环 + 令牌**：只是避免同机其他程序误调，不把它们当权限系统；token 在
  `%LOCALAPPDATA%\DSHPetConsent\token`。
- **失败不阻塞**：`petctl` 失败只返回错误码；`done` 失败不影响 agent 的最终回复。
- **审计**：`%LOCALAPPDATA%\DSHPetConsent\pet.log` 记录每次请求、决定、暂停、释放。

## 素材与许可

- 角色形象：DeepSeek 娘 / 蓝色大肥鱼，社区二创；形象授权
  **CC BY-NC-SA 4.0**（署名 · 非商业 · 相同方式共享）。原型「溟月」出自 B 站
  [@上善无形](https://space.bilibili.com/4456176)，DeepSeek 版设计出自
  [@ZipZipPipe](https://space.bilibili.com/4168597)。
- 动画素材：来自 [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet)
  的透明 WebM（MIT 代码；素材随角色形象授权）。本项目用 ffmpeg 转为 PNG 序列，
  仅保留 10 个动作。
- 托盘头像：由用户提供的透明头像（`assets/icons/avatar-transparent.png`）裁切生成；
  16/20px 用脸部，24px 以上用全头，外环颜色表示状态。角色素材仍遵循上面的
  CC BY-NC-SA 4.0。
- 本项目代码为个人项目，**代码按 MIT 发布**；**角色素材不可商用**，见下面的「许可」。
- 依赖：PySide6（LGPL）、Qt（LGPL）、Pillow（HPND）、ffmpeg（构建期，LGPL/GPL 视构建而定）。

详见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。

## 开发

```powershell
# 状态机 + 协议测试
.\.venv\Scripts\python.exe -m pytest -q

# 重建动画（需要 ffmpeg；默认读资源目录，可用 FFMPEG 环境变量覆盖）
.\.venv\Scripts\python.exe tools\prepare_assets.py

# 重建提示音
.\.venv\Scripts\python.exe tools\make_sounds.py

# UI 全状态截图（先以 DSHPET_DEBUG=1 启动 app）
$env:DSHPET_DEBUG='1'; python -m app
python tools\dev_flow.py
```

### 打包

```powershell
pip install pyinstaller
.\build.bat
# 产物：dist\DSHPetConsent\DSHPetConsent.exe（onedir，含 assets）
```

版本管理：开发时用 [fossil](https://fossil-scm.org/)（仓库文件在项目根目录的
`project.fossil`，已被 git 忽略），发布到 GitHub 的是从它导出的 git 仓库；两边内容一致，
提交历史各自保留。只想用 git 的话，`.gitignore` 已经够用，忽略掉上面这些本地文件即可。

```powershell
fossil status
fossil add .
fossil commit -m "..."      # 提交信息先写进文件再 -M 更稳（Windows 引号很脆）
```

## 安全边界（请先读这一节）

- 这是**沟通工具，不是安全边界**。它不做权限隔离、不拦截系统输入、不防恶意程序。
- 本地 API 只监听 `127.0.0.1`，每次请求带 `Authorization: Bearer <token>`，
  token 存在数据目录的 `token` 文件里；**任何能读到这个文件的本地进程都能调用它**。
- 数据目录：`%LOCALAPPDATA%\DSHPetConsent\`（写不进去时回退到 exe 旁边的 `data\`），
  里面有 `config.json`、`token`、`pet.log`、`shots/`。
- 授权默认**没有租约、不会自动过期**，这是刻意设计：agent 崩了不会自动丢权，
  由你按 `Ctrl+Alt+Q` 收回。担心的话把 `lease_seconds` 设成正数。

## 许可

- **代码**（`app/`、`tests/`、`tools/`、脚本、协议文档）：MIT，见 [LICENSE](LICENSE)。
- **素材**（`assets/` 下的角色图片、动画帧、由它生成的图标和提示音）：
  CC BY-NC-SA 4.0，来源 [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet)，
  见 [assets/LICENSE](assets/LICENSE)。**不能商用，演绎作品必须同样开源。**
- 第三方组件（PySide6 / Qt、Pillow 等）见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- 想把项目用在商业产品里，请先把 `assets/` 换成你自己的形象（代码部分 MIT 不拦你）。

## 已知限制

- 仅 Windows；Windows 的独占全屏（部分游戏）会盖住任何置顶窗口，桌宠也会被盖住。
- 未做代码签名；首次运行 SmartScreen 可能提示。
- 多显示器 / 混合 DPI 只做了基本处理，未在所有组合下实测。
- 全屏应用、锁屏、远程桌面等场景下的提醒策略还可以继续打磨。
- 无租约后，如果 agent 崩溃且没有调用 `done`，状态牌会一直显示“已用 …”，
  需要你按 `Ctrl+Alt+Q` 或点“收回”结束；这是“不设时限”的代价。
- 完成通知靠 agent 每轮调用 `petctl notice --kind done`（提示词约定），
  不是宿主工具的自动事件；以后可以接各家的 stop hook。
- 「查看」按钮目前指向 `http://127.0.0.1:19387`（DSH 的 Web 界面），换宿主工具需要改
  `app/main.py::_on_view_done`。
- 角色素材为非商用；如果要分发或商用，请替换为原创形象。

## 作者

Zihe Liu · GitHub [@Buggist](https://github.com/Buggist) · <poropie@foxmail.com>

问题 / 建议请走 [Issues](https://github.com/Buggist/pet-consent/issues)；
角色形象与动画的署名要求见上面的「素材与许可」。
