![Tri-Agent 桌面协作，三个相连的按键代表调度、实现与复核](docs/images/tri-agent.webp)

[English](README.en.md)　·　[安装指南](#安装)　·　[下载 v3.3.0](https://github.com/taylorswiftzhang/tri-agent/releases/tag/v3.3.0)　·　[离线测试](#离线测试)　·　[MIT](LICENSE)

**Tri-Agent 让 Codex 在 Windows 上协调两个已有的桌面对话。** 你给出目标和验收条件，DeepSeek Harness 动手实现，Antigravity 独立复核，Codex 复测后决定通过、返工或暂停。

![Codex 通过两个本地接收器分别向 DeepSeek Harness 派发实现任务、向 Antigravity 发起只读复核，再独立验收。](docs/images/architecture-zh.png)

两个应用沿用各自已登录的账号，回复保存在你指定的对话中。日常派发不模拟键鼠，也不用复制启动语。默认按顺序执行，互不依赖的任务可以并行，写入范围应当分开。

## 一次返工示例

要求 `positive_total` 只累加正整数。第一版直接对整个列表求和，遇到负数就会出错。复核时可以用同一个反例说明问题，再让 Codex 用原验收条件检查修复结果。

![离线 Python 示例。输入负三、二、五时，直接求和得到四。过滤掉负三后，结果为七。](docs/images/example-zh.png)

上图的两组结果由 Python 离线计算。要在真实会话中试用，请先[完成安装](#安装)，再用两个桌面应用打开同一个测试目录。各发一条消息保存会话，分别命名为“样例实现”和“样例审核”。然后把下面这段任务交给 Codex。

```text
用 $tri-agent:tri-dispatch，指定 DeepSeek Harness 的“样例实现”和 Antigravity 的“样例审核”。
让 DeepSeek 只修改 calc.py，实现 positive_total(values)，只累加正整数。
让 Antigravity 只读复核，找出反例和对应代码位置。
由 Codex 独立测试。空列表和全负数列表返回 0，[-3, 2, 5] 返回 7，原列表不变。
如果不通过，说明失败的输入、实际值和期望值，限定修改范围后再派发。
修复后重新复核和测试，通过后汇总证据。遇到阻塞先暂停并说明原因。
```

持续验收需要保持 Codex 主会话运行。中断后可以按流程编号恢复。

## 新版使用示例

不记得流程编号时，可以直接让 Codex 查找。只想查看状态时，请说明“只检查，不派发”。

| 你可以这样说 | 插件做什么 |
| --- | --- |
| 用 $tri-agent 检查安装和在线状态，不发消息 | 比对接收器文件、Node 路径和心跳，区分已安装与已加载 |
| 查一下“示例项目”最近没完成的目标 | 按项目和进度筛选，显示当前轮次、剩余额度和建议的下一步 |
| 继续上次的文字修订，保留原标准 | 引用上次有效稿，放在独立的只读文件里，按原条件复核 |
| 重新核对交付物并导出简版验收报告 | 对照原回执和文件快照，生成不含任务正文、路径和会话标识的 Markdown 报告 |

在 PowerShell 中完成下方安装并设置 `$scripts` 后，可以运行这些只读命令。

```powershell
python -I -B -X utf8 "$scripts\doctor.py" --offline
python -I -B -X utf8 "$scripts\doctor.py"
python -I -B -X utf8 "$scripts\overview.py" --unfinished --limit 5
python -I -B -X utf8 "$scripts\overview.py" --diagnose
```

`--offline` 仅比较安装文件。检查不同位置的接收器可指定 `--dsh-dir` 或 `--agy-dir`。默认运行还会检查心跳，`installed` 和 `ready` 分别表示文件已匹配、两端已加载对应运行版本。查看历史不会自动继续任务。需要重绑或解绑时，请明确指定项目、应用和原会话，原对话会保留。

## 从旧版升级

先让正在进行的任务结束，记下流程编号，备份原有插件目录和两个桌面接收器。保留本地队列和各项目里的 `.tri-agent/`。这些目录包含恢复所需的记录，请勿随插件一同上传。

1. 将完整源码解压到独立目录。按下方说明更新 Codex 插件市场和插件。保留原有的全局技能或市场名称时，请核对它实际指向的目录。
2. 更新 Antigravity 的 `sidecar.mjs` 和 `receiver.mjs`，保留自己在 `sidecar.json` 设置的 Node 路径。在 DeepSeek Harness 中更新已登记的插件目录，保留原有授权。不要同时运行新旧两个副本。
3. 在两个应用下次正常启动后执行[健康检查](#4-检查和试用)。两个接收器都应报告 `ready: true` 和 `receiver_version: "3.3.0"`。旧接收器的版本可能显示为 `null`。
4. 对已有流程先查询原编号。旧任务缺少必要的历史证据时，请核对会话、交付文件和原任务，避免重复投递。需要回退时，先停止新派发并核对在途任务，再恢复对应备份。

[查看版本说明](CHANGELOG.md)　·　[直接使用独立插件包](https://github.com/taylorswiftzhang/tri-agent/releases/download/v3.3.0/tri-agent-desktop-3.3.0.zip)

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

请先查看 [Sidecar 代码](plugins/tri-agent/skills/tri-dispatch/scripts/receivers/antigravity/) 及 [Google 的 Sidecar 说明](https://antigravity.google/docs/sidecars/)，再用 PowerShell 复制接收器文件。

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

### 5. 只检查，不派发

可以直接告诉 Codex “用 Tri-Agent 检查这两个原对话能否接单，确认文件范围，不发送任务”。Codex 可按[计划格式](plugins/tri-agent/skills/tri-dispatch/SKILL.md)准备 `plan.json`，然后运行以下命令。

```powershell
python -I -B -X utf8 "$scripts\cycle.py" --check .\plan.json
```

结果中 `published: false` 表示没有派发。预检会核对指定会话、双方接收器、材料清单和正在运行的任务，不创建流程。正式派发前还会重新核对。用户要求限制轮数时，在计划加入 `"max_rounds": 5`。首轮和每次重新复核都占一轮，达到上限仍可验收，未通过时暂停，获授权后可以续加轮次。

## 数据、权限和限制

- 本地队列位于 `%LOCALAPPDATA%\tri-agent`。每个工作区的 `.tri-agent/` 会保存任务、回复和标记。**请在每个目标仓库的 .gitignore 中添加 .tri-agent/**。不要公开历史查询结果、真实会话 ID、任务目录或诊断日志。
- 任务和获准读取的材料会交给对应模型服务，使用各自账号的额度。不要传递凭据、受限数据或未经批准的项目。当前 Windows 用户下能写入队列的程序也可能发出请求，只在可信环境下使用。
- 文件范围和复核角色依赖宿主权限、提示和结果校验，不提供操作系统级隔离。建议使用单独的测试目录、版本控制及可恢复的副本。回复正文上限为 8 KiB，长文请写入声明的交付文件。
- 接收器回执只说明收件情况。超时不会自动释放任务。请先核对原会话、文件和任务号。目标流程用原编号恢复，单独派发的异常任务可按 [SKILL.md](plugins/tri-agent/skills/tri-dispatch/SKILL.md) 的说明确认结束。桌面应用或 Windows 自身仍可能显示提示或激活窗口。
- 可选焦点诊断脚本使用 `TRI_AGENT_DSH_EXE` 指定非默认安装的 DeepSeek Harness 可执行文件绝对路径。也可以在 `%LOCALAPPDATA%\tri-agent\focus\dsh-path.txt` 单独保存一行路径。环境变量优先。诊断不读取剪贴板内容，也不参与派发。
- 停用时，在两个应用中关闭对应接收器，再按需移除 Codex 插件。更新仓库后也请检查两端实际加载的接收器版本。

## 离线测试

在 Windows 的仓库根目录运行。测试使用临时目录和模拟接收器，不调用模型。会话格式与宿主接口可能随版本变化，首次使用请在独立的测试项目里复核结果。

```powershell
python -I -B -X utf8 tests\run_all.py
# 可选长测，连续 100 次实现，另含一次恢复复核
python -I -B -X utf8 tests\run_all.py --rounds 100
```

详见 [工作流与恢复说明](plugins/tri-agent/skills/tri-dispatch/SKILL.md)。本项目为独立社区工具，与相关产品厂商没有隶属关系。
