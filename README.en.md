# NetPro AI Gateway v3.0 — All-in-One AI Gateway

> **Language:** [العربية](README.md) | **English**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> **Open Source project** licensed under the **MIT License** — see [LICENSE](LICENSE) and [NOTICE](NOTICE).
> Contributions are welcome — read [CONTRIBUTING.md](CONTRIBUTING.md).

A single local gateway that aggregates **multiple AI providers** (OpenAI, DeepSeek, Z.ai, Qwen, Manus, ...)
behind one endpoint for Kilo Code, with a full web dashboard, smart load balancing, circuit breakers, an internal Playground, and response caching.

---

## 🚀 Architecture (Rust Edge Engine + Next.js Dashboard)

The system has been extended with a high-performance routing engine and a modern monitoring dashboard while keeping full backward compatibility with the existing Python gateway:

- **`edge-gateway/`**: Smart routing engine written in **Rust** (Axum + Tokio) listening on port **`8787`**.
  - Fallback chains and circuit breakers.
  - Multi-key API key rotation with full key masking.
  - Rate limiting and response caching.
  - Full live streaming support (`SSE`) and task-based providers such as Manus.
- **`edge-frontend/`**: Monitoring and control dashboard built with **Next.js** and **React** on port **`3000`**.
  - Live monitoring of circuit breakers, fallback chains, and key rotation status.
  - Performance diagnostics panel (cache statistics, hit rate, rate limiting).
  - Interactive Playground with live diagnostic headers.
- **`ai-gateway.py`**: Classic Python gateway (runs on the same port `8787` with the shared config file) for full compatibility.

---

## 📸 Screenshots

| Screenshot | Description |
| --- | --- |
| ![Desktop application](<Screenshots/Screenshot 2026-12-23 025429.png>) | **NetPro AI Desktop** app on Windows: gateway in the ready state, port `8787`, masked API key, and Kilo Code connection guidance. |
| ![Browser dashboard](<Screenshots/Screenshot 2026-12-23 025509.png>) | Browser dashboard (**NetPro AI Gateway v3.0**): Kilo Code connection settings, default gateway key `anykey`, and a sample provider configuration. |

---

## 📦 Install from a Release (GitHub Releases)

1. Download the latest `NetPro-AI-Gateway-<version>-win64.zip` from the **Releases** page.
2. Verify integrity using `SHA256SUMS.txt`:
   ```powershell
   Expand-Archive .\NetPro-AI-Gateway-3.0.0-win64.zip -DestinationPath .
   cd NetPro-AI-Gateway-3.0.0-win64
   ```
3. Copy the configuration:
   ```powershell
   copy gateway-config.example.json gateway-config.json
   # Add your real API keys inside gateway-config.json
   ```
4. Start the stack:
   - `.bat` launcher for quick start (`start-stack.bat`), or
   - `python ai-gateway.py` for the Python gateway only.
5. For the `edge-frontend` dashboard (if not installed): run `npm ci --omit=dev` then `npm start`.

> Note: built release packages never include API keys or user data.

## ⚡ Quick Start (from source)

1. **Requirements**: Python 3.10+, Rust 1.75+ (engine), Node.js 18+ and npm 9+ (dashboard).
2. **Copy the reference configuration**:
   ```powershell
   copy gateway-config.example.json gateway-config.json
   ```
3. **Prepare dependencies locally**:
   ```powershell
   cd edge-gateway; cargo build; cd ..
   cd edge-frontend; npm install; cd ..
   ```
4. **Start the stack**:
   ```powershell
   .\start-stack.bat
   ```
5. **Access the interfaces**:
   - **Modern dashboard**: `http://localhost:3000/`
   - **OpenAI endpoint**: `http://127.0.0.1:8787/v1`

> **📖 For advanced operation and maintenance**: see the [RUNBOOK.md](RUNBOOK.md) for service management, troubleshooting, and backup procedures.

---

## 🗺️ Project Files and Documentation Map

