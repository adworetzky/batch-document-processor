# Batch Document Processor

## Environment
- Python command: `py` (not `python` or `python3`) — Windows app alias issue
- Read Python files with `encoding='utf-8'` explicitly (Windows default is cp1252)
- Syntax check: `py -c "import ast; ast.parse(open('app.py', encoding='utf-8').read())"`

## Project
- Single-file Streamlit app: `app.py` — do not split into multiple files
- Launch: `py -m streamlit run app.py`
- State persists in `batch_state.json`; templates in `job_templates.json`

## Claude Model IDs (current)
- Haiku: `claude-haiku-4-5-20251001`
- Sonnet: `claude-sonnet-4-6`
- Opus: `claude-opus-4-6`
