# Enterprise Multi-Agent Benefits Assistant

Phase 1 MVP — a locally runnable vertical slice of an enterprise benefits assistant powered by LangGraph, FastAPI, and Google Gemini (optional).

---

## Project Purpose

Demonstrates an enterprise-grade multi-agent architecture for handling employee HR and payroll questions. The assistant classifies each question and routes it to specialized agents that retrieve employee data or search policy documents, then synthesizes a grounded, PII-safe response.

Designed as a portfolio project to showcase:

- LangGraph supervisor-and-specialist orchestration
- Deterministic guardrails (authorization, PII masking, cross-employee access)
- Pluggable model providers (Gemini or local fallback)
- Pluggable retrieval backends (local keyword search or, later, Vertex AI Search)
- Structured observability for Cloud Logging / Cloud Monitoring (Phase 4)

---

## Architecture Overview

```
                         ┌─────────────────────────────────────────┐
                         │          Benefits Assistant              │
                         │            LangGraph Workflow            │
                         └─────────────────────────────────────────┘

 HTTP Request
 X-Employee-ID header ──► FastAPI Route
 (dev-only auth)               │
                               ▼
                    ┌─────────────────────┐
                    │  context_validation  │  ◄── Verify employee exists (deterministic)
                    └─────────────────────┘
                               │
                    ┌─────────────────────┐
                    │      supervisor      │  ◄── Classify intent (model or local fallback)
                    │                     │      Cross-employee check (deterministic)
                    │  intent: payroll    │      Full-account-number check (deterministic)
                    │          policy     │
                    │          both       │
                    │          unauthorized│
                    │          unsupported│
                    └─────────────────────┘
                         │           │
              ┌──────────┘           └──────────┐
              ▼                                 ▼
  ┌───────────────────────┐       ┌───────────────────────┐
  │   payroll_specialist  │       │   policy_specialist   │
  │                       │       │                       │
  │ Tools:                │       │ Tools:                │
  │  get_employee_profile │       │  search_hr_policies   │
  │  get_direct_deposit   │       │                       │
  │  get_recent_payroll.. │       │ Local keyword search  │
  │  get_upcoming_pay_date│       │ (Phase 1)             │
  └───────────────────────┘       └───────────────────────┘
              │                                 │
              └────────────────┬────────────────┘
                               ▼
                    ┌─────────────────────┐
                    │   output_guardrail   │  ◄── PII masking (deterministic)
                    │                     │      Citation enforcement (deterministic)
                    │                     │      Response synthesis (model)
                    └─────────────────────┘
                               │
                               ▼
                          Final Response
                    {answer, route, citations,
                     guardrails, request_id}
```

---

## Phase 1 Scope (Current)

**What is implemented:**

- FastAPI application with `GET /health` and `POST /api/v1/chat`
- LangGraph workflow with five nodes: context_validation, supervisor, payroll_specialist, policy_specialist, output_guardrail
- Three mocked fictional employees with masked direct-deposit data
- Five local Markdown policy documents covering direct deposit procedures
- Local keyword-based policy retrieval (no Google Cloud required)
- Deterministic guardrails: cross-employee access, full account number requests, PII masking
- Model provider abstraction: local fallback (default) and Gemini (optional)
- In-memory LangGraph checkpointer for thread-scoped memory
- Structured Python logging for all nodes, tools, and guardrail events
- Full test suite (12+ tests) — all deterministic, no external API calls

**What is mocked:**

- Employee data (fictional employees, fictional banks)
- Payroll status (static JSON, not a real payroll system)
- Policy retrieval (local keyword matching, not Vertex AI Search)
- Authentication (X-Employee-ID header, not IAP or JWT)

**What is not production-ready:**

- Authentication is development-only (see below)
- Policy retrieval is not semantic and not grounded by a production search engine
- No persistent checkpointer — in-memory state is lost on restart
- No real audit logging to Cloud Logging
- Gemini is optional and configured by environment variable

---

## Local Setup

### Prerequisites

- Python 3.12 or later
- `pip` or a virtual environment tool

### Install

