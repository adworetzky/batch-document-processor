"""
Batch Document Processor
Process documents and images through Claude AI using the Batch API (50% cost savings).
"""

import os
import json
import base64
import time
import csv
import io
from pathlib import Path
from datetime import datetime

import streamlit as st
from dotenv import load_dotenv
import anthropic

# ─────────────────────────────────────────────
# Constants
# ─────────────────────────────────────────────

STATE_FILE = "batch_state.json"

ENV_FILE = ".env"
RESULTS_DIR = "results"

TEXT_EXTENSIONS = {".txt", ".md", ".rtf", ".doc", ".docx", ".pdf"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
DEFAULT_MAX_FILE_SIZE_MB = 20  # user-adjustable; raised from original 5 MB
MAX_FILE_SIZE = DEFAULT_MAX_FILE_SIZE_MB * 1024 * 1024

MODEL_OPTIONS = [
    "claude-haiku-4-5-20251001",
    "claude-sonnet-4-6",
    "claude-opus-4-6",
]

MODEL_LABELS = {
    "claude-haiku-4-5-20251001": "Haiku (fastest, cheapest)",
    "claude-sonnet-4-6": "Sonnet (balanced)",
    "claude-opus-4-6": "Opus (most capable)",
}

# Batch pricing: (input_per_million, output_per_million) — already at 50% batch discount
MODEL_PRICING = {
    "claude-haiku-4-5-20251001": (0.40, 2.00),
    "claude-sonnet-4-6": (1.50, 7.50),
    "claude-opus-4-6": (7.50, 37.50),
}

POLL_INTERVAL = 30  # seconds between API polls

# ─────────────────────────────────────────────
# Session State
# ─────────────────────────────────────────────

def init_session_state():
    defaults = {
        "api_key": "",
        "model": MODEL_OPTIONS[0],
        "folder_path": "",
        "include_text": True,
        "include_images": True,
        "prompt": "",
        "scanned_files": [],
        "batch_id": None,
        "batch_status": None,
        "batch_counts": {},
        "results": [],
        "context_map": "",
        "last_poll_time": 0,
        "auto_refresh": False,
        "cost_estimate": None,
        "max_file_size_mb": DEFAULT_MAX_FILE_SIZE_MB,
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val

# ─────────────────────────────────────────────
# State Persistence
# ─────────────────────────────────────────────

def save_state():
    data = {
        "batch_id": st.session_state.batch_id,
        "batch_status": st.session_state.batch_status,
        "batch_counts": st.session_state.batch_counts,
        "scanned_files": st.session_state.scanned_files,
        "results": st.session_state.results,
        "prompt": st.session_state.prompt,
        "model": st.session_state.model,
        "folder_path": st.session_state.folder_path,
        "max_file_size_mb": st.session_state.max_file_size_mb,
    }
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


def load_state():
    try:
        with open(STATE_FILE) as f:
            data = json.load(f)
        for key, val in data.items():
            if key in st.session_state:
                st.session_state[key] = val
    except Exception:
        pass  # silently start fresh


def clear_state():
    st.session_state.batch_id = None
    st.session_state.batch_status = None
    st.session_state.batch_counts = {}
    st.session_state.scanned_files = []
    st.session_state.results = []
    st.session_state.context_map = ""
    st.session_state.cost_estimate = None
    st.session_state.auto_refresh = False
    st.session_state.last_poll_time = 0
    try:
        if os.path.exists(STATE_FILE):
            os.remove(STATE_FILE)
    except Exception:
        pass


# ─────────────────────────────────────────────
# Folder Picker
# ─────────────────────────────────────────────

def browse_for_folder() -> str | None:
    """Open native OS folder picker. Returns path string or None."""
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.wm_attributes("-topmost", True)
        folder = filedialog.askdirectory(title="Select folder containing your documents")
        root.destroy()
        return folder if folder else None
    except Exception:
        return None

# ─────────────────────────────────────────────
# File Scanning
# ─────────────────────────────────────────────

def scan_folder(path: str, include_text: bool, include_images: bool, max_size_bytes: int = MAX_FILE_SIZE) -> list:
    """Walk folder, collect files by extension, skip files exceeding max_size_bytes."""
    files = []
    skipped = 0
    root_path = Path(path)

    for dirpath, _, filenames in os.walk(path):
        for fname in filenames:
            fpath = Path(dirpath) / fname
            ext = fpath.suffix.lower()

            is_text = ext in TEXT_EXTENSIONS
            is_image = ext in IMAGE_EXTENSIONS

            if not ((include_text and is_text) or (include_images and is_image)):
                continue

            try:
                size = fpath.stat().st_size
            except Exception:
                skipped += 1
                continue

            if size > max_size_bytes:
                skipped += 1
                continue

            # Use relative path as custom_id to handle duplicate filenames across subdirs
            try:
                rel = str(fpath.relative_to(root_path))
            except ValueError:
                rel = str(fpath)

            files.append({
                "path": str(fpath),
                "name": fname,
                "rel_path": rel,
                "type": "text" if is_text else "image",
                "ext": ext,
                "size_bytes": size,
            })

    return files, skipped

# ─────────────────────────────────────────────
# Cost Estimation
# ─────────────────────────────────────────────

def estimate_cost(files: list, model: str, avg_output_tokens: int = 300) -> dict:
    input_per_m, output_per_m = MODEL_PRICING.get(model, (0.40, 2.00))

    total_input_tokens = 0
    for f in files:
        if f["type"] == "text":
            total_input_tokens += f["size_bytes"] / 4  # ~4 chars per token
        else:
            total_input_tokens += 1000  # typical image estimate

    total_output_tokens = len(files) * avg_output_tokens

    input_cost = (total_input_tokens / 1_000_000) * input_per_m
    output_cost = (total_output_tokens / 1_000_000) * output_per_m

    return {
        "input_tokens": int(total_input_tokens),
        "output_tokens": total_output_tokens,
        "input_cost": input_cost,
        "output_cost": output_cost,
        "total_cost": input_cost + output_cost,
    }

# ─────────────────────────────────────────────
# Content Block Builders
# ─────────────────────────────────────────────

def build_text_content_block(path: str, prompt: str) -> list:
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    return [
        {"type": "text", "text": text},
        {"type": "text", "text": prompt},
    ]


MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
}

def build_image_content_block(path: str, prompt: str) -> list:
    ext = Path(path).suffix.lower()
    media_type = MEDIA_TYPES.get(ext, "image/jpeg")
    with open(path, "rb") as f:
        data = base64.standard_b64encode(f.read()).decode("utf-8")
    return [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": media_type,
                "data": data,
            },
        },
        {"type": "text", "text": prompt},
    ]