| File / Directory | Description |
|------------------|-------------|
| **`gateway-config.example.json`** | Safe reference configuration with dummy examples for all options. |
| **`gateway-config.json`** | Actual configuration file (excluded from Git to protect keys). |
| **`ARCHITECTURE.md`** | Comprehensive engineering and architectural documentation of the project and its features. |
| **`RUNBOOK.md`** | Daily operations, troubleshooting, and maintenance guide. |
| **`edge-gateway/`** | Rust routing engine source and tests. |
| **`edge-frontend/`** | Modern dashboard source built with Next.js. |
| **`tests/parity_python_vs_rust.py`** | Automated parity comparison between the two gateways. |
| **`scripts/windows/`** | Process management and monitoring scripts for Windows. |
| **`scripts/build-release.ps1`** | Assembles the production package in `dist/` with SHA256 checksums. |
| **`docs/RELEASING.md`** | Guide for preparing and publishing releases on GitHub. |
| **`verify-build.ps1`** | Unified offline build and verification script. |
| **`start-stack.bat`** | Full stack launcher (engine + dashboard). |
| **`stop-stack.bat`** | Clean shutdown script for all services. |
| **`edge-frontend/src-tauri/`** | Desktop application shell (Tauri) and sidecar gateway management. |
| **`LICENSE` / `NOTICE`** | MIT license and source/third-party attribution notice. |
| **`CONTRIBUTING.md` / `SECURITY.md`** | Contribution guide and vulnerability disclosure policy. |
| **`CHANGELOG.md`** | Release changelog. |

---

## ⚙ Manus Support (Task-based Providers)

The gateway supports **task-based** providers such as Manus — when adding a provider, choose “Interface Type: Manus” and every chat request is automatically translated to:
create a task `POST /v1/tasks` (with the `API_KEY` header) → poll until completion → return the result in OpenAI format.
The gateway also supports selecting the “key delivery style” per provider: `Bearer` / `API_KEY` / `X-API-Key`.
⚠️ If `api.manus.ai` is blocked on your network, start the gateway behind a proxy:
`HTTPS_PROXY=http://127.0.0.1:7890 python ai-gateway.py` — the gateway honors proxy environment variables automatically.

---

> **⚙ Manus support [new]**: The gateway now supports **task-based** providers such as Manus —
> when adding a provider choose “Interface Type: Manus” and every chat request is automatically translated to:
> create a task `POST /v1/tasks` (with the `API_KEY` header) → poll until completion → return the result in OpenAI format.
> You can also select the key delivery style per provider: `Bearer` / `API_KEY` / `X-API-Key`.
> ⚠️ If `api.manus.ai` is blocked on your network (as on your machine currently), start the gateway behind a proxy:
> `HTTPS_PROXY=http://127.0.0.1:7890 python ai-gateway.py` — the gateway honors proxy environment variables automatically.

> **🔒 Security update v3.0.1**: Important security and functional fixes —
> ① `PUT`/`DELETE` are now protected by the security layer (IP allowlist + rate limiting + crawler blocking) like `GET`/`POST`.
> ② The `X-Forwarded-For` header is trusted only when “trusted reverse proxy” is enabled in the Security tab (disabled by default) — it could previously be spoofed to bypass the IP allowlist.
> ③ Changing the gateway key (`POST /api/auth`) now requires sending the current key in the `currentKey` field (initial setup requires nothing).
> ④ `/api/info` no longer returns the plaintext gateway key — it returns `apiKeyMasked` only.
> ⑤ Project/chat/user IDs are now truly unique (they previously collided and shared file folders between users).
> ⑥ Fixed the project file read route `GET /api/projects/file` (it always returned 404).
> ⑦ `POST /api/login` is now subject to rate limiting and the IP allowlist (it previously had no limit on guessing attempts).

**[New in v3.0]** In addition, the gateway has become a complete work platform thanks to three new features:
- **👥 User management**: Multiple accounts with roles (admin / user) and separate authentication.
- **💬 Full chat interface**: Multiple conversations, history persistence, streaming support, and parameter tuning.
- **📁 Project management**: Create projects, upload files, and view text file contents directly.

| Kilo Code setting | Value |
| --- | --- |
| **Base URL** | `http://127.0.0.1:8787/v1` |
| **API Key** | `anykey` (or a key configured in the Settings tab) |
| **API type** | `openai-completions` |