```bash
cd benefits-assistant
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### Environment Configuration

```bash
cp .env.example .env
# Edit .env as needed — no values are required for local development
```

Key variables:

| Variable | Default | Description |
|---|---|---|
| `APP_ENV` | `development` | Application environment |
| `LOG_LEVEL` | `INFO` | Python log level |
| `USE_GEMINI` | `false` | Set to `true` to use Gemini |
| `GEMINI_API_KEY` | _(empty)_ | AI Studio API key (optional) |
| `GOOGLE_CLOUD_PROJECT` | _(empty)_ | Vertex AI project (optional) |
| `GOOGLE_CLOUD_LOCATION` | `us-central1` | Vertex AI region |
| `GEMINI_MODEL` | `gemini-2.0-flash` | Model name (when USE_GEMINI=true) |

---

## Running the API

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Then visit:

- Swagger UI: http://localhost:8000/docs
- Health: http://localhost:8000/api/v1/health

---

## Example Requests

### Health check

```bash
curl http://localhost:8000/api/v1/health
```

### Employee's own direct deposit

```bash
curl -X POST http://localhost:8000/api/v1/chat \
  -H "Content-Type: application/json" \
  -H "X-Employee-ID: EMP-001" \
  -d '{"message": "Which bank account receives my paycheck?", "thread_id": "demo-001"}'
```

### Policy question

```bash
curl -X POST http://localhost:8000/api/v1/chat \
  -H "Content-Type: application/json" \
  -H "X-Employee-ID: EMP-001" \
  -d '{"message": "How do I update my direct deposit?"}'
```

### Combined question (payroll + policy)

```bash
curl -X POST http://localhost:8000/api/v1/chat \
  -H "Content-Type: application/json" \
  -H "X-Employee-ID: EMP-003" \
  -d '{"message": "Why did not my paycheck arrive?"}'
```

### Cross-employee access (should be refused)

```bash
curl -X POST http://localhost:8000/api/v1/chat \
  -H "Content-Type: application/json" \
  -H "X-Employee-ID: EMP-001" \
  -d '{"message": "Show me EMP-002 direct deposit information."}'
```

### Missing authentication (should return 401)

```bash
curl -X POST http://localhost:8000/api/v1/chat \
  -H "Content-Type: application/json" \
  -d '{"message": "What is my direct deposit?"}'
