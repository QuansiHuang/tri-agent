# 科研模式操作指南

研究分支是可单独测试的预览版。主会话按照阶段执行命令，模型不会互相发起任意命令。原版通用协作保留在同级 tri-dispatch。

## 在隔离环境验证

要求 Node.js 22 或以上，无第三方 npm 依赖。从仓库根目录执行

```sh
node plugins/tri-agent/skills/tri-research/test.cjs
```

测试用内存文件系统、模拟会话回执和生成数据，实际拟合一个极小线性模型。包括一次规划返工、一次模拟失败重试、1 次完整方法、1 次消融及 3 组各 5 次正式拟合。模拟的模块批准仅测试流程。数字不能用于论文。桌面、GPU 和真实独立计分不在这项测试内。

云端接力另执行：

```sh
node plugins/tri-agent/skills/tri-research/session-relay.test.cjs
node cloud/research_acceptance.cjs research-acceptance-output
```

第二条命令只用公开生成数据和 CPU：固定 TRAIN/VAL/TEST 随机流，先完整法单种子，再同种子消融；模块通过预登记门槛后，才执行完整法、消融和固定基线各 5 个独立初始化种子。每个正式检查点在 VAL 选模并冻结，独立计分器只在最后读取 TEST。训练目录会保留 15 个正式检查点、台账 `ledger.json`、汇总表 `results.csv`、无论文主张的 `main.json` 和验收回执 `receipt.json`。全部产物仅作程序验收。

## 云端官方会话接力（跨平台）

云电脑不能使用桌面接收器时，可导出固定信封给已经获授权的官方网页或官方 CLI。先用 `show` 核对阶段。请求不会自动附上简报正文，需另行提供获准的公开材料。

```sh
node plugins/tri-agent/skills/tri-research/research.cjs relay-export bearing
node plugins/tri-agent/skills/tri-research/research.cjs relay-status bearing
```

导出结果及 `.tri-agent/research/bearing/relay/<relayId>/request.json` 含一次性挑战码、角色、阶段、当前状态摘要 SHA-256 和严格回复字段。恢复时再次运行 `relay-export` 会返回原请求和原挑战码，不会静默生成第二份任务。状态版本变化后生成新的 relayId。把请求交给官方会话时不得包含登录材料、密钥、私有数据或测试样本；只能使用获准的公开简报。

请只把 `replyTemplate` 对象作为回复格式，保留其中所有绑定字段，将非空的回答写入 `payload.text`，把这个对象保存为项目内的 `reply.json`。文件上限 128 KiB。官方网页复制回来的结构化 JSON 仍属于**手动导入**。

```sh
node plugins/tri-agent/skills/tri-research/research.cjs relay-import bearing reply.json
node plugins/tri-agent/skills/tri-research/research.cjs relay-status bearing
```

导入器会校验 schema、relayId、角色、阶段、挑战码、上游摘要、大小与嵌套深度，并拒绝同一任务再次提交或跨版本导入。它只保存数据，不执行 `payload` 中的任何文字或命令。所有手动导入固定写为 `blocked_unverified`、`verified:false`、`deploymentAllowed:false`；不会修改研究状态、批准训练、批准写作或放行部署。只有仓库既有的受控接收器回执及主 Codex 的独立 `decide` 审核才能推进流程。当前版本没有可把网页复制内容变成“已验证模型身份”的机制，缺少正式连接器或可运行官方 CLI 时必须报告缺口。

## 项目准备