| Browser chat setting | Value |
| --- | --- |
| **URL** | `http://127.0.0.1:8787/` → “💬 Chat” tab |
| **Default user** | `admin` / `admin123` (change it immediately after first login) |

---

## 🌟 Features (v2.1)

### Core Features (v1.0)
- **Multi-provider management**: Add/edit/delete any number of providers (Base URL + API Key per provider).
- **Model aggregation**: All models from all providers appear in a single list as `provider_id/model_name`.
- **Smart routing**: A request for `deepseek/deepseek-chat` is routed automatically to the `deepseek` provider.
- **Streaming support (SSE)**: Essential for Kilo Code — response chunks stream live.
- **Persistent storage**: Configuration is stored in `gateway-config.json`.

### New Features (v2.0)

1. **⛓️ Failover Chains**
   Define an `alias` (such as `fast`) routed to multiple providers. When one fails (timeout/5xx/429), the gateway automatically moves to the next.
   Use the alias as a model name in Kilo Code.

2. **💰 Usage and Cost Tracking Dashboard**
   Record tokens (input/output) and estimated cost per request, with two tables (by model + by provider).
   Built-in pricing table for popular models (GPT-4o, DeepSeek, GLM, Qwen, Claude, Gemini, Llama).

3. **🔌 Additional OpenAI Endpoints**
   - `/v1/embeddings` — route embedding requests.
   - `/v1/images/generations` — route image generation requests.
   - `/v1/audio/transcriptions` — route speech-to-text requests.
   - `/v1/audio/speech` — route text-to-speech requests.

4. **🔐 Real Authentication + Request Log**
   - Set a gateway key from the Settings tab (by default `anykey` accepts any value).
   - Keeps the last 500 requests in memory + a `gateway-requests.log` file on disk.

5. **🩺 Show/Hide Models Based on Response Health**
   - Automatic health probe for every provider every 5 minutes.
   - A failing provider (❌) has its models hidden automatically from the Kilo Code list.
   - Manual hiding of any model from the “Models” tab.

6. **📤 Config Import / Export**
   - Export all settings (with or without API keys) as a JSON file.
   - Import settings from a file to move configuration between machines.

### Professional Features (v2.1)

7. **⚖️ Smart Load Balancing**
   For each chain, choose a distribution policy among members instead of fixed ordering:
   - **round_robin** — equal round-robin distribution among members.
   - **least_latency** — pick the fastest based on a window of the last 20 requests.
   - **weighted** — favor higher-weight members (configurable per member).
   - **cheapest_first** — order by price per 1K tokens (cost saving).
   Updated from the “Chains” tab via the policy selector. Providers with open circuit breakers are skipped automatically.

8. **🛡️ Circuit Breaker + Exponential Backoff Retry**
   - **Circuit Breaker**: A provider failing 5 consecutive times → breaker opens (30 seconds) so chains skip it automatically, then enters half-open mode for probing before closing.
   - **Exponential backoff retry**: On 429/5xx/timeout, retry after 0.5s → 1s → 2s (respecting the `Retry-After` header when present), up to 3 attempts and 8 seconds.
   - The “Reliability” panel shows each breaker's state, consecutive failure count, and average latency, with reset buttons.

9. **🧪 Internal Playground**
   A tab for live testing of any model or chain from the browser:
   - Select model/chain, temperature, max tokens, and streaming mode.
   - Per-response metadata: provider used, latency, input/output tokens, and estimated cost.
   - Supports live streaming with real SSE routing via `/api/playground/chat`.

10. **💾 Response Cache**
    - Store SHA256(model + body) → response. On repeated identical requests, return the response immediately (0 cost, 0 upstream calls).
    - Configurable TTL (default 300 seconds, 0 = disabled). Streaming responses and large responses (>512KB) are not cached.
    - Live statistics: entry count, hits, misses, hit rate.
    - Manual invalidation in one click. `X-Cache: HIT|MISS` header on every cached response.

### Security Features (v2.1)

