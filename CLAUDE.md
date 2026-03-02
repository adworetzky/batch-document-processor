# Batch Document Processor

## Environment
- Python command: `py -3.11` — `py` defaults to 3.14 which lacks packages; all deps installed under 3.11
- Read Python files with `encoding='utf-8'` explicitly (Windows default is cp1252)
- Syntax check: `py -3.11 -c "import ast; ast.parse(open('app.py', encoding='utf-8').read())"`
- Install deps: `py -3.11 -m pip install -r requirements.txt`

## Project
- Single-file Streamlit app: `app.py` — do not split into multiple files
- Launch: `py -3.11 -m streamlit run app.py`
- State persists in `batch_state.json`
- Mac distribution: `install_and_run_mac.command` (double-click installer for dad's machine)

## App Structure (single-page, 7 sections)
1. **Configuration** — API key, model selector
2. **Folder** — folder picker (tkinter)
3. **File Types & Size Limit** — checkboxes, max MB
4. **Scan** — scan button, results + cost estimate (right column)
5. **Prompt** — free-text prompt
6. **Progress** — live polling (30 s auto-refresh), cancel, fetch results
7. **Results** — filter/search, expandable cards, CSV/JSON export, Context Map

## Runtime-Generated Files (do not commit)
- `.env` — API key
- `batch_state.json` — active batch state; survives restarts
- `results/` — CSV/JSON exports

## Claude Model IDs (current)
- Haiku: `claude-haiku-4-5-20251001`
- Sonnet: `claude-sonnet-4-6`
- Opus: `claude-opus-4-6`

## Key Gotchas
- `custom_id` = relative file path (handles duplicate filenames across subdirs)
- Max file size default: 20 MB (`DEFAULT_MAX_FILE_SIZE_MB`); user-adjustable in Process tab
- Images: file size ≠ token cost (Anthropic resizes internally); text: ~4 chars/token → keep under ~1 MB
- Target user: non-technical Mac user; zero CLI requirement — design decisions flow from this