# ─────────────────────────────────────────────
# Batch API Calls
# ─────────────────────────────────────────────

def get_client(api_key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key)


def submit_batch(api_key: str, model: str, files: list, prompt: str) -> str:
    """Build requests and submit batch. Returns batch_id."""
    client = get_client(api_key)
    requests = []

    for f in files:
        try:
            if f["type"] == "text":
                content = build_text_content_block(f["path"], prompt)
            else:
                content = build_image_content_block(f["path"], prompt)
        except Exception as e:
            st.warning(f"Skipping {f['name']}: {e}")
            continue

        requests.append({
            "custom_id": f["rel_path"],
            "params": {
                "model": model,
                "max_tokens": 1024,
                "messages": [{"role": "user", "content": content}],
            },
        })

    if not requests:
        raise ValueError("No valid files to process.")

    batch = client.messages.batches.create(requests=requests)
    return batch.id


def poll_batch(api_key: str, batch_id: str) -> dict:
    """Retrieve batch status. Returns dict with status and request_counts."""
    client = get_client(api_key)
    batch = client.messages.batches.retrieve(batch_id)
    counts = batch.request_counts
    return {
        "status": batch.processing_status,
        "processing": counts.processing,
        "succeeded": counts.succeeded,
        "errored": counts.errored,
        "canceled": counts.canceled,
        "expired": counts.expired,
    }


def fetch_results(api_key: str, batch_id: str, files: list) -> list:
    """Stream batch results, match by custom_id to original file info."""
    client = get_client(api_key)
    file_map = {f["rel_path"]: f for f in files}
    results = []

    for result in client.messages.batches.results(batch_id):
        custom_id = result.custom_id
        file_info = file_map.get(custom_id, {"name": custom_id, "rel_path": custom_id, "type": "unknown"})

        if result.result.type == "succeeded":
            text_blocks = [
                block.text
                for block in result.result.message.content
                if hasattr(block, "text")
            ]
            output = "\n".join(text_blocks)
            results.append({
                "custom_id": custom_id,
                "name": file_info.get("name", custom_id),
                "rel_path": custom_id,
                "type": file_info.get("type", "unknown"),
                "status": "succeeded",
                "output": output,
                "error": None,
            })
        else:
            error_msg = str(result.result.error) if hasattr(result.result, "error") else "Unknown error"
            results.append({
                "custom_id": custom_id,
                "name": file_info.get("name", custom_id),
                "rel_path": custom_id,
                "type": file_info.get("type", "unknown"),
                "status": result.result.type,
                "output": None,
                "error": error_msg,
            })

    return results


def cancel_batch(api_key: str, batch_id: str):
    client = get_client(api_key)
    client.messages.batches.cancel(batch_id)


