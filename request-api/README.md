# Event request worker and checker

How a request submitted on the events page is checked and, once the owner approves it,
registered. No AI is involved anywhere in it.

```text
page form --POST /api/request-event--> worker --stores--> R2 requests/<id>.json
                                          |
                                          +--starts--> GitHub Actions "Check event requests"
                                                         python3 process_request.py --all --send-mail
                                                           claim -> six-step check -> progress -> verdict
                                                           one email for the run: accepted (approval link) and rejected (reason)
page polls GET /api/request-status?key=... and shows the step list, then the verdict
owner opens the emailed link, presses the button  --POST /api/approve-request--> R2 approvals/<id>
                                          |
                                          +--starts--> GitHub Actions "Register approved requests"
                                                         python3 register_approved.py --push
                                                           registered_events.json -> commit to main -> outcome
                                                         starts "Publish registered events"
owner opens the same link again and sees the outcome
```

`process_request.py` and `register_approved.py` are plain scripts. They run anywhere that has
`REQUEST_API_TOKEN`.

## R2 layout (bucket binding `REQUESTS`)

| Prefix | Written by | Meaning |
|---|---|---|
| `requests/` | public form | the stored request: link, requester email, note, and a random `approve_token` |
| `claims/` | checker | a request being checked, and how many times it was tried; a claim older than 15 minutes can be taken over |
| `progress/` | checker | current step of the six-step check, shown live on the page |
| `verdicts/` | checker | `accepted` or `rejected` with reason codes; written once. A rejected request's verdict is written at once; an accepted request's only after the email went out |
| `approvals/` | approve page | the owner's approval of a request, marked `token_checked` |
| `registration-tries/` | registration | how many times the registration of an approved request could not be finished |
| `registrations/` | registration | the final outcome: `registered` with the event id, `duplicate`, or `failed` with the reason; written once |
| `meta/` | worker | the per-hour counter that caps workflow starts |

## Admin endpoints

Bearer token = the `ADMIN_TOKEN` secret. They return 404 until `ADMIN_TOKEN` is set
to at least 32 characters, and 401 for a wrong or missing token.

| Endpoint | Does |
|---|---|
| `GET /api/admin/pending` | up to 25 requests with no verdict, with their records |
| `GET /api/admin/request?key=` | one request record |
| `POST /api/admin/claim?key=` | `{claimed: true/false, attempts}`; false if claimed in the last 15 minutes or already decided |
| `POST /api/admin/progress?key=` | `{steps: [{id, state}]}`; only known step ids and states are kept |
| `POST /api/admin/verdict?key=` | `{status: accepted/rejected, reason, reason_ko, reason_en}`; 409 if a verdict exists |
| `GET /api/admin/approved` | up to 25 approved requests without a final outcome: key, article link and number of tries |
| `POST /api/admin/registration?key=` | `{status: registered/duplicate/failed, event_id, reason, reason_ko}`, 409 if there is one already; `{status: retry}` only counts a try |

The paths are relative to wherever the worker is mounted. The approve link in use is
`https://sdykim.me/bond-credit-monitor/api/approve-request`, so the checker's default
base is `https://sdykim.me/bond-credit-monitor/api` (`REQUEST_API_BASE` overrides it).

## Approval

The submitter is given the request key (to poll the status), so the key alone must not
approve. Each request has a random `approve_token` that is stored with it and never
returned to the submitter or by the public status endpoint. The emailed link is
`/api/approve-request?key=...&t=<approve_token>`. Opening it only shows a button, because
mail scanners and link previews open links; pressing the button (a POST) approves. A request
stored before this change has no token and cannot be approved.

An approval made this way is marked `token_checked`, and only marked approvals are registered.
An earlier version of the worker recorded approvals from the key alone, so the submitter could
have made those. They are ignored. The owner can approve such a request again if it has a token.

## Registration

Pressing the button starts `register-approved.yml` at once (with `GH_DISPATCH_TOKEN`), and the
hourly run picks up anything that was missed. `register_approved.py --push` handles at most 10
approvals per run:

- It reads the article again and runs the same six-step check, so the card holds what the
  article says at that moment.
- It commits the new events to `registered_events.json` on `main`. When someone else pushed in
  between, it registers them again on top of the new `main`, up to three times. The outcome is
  written to the bucket only after the push.
- It starts `publish-registered.yml`, which puts the cards into the page and copies it to the
  GitHub Pages repository. The Cloudflare site shows them after its next deployment
  (`pages_deploy.py`).
- An article or trade data that cannot be read for now is tried again by a later run. After 5
  tries the outcome is `failed`. An article that no longer passes the check is `failed` at once.
- `failed`, a retry and a refused push mark the run as failed, so GitHub's failed-workflow
  email reaches the owner. A failed request can still be registered with a GitHub issue.

Without `--push` the script only checks the approved requests and changes nothing.

Article text and links come from outside and end up in the page. `register_event.py` replaces
angle brackets in them and encodes quotes in the link, so an article cannot put markup or
scripts into the page. This covers registration through a GitHub issue too.

## Worker secrets (Cloudflare Pages project, Settings, Variables and Secrets)