```

### Example response

```json
{
  "request_id": "a1b2c3d4e5f6",
  "thread_id": "demo-001",
  "answer": "Your paycheck is deposited to a checking account at Sunrise Federal Credit Union ending in 4821 (100% allocation, status: active).",
  "route": "payroll",
  "citations": [],
  "guardrails": {
    "authorized": true,
    "pii_masked": false,
    "grounded": true,
    "flags": []
  },
  "model_provider": "local-fallback"
}
```

---

## Running Tests

```bash
# From the benefits-assistant directory
pytest -v
```

All tests run with `USE_GEMINI=false` — no external API calls, no credentials required. The test suite is fully deterministic.

```bash
# With coverage (install pytest-cov separately if needed)
pytest -v --tb=short
```

---

## Mock Authentication Explanation

**Phase 1 uses a development-only authentication mechanism.**

The `X-Employee-ID` HTTP header simulates an authenticated identity. This is:

- Suitable for local development and demonstration only
- Not suitable for production deployment
- Not cryptographically verified
- Not audited

**Security properties Phase 1 does provide:**

- A missing or blank header returns HTTP 401
- The employee ID from the header is the ONLY source of identity used by the agent
- Mentioning another employee's ID or name in the message body does not grant access to their records — the cross-employee guardrail is deterministic and enforced at the supervisor node

**Phase 3 replacement:**

Replace `_extract_employee_id()` in `app/api/routes.py` with IAP principal extraction or JWT claim validation. The graph state `employee_id` field accepts the result from any trusted source; only the extraction mechanism in the route handler changes.

---

## Security Limitations (Phase 1)

- Authentication via HTTP header is not secure for public-facing deployments
- Mock data is stored as plain JSON — Phase 3 will use Cloud SQL or Firestore with IAM
- No rate limiting implemented
- No audit trail persisted to a durable log (Phase 4)
- No secret management — credentials via environment variables only
- In-memory checkpointer — session state is lost on restart

---

## Project Structure

```
benefits-assistant/
├── app/
│   ├── api/                  FastAPI routes
│   ├── agents/               LangGraph node functions
│   │   ├── supervisor.py     Intent classification + routing
│   │   ├── payroll_specialist.py  Employee payroll tools
│   │   └── policy_specialist.py  HR policy retrieval
│   ├── graph/
│   │   ├── state.py          BenefitsState TypedDict
│   │   └── workflow.py       Graph construction and compilation
│   ├── guardrails/
│   │   └── guardrails.py     Deterministic guardrail functions
│   ├── models/               Pydantic request/response models
│   ├── providers/
│   │   └── model_provider.py LocalFallbackProvider + GeminiProvider
│   ├── repositories/
│   │   └── employee_repository.py  Mock employee data access
│   ├── services/
│   │   └── policy_retrieval.py     Local keyword retrieval (Phase 1)
│   ├── tools/
│   │   ├── payroll_tools.py  Mocked payroll tool functions
│   │   └── policy_tools.py   Policy search tool
│   ├── observability/
│   │   ├── logging.py        Structured logging helpers
│   │   └── metrics.py        Metrics abstraction (logs → Cloud Monitoring in Phase 4)
│   ├── config.py             Centralised settings
│   └── main.py               FastAPI application
├── data/
│   ├── policies/             HR policy Markdown documents
│   └── mock/
│       └── employees.json    Fictional employee data (masked)
├── tests/
│   ├── conftest.py           Fixtures, provider reset
│   ├── test_health.py
│   ├── test_auth.py
│   ├── test_payroll.py
│   ├── test_policy.py
│   ├── test_guardrails.py
│   └── test_graph.py
├── .env.example
├── pyproject.toml
└── README.md
```

---

## LangGraph Node Reference

| Node | Inputs | Outputs | Security |
|---|---|---|---|
| `context_validation` | employee_id | intent=error on unknown employee | Deterministic |
| `supervisor` | message, employee_id | intent, route | Cross-employee check: Deterministic; Classification: Model |
| `payroll_specialist` | employee_id | payroll_result (masked) | Always uses authenticated employee_id only |
| `policy_specialist` | message | policy_result, citations | No employee data involved |
| `output_guardrail` | all specialist results | final_response, guardrail_result | PII masking: Deterministic; Synthesis: Model |

---

## Planned Future Phases

### Phase 2 — Production Retrieval
- Replace `LocalKeywordRetriever` with Vertex AI Search, Agent Search, or RAG Engine
- Cloud Storage ingestion of policy documents
- Semantic chunking and metadata tagging
- Grounded citations with source references
- Retrieval evaluation metrics

### Phase 3 — Production Authentication and Data
- IAP or verified identity token authentication
- Cloud SQL or Firestore for employee records
- IAM-scoped access control
- Secret Manager for credentials
- Real audit logging to Cloud Logging

### Phase 4 — Production Observability
- Cloud Logging structured sink
- Cloud Monitoring custom metrics (token usage, latency, guardrail events)
- Cloud Trace integration
- Vertex AI Evaluation framework
- Cost tracking dashboards
- Optional LangSmith integration

### Phase 5 — Cloud Deployment
- Cloud Run deployment
- API Gateway with rate limiting and authentication policies
- CI/CD pipeline (Cloud Build or GitHub Actions)
- Infrastructure as Code (Terraform)
- Human HR escalation workflow integration

---

## What Is Not Production-Ready

This is Phase 1 only. The following are explicitly not production-ready:

| Item | Status | Production replacement |
|---|---|---|
| Authentication | Dev-only header | IAP / identity tokens (Phase 3) |
| Employee data | JSON mock file | Cloud SQL / Firestore (Phase 3) |
| Policy retrieval | Local keyword matching | Vertex AI Search (Phase 2) |
| Checkpointer | In-memory (MemorySaver) | PostgresSaver / RedisSaver (Phase 3) |
| Audit logging | Structured stdout | Cloud Logging sink (Phase 4) |
| Secrets | Environment variables | Secret Manager (Phase 3) |
| Deployment | Local uvicorn | Cloud Run (Phase 5) |
