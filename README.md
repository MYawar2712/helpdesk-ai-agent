<p align="center">
  <img src="docs/assets/banner.svg" alt="Helpdesk AI Agent: AI support with a human in control" width="100%">
</p>

<p align="center">
  <img alt="Python 3.11" src="https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white">
  <img alt="LangGraph" src="https://img.shields.io/badge/LangGraph-1C3C3C?logo=langchain&logoColor=white">
  <img alt="Next.js 16" src="https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs&logoColor=white">
  <img alt="Linted with Ruff" src="https://img.shields.io/badge/lint-ruff-D7FF64?logo=ruff&logoColor=black">
</p>

<p align="center">
  <a href="#how-it-works">How it works</a> ·
  <a href="#features">Features</a> ·
  <a href="#security-design">Security</a> ·
  <a href="#quick-start">Quick start</a>
</p>

Helpdesk AI Agent handles customer support for field-service companies such as heating, cooling and
electrical contractors. Customers chat with it to ask questions, check on jobs or request changes.
A team of AI agents works out what they need, and risky actions wait for a staff member to approve.

The main design idea is to **treat the AI as untrusted**. It can suggest an action, but ordinary
code decides whether that action is allowed.

<p align="center">
  <img src="docs/assets/chat.png" alt="Customer chat: a job status question, then a cancellation sent for approval and confirmed" width="49%">
  <img src="docs/assets/approval.png" alt="Staff dashboard: reviewing the cancellation, with Approve and Reject buttons" width="49%">
</p>
<p align="center"><em>A customer asks to cancel a job, and staff approve it from the dashboard. Sample data.</em></p>

## How it works

```mermaid
flowchart LR
    A[Customer<br/>message] --> B[Triage]
    B --> C[Support]
    B --> D[Job]
    B --> E[Invoice]
    B --> F[Human<br/>handover]
    D --> G{Risky?}
    E --> G
    G -- no --> H[Run action]
    G -- yes --> I[Staff<br/>approval]
    I -- approved --> H
```

1. **Triage** works out the request with fixed rules first. The AI can refine that choice, but its
   answer is validated before it's used.
2. **A specialist agent** takes over: Support, Job, Invoice or Human Escalation. Each can use only
   its own set of tools.
3. **The approval policy** checks every action. Cancelling or rescheduling a job pauses the
   conversation until staff approve it, while simple lookups go straight through.
4. **The conversation resumes** from its saved state after the decision.

## Features

| Feature | What it does |
|---|---|
| **Specialist agents** | A LangGraph supervisor coordinates triage and four specialists |
| **Human approvals** | Staff review risky actions from a queue, and each approved action is claimed only once |
| **Company knowledge** | Answers draw on each company's own documents, with keyword search as a fallback |
| **Multiple companies** | Each company has separate data, AI settings and documents |
| **Staff dashboard** | Tickets, jobs, customers, engineers, invoices, approvals and audit logs |
| **Customer chat** | Signed-in customers can hold and return to conversations |
| **Safety checks** | Prompt-injection attempts and card numbers are stopped before they reach an agent |
| **MCP server** | Makes job lookups available to other AI tools |

## Security design

- **Company data stays separate.** In the dashboard and chat, the company is taken from the
  signed-in user, never from the request or the AI.
- **Role-based access.** Five roles with specific permissions, checked on the server. Signing up only
  ever creates a customer account; staff accounts are created by an administrator.
- **Messages are checked both ways.** Unsafe requests are refused, personal data such as emails and
  phone numbers is hidden from the AI, and replies are checked before they're sent
  ([checks.py](src/guardrails/checks.py)).
- **Approval rules live in code.** A company can require more approvals but can't remove the
  built-in ones. Unknown actions always need approval
  ([approval_policy.py](src/agents/approval_policy.py)).
- **Actions run once.** A database claim stops retries from repeating an approved action
  ([service.py](src/hitl/service.py)).
- **Audit trail.** Approval decisions and agent actions are recorded.

The full reasoning is in the [architecture document](docs/production-helpdesk-architecture.md).

## Tech stack

| Layer | Technology |
|---|---|
| Agents | LangGraph, LangChain, any OpenAI-compatible model |
| API | Python 3.11, FastAPI, Pydantic, SQLAlchemy, Alembic |
| Database | PostgreSQL or SQLite |
| Search | Chroma |
| Background jobs | Celery, Redis |
| Machine learning | scikit-learn ticket classifier |
| Frontend | Next.js 16, React 19, TypeScript, Tailwind CSS 4 |
| Quality | pytest, Ruff, PromptFoo, LangSmith, GitHub Actions |
| Packaging | Docker |

## Quick start

You need Python 3.11+, Node.js 20+ and an API key for an OpenAI-compatible model.

**1. Install the backend**

```bash
git clone https://github.com/MYawar2712/helpdesk-ai-agent.git
cd helpdesk-ai-agent
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

**2. Edit `.env`**

Set `LLM_API_KEY` and replace the `JWT_SECRET_KEY` placeholder with a long random string. The default
database is a local SQLite file; for PostgreSQL, change `DATABASE_URL`.

**3. Create the database and demo company**

```bash
alembic upgrade head
python db/seed_demo.py
```

**4. Start the API**

```bash
uvicorn src.api.main:app --reload
```

API docs are at <http://localhost:8000/docs>.

**5. Start the frontend** in a second terminal

```bash
cd frontend
npm install
npm run dev
```

Open <http://localhost:3000> and sign in with the password `demo-password`:

- `admin@example.com` opens the staff dashboard
- `ada@example.com` opens the customer chat

Try asking for the status of `job-6`, then ask to cancel it and approve the request as the admin.

### Run the API with Docker

This uses the PostgreSQL database set in `DATABASE_URL`:

```bash
docker build -t helpdesk-ai-agent .
docker run --rm --env-file .env helpdesk-ai-agent sh -c "alembic upgrade head && python db/seed_demo.py"
docker run --rm -p 8000:8000 --env-file .env helpdesk-ai-agent
```

## Tests and evaluation

```bash
pytest
ruff check .
```

The suite has 679 tests, run on every push together with linting and a Docker build. The [eval](eval/README.md) folder adds a golden dataset, 22 adversarial
cases and a side-by-side comparison of three prompt versions.

## Project structure

```
src/agents/      Supervisor, triage, specialists and approval policy
src/hitl/        Human approval workflow
src/api/         FastAPI routes
src/auth/        Roles and permissions
src/rag/         Document processing and search
src/guardrails/  Personal-data and prompt-injection checks
mcp_server/      MCP server and client
eval/            Evaluation datasets and runners
frontend/        Next.js dashboard and customer chat
```

Detailed build notes are in [docs/REFERENCE.md](docs/REFERENCE.md).