11. **🌐 Configurable Host and Port** — via `--host` / `--port` or `GATEWAY_HOST` / `GATEWAY_PORT`. Bind to `0.0.0.0` to expose on the LAN, or `127.0.0.1` (default) for the local machine only.
12. **🔑 API Key + Constant-Time Auth** — all tools send `Authorization: Bearer <key>`; keys are compared using a timing-attack-resistant method.
13. **📋 IP Allowlist** — restrict access to specific CIDR networks or IPs; everything else is rejected with 403.
14. **⏱️ Rate Limiting** — per-IP requests-per-minute limit with `429 + Retry-After` when exceeded.
15. **🕷️ Crawler Blocking** — blocks Shodan / ZoomEye / Censys / Quake / FOFA + scanning tools (nmap/masscan/sqlmap/...); replies with an empty 404 that does not reveal the gateway.
16. **👤 Admin Panel Login** — optional second layer (username/password, PBKDF2-HMAC-SHA256, secure HttpOnly Cookie, 8 hours).
17. **🛡️ Security Headers + Fingerprint Hiding + robots.txt** — `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `X-XSS-Protection`, `Permissions-Policy`, and hiding the `Server` banner.

### New Features (v3.0)

18. **👥 User Management (Users)**
    A multi-account system separate from the gateway key. Roles:
    - `admin` — full permissions (provider management + user management + chat + projects).
    - `user` — chat and projects only.
    - Default account created on first run: `admin` / `admin123` (change it immediately).
    - Passwords are hashed with PBKDF2-HMAC-SHA256. Sessions are stored in the `gw_user_session` HttpOnly cookie for 8 hours.
    - Storage: `gateway-users.json`.

19. **💬 Chat Interface**
    Multiple conversations per user, saved on the server (`gateway-chats-<userId>.json`) and in browser `localStorage`.
    - Choose any model from the gateway providers (`provider_id/model` or a chain alias).
    - Adjust `temperature` and `max_tokens` and enable/disable streaming (SSE).
    - Conversations can be opened and deleted, with an automatic title from the first message.
    - Supports stopping generation while streaming (⏹ button).

20. **📁 Project Management (Projects)**
    Each user has their own projects with an independent files folder:
    - Create a project with a name and description.
    - Upload files (up to 20MB per file) via multipart.
    - View text file contents (txt, md, json, py, js, ...) directly in a window.
    - Delete files and projects.
    - Storage: `gateway-projects-<userId>.json` (metadata) + `gateway-projects/<projId>/` (files).

21. **🔐 Separate Panel and User Authentication**
    - **Gateway key** (`gatewayApiKey`): for programmatic tools (Kilo Code / Roo Code) via `Authorization: Bearer`.
    - **User session** (`gw_user_session`): for interactive tabs (chat, projects, users).
    - The gateway attaches the API key automatically to every panel request (sessionStorage) to avoid silent save failures.

---

## 📂 Files

| File | Description |
| --- | --- |
| `ai-gateway.py` | Unified gateway + embedded control panel (the main server). |
| `start-gateway.bat` | Run in a terminal window (to watch live logs). |
| `start-gateway-silent.vbs` | Silent background start without a terminal window. |
| `stop-gateway.bat` | Stop the running gateway. |
| `ai-api-tester.html` | Quick one-provider testing tool (static web page, no server). |
| `gateway-config.json` | Created automatically — stores providers, chains, hidden models, and the gateway key. |
| `gateway-usage.json` | Created automatically — stores usage and cost records. |
| `gateway-requests.log` | Created automatically — plain-text log of every request. |
| `gateway-users.json` | [v3.0] User accounts (admin/user) with hashed passwords. |
| `gateway-chats-<userId>.json` | [v3.0] Per-user conversations (created on first chat). |
| `gateway-projects-<userId>.json` | [v3.0] Per-user project metadata. |
| `gateway-projects/<projId>/` | [v3.0] Per-project files folder (user uploads). |

---

## 🚀 Running the Gateway

### Method 1: Terminal window (to watch logs)
Double-click `start-gateway.bat`, or run:
```
python ai-gateway.py
```

### Method 2: Silent in the background (no window)
Double-click `start-gateway-silent.vbs`. The gateway starts in the background and the browser opens automatically.

### Method 3: Stop the gateway
Double-click `stop-gateway.bat`.

### Method 4: Change host and port (CLI or environment variables)
By default, the gateway binds to `127.0.0.1:8787` (local machine only). To allow other machines on the LAN to connect, use `--host 0.0.0.0`:
```
python ai-gateway.py --host 0.0.0.0 --port 8787
# or via environment variables:
GATEWAY_HOST=0.0.0.0 GATEWAY_PORT=8787 python ai-gateway.py
```
When binding to `0.0.0.0`, the gateway prints the local IP address automatically. From another machine on the same network, use in Kilo Code / Roo Code:
```
Base URL: http://192.168.x.x:8787/v1
```

> ⚠️ **Security warning**: When binding to `0.0.0.0`, set an API key + IP allowlist from the “Security” tab to restrict who can access the gateway (see the [🔒 Security](#-security) section).

### Method 5: Connect multiple tools simultaneously
Since the gateway is a single OpenAI-compatible endpoint, any number of tools (Kilo Code, Roo Code, Continue, Cline, OpenAI SDK libraries, etc.) can call the same gateway at the same time — each sends `Authorization: Bearer <your-key>` and receives the same aggregated model list. The gateway distributes requests across threads and tools do not interfere with each other.

---

## 📖 Connecting Kilo Code (Step by Step)

1. Start the gateway using one of the methods above.
2. Open http://127.0.0.1:8787/ in the browser.
3. **“Providers” tab**: Add each provider (name, Base URL, API Key), and click “Test” to verify.
4. **“Chains” tab** (optional): Define a fallback chain such as:
   - alias: `fast`
   - members: `deepseek/deepseek-chat`, `qwen/qwen-turbo`, `zai/glm-4-flash`
5. **“Models” tab** (optional): Hide any unwanted model.
6. **“Settings” tab** (optional): Set a gateway key for security.
7. In **Kilo Code**: Settings → Providers → add a custom provider (OpenAI Compatible):
   - Base URL: `http://127.0.0.1:8787/v1`
   - API Key: `anykey` (or the configured key)
   - API type: `openai-completions`
