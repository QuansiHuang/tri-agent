# Tri-Agent

[English](README.en.md) · [下载 v3.1.2](https://github.com/taylorswiftzhang/tri-agent/releases/tag/v3.1.2) · [MIT](LICENSE)

在 Windows 上，让 **Codex 派发任务，DeepSeek Harness 实现，Antigravity 复核**。三个应用使用各自已经登录的账号，回复留在选定的桌面对话中。日常派发不模拟键盘、鼠标或剪贴板操作。

## 一个例子

先在两个桌面应用中打开同一个测试目录，在各自的对话里发一条消息，让应用保存会话。给它们取两个容易识别的名字。完成下方安装后，在 Codex 中输入：

```text
用 $tri-agent:tri-dispatch，在“样例实现”和“样例审核”中完成任务。
让 DeepSeek 在 calc.py 中写 positive_total(values)，只累加正整数。
让 Antigravity 只读检查代码，指出反例。
Codex 独立测试。空列表返回 0，[-3, 2, 5] 返回 7，不能改动原列表。
有不符合的地方就给出修复提示，复检通过后汇总证据。
```

| 步骤 | 负责方 | 结果 |
| --- | --- | --- |
| 明确验收条件 | Codex | 固定目标、文件范围、目标会话 |
| 实现 | DeepSeek Harness | 交付文件、修改说明、未解决的问题 |
| 复核 | Antigravity | 根据实际产物给出问题位置和可复现反例 |
| 验收 | Codex | 独立检查，选择通过、返工或暂停 |

默认按顺序执行。互不依赖的任务也可以要求并行处理，避免两个会话同时编辑同一文件。主会话需要保持运行才能持续推进验收，停止后可按流程编号恢复。

## 安装

适用于 Windows 10/11。准备 Python 3.9+、Node.js 22+、支持本地插件市场的 Codex，以及已登录的 Antigravity App 和 DeepSeek Harness 桌面版。以下步骤均在同一个 Windows 用户下完成。

### 1. 安装 Codex 插件

在 PowerShell 中执行：

```powershell
git clone https://github.com/taylorswiftzhang/tri-agent.git
Set-Location tri-agent
codex plugin marketplace add .
codex plugin add tri-agent@tri-agent-community
$scripts = (Resolve-Path .\plugins\tri-agent\skills\tri-dispatch\scripts).Path
```

也可以在 [Releases](https://github.com/taylorswiftzhang/tri-agent/releases) 下载完整的 **Source code (zip)**，解压后在包含 `.agents` 的仓库根目录运行最后三行。独立插件 ZIP 仅含插件目录，供已有本地市场使用。保留安装时使用的目录。

### 2. 接入 Antigravity

请先查看 [Sidecar 代码](plugins/tri-agent/skills/tri-dispatch/scripts/receivers/antigravity/) 及 [Google 的 Sidecar 说明](https://antigravity.google/docs/sidecars/)，再复制：

```powershell
$dest = Join-Path $HOME '.gemini\config\sidecars\tri-agent-desktop'
if (Test-Path -LiteralPath $dest) { throw '已有同名接收器。请先核对版本，避免覆盖。' }
New-Item -ItemType Directory -Path $dest | Out-Null
Copy-Item -Path "$scripts\receivers\antigravity\*" -Destination $dest
(Get-Command node).Source
```

确认目标目录里 `sidecar.json` 的 `command` 与 Node.js 可执行文件路径一致，默认是 `C:\Program Files\nodejs\node.exe`。在 Antigravity 的「自动化」里启用 **Tri-Agent 桌面接单**。该适配器由桌面端托管，核对官方 `agentapi.bat` 与标准安装路径后投递到指定旧会话。非默认安装或官方包装脚本变化可能使其显示离线。

### 3. 接入 DeepSeek Harness

在桌面端打开「插件 → 添加插件 → 安装第三方插件」，选择以下本地目录并启用：

```text
plugins\tri-agent\skills\tri-dispatch\scripts\receivers\deepseek
```

接收器依赖 Host 的会话服务，使用默认 `%USERPROFILE%\.dsh`。若应用提示重启，请先完成当前任务。两个接收器都需要单独启用。桌面扩展会以当前用户权限工作，安装前请审阅源码。

### 4. 检查和试用

```powershell
python -I -B -X utf8 "$scripts\autodispatch.py" --health
```

当两个接收器都返回 `ready: true`，在 Codex 新对话中试用上面的例子。也可以给 Codex 看标出目标的截图，要求先核对标题、目录和会话 ID。标题重名时应先消除歧义。可以指定「只检查，不发送」。

## 数据、权限和限制

- 本地队列位于 `%LOCALAPPDATA%\tri-agent`。每个工作区的 `.tri-agent/` 会保存任务、回复和标记。**请在每个目标仓库的 .gitignore 中添加 .tri-agent/**。不要公开历史查询结果、真实会话 ID、任务目录或诊断日志。
- 任务和获准读取的材料会交给对应模型服务，使用各自账号的额度。不要传递凭据、受限数据或未经批准的项目。当前 Windows 用户下能写入队列的程序也可能发出请求，只在可信环境下使用。
- 文件范围和复核角色依赖宿主权限、提示和结果校验，不提供操作系统级隔离。建议使用单独的测试目录、版本控制及可恢复的副本。回复正文上限为 8 KiB，长文请写入声明的交付文件。
- 接收器回执只说明收件情况。遇到超时请先核对原会话和文件，再决定是否重发。桌面应用或 Windows 自身仍可能显示提示或激活窗口。
- 可选焦点诊断脚本使用 `TRI_AGENT_DSH_EXE` 指定非默认安装的 DeepSeek Harness 可执行文件绝对路径。不会读取剪贴板内容。该脚本不参与派发。
- 停用时，在两个应用中关闭对应接收器，再按需移除 Codex 插件。更新仓库后也请检查两端实际加载的接收器版本。

## 离线测试

在 Windows 的仓库根目录运行。测试使用临时目录和模拟接收器，不调用模型。会话格式与宿主接口可能随版本变化，首次使用请在独立的测试项目里复核结果。

```powershell
python -I -B -X utf8 tests\test_cycle.py
python -I -B -X utf8 tests\test_receivers.py
```

详见 [工作流与恢复说明](plugins/tri-agent/skills/tri-dispatch/SKILL.md)。本项目为独立社区工具，与相关产品厂商没有隶属关系。