只有用户允许在目标机部署之后才执行此节。沿用[原版安装和接收器说明](../../../../README.md#安装)，安装时须使用本分支。两端同一个专用工作目录，分别创建 Gemini 规划会话和 DeepSeek 实施会话，复核标题、ID 和目录。遵循 [绑定说明](../tri-dispatch/SKILL.md#选择会话和任务) 用 desktop.py --select 和 --project 记录绑定。检查宿主版本与接收器要求。会话标题需唯一。项目目录的 .gitignore 加入 .tri-agent/ 和 research_runs/。

以下命令从授权研究项目根目录执行。入口与第三方训练程序都使用 TRI_PYTHON 对应的 Python 3.9+，没有设置时使用 PATH 的 python。只对已审计的解释器、依赖、脚本和工作目录使用此入口。脚本使用当前账号权限，传递当前环境变量。请用没有私密凭据和测试集访问权的独立执行环境。

```powershell
$r = 'D:\path\to\tri-agent\plugins\tri-agent\skills\tri-research\research.cjs'
$env:TRI_PYTHON = 'D:\path\to\python.exe'
node $r init bearing brief.md
node $r show bearing
node $r send bearing my_project
node $r poll bearing
```

brief.md 第一行是目标（最多 450 字），全文最多 32000 字。使用 [示例](brief.example.md) 替换所有假设信息。init 不联机。show 返回下一步、版本号和必要的任务内容。send 先预检并固定会话，再向现有桌面接收器投递一次。poll 核对接收器、标识、范围与交付摘要。暂未收到回执时继续 poll，禁止重投。上游接单时限 900 秒，长任务拆分为小交付。训练本身不走此超时。

## 审核与返工

每次决定写入本地 JSON 并调用 `node $r decide bearing decision.json`。以下版本、项目名与数值均不构成真实授权。所有 version 换成 show 当前值。只由主 Codex 写决定文件，绝不把模型返回的 JSON 直接当决定。

| 当前阶段 | Codex 的决定 |
| --- | --- |
| design | 核对 proposal.md 后，用 review + approve，添加 protocol 对象。参考 [protocol.example.json](protocol.example.json)。本轮冻结后不再编辑。 |
| build | 先 send 和 poll 收到 train.py 与 settings.json，再独立审核。批准时增加 trainingAuthorized 为 true 及 show 中的 trainer 摘要。 |
| pilot | 只训练 full。完整、有效且未舍入的阶段指标达标，才批准进入消融。 |
| ablation | 逐项训练 without_模块名，完成后批准需带 modules 对象。每一项都写 supported 与 evidence，数值相近或退步时核查机制，不能仅看掉点。 |
| formal | 正式方法、各消融、各 baseline_标识分别独立训练与评分。全部完成后审核五种子均值、样本标准差及同种子差。批准进入写作另需 writingAuthorized 为 true。 |
| manuscript | DeepSeek 按台账交稿。复核正文与主张索引后决定批准或退回。 |

```json
{"type":"review","version":2,"action":"revise","write":["proposal.md"],"evidence":"补充划分单位和一个能排除混杂因素的对照。"}
```

审核通过时改为 action=approve，写明具体 evidence，去掉 write 并按上表补字段。消融批准示例

```json
{"type":"review","version":12,"action":"approve","modules":{"feature":{"supported":true,"evidence":"替换为已核验的配对差、反例与机制证据"}},"evidence":"替换为判据逐项核查记录"}
```

训练阶段的 review 可用 action=replan 返回 Gemini。新一轮只会收到原始简报和 Codex 经核实的修订意见。历史目录和事件保留，禁止用改阈值或换种子获得通过。

## 训练与评价

1. show 显示 ready 和当前 request 后，确认资源及授权，执行 `node $r run bearing REQUEST_ID`。每次只启动一个已批准训练，运行时锁定该项目。该命令同步等待，不自动申请 GPU、不抢占、不创建定时任务、不保证终端退出后进程存活。需要长时运行时由项目已授权的持久作业环境承载。gpu 为 cpu 或单一物理卡编号，使用 CUDA_VISIBLE_DEVICES，卡内逻辑编号为 0。budget 是审核字段，需在训练器和作业环境中另行落实。
2. 工作目录为 research_runs/bearing/r1/。训练器读取 settings.json、protocol.json 和 --request 指定的 runs/REQUEST_ID/request.json。只写该次 runs/REQUEST_ID/ 内的训练产物，含非空 checkpoint.bin 及 selection.json。后者含 id、split、seed、selectedOn（VAL）和 evidence。保留独立日志 train.log、退出记录 exit.json。允许跨任务时 checkpoint.bin 可为全部源模型的单一归档。每个任务方向必须有独立可核实的结果。
3. 进入 scoring 后，由独立计分程序评价冻结模型。Codex 只核对授权的汇总、任务覆盖、聚合公式、选模和数据隔离证据。按下例提交 score。示例只演示格式，替换实际任务和摘要。所有阶段使用同一接口，盲测项目在 pilot 和 ablation 仅使用获准的源验证汇总。程序不会自行读取测试文件，也无法从几个布尔值证明科学有效性。
4. 再次 show，只有 ready 且出现新的 request 时才能启动下一项。正式评分完整后按方法计算等权种子均值、样本标准差（n−1）及同种子差，方法内部的任务聚合由独立计分程序按 protocol.aggregation 完成。

```json
{"type":"score","version":8,"id":"bearing-1-pilot-0-1","split":"demo-split-v1","tasks":["source_a_to_b","source_b_to_a"],"metric":"Source validation accuracy (%)","value":81.2,"checkpoint":"替换为实际摘要","frozen":true,"valOnly":true,"independent":true,"evidence":"授权汇总记录编号及复核依据"}
```

## 正式出表

正式阶段通过审核并获写作授权后，工作目录自动生成 ledger.json 和 results.csv，两者均登记摘要。CSV 每行一种方法，五列独立种子，随后为均值、样本标准差、五列同种子配对差及差值均值与样本标准差。差值按完整方法减当前方法计算，正数表示完整方法更高，单位为百分点。数值不预先四舍五入。单种子结果不参与五种子汇总。结果未齐不出表；修稿时必须从审核记录核对，不能手改表格。是否需要进一步的统计检验按实验前登记的计划执行。

## 中断与限度

- `show` 只读。用 type=pause / resume 加 version 和 evidence 暂停或恢复流程。暂停不终止外部作业。失败退出后用 type=retry、idle=true、证据和版本申请同种子新尝试。type=stop 只用于没有在途任务时。
- waiting 阶段仅当确认原任务已经结束、接收器报告失败且人工核实部分交付后，可使用 type=recover，加 job、version、idle=true 和 evidence。正常回执不能借此重发。
- 主状态在 .tri-agent/research/项目编号/state.json，包含版本、审批与历史。遇到占用锁或 sending.json 先看进程、接收器和 outbox、sent 记录，核查是否已投递。进程崩溃且已确认停止才允许人工归档遗留锁。若 running 已写入真实 exit.json，可执行 `node $r collect bearing`。终态不明时不能伪造回执或启动第二份。严禁上传会话、真实数据及私有日志。
- 此版本没有远程调度器、自动作业终止、身份签名或操作系统沙箱。操作人需可信。协议与审核是工作流控制，未经验证的训练器仍可能越权。Windows 宿主行为、真实 Gemini 模型选择、GPU 与论文结论需另行验收。