8. All models from all your providers appear in Kilo Code as names like `deepseek/deepseek-chat` and `openai/gpt-4o`. Chains appear as alias names like `fast`.

---

## 🛠️ Control Panel (Tabs)

- **📊 Overview**: Quick summary (provider count, healthy/failed, models, chains, usage).
- **🗂️ Providers**: Add/edit/delete/test/health-probe each provider.
- **🎛️ Models**: Show/hide each model (manually or automatically based on health).
- **⛓️ Chains**: Define and manage fallback chains + choose the routing policy (round-robin / least-latency / weighted / cheapest-first).
- **🧪 Playground**: Live testing of any model or chain, showing provider used, latency, tokens, and cost.
- **🛡️ Reliability**: Breaker state per provider, average latency, cache statistics + reset.
- **💰 Usage**: Two tables for usage and cost by provider and by model + reset.
- **📜 Logs**: Last 100 requests with timestamp, status, and latency.
- **🔒 Security**: API key + IP allowlist + rate limiting + crawler blocking + admin panel login.
- **⚙️ Settings**: Import/export + connection guide.
- **💬 Chat** [v3.0]: Full chat interface — multiple conversations, model selection, streaming, autosave.
- **📁 Projects** [v3.0]: Create projects, upload files, view text file contents.
- **👥 Users** [v3.0]: Manage accounts and roles (admin/user) — requires admin privileges.

---

## 🔒 Security

The gateway uses **four protection layers** configurable from the “Security” tab:

### 1. Gateway API Key (Authentication)
All tools (Kilo Code / Roo Code / others) send the key in the `Authorization: Bearer <key>` header. Empty = `anykey` mode (accepts any value, suitable for local testing only).
- Keys are compared in constant time (`hmac.compare_digest`) to resist timing attacks.
- When authentication is disabled (anykey mode), restricting access via the IP allowlist is recommended.

