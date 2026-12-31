# ReelDesk

By [Crawdad Nights](https://github.com/crawfishnights) · [MIT license](LICENSE)

ReelDesk is a local video scheduler for Windows. Import a clip, preview it, set a time and lock the exact file and caption into a queue. I built it after hitting a hosted scheduling limit. The desktop app works offline. A separate experimental Instagram worker can deliver one explicitly authorized release.

**Early release.** The queue and worker have automated tests using synthetic media and a simulated provider. Delivery to a real Instagram account is unverified. You still need a supported professional account, an authorized Meta app and a linked Facebook Page for the optional worker. Platform limits still apply.

## Start on Windows

Download the [source ZIP from the latest release](https://github.com/crawfishnights/ReelDesk/releases/latest), extract it and open PowerShell in the folder containing `Start.cmd`. Install [Python 3.13](https://www.python.org/downloads/windows/) with its launcher and run these commands once.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Double-click **Start.cmd**. Edge opens an app window if installed. Otherwise your default browser opens. The console hosts the planner on a random loopback port. Close the console to stop the server. Keep the local URL private.

## Try it without an account

What happens if a scheduler sends a video but never gets an answer? Retrying might post the same video twice. Run this offline walkthrough to see both a confirmed delivery and a lost reply.

```powershell
.\.venv\Scripts\python.exe demo.py
```

The demo generates a one-second test clip, schedules it, reopens the queue from disk and advances a simulated clock. It uses temporary libraries and an in-memory provider. No network, token or personal files are needed.

| Simulated event | Queue behavior |
| --- | --- |
| One second early | No delivery attempt |
| Receipt received | One attempt, marked posted |
| Reply lost | One attempt, marked uncertain for manual review |
| Worker runs again | Neither job is sent twice |

For a real uncertain job, check your account and provider history before taking any action. Duplicate prevention covers this local queue. Another scheduler can still send a copy.

## Plan a Reel

1. Choose **Add Reel** and select a trusted MP4 up to 300 MB. Use H.264 for browser compatibility. A local copy is stored in the library.
2. Enter a title. Include an Instagram handle and caption to save a planned time, or leave the time blank to save a draft. Times display in the computer's local zone.
3. Select **Local** to review the result. **Edit local plan** changes only a planner record. Clear its time to return to a draft. The same account cannot reserve two local plans in the same minute.
4. Use **Needs review** to inspect holds and uncertain receipts. **Refresh** rereads the local database and the optional adapter. Check the original provider for current status.
5. Select a timed local plan and choose **Review & schedule** → **Check video**. Check the file, account, caption and time. Confirm and choose **Schedule locally**. Look under **Scheduled** for the queued job. **Return to editing** releases a pending reservation and keeps the clip. A changed video or time requires a new review.

Planning and scheduling need no credentials. The desktop app cannot send anything by itself. Its handle field is a label until a worker verifies it.

## Optional Instagram worker

Expand **Reserved job review code** and copy the code. Check a standalone reservation without network access first.

```powershell
.\.venv\Scripts\python.exe instagram_worker.py --review REVIEW_CODE
```

The offline check compares the approval, current draft, file and scheduled time. It rejects a missed window. It cannot validate credentials, confirm that Instagram will accept the media or reserve a slot on Instagram.

The following command can publish a real Reel. Only run it for your own authorized account. Replace the placeholders and use `--ai yes` if AI disclosure is required for your content. Check [Meta's publishing requirements](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-facebook-login/content-publishing/) before scheduling.

```powershell
.\.venv\Scripts\python.exe instagram_worker.py --review REVIEW_CODE --page PAGE_ID --ig IG_ID --ai no --live
```

Confirm the handle and enter the Page token at the hidden terminal prompt. Never put a token in a command, source file or issue. Leave the terminal running and the computer awake. The worker checks the linked account, waits for the slot, uploads, polls processing and checks the resulting receipt. It will not begin publishing outside the five-minute window. A long upload can miss this window. Refresh the app to read the latest state. For an interrupted or uncertain submission, check Instagram before doing anything else. The worker never retries a claimed job.

This worker uses only the standalone library. It does not monitor other schedulers or prevent another app from posting the same Reel.

## Integrating an existing publisher

A trusted host can offer **Review in publisher** on external records. Choose a Chicago time and run a rehearsal. Outstanding holds prevent reservations. After a successful clear rehearsal, explicit confirmation can reserve the reviewed job locally. Imported drafts use the separate local queue.

When **Launch armed** appears, an external task controls a reservation and can publish without this app running. Use Refresh to reread its last saved status. The adapter can offer a simulated replay at that exact time without changing the original job.

The host calls `desk.launch(source, home, engine)`. Eligible source rows include `engineSlots` with offset ISO timestamps and a master hash. Set `launchArmed` for externally managed reservations. The adapter receives `engine(action, id, slot, review)`. For `rehearse`, return a dictionary with `account`, `caption`, `master`, `delivery`, `bytes`, `review` and a list of `holds`. For `reserve`, recheck identity, holds, content, time and review code under the publisher lock, then reserve once and return `{"reserved": true}`. The review code must bind all reviewed fields. Use `desk.EngineHold` for safe user-facing errors. Keep secrets and private identifiers out of responses. The host must enforce its own rules and never expose a live send operation.

## Data and development

Default library on Windows is `%LOCALAPPDATA%\ReelDesk`. The SQLite database and media are private local files without app-level encryption. Back them up together. Only import your own trusted media. This is a single-user desktop tool. Do not expose it over a network or a tunnel.

The optional Python host can call `desk.launch(source, home)` with a private directory and a trusted function returning fresh dictionaries. Include a unique URL-safe id, title, caption, account without @, provider, state, slot (offset ISO timestamp or null), seconds, absolute path to an approved MP4 and optional hash (SHA-256 hex) and note. Only the approved MP4 paths should be returned. The adapter runs locally and can read your files. Never put tokens, private account identifiers or unpublished media in examples or bug reports.

Run `python -m unittest -v` and `node --check app.js`. Tests generate a small video in memory, use temporary directories and need no account. See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

MIT licensed. See [LICENSE](LICENSE).
