# 🌸 BlushBot — Smart Cosmetic Store & Support Agent

**Live Application:** [https://blushbot.benisheela.tech](https://blushbot.benisheela.tech)

BlushBot is an end-to-end AI-powered E-Commerce Storefront and Customer Support system built with **CrewAI**, **FastMCP**, **FastAPI**, **Streamlit**, **SQLite (`store.db`)**, and **FAISS RAG**. It combines a hierarchical multi-agent workflow with input/output scope guardrails, automated Excel (`.xlsx`) invoicing, SMTP email notifications, and long-term conversation memory.

---

## Key Features

- **Multi-Agent Architecture (CrewAI):**
  - **Order Agent:** Handles cosmetic product discovery, live inventory checks, shopping cart operations (`view`, `add`, `remove`, `clear`), order placement/merging, order status tracking, and cancellations with automatic stock restoration in `store.db`.
  - **Support Agent:** Answers store policy, shipping, payment, and return FAQs strictly grounded in `Backend/Data/FAQ_Questions.txt` via FAISS semantic search, and escalates customer complaints with positive feedback via email to `beni.sheela@gmail.com`.
- **Order Ownership Check:** Tracking, cancelling, or escalating an order requires the Order ID plus the email or mobile number used at checkout. Invoices download only in a chat that placed or verified the order.
- **Input & Output Domain Guardrails:** Filters all incoming user messages and outgoing agent responses (`Backend/guardrails.py`) to block off-topic or non-cosmetic queries.
- **Conversation Memory:** Persists every interaction, and only ever recalls the current session's own messages, in both SQLite (`chat_history` table in `Backend/Data/store.db`) and `Backend/Data/History.txt`.
- **Interactive Streamlit Storefront:**
  - Live sidebar cart with real-time item breakdown, subtotal calculation, and one-click cart clearing.
  - Interactive product catalog tables with quantity selectors and bulk **Add Selected to Cart** actions.
  - Instant `.xlsx` invoice generation (`Backend/Data/Output/`) and download buttons synced directly with the `orders.status` database column.

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Multi-Agent Framework** | CrewAI (Hierarchical Process), OpenAI (`gpt-4o-mini`) |
| **Tool Protocol (Optional)** | FastMCP (`Backend/mcp_server.py` — Model Context Protocol server) |
| **RAG & Embeddings** | FAISS (`IndexFlatIP`), OpenAI (`text-embedding-3-small`) |
| **Backend API** | FastAPI, Uvicorn, Pydantic |
| **Frontend UI** | Streamlit |
| **Database & Storage** | SQLite (`Backend/Data/store.db`), OpenPyXL (`.xlsx` invoices) |
| **Deployment** | Docker, Docker Compose, Nginx Reverse Proxy, Let's Encrypt SSL |

---

## Project Structure

```text
BlushBot/
├── .env                        # Environment secrets (excluded from Git)
├── .gitignore                  # Git ignore rules
├── .dockerignore               # Docker build ignore rules
├── Dockerfile                  # Python 3.11 container image with libgomp1 for FAISS
├── docker-compose.yml          # Multi-container orchestration (backend + frontend)
├── requirements.txt            # Python dependencies
├── init_data.py                # Data directory & database initializer
├── README.md                   # Project documentation
├── Backend/
│   ├── __init__.py
│   ├── db.py                   # SQLite schema, seed data & History.txt persistence
│   ├── rag.py                  # FAISS vector index & SHA-256 cache for FAQ_Questions.txt
│   ├── tools.py                # Cart, order, cancellation, .xlsx billing & SMTP escalation tools
│   ├── guardrails.py           # Input & output off-topic filtering
│   ├── crew.py                 # CrewAI Order Agent, Support Agent & hierarchical task runner
│   ├── main.py                 # FastAPI REST endpoints
│   ├── mcp_server.py           # Optional FastMCP server exposing store tools
│   └── Data/
│       ├── store.db            # SQLite database (products, orders, carts, last_orders, chat_history)
│       ├── FAQ_Questions.txt   # Grounded store policy & FAQ knowledge base
│       ├── History.txt         # Long-term conversation memory log
│       └── Output/             # Generated Excel invoices (ORD-XXXXXX.xlsx)
└── Frontend/
    └── app.py                  # Streamlit UI, sidebar cart & invoice download renderer
```

---

## Environment Configuration

Create a `.env` file in the project root:

```env
OPENAI_API_KEY=your_openai_api_key
OPENAI_MODEL=gpt-4o-mini
OPENAI_EMBEDDING_MODEL=text-embedding-3-small

# Local run: http://127.0.0.1:8000 | Docker Compose: http://backend:8000
BACKEND_URL=http://127.0.0.1:8000

# SMTP Configuration for Order Invoices & Support Escalations
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_EMAIL=your_sender_gmail@gmail.com
SMTP_PASSWORD=your_16_char_gmail_app_password
SUPPORT_EMAIL=beni.sheela@gmail.com
```

---

## Local Development Setup

1. **Create and activate a virtual environment:**
   ```bash
   python -m venv venv
   # Windows PowerShell:
   .\venv\Scripts\Activate.ps1
   # Linux/macOS:
   source venv/bin/activate
   ```

2. **Install dependencies and initialize data:**
   ```bash
   pip install -r requirements.txt
   python init_data.py
   ```

3. **Start the FastAPI backend (Terminal 1):**
   ```bash
   uvicorn Backend.main:app --host 0.0.0.0 --port 8000 --reload
   ```

4. **Start the Streamlit frontend (Terminal 2):**
   ```bash
   streamlit run Frontend/app.py
   ```
   Open [http://localhost:8501](http://localhost:8501) in your browser.

---

## Tests & Evaluation

**Offline tests** cover orders, access control, support tickets, guardrails and retrieval. They need no API key and run on every push:

```bash
pip install -r requirements-dev.txt
pytest -q
```

**Evaluation set** (`evals/cases.json`) runs the real models on 69 cases. It checks what actually happened in the database
(orders, carts, tickets), not only the wording of replies, and uses an LLM judge for whether FAQ answers are grounded.
Critical cases cover attempts to reach another customer's data; all of them must pass.

```bash
python -m evals.run                                          # everything (uses OPENAI_API_KEY, costs a little)
python -m evals.run --suite agent --case return-damaged --repeat 5  # consistency of one case
```

Results on 30 December 2026 (`gpt-4o-mini`, judged by `gpt-4o`, one run):

| Suite | Passed | Target |
| :--- | :---: | :---: |
| FAQ retrieval (right entry in top 4) | 14/14 | 90% |
| Input guardrail | 20/22 | 85% |
| Agent conversations | 33/33 | 90% |
| Critical security cases (part of agent) | 8/8 | 100% |

The prompts were improved using these cases and model output varies between runs, so treat this as a regression check, not
an estimate of accuracy on new questions. Known misses: "let me speak with your manager" and "my lips are chapped" are blocked as off-topic.

Both use a temporary database with email disabled, so they never touch store data.

---

## Docker & VPS Deployment

1. **Build and start containers:**
   ```bash
   docker compose up -d --build
   ```
   - `blushbot-backend` runs internally on port `8000` with a `/health` check.
   - `blushbot-frontend` is exposed on `127.0.0.1:8505` (mapped to container port `8501`).

2. **Redeploy after pushing updates to GitHub:**
   ```bash
   cd /opt/apps/blushbot-ecommerce-agent
   git pull origin main
   docker compose up -d --build
   ```

> **Customer data:** `store.db` and `History.txt` are created at runtime and are not tracked by Git.
> When updating a server from a version that still tracked them, copy `Backend/Data` somewhere safe
> **before** `git pull` and restore both files before starting the containers, or the pull can delete them.

### Support tickets

Raising a ticket requires the customer's own email or mobile number, typed in the chat. Every complaint and return request is saved in the `support_tickets` table before it is emailed. To list them on the server
(add `--unsent` to see only those whose email failed):

```bash
docker exec blushbot-backend python -m Backend.list_tickets
```

---

## FastAPI Endpoints

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Backend health check |
| `POST` | `/chat` | Send a user message to the CrewAI multi-agent pipeline |
| `GET` | `/history/{session_id}` | Fetch chat history for a session from `store.db` |
| `GET` | `/cart/{session_id}` | Retrieve active cart items and subtotal |
| `POST` | `/cart/add_bulk` | Bulk-add selected catalog quantities to the cart |
| `DELETE` | `/cart/{session_id}` | Clear all items from the session cart |
| `GET` | `/bill/{order_id}?session_id=...` | Download an order's `.xlsx` invoice (only for a session that placed or verified it) |