### 2. IP Allowlist
Restrict access to specific networks/machines. One entry per line: a single IP (`10.0.0.5`) or a CIDR network (`192.168.1.0/24`). Empty = all allowed. Everything else is rejected with `403 Forbidden`.
```
127.0.0.1
192.168.1.0/24
10.0.0.0/8
```

### 3. Rate Limiting
Maximum requests per IP per minute. Protects against abuse and aggressive scanning. When exceeded, returns `429 Too Many Requests` with a `Retry-After` header.

### 4. Crawler Blocking
Automatically blocks:
- **Device-search crawlers**: Shodan, ZoomEye, Censys, Quake, FOFA, BinaryEdge, ...
- **Security scanning tools**: nmap, masscan, sqlmap, nikto, dirbuster, wpscan, acunetix, nessus, openvas, ...
- When blocked, the crawler receives an empty `404 Not Found` that does not reveal the gateway (it looks like an empty server).

### 5. Admin Panel Login (optional)
A second layer above the API key: when enabled, opening the admin page (`/`) requires a username and password.
- Passwords are hashed with **PBKDF2-HMAC-SHA256** (100,000 iterations, random salt) — never stored in plaintext.
- A 0.2-second delay on each failed attempt to resist brute-force attacks.
- Session: secure `HttpOnly; SameSite=Lax` cookie, valid for 8 hours, revocable.
- When credentials change, all current sessions are terminated (forcing re-login).

### 6. Security Headers and Fingerprint Hiding
Every response includes:
- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: DENY` — prevent iframe embedding (clickjacking protection)
- `Referrer-Policy: no-referrer`
- `X-XSS-Protection: 1; mode=block`
- `Permissions-Policy` — disable camera/microphone/location
- Hide server fingerprint: `Server: Gateway` (does not expose `AIGateway/2.1` or the Python version)
- `robots.txt`: `User-agent: * / Disallow: /` — prevents search engine indexing

### Security API Endpoints
| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/security/status` | Public security status (no secrets): whether the key/allowlist/limit is active. |
| `GET` | `/api/security` | Full security settings (requires authentication). |
| `POST` | `/api/security` | Update security settings (fields: `allowlist`, `rateLimitPerMin`, `blockCrawlers`, `trustProxyHeaders`, `adminEnabled`, `adminUsername`, `adminPassword`). |
| `POST` | `/api/login` | Admin panel login (subject to the IP allowlist and rate limiting). |
| `POST` | `/api/logout` | End the current admin session. |
| `GET` | `/robots.txt` | Indexing policy (Disallow: /). |

> **v3.0.1 notes**:
> - `trustProxyHeaders` (default `false`): enable only when the gateway is behind a trusted reverse proxy (nginx/traefik) so the client IP is read from `X-Forwarded-For`. When running directly, any client can spoof it to bypass the IP allowlist and rate limiting.
> - Changing the gateway key via `POST /api/auth` requires `{"gatewayApiKey": "<new>", "currentKey": "<current>"}`. Initial setup (no current key) is accepted without `currentKey`. If you lose the current key: edit `gateway-config.json` manually and restart.
> - `GET /api/info` returns `apiKeyMasked` (example `sk-g…y2024`) and never returns the plaintext key.

### Example: Securing the Gateway for the Local Network (CLI)
```bash
# 1. Bind to all interfaces (to allow other machines)
python ai-gateway.py --host 0.0.0.0

# 2. From the “Security” tab in the browser:
#    - API key: sk-gw-strong-random-key
#    - IP allowlist: 127.0.0.1  +  192.168.1.0/24  (your network)
#    - Rate limit: 60/minute
#    - Crawler blocking: enabled
#    - Admin login: enabled (admin / strong password)

# 3. In Kilo Code / Roo Code (from any machine on the network):
#    Base URL: http://192.168.x.x:8787/v1
#    API Key:  sk-gw-strong-random-key
```

