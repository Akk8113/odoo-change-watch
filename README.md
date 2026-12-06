#
odoo-change-watch
A small Python AI agent that reviews public Odoo 19 code changes for upgrade risk.
It runs on a schedule in GitHub Actions and opens a GitHub issue in this repo for a person to check.

It never writes to Odoo's repo and never changes any code. It only reads public commits.

Status: working, and still being improved. See the real results in
Issues and
Actions.
What it does
 Lists recent commits on odoo/odoo, branch 19.0, in these paths:addons/account, addons/sale, addons/stock, addons/mail, odoo/addons/base.
 Skips merge commits, translation-only commits, and commits it has already reviewed.
 For up to 2 changes per run, an LLM reads the change and chooses which file diffs to read.
 The LLM either submits a review (low / medium / high risk, a summary, and what to test)or flags the change for a human.
 A separate job checks the result and creates one GitHub issue per change.
How it works
  GitHub Actions (scheduled hourly, or started manually)
  +------------------------------------------+      +--------------------------------------+
  | Job 1: ANALYSE (in Docker)               |      | Job 2: PUBLISH (no model, no AI key) |
  | - reads public Odoo commits              | JSON | - validates the result file          |
  | - runs the LLM with 4 fixed tools        |----->| - builds the issue text in code      |
  | - has the OpenRouter key                 | file | - creates issues in THIS repo only   |
  | - GitHub token is READ-ONLY              |      | - has issues: write                  |
  +------------------------------------------+      +--------------------------------------+
                                                                        |
                                                       a person checks each issue

Why two jobs: commit messages and diffs are untrusted text. If a commit contains a
prompt injection, the job running the model still can't create issues or change code.
It can only produce a result file, which the publish job validates first.
The model's tools
Tool What it does, Table
The model can't choose a repo, commit or URL, and it has no shell, web, file or write tools.
Code chooses the commit and keeps it fixed.
Safety rules in the code
 Workflow permissions: top level {}; ANALYSE has contents: read, issues: read;PUBLISH has contents: read, issues: write.
 The OpenRouter key is only given to the ANALYSE job.
 The container runs with --read-only, --cap-drop=ALL, no-new-privileges, and memory/CPU limits.
 Only free OpenRouter models (:free) are allowed. Requests ask providers not to store data(data_collection: deny).
 Issue text is built by code. Every issue says it's AI-generated and must be checked by a person.
 No duplicates: each issue has a hidden marker with the full commit SHA. Before choosing changes,the agent reads existing issues and only trusts markers in issues created by github-actions[bot]with the odoo-change-watch label.
Results so far
 6 Dec 2026: the agent reviewed 2 real Odoo commits and createdissue #1 (medium risk) andissue #2 (low risk).I compared both reviews with the real commits; both were accurate.
 A second run created no duplicate issues.
 Model: baidu/ernie-5.5-flash-preview:free through OpenRouter. Cost: $0.
What broke
First unattended run (2 Dec 2026): the
scheduled run
failed in PUBLISH with Expecting value. The result file copied out of the Docker container
was empty, because it was copied with cp ... /dev/stdout. It failed on every scheduled run
for about four days before I noticed, because there were no alerts.
Fix: commit 6a1dc31 copies the file with cat and fails loudly if it's missing.

Then, "green but did no work": after that fix, runs passed but found 0 changes.
My tests used fake GitHub data in a shape the real API never returns (the commit list
doesn't include changed files). I rewrote the tests using the real response shape and now
fetch each commit's files separately.

Then, the real model's tool calls were ignored because the loop read a different response
shape than the real client returned, and the API key secret had a hidden line break.
Both are fixed, with tests.

What I'd do differently: alerts from day one, tests built from real recorded API responses,
and treating a run that reviews nothing as a warning.
Quick start (tests only, no key needed)
 pip install -r requirements.txt pytest
 python -m pytest tests/ -v

Tests use a clearly labelled fake model and fake API responses. They never need a real key.
How to stop it
GitHub → Actions → agent → … → Disable workflow. If a run is in progress, cancel it too.

GitHub also turns off scheduled workflows in public repos after 60 days without activity,
and it may delay or skip scheduled runs.
Known limitations
 Reviews are AI-generated and may be wrong. A person must check every issue.
 A free model's quality and availability can change.
 Change selection is still being improved: a run picks the 2 oldest changes in a 14-day windowand then skips the ones already reviewed, so a run can do no new work until older changes leavethat window.
 Retry rules, request counting and the cost check still need tightening.
 GitHub Actions are pinned to version tags, not commit SHAs, and the container runs as root(with all capabilities dropped).
 Diffs may contain names or email addresses from Odoo's public commits.
How it was built
I designed, tested and debugged this project myself, with help from AI coding tools
(the Claude Code CLI with OpenRouter models).

This project isn't affiliated with Odoo.