def create_context_map(api_key: str, model: str, results: list) -> str:
    """Single synchronous call to create an organized context map."""
    client = get_client(api_key)

    succeeded = [r for r in results if r["status"] == "succeeded"]
    if not succeeded:
        return "No successful results to summarize."

    summaries_text = "\n\n".join(
        f"--- {r['name']} ---\n{r['output']}"
        for r in succeeded
    )

    prompt = (
        "You have been given individual summaries of a collection of documents and/or images. "
        "Please create an organized 'context map' — a structured overview of the entire collection. "
        "Include:\n"
        "1. A brief overview of what the collection contains\n"
        "2. Major themes and topics that appear across multiple items\n"
        "3. Notable patterns, recurring characters, or ideas\n"
        "4. Any interesting connections between items\n"
        "5. A suggested organizational structure (categories or groupings)\n\n"
        "Here are the individual summaries:\n\n"
        + summaries_text
    )

    response = client.messages.create(
        model=model,
        max_tokens=4096,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.content[0].text

# ─────────────────────────────────────────────
# Export
# ─────────────────────────────────────────────

def export_csv(results: list) -> str:
    output = io.StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=["name", "rel_path", "type", "status", "output", "error"],
        extrasaction="ignore",
    )
    writer.writeheader()
    writer.writerows(results)
    return output.getvalue()


def export_json(results: list) -> str:
    return json.dumps(results, indent=2)

# ─────────────────────────────────────────────
# Polling Helper
# ─────────────────────────────────────────────

def _do_poll():
    """Poll the batch API and update session state."""
    api_key = st.session_state.api_key
    batch_id = st.session_state.batch_id
    if not api_key or not batch_id:
        return
    try:
        info = poll_batch(api_key, batch_id)
        st.session_state.batch_status = info["status"]
        st.session_state.batch_counts = {
            k: info[k] for k in ("processing", "succeeded", "errored", "canceled", "expired")
        }
        st.session_state.last_poll_time = time.time()
        save_state()
        # Stop auto-refresh when batch ends
        if info["status"] in ("ended",):
            st.session_state.auto_refresh = False
    except Exception as e:
        st.warning(f"Poll failed (will retry): {e}")

# ─────────────────────────────────────────────
# UI Helpers
# ─────────────────────────────────────────────

def _sec(n: str, title: str):
    st.markdown(
        f'<div class="sec-head">'
        f'<span class="sec-num">{n}</span>'
        f'<span class="sec-title">{title}</span>'
        f'</div>',
        unsafe_allow_html=True,
    )

# ─────────────────────────────────────────────
# Render: Header
# ─────────────────────────────────────────────

def render_header():
    api_ok = bool(st.session_state.api_key)
    dot_cls = "on" if api_ok else "off"
    dot_label = "Connected" if api_ok else "No API key"
    model_short = MODEL_LABELS.get(st.session_state.model, "").split(" ")[0]
    st.markdown(
        f'<div class="app-header">'
        f'  <div>'
        f'    <span class="app-name">Batch Document Processor</span>'
        f'    <span class="app-tag">Claude · 50% off</span>'
        f'  </div>'
        f'  <div style="display:flex;align-items:center;gap:14px;">'
        f'    <span class="api-status"><span class="status-dot {dot_cls}"></span>{dot_label}</span>'
        f'    <span class="model-chip">{model_short}</span>'
        f'  </div>'
        f'</div>',
        unsafe_allow_html=True,
    )

# ─────────────────────────────────────────────
# Render: Settings
# ─────────────────────────────────────────────

def render_settings():
    with st.container(border=True):
        _sec("⚙", "Configuration")
        col_key, col_model = st.columns([3, 1], gap="medium")
        with col_key:
            api_key = st.text_input(
                "Anthropic API Key",
                value=st.session_state.api_key,
                type="password",
                placeholder="sk-ant-...",
                help="Saved locally in .env — never sent anywhere except Anthropic.",
            )
            c1, c2 = st.columns([1, 5])
            with c1:
                if st.button("Save", type="primary"):
                    if api_key.startswith("sk-ant-") or api_key.startswith("sk-"):
                        st.session_state.api_key = api_key
                        with open(ENV_FILE, "w") as f:
                            f.write(f"ANTHROPIC_API_KEY={api_key}\n")
                        st.success("Saved!")
                    else:
                        st.error("Key should start with sk-ant-")
        with col_model:
            model_choice = st.selectbox(
                "Model",
                options=MODEL_OPTIONS,
                format_func=lambda m: MODEL_LABELS.get(m, m),
                index=MODEL_OPTIONS.index(st.session_state.model) if st.session_state.model in MODEL_OPTIONS else 0,
            )
            st.session_state.model = model_choice
            st.caption("Pricing (per 1M tokens, batch rate)")
            inp, out = MODEL_PRICING.get(st.session_state.model, (0, 0))
            st.caption(f"in ${inp:.2f} · out ${out:.2f}")