## 🔌 API Endpoints for Professional Features

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/circuit` | Breaker state per provider + average latency + breaker settings. |
| `POST` | `/api/circuit/reset` | Reset all circuit breakers. |
| `DELETE` | `/api/circuit/{providerId}` | Reset a single provider's breaker. |
| `GET` | `/api/cache` | Cache statistics (size, hits, misses, ttl, enabled). |
| `POST` | `/api/cache/invalidate` | Flush all cached responses. |
| `POST` | `/api/cache/config` | Set cache TTL (body: `{"ttlSeconds": N}`, 0 = disabled). |
| `GET` | `/api/playground/models` | List of models and chains available for testing. |
| `POST` | `/api/playground/chat` | Test a chat request and return metadata (provider used, latency, tokens, cost). Supports streaming. |

When creating/updating a chain, add the `strategy` field with one of: `round_robin`, `least_latency`, `weighted`, `cheapest_first`, and (optionally) `weights` as a `{member: weight}` object.

### API Endpoints for New Features (v3.0)

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/api/users/login` | User login (sets the `gw_user_session` cookie). Body: `{"username","password"}`. |
| `POST` | `/api/users/logout` | End the session. |
| `GET` | `/api/users/me` | Current user data. |
| `GET` | `/api/users` | [admin] List all users. |
| `POST` | `/api/users` | [admin] Create a user. Body: `{"username","password","role","displayName"}`. |
| `PUT` | `/api/users/{id}` | [admin] Update a user (displayName/role/active/password). |
| `DELETE` | `/api/users/{id}` | [admin] Delete a user (deleting the last admin or current account is prevented). |
| `GET` | `/api/chats` | List the user's conversations (summary). |
| `POST` | `/api/chats` | Save/create a conversation. Body: `{"id?","title","model","messages"}`. |
| `POST` | `/api/chats/delete` | Delete a conversation. Body: `{"id"}`. |
| `GET` | `/api/projects` | List the user's projects. |
| `POST` | `/api/projects` | Create a project. Body: `{"name","description"}`. |
| `POST` | `/api/projects/delete` | Delete a project and its files. Body: `{"id"}`. |
| `GET` | `/api/projects/files?project={id}` | List a project's files. |
| `GET` | `/api/projects/file?project={id}&file={name}` | Read a text file's contents. |
| `POST` | `/api/projects/upload` | Upload a file (multipart: `project` + `file`). 20MB limit. |
| `DELETE` | `/api/projects/file/{projectId}/{filename}` | Delete a file. |

> All v3.0 routes require a valid user session (`gw_user_session` cookie); the administrative `users` routes require the `admin` role.


---

## 📜 License & Attribution

- **License:** [MIT License](LICENSE) — © 2026 NetPro AI Gateway contributors.
- **Attribution notice:** [NOTICE](NOTICE) — explains copyright, attribution requirements, and third-party components.
- Use, modification, distribution, and commercial redistribution are permitted provided the copyright
  notice and MIT license are retained in all copies or substantial portions of the software.
- **If you download, fork, or develop this project:** please keep the `LICENSE` and `NOTICE` files,
  state that the work is based on **NetPro AI Gateway** in your repository or release description,
  and contribute your changes under the same license (MIT).
