# SonicPeel team login + admin panel — deployment guide

## What this adds

Three things were added to SonicPeel:
1. **Login gate** — members must sign in before the app's main UI opens.
2. **Usage reporting** — who logged in, when, and what file was separated / how long it took, all reported to the server.
3. **Admin panel** — open a web page to see the member list, usage stats, and disable/delete members.

For internal team use, not public. When offline the client works normally and auto-uploads records once reconnected.

## Directory layout

```
sonicpeel_server/
├── server.py          # backend (zero deps, stdlib + SQLite)
├── admin.html         # admin panel web page
├── config.json        # config: port, admin password
├── deploy.sh          # one-click deploy script on the server
├── sonicpeel.db       # database (from local testing; do NOT deploy this)
└── DEPLOYMENT.md      # this file

app/
├── main.swift         # main UI (wired: startup login gate + report on separation)
├── auth.swift         # login module (register/login/validate/offline re-upload)
└── server.txt         # server address the client points to <- change to public IP after deploy
```

## Server info (already owned by the user)

- Platform: Alibaba Cloud ECS
- Public IP: `YOUR_SERVER_IP`
- OS: Ubuntu 22.04 LTS
- Open ports: SSH(22), 80, 3000; 443 closed
- Port 3000 runs another program "New API" (AI gateway) — **do not touch it**
- SonicPeel backend uses port **8899**, no conflict

**To be provided by user: SSH login method (root password or key)**

## Deployment steps (after getting SSH)

1. Upload the whole `sonicpeel_server/` (excluding sonicpeel.db) to the server:
   ```bash
   scp -r sonicpeel_server/{server.py,admin.html,config.json,deploy.sh} root@YOUR_SERVER_IP:/tmp/spdeploy/
   ```
2. On the server, run:
   ```bash
   sudo bash /tmp/spdeploy/deploy.sh
   ```
3. **Alibaba Cloud console → Security Group → Add rule**: allow TCP 8899 (source 0.0.0.0/0)
4. Change the admin password (`admin_password` in `config.json`), then `systemctl restart sonicpeel`
5. Open `http://YOUR_SERVER_IP:8899/` in a browser to verify the admin panel loads
6. Change client `app/server.txt` to `http://YOUR_SERVER_IP:8899`, then recompile and repackage
7. Give the new dmg to users

## Security notes

- 8899 is plain HTTP, acceptable for internal team use. For more robustness, add Nginx + Let's Encrypt HTTPS later.
- Always change the admin password; never keep the default.
- Member passwords are stored as pbkdf2 salted hashes, never plaintext.
- A disabled member's token is revoked immediately; they cannot log in again.

## Client logic (auth.swift)

- Launch → background thread validates the local token:
  - valid → main UI
  - explicitly rejected by server (disabled/expired/invalid) → clear local login state → show login window
  - network unreachable → allow through based on the last successful validation within 30 days; beyond that show login window
- No login state on first launch → show login window (register/login)
- Separation finished → report usage event; on failure write to pending_events.json cache
- Next launch / reconnect → auto-upload cached events

## Local test record (2026-12-02)

All 14 end-to-end API tests passed: register, login, token validation, online reporting, offline re-upload (marked "re-uploaded"), admin overview/members/records, disable revokes token immediately, disabled cannot log in, delete member.

Three client paths verified with screenshots:
- No login state → login window ✓
- Valid login state → main UI ✓
- Disabled → bounce back to login window ✓