# ─────────────────────────────────────────────
# Render: Configure (left panel)
# ─────────────────────────────────────────────

def render_configure():
    with st.container(border=True):
        _sec("1", "Folder")
        btn_col, path_col = st.columns([1, 3])
        with btn_col:
            if st.button("📁 Browse"):
                path = browse_for_folder()
                if path:
                    st.session_state.folder_path = path
                    st.session_state.scanned_files = []
                    st.session_state.cost_estimate = None
                    st.rerun()
                else:
                    st.info("Paste path below.")
        with path_col:
            folder_path = st.text_input(
                "Folder path",
                value=st.session_state.get("folder_path", ""),
                placeholder="/Users/yourname/Documents",
                label_visibility="collapsed",
            )
            if folder_path != st.session_state.folder_path:
                st.session_state.folder_path = folder_path
                st.session_state.scanned_files = []
                st.session_state.cost_estimate = None

    with st.container(border=True):
        _sec("2", "File Types & Size Limit")
        col_a, col_b = st.columns(2)
        with col_a:
            include_text = st.checkbox(
                "Text files (.txt, .md, .doc, .pdf …)",
                value=st.session_state.include_text,
            )
            st.session_state.include_text = include_text
        with col_b:
            include_images = st.checkbox(
                "Images (.jpg, .png, .gif, .webp)",
                value=st.session_state.include_images,
            )
            st.session_state.include_images = include_images
        max_mb = st.number_input(
            "Max file size (MB)",
            min_value=1, max_value=500,
            value=st.session_state.max_file_size_mb,
            step=1,
            help="Images: higher limits are fine — Claude resizes them internally. Text: keep under ~1 MB.",
        )
        st.session_state.max_file_size_mb = int(max_mb)

    with st.container(border=True):
        _sec("3", "Scan")
        if st.button("Scan Folder", type="primary"):
            if not st.session_state.folder_path:
                st.error("Select a folder first.")
            elif not os.path.isdir(st.session_state.folder_path):
                st.error("Folder not found — check the path.")
            elif not st.session_state.include_text and not st.session_state.include_images:
                st.error("Select at least one file type.")
            else:
                with st.spinner("Scanning…"):
                    files, skipped = scan_folder(
                        st.session_state.folder_path,
                        st.session_state.include_text,
                        st.session_state.include_images,
                        max_size_bytes=st.session_state.max_file_size_mb * 1024 * 1024,
                    )
                    st.session_state.scanned_files = files
                    st.session_state.cost_estimate = estimate_cost(files, st.session_state.model)
                if skipped:
                    st.warning(f"{skipped} file(s) skipped (too large or unreadable).")
                if not st.session_state.scanned_files:
                    st.info("No matching files found.")

# ─────────────────────────────────────────────
# Render: Scan output (right panel)
# ─────────────────────────────────────────────

def render_scan_output():
    files = st.session_state.scanned_files
    est = st.session_state.cost_estimate

    with st.container(border=True):
        _sec("→", "Scan Results")
        if not files:
            st.markdown(
                '<p style="color:var(--text-3);font-size:0.875rem;margin:0;">'
                'Scan a folder to see results here.</p>',
                unsafe_allow_html=True,
            )
        else:
            text_count  = sum(1 for f in files if f["type"] == "text")
            image_count = sum(1 for f in files if f["type"] == "image")
            total_mb    = sum(f["size_bytes"] for f in files) / (1024 * 1024)
            m1, m2, m3 = st.columns(3)
            m1.metric("Text Files",  text_count)
            m2.metric("Image Files", image_count)
            m3.metric("Total Size",  f"{total_mb:.1f} MB")
            with st.expander(f"Preview ({len(files)} files found)"):
                for f in files[:10]:
                    icon = "📄" if f["type"] == "text" else "🖼️"
                    st.write(f"{icon} `{f['rel_path']}` — {f['size_bytes']/1024:.1f} KB")
                if len(files) > 10:
                    st.caption(f"… and {len(files) - 10} more")

    if est:
        with st.container(border=True):
            _sec("💰", "Cost Estimate")
            c1, c2 = st.columns([3, 1])
            c1.write(f"~{est['input_tokens']:,} input tokens")
            c2.write(f"~${est['input_cost']:.2f}")
            c1b, c2b = st.columns([3, 1])
            c1b.write(f"~{est['output_tokens']:,} output tokens")
            c2b.write(f"~${est['output_cost']:.2f}")
            st.divider()
            ct1, ct2 = st.columns([3, 1])
            ct1.markdown("**Total**")
            ct2.markdown(f"**~${est['total_cost']:.2f}**")
            st.caption("50% batch discount applied. Images ~1,000 tokens. Actual cost may vary.")

# ─────────────────────────────────────────────
# Render: Prompt + Submit
# ─────────────────────────────────────────────