- **Contributing:** read [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
- **Reporting vulnerabilities:** see [SECURITY.md](SECURITY.md) (do not open a public Issue for a security vulnerability).

## 🔒 Privacy

- Keys never leave your machine except to the provider you choose directly.
- The gateway is local on `127.0.0.1` and is not exposed to the external network.
- `gateway-config.json` contains your keys — do not share it.
- `gateway-requests.log` and `gateway-usage.json` may contain usage information — do not share them.

---

## 🧪 Quick Tester Tool (Single Provider)

`ai-api-tester.html` — a static web page to test a single key (no server). It verifies:
1. Does the key work? (`/models` request)
2. Does it fetch the models?
3. Does it respond and return a reply? (`/chat/completions` request)

Open it by double-clicking in the browser. 16 providers are pre-filled (OpenAI, DeepSeek, Z.ai, Moonshot, Qwen, OpenRouter, Groq, Together, Mistral, SiliconFlow, Gemini, xAI, Cerebras, Perplexity, Fireworks, Volcengine).

---

## ✅ Automated Tests

The project ships with a test suite in `tests/` and engine integration tests in `edge-gateway/tests/`:

| Script | Description |
| --- | --- |
| `tests/test_circuit_settings.py` | Circuit breaker settings tests for the Python gateway. |
| `tests/test_desktop_gateway.py` | Desktop mode integration tests and isolated gateway startup. |
| `tests/parity_python_vs_rust.py` | Parity comparison between the Python gateway and the Rust engine (supports `--mock-only` and `--report`). |
| `edge-gateway/tests/fallback_and_circuit_tests.rs` | Rust integration tests: fallback, circuit breakers, SSE, and candidate exhaustion. |

Run the tests:

```powershell
# Python tests
python -m unittest discover -s tests -p "test_*.py" -v

# Rust tests
cd edge-gateway; cargo test --locked; cd ..

# Parity check between the two gateways (with built-in mock server)
python tests/parity_python_vs_rust.py --mock-only

# Dashboard lint and build
cd edge-frontend; npm run lint; npm run typecheck; npm run build; cd ..

# Unified full verification
.\verify-build.ps1
```

## 🏗️ Production Build and Release

```powershell
# Prepare the full package (Rust release + Next.js build + zip + SHA256)
.\scripts\build-release.ps1 -Version 3.0.0
```

Produces `dist/NetPro-AI-Gateway-3.0.0-win64.zip`, ready to upload as a GitHub Release.
For full details (tags, GitHub Actions workflow, integrity verification) see
[docs/RELEASING.md](docs/RELEASING.md).

---

## 🔧 Troubleshooting

- **No models appear in Kilo Code**: Make sure the gateway is running, and at least one provider has been added and tested successfully. Open the “Overview” tab to confirm the provider status is “ok” ✅.
- **Provider shows ❌**: Click “🩺 Health check” then “🔍 Test”. A failing provider's models are hidden automatically from Kilo Code until it recovers.
- **401 error from the gateway**: You set a gateway key in the Security tab. Use the same key in Kilo Code / Roo Code, or disable it by leaving the field empty and saving (anykey mode).
- **403 Forbidden error**: The client IP is not in the IP allowlist. Add the client's network to the list in the “Security” tab, or clear the list (all allowed).
- **429 Too Many Requests error**: You exceeded the per-minute rate limit. Raise the value in the Security tab, or wait for the `Retry-After` seconds.
- **Tool on another machine cannot connect**: The gateway binds to `127.0.0.1` by default. Start it with `--host 0.0.0.0` and connect via the local IP address (`http://192.168.x.x:8787/v1`). Check the firewall and that the port is open.
- **curl/requests calls are rejected with 404**: Crawler blocking blocks `curl/` and `python-requests/` (they look like scanning tools). Use `User-Agent: Mozilla/...` in programmatic requests, or disable blocking from the Security tab (not recommended).
- **A chain does not work**: Make sure chain members are in the correct `provider_id/model_name` format, and that the providers are healthy (✅).
- **A specific model does not appear**: You may have hidden it manually in the “Models” tab, or its provider is failing.
- **Port 8787 is busy**: Run `python ai-gateway.py --port 9000` or `GATEWAY_PORT=9000 python ai-gateway.py`, and update the Base URL in your tools.

---

## 📐 Complete Usage Example

Scenario: You want to use DeepSeek as primary, Qwen as fallback, and hide some unwanted models.

1. Run `start-gateway.bat`.
2. “Providers” tab:
   - Add `deepseek` → `https://api.deepseek.com/v1` + your key. Click “Test” ✅.
   - Add `qwen` → `https://dashscope.aliyuncs.com/compatible-mode/v1` + your key. Click “Test” ✅.
3. “Chains” tab:
   - alias: `chat`
   - members: `deepseek/deepseek-chat`, `qwen/qwen-turbo`
   - Add.
4. “Models” tab:
   - Click 👁 next to `deepseek/embedding-mock` and others to hide them.
5. In Kilo Code: add a custom provider with the values above.
6. Use in Kilo Code:
   - `deepseek/deepseek-chat` for direct routing.
   - `chat` to use the chain (deepseek first, then qwen if it fails).
