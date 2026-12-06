# Odoo Change Watch

**An AI-powered upgrade risk analysis agent for Odoo 19.**

Odoo Change Watch is a Python-based AI agent that monitors public code changes in the [Odoo 19 repository](https://github.com/odoo/odoo) and evaluates their potential impact on existing functionality and future upgrades.

It is scheduled to run through GitHub Actions and creates GitHub Issues containing risk assessments, summaries, and recommended testing steps for human review.

**The agent is strictly read-only.** It never modifies Odoo's source code, pushes commits, or makes changes to the upstream repository. It only reads publicly available commits and produces review reports in its own repository.

**Status:** Working and actively being improved.

Explore the actual results in [Issues](https://github.com/Akk8113/odoo-change-watch/issues) and [GitHub Actions](https://github.com/Akk8113/odoo-change-watch/actions).

---

## What It Does

The agent monitors selected areas of the Odoo 19 codebase:

- `addons/account`
- `addons/sale`
- `addons/stock`
- `addons/mail`
- `odoo/addons/base`

Its workflow:

1. Retrieves recent commits from the `19.0` branch of the official Odoo repository.
2. Filters out merge commits, translation-only changes, and previously reviewed commits.
3. Selects up to two changes per execution for analysis.
4. Uses an LLM to inspect each commit and decide which file diffs are relevant.
5. Evaluates potential upgrade risks and produces one of the following:
   - **Low Risk:** Changes with limited expected impact.
   - **Medium Risk:** Changes that may affect existing functionality or require additional testing.
   - **High Risk:** Changes that could introduce significant regressions or compatibility issues.
   - **Human Review Required:** Changes that cannot be confidently assessed by the AI.
6. A separate publishing job validates the analysis and creates a GitHub Issue for each reviewed change.

Each generated issue includes:
- Commit reference and identification.
- Risk classification.
- Technical summary.
- Recommended testing scenarios.
- A clear indication that the assessment is AI-generated and requires human verification.

---

## Architecture

The project uses a two-job GitHub Actions architecture to separate AI analysis from GitHub publishing.

```text
              GitHub Actions
           Scheduled / Manual Run
                     |
                     v
       +---------------------------+
       |       JOB 1: ANALYSE      |
       |      (Docker Container)   |
       +---------------------------+
       |                           |
       | 1. Fetch public commits   |
       | 2. Skip reviewed commits  |
       | 3. Run LLM analysis       |
       | 4. Select relevant diffs  |
       | 5. Generate JSON result   |
       |                           |
       | OpenRouter API Key        |
       | GitHub: Read-only         |
       +---------------------------+
                     |
                     | Validated-format
                     | JSON result file
                     v
       +---------------------------+
       |      JOB 2: PUBLISH       |
       |       (No AI / LLM)       |
       +---------------------------+
       |                           |
       | 1. Validate JSON output   |
       | 2. Verify result structure|
       | 3. Build issue content    |
       | 4. Create GitHub Issues   |
       |                           |
       | GitHub: Issues Write      |
       | No OpenRouter API Key     |
       +---------------------------+
                     |
                     v
          GitHub Issues Created
                     |
                     v
             Human Verification
```

### Why Two Separate Jobs?

Commit messages and source-code diffs are untrusted input. They may contain malicious instructions or prompt injection attempts.

The analysis job has no permission to create issues or modify repository content. Its only responsibility is to produce a structured result file.

The publishing job does not execute the model. It validates the generated result and constructs issue content using application code.

This separation reduces the risk of an untrusted commit influencing privileged GitHub operations.

---

## AI Analysis and Tool Restrictions

The LLM operates through OpenRouter using a restricted set of four predefined tools.

| Tool | What it does |
|---|---|
| `get_change` | Returns the commit message and the list of changed files |
| `get_file_diff(path)` | Returns one file's diff. The path must be part of the change. |
| `submit_review(risk, summary, what_to_test, evidence_paths)` | Final review. Evidence must be files whose diffs were read. |
| `flag_for_human(reason)` | Hands the change to a person instead |

The agent follows a controlled analysis workflow:

- The application selects the repository and commit.
- The commit identity remains fixed throughout the analysis.
- The model cannot select arbitrary repositories, commits, or URLs.
- The model cannot access a shell, unrestricted web access, filesystem tools, or write operations.
- The model can only request information through the predefined tools.

The application controls what information is available to the model rather than allowing it to independently navigate external resources.

---

## Security and Safety Measures

Security is a core part of the project architecture.

| Area | Implementation |
|---|---|
| Workflow permissions | Top-level permissions set to `{}` |
| Analysis job | `contents: read`, `issues: read` |
| Publishing job | `contents: read`, `issues: write` |
| API key isolation | OpenRouter key available only to the analysis job |
| Container security | Read-only filesystem |
| Linux capabilities | All capabilities dropped using `--cap-drop=ALL` |
| Privilege escalation | Disabled using `no-new-privileges` |
| Resource limits | Memory and CPU limits configured |
| Model selection | Only free OpenRouter models (`:free`) |
| Data collection | Requests specify `data_collection: deny` |
| Issue generation | Issue content constructed by application code |
| Human verification | Every generated issue requires human review |

### Duplicate Prevention

The agent prevents duplicate reviews using the full commit SHA.

Each generated issue contains a hidden marker identifying the reviewed commit.

Before reviewing changes, the analysis job checks existing GitHub Issues and trusts markers only when they belong to issues created by `github-actions[bot]` with the `odoo-change-watch` label.

This prevents unrelated issues from incorrectly influencing duplicate detection.

---

## Results So Far

**Last verified results: 6 December 2026**

The agent successfully reviewed two real commits from the official Odoo 19 repository in manually started GitHub Actions runs.

| Metric | Result |
|---|---|
| Real commits reviewed | 2 |
| GitHub Issues created | 2 |
| Medium-risk assessments | 1 |
| Low-risk assessments | 1 |
| Duplicate issues in second run | 0 |
| AI model cost | $0 |

Both generated assessments were manually compared against their original Odoo commits, and both were found to be accurate.

A subsequent execution also confirmed that the duplicate-prevention mechanism worked as expected.

### Model Used

`baidu/ernie-5.5-flash-preview:free`

**Provider:** OpenRouter  
**Model access:** Free tier  
**AI API cost for the reported runs:** $0

---

## Development Challenges and Lessons Learned

Building an unattended AI agent revealed several issues that were not visible during initial local testing.

Here are the major problems encountered and how they were resolved.

### 1. Empty Result File in GitHub Actions

**Problem:**

The first unattended execution on 2 December 2026 failed during the publishing job.

The JSON result file was empty because it was copied out of the Docker container using:

`cp ... /dev/stdout`

This caused the publishing job to fail with:

`Expecting value`

The scheduled workflow continued failing for approximately four days without being noticed because no alerts were configured.

**Solution:**

Commit `6a1dc31` replaced the incorrect copy operation with `cat` and added an explicit failure when the result file is missing.

**Lesson:** Automated workflows need proper failure detection and alerts, not just successful local execution.

### 2. Workflow Passed but Found No Changes

**Problem:**

After fixing the result-file issue, GitHub Actions executions completed successfully but consistently reported zero changes.

The problem was in the tests: they used simulated GitHub API responses that did not match the actual API response structure.

In particular, the real commit-list response does not contain the changed files.

**Solution:**

The tests were rewritten to reflect the real GitHub API response structure. The application now fetches the changed files separately for each commit.

**Lesson:** Tests should be based on real recorded API responses rather than assumptions about external services.

### 3. LLM Tool Calls Were Ignored

**Problem:**

The model generated tool calls, but the application failed to process them because the execution loop expected a different response structure from the actual client.

There was also an issue with the OpenRouter API key containing a hidden line break.

**Solution:**

Both issues were corrected. A test now checks the real client response format, and the API key is stripped of hidden whitespace.

**Lesson:** Integrating an LLM requires testing the real client response structure, not just the expected model behavior.

---

## What I Would Do Differently

This project highlighted several important engineering practices:

- Implement monitoring and failure notifications from day one.
- Build tests using real recorded API responses.
- Treat a successful execution with zero reviewed changes as a potential warning.
- Validate every boundary between external APIs, Docker containers, and publishing workflows.
- Add stronger request counting, retry handling, and cost controls before increasing execution frequency.

---

## Known Limitations and Future Improvements

The project is functional, but several areas still need improvement.

- **AI accuracy:** AI-generated assessments may be incorrect or incomplete. Every issue requires human verification.
- **Model availability:** Free OpenRouter models may change in quality, availability, or rate limits.
- **Change selection:** Each execution currently selects the two oldest changes within a 14-day window and then skips previously reviewed commits. This can result in no new work until older changes leave the selection window.
- **Scheduled runs:** GitHub may delay or skip scheduled runs. The reported results come from manually started runs.
- **Retry handling:** API retry rules and failure recovery need further refinement.
- **Request tracking:** Request counting and usage limits require tighter controls.
- **Cost protection:** The cost-checking mechanism needs additional safeguards.
- **Workflow security:** GitHub Actions dependencies are pinned to version tags rather than immutable commit SHAs.
- **Container isolation:** The container currently runs as root, although all Linux capabilities are dropped.
- **Data privacy:** Public Odoo diffs may contain personal information, such as names or email addresses.

These limitations are documented to make the current capabilities and remaining engineering work transparent.

---

## Quick Start

You can run the test suite locally without an OpenRouter API key.

### 1. Clone the Repository

```bash
git clone https://github.com/Akk8113/odoo-change-watch.git
cd odoo-change-watch
```

### 2. Install Dependencies

```bash
pip install -r requirements.txt
pip install pytest
```

### 3. Run Tests

```bash
python -m pytest tests/ -v
```

The test suite uses clearly labelled fake model responses and simulated API responses.

**No real OpenRouter API key is required to run the tests.**

---

## How to Stop the Agent

To disable scheduled executions:

1. Open the repository on GitHub.
2. Navigate to **Actions**.
3. Select the agent workflow.
4. Open the three-dot menu.
5. Select **Disable workflow**.

If an execution is already running, cancel it separately.

**Note:** GitHub may automatically disable scheduled workflows in public repositories after 60 days without repository activity. Scheduled executions may also be delayed or skipped by GitHub.

---

## Technology Stack

- **Language:** Python
- **AI Integration:** OpenRouter API
- **AI Model:** ERNIE 5.5 Flash Preview (Free)
- **Automation:** GitHub Actions
- **Containerization:** Docker
- **Testing:** Pytest
- **Version Control:** Git and GitHub
- **Data Source:** Official Odoo 19 public repository

---

## How It Was Built

I designed, implemented, tested, and debugged this project myself, with significant help from AI coding tools.

The development process involved working with the Claude Code CLI integrated with OpenRouter-hosted models.

The project involved more than connecting an LLM to a GitHub workflow. Significant effort went into designing permission boundaries, handling untrusted source-code changes, validating API responses, implementing duplicate prevention, testing unattended execution, and debugging real-world CI/CD failures.

The goal was to build a practical AI-assisted engineering tool that can identify potentially risky Odoo changes while keeping the final decision in human hands.

---

## Disclaimer

This project is an independent, community-oriented tool.

It is not affiliated with, endorsed by, or officially associated with Odoo S.A.

All source-code analysis is performed against publicly available Odoo commits. AI-generated results are informational and should not be treated as definitive upgrade recommendations.

---

**Built with Python, AI, Docker, and GitHub Actions.**