| Name | Needed for |
|---|---|
| `ADMIN_TOKEN` | the admin endpoints. Make one, for example `openssl rand -hex 32` |
| `GH_DISPATCH_TOKEN` | starting the checker and the registration workflow at once. A fine-grained GitHub token limited to this one repository with the "Actions: Read and write" permission (check the permission name in GitHub's token form) |
| `GH_REPO`, `GH_WORKFLOW` | optional, default `lazybuttrying/bond-credit-monitor` and `check-requests.yml` |
| `FIRE_MAX_PER_HOUR` | optional cap on checker starts per hour, default 10. Starts after an approval are not capped |

Without `GH_DISPATCH_TOKEN` nothing is started and requests wait for the hourly run. A
request that was not started for is still picked up, because the checker lists every pending
request.

## GitHub repository settings (Settings, Secrets and variables, Actions)

| Kind | Name | Value |
|---|---|---|
| secret | `REQUEST_API_TOKEN` | the same value as the worker's `ADMIN_TOKEN` |
| secret | `SMTP_HOST`, `MAIL_TO` | for example `smtp.gmail.com` and the owner's address |
| secret | `SMTP_USER`, `SMTP_PASSWORD` | the mail login. For Gmail use an app password, not the account password |
| variable | `SMTP_PORT` | optional, default 465 (implicit TLS). Any other port uses STARTTLS |
| variable | `MAIL_FROM`, `REQUEST_API_BASE` | optional |
| variable | `REQUEST_CHECKER_ENABLED` | set to `true` last. Until then the check and the registration do nothing |

## Setup, in order

1. Merge.
2. Set `ADMIN_TOKEN` in Cloudflare, and the same value as `REQUEST_API_TOKEN` in GitHub.
3. Add the mail secrets in GitHub. Create the fine-grained token and set `GH_DISPATCH_TOKEN` in Cloudflare.
4. Stop the earlier scheduled check, if one still runs. It reads the bucket on its own and
   mails approval links without `t=`, and the new worker refuses those links.
5. Deploy the site and the worker from the machine that builds the pages, after a build:
   `python3 pages_deploy.py --from-repo` (see the main README). Cloudflare Pages gives a
   secret only to deployments made after it was set, so a secret that is added or changed
   later needs another deployment.
6. Set `REQUEST_CHECKER_ENABLED` to `true`.
7. Submit a test request on the page. Watch the step list, the email, and the verdict. Approve
   it, wait for the "Register approved requests" run, and open the approval link again. This
   registers a real event, so use an article that should be on the site.

## Which data the check uses

The check reads the trade data that the site publishes (`analysis-index.json`, next to
`/api`), so a request is judged on the same dates as the page. The copy committed in this
repository is older. `--data` names another file or URL. Registration through a GitHub issue
(`register-event.yml`) and its weekly self-test use the same published data.

## Requests that cannot be checked

- A link that is not a usable web address is rejected at once (`bad_url`).
- An article that could not be read because of a network or site error, a check that ran
  longer than 150 seconds and a check that broke down leave the request pending. A later
  run tries it again, at the earliest after 15 minutes. After 5 tries it is rejected.
- A run starts no new check after 270 seconds, so that the email still goes out before the
  workflow's 10-minute limit. The rest wait for the next run.

## Email

With `--send-mail` the owner gets one email per run, to `MAIL_TO`:

- one accepted request and nothing else: the single-request email with the article, the check
  result, the requester's email, the note and the approval link;
- anything else: one digest with a section for the accepted requests (each with its approval
  link) and one for the rejected ones (article, reason, requester, note; no link, since there is
  nothing to approve). The subject carries the counts.

One email per run, and at most 10 requests handled per run (`--max`), so a flood of junk
requests cannot flood the mailbox. The rest wait for the next run, which the worker starts for
each new request and the hourly schedule backs up.

If the email fails, the accepted requests stay pending (their verdicts are not written) and are
retried on a later run, and the run is marked failed, so GitHub's own failed-workflow email
reaches the owner. The rejected requests were already decided and are not retried. A request
that could not be checked and will be tried again also fails the run.

## Public logs

The repository is public, so its Actions logs are too. The request key and the approval
link are credentials. With `--send-mail`, `process_request.py` prints only a short id (a hash
of the key), the outcome and a reason code. It never prints the key, the approval link, the
requester's email or the note. SMTP errors are reported by exception class only. The email,
which does carry the note, the article title and the link, goes to `MAIL_TO` and nowhere else.

GitHub disables a scheduled workflow on a public repository after 60 days without repository
activity, the whole file and not only its schedule. The hourly run is therefore in a file of
its own, `check-requests-hourly.yml`. The worker starts `check-requests.yml`, which has no
schedule. When the hourly run was disabled, enable it again on the Actions tab.

## Not covered

- Deploying to Cloudflare. A registered card is on `main` and in the GitHub Pages repository;
  the Cloudflare site needs a deployment.
- Telling the requester that their event was registered.
- Cleaning up old objects in the bucket.
- No spam protection beyond the start cap and the claim. A CAPTCHA on the form would be the next step.

## Tests

```bash
node --test request-api/worker.test.mjs      # the worker, with an in-memory bucket
python3 test_process_request.py              # the checker: email text, SMTP, and whole runs
python3 test_register_approved.py            # the registration, against a git remote in a temporary folder
```