def render_prompt():
    with st.container(border=True):
        _sec("4", "Prompt")
        prompt = st.text_area(
            "prompt",
            value=st.session_state.prompt,
            height=130,
            placeholder="e.g. Please write a short summary of this document.",
            label_visibility="collapsed",
        )
        st.session_state.prompt = prompt

    with st.container(border=True):
        _sec("5", "Start Batch")
        files  = st.session_state.scanned_files
        prompt = st.session_state.prompt
        if not st.session_state.api_key:
            st.warning("Enter your API key in Configuration above first.")
        elif st.session_state.batch_id:
            st.info(f"Batch already running: `{st.session_state.batch_id}` — see Progress below.")
            if st.button("Clear & Start New"):
                clear_state()
                st.rerun()
        else:
            can_submit = bool(files) and bool(prompt.strip())
            hints = []
            if not files:
                hints.append("scan a folder")
            if not prompt.strip():
                hints.append("write a prompt")
            if hints:
                st.caption("To submit: " + " and ".join(hints) + " first.")
            if st.button("🚀 Start Batch Processing", type="primary", disabled=not can_submit):
                with st.spinner("Submitting to Claude…"):
                    try:
                        batch_id = submit_batch(
                            st.session_state.api_key,
                            st.session_state.model,
                            files,
                            prompt,
                        )
                        st.session_state.batch_id = batch_id
                        st.session_state.batch_status = "in_progress"
                        st.session_state.auto_refresh = True
                        st.session_state.last_poll_time = time.time()
                        save_state()
                        st.success(f"Batch submitted! ID: `{batch_id}`")
                    except anthropic.AuthenticationError:
                        st.error("Invalid API key.")
                    except Exception as e:
                        st.error(f"Submission failed: {e}")

# ─────────────────────────────────────────────
# Render: Progress
# ─────────────────────────────────────────────

def render_progress():
    with st.container(border=True):
        _sec("6", "Progress")
        if not st.session_state.batch_id:
            st.markdown(
                '<p style="color:var(--text-3);font-size:0.875rem;margin:0;">'
                'No active batch. Submit one above.</p>',
                unsafe_allow_html=True,
            )
            return
        if not st.session_state.api_key:
            st.warning("API key required.")
            return

        status = st.session_state.batch_status or "unknown"
        STATUS_CHIPS = {
            "in_progress": ("#1a2e1a", "#4ade80", "● In Progress"),
            "ended":       ("#162413", "#4ade80", "✓  Complete"),
            "canceling":   ("#2e1414", "#f87171", "⊗  Canceling"),
            "canceled":    ("#1e1e24", "#666680", "—  Canceled"),
            "expired":     ("#2a1f0e", "#fb923c", "⊘  Expired"),
        }
        bg, fg, label = STATUS_CHIPS.get(
            status, ("#f5f5f4", "#78716c", status.replace("_", " ").title())
        )

        id_col, st_col = st.columns([2, 1])
        with id_col:
            st.caption("BATCH ID")
            st.code(st.session_state.batch_id, language=None)
        with st_col:
            st.caption("STATUS")
            st.markdown(
                f'<div style="margin-top:4px;display:inline-block;background:{bg};color:{fg};'
                f'font-family:var(--font-m);font-size:0.75rem;font-weight:600;'
                f'padding:5px 14px;border-radius:99px;">{label}</div>',
                unsafe_allow_html=True,
            )

        counts = st.session_state.batch_counts
        if counts:
            total = sum(counts.values())
            done  = counts.get("succeeded", 0) + counts.get("errored", 0) + counts.get("canceled", 0) + counts.get("expired", 0)
            st.progress(done / total if total else 0)
            st.caption(f"{done} / {total} requests completed")
            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Processing", counts.get("processing", "—"))
            m2.metric("Succeeded",  counts.get("succeeded",  "—"))
            m3.metric("Errored",    counts.get("errored",    "—"))
            m4.metric("Canceled",   counts.get("canceled",   "—"))
            m5.metric("Expired",    counts.get("expired",    "—"))

        ca, cb = st.columns(2)
        with ca:
            if st.button("🔄 Refresh Now"):
                with st.spinner("Polling…"):
                    _do_poll()
                st.rerun()
        with cb:
            if status not in ("ended", "canceled", "expired"):
                if st.button("⛔ Cancel Batch"):
                    try:
                        cancel_batch(st.session_state.api_key, st.session_state.batch_id)
                        st.session_state.batch_status = "canceling"
                        st.session_state.auto_refresh = False
                        save_state()
                        st.rerun()
                    except Exception as e:
                        st.error(f"Cancel failed: {e}")

        if status == "in_progress":
            auto = st.toggle("Auto-refresh every 30s", value=st.session_state.auto_refresh)
            st.session_state.auto_refresh = auto
            if auto:
                elapsed   = time.time() - st.session_state.last_poll_time
                remaining = max(0, POLL_INTERVAL - elapsed)
                st.caption(f"Next refresh in {int(remaining)}s")
                if elapsed >= POLL_INTERVAL:
                    _do_poll()
                    st.rerun()
                else:
                    time.sleep(1)
                    st.rerun()

        if status == "ended":
            st.success("Batch complete!")
            if st.button("📥 Fetch Results", type="primary"):
                with st.spinner("Downloading results…"):
                    try:
                        results = fetch_results(
                            st.session_state.api_key,
                            st.session_state.batch_id,
                            st.session_state.scanned_files,
                        )
                        st.session_state.results = results
                        save_state()
                        st.success(f"Fetched {len(results)} results.")
                        st.rerun()
                    except Exception as e:
                        st.error(f"Failed: {e}")

