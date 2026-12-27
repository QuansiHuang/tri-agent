![Tri-Agent desktop orchestration. Three connected keys represent dispatch, implementation and review.](docs/images/tri-agent.webp)

[简体中文](README.md)　·　[Setup](#setup)　·　[Release v3.3.0](https://github.com/taylorswiftzhang/tri-agent/releases/tag/v3.3.0)　·　[Offline checks](#offline-checks)　·　[MIT](LICENSE)

**Tri-Agent lets Codex coordinate two existing desktop conversations on Windows.** You set the goal and acceptance criteria. DeepSeek Harness implements the change, Antigravity reviews it, and Codex independently retests it before accepting, requesting a revision or pausing.

![Codex uses two local receivers to send work to DeepSeek Harness and ask Antigravity for a read-only review. Both report back to Codex.](docs/images/architecture-en.png)

The apps use their own signed-in accounts and keep replies in the selected conversations. Dispatch uses a local queue without simulated mouse or keyboard input. [Try a small task](#try-a-small-task) after setup.

## Finding work and checking an installation

Ask Codex to find an unfinished goal by project, check both receivers without sending messages, or export a short acceptance report. After setup, the following commands work from PowerShell.

```powershell
python -I -B -X utf8 "$scripts\doctor.py" --offline
python -I -B -X utf8 "$scripts\doctor.py"
python -I -B -X utf8 "$scripts\overview.py" --unfinished --limit 5
python -I -B -X utf8 "$scripts\overview.py" --diagnose
```

The offline check compares installed files. For custom installations, use `--dsh-dir` or `--agy-dir`. The normal check also verifies which versions are reporting live heartbeats. Listing goals does not resume them. See [the workflow guide](plugins/tri-agent/skills/tri-dispatch/SKILL.md) for report export, explicit binding checks and recovery commands.

## Upgrading from previous releases

Wait for current work to finish and keep the original cycle IDs. Back up the Codex plugin and both receiver directories. Keep local queues and `.tri-agent/` folders private and in place.

Update all three components. Preserve your custom Node.js path in `sidecar.json` and the existing DeepSeek registration. After the desktop apps next start, both heartbeats should show `ready: true` and `receiver_version: "3.3.0"`. Older receivers may report a null version. Revisit a saved cycle by ID before sending another request. To roll back, settle pending work and restore all three backups together.

[Release notes](CHANGELOG.md) · [Standalone plugin ZIP](https://github.com/taylorswiftzhang/tri-agent/releases/download/v3.3.0/tri-agent-desktop-3.3.0.zip)

## Setup

Use one Windows account with Python 3.9+, Node.js 22+, a Codex build with local marketplace support, and signed-in installations of Antigravity App and DeepSeek Harness.

1. Clone the repository or extract the full source archive. Keep the hidden `.agents` folder. The standalone release ZIP contains only the plugin for an existing marketplace.
2. Run these commands in PowerShell from the repository root.

```powershell
codex plugin marketplace add .
codex plugin add tri-agent@tri-agent-community
$scripts = (Resolve-Path .\plugins\tri-agent\skills\tri-dispatch\scripts).Path
```

3. Review both [desktop receivers](plugins/tri-agent/skills/tri-dispatch/scripts/receivers/) before installing them. They run with your user account's permissions. Copy the contents of `$scripts\receivers\antigravity` into a new `%USERPROFILE%\.gemini\config\sidecars\tri-agent-desktop` folder. Check that the Node.js path in `sidecar.json` matches `(Get-Command node).Source`. Enable the sidecar in the app's Automations page. See the [official sidecar documentation](https://antigravity.google/docs/sidecars/).
4. Use the DeepSeek Harness desktop plugin manager to install and enable the local folder `$scripts\receivers\deepseek`. Restart the app if prompted, after current tasks finish. Keep the source folder in place.
5. Run the health check and confirm that both receivers report `ready: true`.

```powershell
python -I -B -X utf8 "$scripts\autodispatch.py" --health
```

The adapters rely on the standard Windows Antigravity installation, its app-managed agentapi wrapper and the default DeepSeek Harness home. App updates can change those interfaces. For optional focus diagnostics, set `TRI_AGENT_DSH_EXE` to the full path of a non-default DeepSeek Harness executable.

## Try a small task

Suppose `positive_total` should add only positive integers. Summing every value fails as soon as the list contains a negative number. A reviewer can flag a counterexample, then Codex can use that same input to verify the fix.

![Offline Python example. Adding minus three, two and five yields four. Skipping the negative value gives the expected seven.](docs/images/example-en.png)

The numbers above come from an offline Python example. To try the workflow, open the same disposable project folder in both apps. Send one message in each conversation so the apps save it. Name the conversations “Implementation” and “Review”, then give Codex this task.

```text
Use $tri-agent:tri-dispatch with “Implementation” in DeepSeek Harness and “Review” in Antigravity.
Have DeepSeek edit only calc.py to implement positive_total(values). Sum positive integers only.
Ask Antigravity for a read-only review with counterexamples and code locations.
Independently check that empty and all-negative lists return 0, [-3, 2, 5] returns 7,
and the original list stays unchanged. On failure, report the input and the expected
and actual values. Request a scoped fix, then review and retest. Summarize the evidence
if the checks pass, or pause and explain any blocker.
```

Codex must stay active to judge each round. Use the saved cycle ID to resume. Independent tasks can run in parallel with disjoint write scopes. Check original conversations before retrying an uncertain delivery.

## Preview a goal

Ask Codex to check the conversations and file permissions without sending a task. With a [goal plan](plugins/tri-agent/skills/tri-dispatch/SKILL.md), run this in PowerShell.

```powershell
python -I -B -X utf8 "$scripts\cycle.py" --check .\plan.json
```

A preview reports `published: false`, checks both receivers, current work, and file scopes, and creates no cycle. The optional `max_rounds` field limits the number of rounds, counting the first round and each review-only recovery. When the limit is reached, Codex can accept passing work or pause for an explicit budget extension.

## Privacy and limits

Add `.tri-agent/` to **each target project's** ignore file. Tasks, local paths, conversation identifiers and replies may appear there and under `%LOCALAPPDATA%\tri-agent`. The receivers do not require sharing your credentials. Requests use your existing model services and may consume quota. Keep other processes that can write the local queue trusted. File lists, prompts and output checks do not create an OS sandbox. Keep secrets and unapproved content out of tasks. Put long results in declared files and keep the receipt below 8 KiB. To stop receiving tasks, disable both host integrations.

## Offline checks

```powershell
python -I -B -X utf8 tests\run_all.py
# Optional stress run with 100 implementations and one extra recovery review
python -I -B -X utf8 tests\run_all.py --rounds 100
```

The tests use temporary state and simulated hosts. They do not send model requests. This independent community project is unaffiliated with the product vendors.
