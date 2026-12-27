# PRAXA backend

The Python half of PRAXA: the FastAPI server, the retrieval pipeline, the agent
loop, the stores and the knowledge base. The React app is in
[`../frontend`](../frontend); the project overview is the
[root README](../README.md).

Every backend command runs from this folder, because the knowledge base
(`kb/`), the data folder (`data/`) and the `.env` are all found relative to it.

```powershell
Set-Location backend
pip install -e ".[dev]"
Copy-Item .env.example .env        # then add your OPENROUTER_API_KEY
python scripts/check_models.py
python scripts/ingest.py
python -m uvicorn "career_copilot.api.app:create_app" --factory --port 8000
```

| Folder | What it holds |
|---|---|
| `career_copilot/` | The package: API, agent, retrieval, interview, memory, storage |
| `tests/` | Unit, integration, API and live suites |
| `scripts/` | Indexing, model checks, evaluation and maintenance commands |
| `kb/` | The knowledge base: guides, domain notes, sample CVs |
| `data/` | Runtime state - index, database, real CVs. Gitignored except placeholders |
