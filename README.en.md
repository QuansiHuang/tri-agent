# Tri-Agent

[简体中文](README.md) · [Release v3.1.2](https://github.com/taylorswiftzhang/tri-agent/releases/tag/v3.1.2) · [MIT](LICENSE)

Tri-Agent lets Codex coordinate two existing Windows desktop conversations. DeepSeek Harness implements a task, Antigravity reviews the output, and Codex verifies it against explicit criteria before accepting or requesting a revision. A local queue connects the apps without keyboard or mouse automation.

## Setup

Use one Windows account with Python 3.9+, Node.js 22+, a Codex build with local marketplace support, and signed-in installations of Antigravity App and DeepSeek Harness.

1. Clone the repository or extract the full source archive. Keep the hidden `.agents` folder. The standalone release ZIP contains only the plugin for an existing marketplace.
2. From the repository root, run the following in PowerShell:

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

Use a disposable working folder accessible to both apps. Start and name a conversation in each app. In a new Codex thread, try:

> Use $tri-agent:tri-dispatch. Have DeepSeek implement positive_total in calc.py and Antigravity review it without editing. Verify that an empty list returns 0 and [-3, 2, 5] returns 7. Confirm the input stays unchanged. Revise until these checks pass or report a blocker.

Codex must stay active to judge each round. Use the saved cycle ID to resume. Independent tasks can run in parallel with disjoint write scopes. Check original conversations before retrying an uncertain delivery.

## Privacy and limits

Add `.tri-agent/` to **each target project's** ignore file. Tasks, local paths, conversation identifiers and replies may appear there and under `%LOCALAPPDATA%\tri-agent`. The receivers do not require sharing your credentials. Requests use your existing model services and may consume quota. Keep other processes that can write the local queue trusted. File lists, prompts and output checks do not create an OS sandbox. Keep secrets and unapproved content out of tasks. Put long results in declared files and keep the receipt below 8 KiB. To stop receiving tasks, disable both host integrations.

## Offline checks

```powershell
python -I -B -X utf8 tests\test_cycle.py
python -I -B -X utf8 tests\test_receivers.py
```

The tests use temporary state and simulated hosts. They do not send model requests. This independent community project is unaffiliated with the product vendors.

