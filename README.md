# Job Agent MCP: LinkedIn + Naukri

A local MCP server that lets Claude search jobs, score them against your
resume, fill in applications and refresh your Naukri profile every day. It
works in your own browser and logs in with your own accounts. Nothing is hosted.

```
Claude Desktop ──starts──> server.py ──Playwright──> Chromium ──> linkedin.com / naukri.com
                                │
                                └── ~/.job-agent/  (logins, tracker DB, answers, resume - never in git)
```

## What it does

| Area | LinkedIn | Naukri |
|---|---|---|
| Search jobs (deduplicated in a tracker) | ✅ | ✅ |
| Job details + how to apply | ✅ | ✅ |
| Apply | ✅ Easy Apply: auto-fills, you approve before submit | ✅ Answers recruiter questions, you approve before applying |
| Post | ✅ only after you approve the text | – |
| Daily profile refresh (saved with no changes) | – | ✅ |

Claude does the scoring itself, so you don't need Ollama. It scores each job
against `~/.job-agent/resume.md` and saves the score in the tracker.

**Safety features:** a random 8–20 s gap between page loads, a visible
browser, a cap of 15 applications a day across both sites, and no submit or
post without `confirm=True`. Applications are marked `applied` only after
LinkedIn or Naukri shows a confirmation. Anything unclear is marked
`check_manually`.

## Setup

```bash
git clone https://github.com/ganeshwalkoli/linkedin-naukri-job-agent-mcp.git
cd linkedin-naukri-job-agent-mcp
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

Put your personal files in `~/.job-agent/` (on Windows: `C:\Users\<you>\.job-agent\`):

```bash
mkdir -p ~/.job-agent
cp config.example.yaml  ~/.job-agent/config.yaml     # roles, locations, limits
cp answers.example.json ~/.job-agent/answers.json    # phone, notice period, CTC, years per skill
cp /path/to/ai-job-agent/data/base_resume.md ~/.job-agent/resume.md
```

Log in once. A browser window opens and you log in yourself:

```bash
python cli.py login linkedin
python cli.py login naukri
```

## Connect to Claude Desktop

Open Settings → Developer → Edit Config, then add:

```json
{
  "mcpServers": {
    "job-agent": {
      "command": "C:\\path\\to\\linkedin-naukri-job-agent-mcp\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\linkedin-naukri-job-agent-mcp\\server.py"]
    }
  }
}
```

On Mac or Linux, use `/path/to/linkedin-naukri-job-agent-mcp/.venv/bin/python` and
`/path/to/linkedin-naukri-job-agent-mcp/server.py`. Restart Claude Desktop afterwards.

For Claude Code: `claude mcp add job-agent -- /path/.venv/bin/python /path/server.py`

## Using it

Example prompts in Claude Desktop:

- "Search Naukri and LinkedIn for DevOps Engineer jobs in Navi Mumbai from the
  last 3 days, score them against my resume, and show me the top 10"
- "Apply to #1, #3 and #4. Show me each form before you submit"
- "What's in my tracker that I still need to check manually?"
- "Refresh my Naukri profile"

To scrape every role × location combination without Claude (results go to
the tracker and `~/.job-agent/jobs.csv`):

```bash
python cli.py scrape              # both sites
python cli.py scrape --site naukri
python cli.py stats
```

## Daily Naukri profile refresh

Naukri ranks recently updated profiles higher in recruiter searches. The
refresh opens your Resume headline and saves the same text. Your profile
content does not change, but Naukri shows it as "updated today". To re-upload
your resume file instead, set `naukri.refresh_method: resume` and
`naukri.resume_path`.

`--jitter 45` waits a random 0–45 minutes first, so it doesn't run at the same
minute every day. Results are logged to `~/.job-agent/refresh.log`.

**Windows (Task Scheduler)**, every day at about 9:00 AM:
```bat
schtasks /create /tn "Naukri Profile Refresh" /sc daily /st 09:00 ^
  /tr "C:\path\to\linkedin-naukri-job-agent-mcp\.venv\Scripts\python.exe C:\path\to\linkedin-naukri-job-agent-mcp\cli.py refresh-naukri --jitter 45"
```

**Mac / Linux (cron)**: run `crontab -e` and add:
```
0 9 * * * /path/to/linkedin-naukri-job-agent-mcp/.venv/bin/python /path/to/linkedin-naukri-job-agent-mcp/cli.py refresh-naukri --jitter 45
```
On Linux without a desktop session, add `--headless`.

Your laptop must be on at that time. If it was off, the run is simply skipped
that day. You can also just ask Claude "refresh my Naukri profile".

## When something breaks

LinkedIn and Naukri change their HTML often. If a search returns 0 jobs or a
button is "not found":
1. Open the page in Chrome, right-click the element and choose **Inspect**.
2. Copy a stable attribute, such as an `id`, `aria-label`, `data-*` or a class name.
3. Update the selector in `sites/linkedin.py` or `sites/naukri.py`. The
   selectors are grouped by function.

## Project layout

```
server.py            MCP tools for Claude
cli.py               login / scrape / refresh-naukri / stats
core/config.py       config + paths (~/.job-agent)
core/browser.py      persistent browser per site, pacing
core/tracker.py      SQLite tracker + CSV export
core/answers.py      matches form questions to answers.json
sites/forms.py       generic form filling (Easy Apply)
sites/linkedin.py    LinkedIn search, details, Easy Apply, post
sites/naukri.py      Naukri search, details, apply, profile refresh
```

## Note

LinkedIn's and Naukri's terms of use do not allow automation. Keep the volume
low, review every application yourself, and don't use this for mass messaging
or connection requests.