# ─────────────────────────────────────────────
# Render: Results
# ─────────────────────────────────────────────

def render_results():
    with st.container(border=True):
        _sec("7", "Results")
        results = st.session_state.results
        if not results:
            st.markdown(
                '<p style="color:var(--text-3);font-size:0.875rem;margin:0;">'
                'Results will appear here after fetching.</p>',
                unsafe_allow_html=True,
            )
            return

        succeeded = [r for r in results if r["status"] == "succeeded"]
        errored   = [r for r in results if r["status"] != "succeeded"]
        m1, m2 = st.columns(2)
        m1.metric("Succeeded", len(succeeded))
        m2.metric("Failed",    len(errored))

        st.divider()

        f_col, s_col = st.columns([1, 2])
        with f_col:
            filter_status = st.selectbox("Filter", ["All", "Succeeded", "Failed"])
        with s_col:
            search_query = st.text_input("Search", placeholder="filename or content…")

        filtered = results
        if filter_status == "Succeeded":
            filtered = succeeded
        elif filter_status == "Failed":
            filtered = errored
        if search_query:
            q = search_query.lower()
            filtered = [
                r for r in filtered
                if q in r.get("name", "").lower() or q in (r.get("output") or "").lower()
            ]

        st.caption(f"Showing {len(filtered)} of {len(results)}")

        for r in filtered:
            icon = "✅" if r["status"] == "succeeded" else "❌"
            with st.expander(f"{icon}  {r['name']}  ·  {r['type']}"):
                if r["status"] == "succeeded":
                    st.markdown(r["output"])
                else:
                    st.error(f"{r['status']}  {r.get('error', '')}")

        st.divider()

        dl1, dl2 = st.columns(2)
        with dl1:
            st.download_button(
                "⬇ Download CSV",
                data=export_csv(results),
                file_name=f"results_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                mime="text/csv",
            )
        with dl2:
            st.download_button(
                "⬇ Download JSON",
                data=export_json(results),
                file_name=f"results_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json",
                mime="application/json",
            )

        st.divider()
        st.markdown("**Context Map**")
        st.caption("Generate a single organised overview — themes, patterns, and suggested groupings.")
        if not st.session_state.api_key:
            st.warning("API key required.")
        elif not succeeded:
            st.info("No successful results to map.")
        else:
            if st.button("🗺 Create Context Map", type="primary"):
                with st.spinner("Generating context map…"):
                    try:
                        context_map = create_context_map(
                            st.session_state.api_key,
                            st.session_state.model,
                            results,
                        )
                        st.session_state.context_map = context_map
                        save_state()
                    except anthropic.AuthenticationError:
                        st.error("Invalid API key.")
                    except Exception as e:
                        st.error(f"Failed: {e}")
        if st.session_state.context_map:
            st.markdown(st.session_state.context_map)
            st.download_button(
                "⬇ Download Context Map (.md)",
                data=st.session_state.context_map,
                file_name=f"context_map_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md",
                mime="text/markdown",
            )

# ─────────────────────────────────────────────
# Custom Styling
# ─────────────────────────────────────────────

