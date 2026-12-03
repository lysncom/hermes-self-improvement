# Remote Machine Deployment

Deploying `agent-review` to a remote agent host (Linux / macOS / Windows).

## Steps

### 1. Package the skill
```bash
cd ~/.agent/skills && tar czf /tmp/agent-review.tar.gz agent-review/
```

### 2. Copy to target host
```bash
scp /tmp/agent-review.tar.gz <user>@<remote-host>:/tmp/
```

### 3. Extract to target skills directory
```bash
ssh <user>@<remote-host> "mkdir -p ~/.agent/skills && tar xzf /tmp/agent-review.tar.gz -C ~/.agent/skills"
```

### 4. Schedule periodic review (cron / systemd / Task Scheduler)
```bash
# Example daily 04:00 dry-run check
0 4 * * * python3 ~/.agent/skills/agent-review/scripts/fetch_sessions.py --days 1 --json
```