def inject_custom_css():
    st.markdown("""
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Syne:wght@500;600;700;800&family=Outfit:wght@300;400;500;600&family=JetBrains+Mono:wght@400;500&display=swap');

    :root {
        --bg:          #0d0f14;
        --surface:     #13161d;
        --card:        #191c25;
        --border:      #252830;
        --accent:      #e8a435;
        --accent-dim:  rgba(232,164,53,0.10);
        --accent-mid:  rgba(232,164,53,0.25);
        --text:        #dddde8;
        --text-2:      #888899;
        --text-3:      #4a4a5a;
        --font-d:      'Syne', system-ui, sans-serif;
        --font-b:      'Outfit', system-ui, sans-serif;
        --font-m:      'JetBrains Mono', monospace;
        --r:           12px;
        --shadow:      0 1px 3px rgba(0,0,0,0.3), 0 4px 14px rgba(0,0,0,0.25);
    }

    /* ── Hide Streamlit chrome ── */
    header[data-testid="stHeader"], [data-testid="stToolbar"],
    [data-testid="stDecoration"], #MainMenu, footer { display: none !important; }

    /* ── Shell ── */
    .stApp { background: var(--bg) !important; font-family: var(--font-b); color: var(--text); }
    .block-container { padding: 0 2.5rem 5rem !important; max-width: 1300px !important; margin: 0 auto; }

    /* ── App header ── */
    .app-header {
        display: flex; align-items: center; justify-content: space-between;
        padding: 1.75rem 0 1.5rem; border-bottom: 1px solid var(--border);
        margin-bottom: 1.75rem;
    }
    .app-name {
        font-family: var(--font-d); font-size: 1.25rem; font-weight: 800;
        color: var(--text); letter-spacing: -0.025em;
    }
    .app-tag {
        font-family: var(--font-m); font-size: 0.58rem;
        color: var(--accent); background: var(--accent-dim);
        border: 1px solid var(--accent-mid); border-radius: 99px;
        padding: 2px 9px; letter-spacing: 0.06em; margin-left: 10px;
        vertical-align: middle; text-transform: uppercase;
    }
    .api-status { font-family: var(--font-b); font-size: 0.8rem; color: var(--text-2); }
    .status-dot {
        display: inline-block; width: 7px; height: 7px; border-radius: 50%;
        margin-right: 5px; vertical-align: middle;
    }
    .status-dot.on  { background: #22c55e; box-shadow: 0 0 0 2.5px rgba(34,197,94,0.2); }
    .status-dot.off { background: #f87171; box-shadow: 0 0 0 2.5px rgba(248,113,113,0.2); }
    .model-chip {
        font-family: var(--font-m); font-size: 0.68rem; color: var(--text-2);
        background: var(--surface); border: 1px solid var(--border);
        border-radius: 6px; padding: 3px 9px;
    }

    /* ── Section heading ── */
    .sec-head { display: flex; align-items: center; gap: 9px; margin-bottom: 1.1rem; }
    .sec-num {
        font-family: var(--font-m); font-size: 0.6rem; font-weight: 500;
        color: var(--accent); background: var(--accent-dim);
        width: 20px; height: 20px; border-radius: 50%;
        display: inline-flex; align-items: center; justify-content: center;
        border: 1px solid var(--accent-mid); flex-shrink: 0;
    }
    .sec-title {
        font-family: var(--font-d); font-size: 0.875rem; font-weight: 700;
        color: var(--text); letter-spacing: -0.01em;
    }

    /* ── Cards ── */
    [data-testid="stVerticalBlockBorderWrapper"] > div {
        background: var(--card) !important;
        border: 1px solid var(--border) !important;
        border-radius: var(--r) !important;
        box-shadow: var(--shadow) !important;
        margin-bottom: 1rem !important;
    }
    /* Nested cards: slightly tinted, no extra shadow */
    [data-testid="stVerticalBlockBorderWrapper"] [data-testid="stVerticalBlockBorderWrapper"] > div {
        background: var(--surface) !important;
        box-shadow: none !important;
    }

    /* ── Typography ── */
    h1,h2,h3,h4 { font-family: var(--font-d) !important; color: var(--text) !important; }
    code {
        font-family: var(--font-m) !important; background: var(--surface) !important;
        color: var(--accent) !important; border-radius: 4px;
        padding: 1px 5px; font-size: 0.82em; border: 1px solid var(--border) !important;
    }
    label {
        font-family: var(--font-b) !important; font-size: 0.82rem !important;
        color: var(--text-2) !important; font-weight: 500 !important;
    }

    /* ── Buttons ── */
    .stButton > button, .stDownloadButton > button {
        font-family: var(--font-b) !important; font-weight: 500 !important;
        font-size: 0.875rem !important; border-radius: 8px !important;
        border: 1px solid var(--border) !important;
        background: var(--card) !important; color: var(--text) !important;
        transition: all 0.15s !important; padding: 6px 18px !important;
        box-shadow: 0 1px 2px rgba(0,0,0,0.05) !important;
    }
    .stButton > button:hover, .stDownloadButton > button:hover {
        border-color: var(--accent) !important; color: var(--accent) !important;
        background: var(--accent-dim) !important;
    }
    .stButton > button[kind="primary"] {
        background: var(--accent) !important; color: #fff !important;
        border-color: var(--accent) !important; font-weight: 600 !important;
    }
    .stButton > button[kind="primary"]:hover {
        background: #155844 !important; border-color: #155844 !important;
    }

    /* ── Inputs ── */
    .stTextInput > div > div > input,
    .stTextArea > div > div > textarea,
    .stNumberInput > div > div > input {
        background: var(--surface) !important; border: 1px solid var(--border) !important;
        color: var(--text) !important; font-family: var(--font-b) !important;
        border-radius: 8px !important; font-size: 0.9rem !important;
        transition: border-color 0.15s, box-shadow 0.15s !important;
    }
    .stTextInput > div > div > input[type="password"] {
        font-family: var(--font-m) !important; letter-spacing: 0.1em;
    }
    .stTextInput > div > div > input:focus,
    .stTextArea > div > div > textarea:focus,
    .stNumberInput > div > div > input:focus {
        border-color: var(--accent) !important;
        box-shadow: 0 0 0 3px var(--accent-dim) !important;
    }

    /* ── Select ── */
    .stSelectbox > div > div {
        background: var(--surface) !important; border-color: var(--border) !important;
        border-radius: 8px !important; color: var(--text) !important;
        font-family: var(--font-b) !important;
    }

    /* ── Checkbox ── */
    .stCheckbox label {
        color: var(--text) !important; font-family: var(--font-b) !important;
        font-size: 0.875rem !important;
    }

    /* ── Metrics ── */
    [data-testid="stMetric"] {
        background: var(--surface); border: 1px solid var(--border);
        border-radius: 8px; padding: 0.75rem 1rem;
    }
    [data-testid="stMetricLabel"] > div {
        font-family: var(--font-b) !important; font-size: 0.68rem !important;
        text-transform: uppercase; letter-spacing: 0.08em;
        color: var(--text-3) !important; font-weight: 600 !important;
    }
    [data-testid="stMetricValue"] > div {
        font-family: var(--font-d) !important; font-size: 1.5rem !important;
        font-weight: 700 !important; color: var(--text) !important;
    }

    /* ── Progress bar ── */
    .stProgress > div > div { background: var(--border) !important; border-radius: 99px !important; height: 6px !important; }
    .stProgress > div > div > div > div { background: var(--accent) !important; border-radius: 99px !important; }

    /* ── Alerts ── */
    [data-testid="stNotification"], .stAlert > div {
        border-radius: 8px !important; border-left-width: 3px !important;
        font-family: var(--font-b) !important; font-size: 0.875rem !important;
    }

    /* ── Expander ── */
    .stExpander {
        border: 1px solid var(--border) !important; border-radius: 8px !important;
        overflow: hidden; margin-bottom: 0.4rem !important;
    }
    .stExpander > details > summary {
        font-family: var(--font-b) !important; font-weight: 500 !important;
        font-size: 0.875rem !important; background: var(--surface) !important;
        padding: 0.6rem 1rem !important;
    }
    .stExpander > details[open] > div {
        background: var(--card) !important;
        border-top: 1px solid var(--border) !important;
    }

    /* ── Caption / muted text ── */
    .stCaption, [data-testid="stCaptionContainer"] p {
        color: var(--text-3) !important; font-family: var(--font-b) !important;
        font-size: 0.78rem !important;
    }

    /* ── Divider ── */
    hr { border-color: var(--border) !important; margin: 1.25rem 0; }

    /* ── Toggle ── */
    .stToggle label {
        font-family: var(--font-b) !important; color: var(--text-2) !important;
        font-size: 0.875rem !important;
    }

    /* ── Scrollbar ── */
    ::-webkit-scrollbar { width: 5px; height: 5px; }
    ::-webkit-scrollbar-track { background: transparent; }
    ::-webkit-scrollbar-thumb { background: var(--border); border-radius: 99px; }

    /* ── Spinner ── */
    [data-testid="stSpinner"] > div { border-top-color: var(--accent) !important; }

    /* ── Column padding ── */
    [data-testid="column"] { padding: 0 0.4rem; }
    [data-testid="column"]:first-child { padding-left: 0; }
    [data-testid="column"]:last-child  { padding-right: 0; }

    </style>
    """, unsafe_allow_html=True)

# ─────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────

def main():
    st.set_page_config(
        page_title="Batch Document Processor",
        page_icon="📚",
        layout="wide",
        initial_sidebar_state="collapsed",
    )

    inject_custom_css()
    init_session_state()
    load_dotenv(ENV_FILE, override=False)
    if not st.session_state.api_key:
        env_key = os.getenv("ANTHROPIC_API_KEY", "")
        if env_key:
            st.session_state.api_key = env_key

    if "state_loaded" not in st.session_state:
        load_state()
        st.session_state["state_loaded"] = True

    os.makedirs(RESULTS_DIR, exist_ok=True)

    render_header()
    render_settings()

    left_col, right_col = st.columns([1, 1], gap="large")
    with left_col:
        render_configure()
    with right_col:
        render_scan_output()

    render_prompt()
    render_progress()
    render_results()


if __name__ == "__main__":
    main()

