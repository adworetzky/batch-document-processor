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
TEMPLATES_FILE = "job_templates.json"
ENV_FILE = ".env"
RESULTS_DIR = "results"

TEXT_EXTENSIONS = {".txt", ".md", ".rtf", ".doc", ".docx", ".pdf"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
MAX_FILE_SIZE = 5 * 1024 * 1024  # 5 MB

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
        "active_template": None,
        "auto_refresh": False,
        "cost_estimate": None,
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
# Templates
# ─────────────────────────────────────────────

def load_templates() -> list:
    try:
        with open(TEMPLATES_FILE) as f:
            data = json.load(f)
        return data.get("templates", [])
    except Exception:
        return []


def save_templates(templates: list):
    try:
        with open(TEMPLATES_FILE, "w") as f:
            json.dump({"templates": templates}, f, indent=2)
    except Exception as e:
        st.error(f"Could not save templates: {e}")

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

def scan_folder(path: str, include_text: bool, include_images: bool) -> list:
    """Walk folder, collect files by extension, skip >5MB."""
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

            if size > MAX_FILE_SIZE:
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
# Tab: Setup
# ─────────────────────────────────────────────

def tab_setup():
    st.header("Setup")
    st.write("Configure your Anthropic API key and default model.")

    # API Key
    st.subheader("API Key")
    st.markdown(
        "Get your API key at [console.anthropic.com](https://console.anthropic.com) → API Keys"
    )

    saved_key = ""
    load_dotenv(ENV_FILE, override=False)
    saved_key = os.getenv("ANTHROPIC_API_KEY", "")

    api_key = st.text_input(
        "Anthropic API Key",
        value=st.session_state.api_key or saved_key,
        type="password",
        placeholder="sk-ant-...",
        help="Your key is saved locally in a .env file — never sent anywhere except Anthropic.",
    )

    col1, col2 = st.columns([1, 4])
    with col1:
        if st.button("Save Key", type="primary"):
            if api_key.startswith("sk-ant-") or api_key.startswith("sk-"):
                st.session_state.api_key = api_key
                with open(ENV_FILE, "w") as f:
                    f.write(f"ANTHROPIC_API_KEY={api_key}\n")
                st.success("API key saved!")
            else:
                st.error("That doesn't look like a valid Anthropic API key (should start with sk-ant-).")

    if st.session_state.api_key or saved_key:
        if not st.session_state.api_key:
            st.session_state.api_key = saved_key
        st.success("API key loaded.")

    st.divider()

    # Model selector
    st.subheader("Default Model")
    model_choice = st.selectbox(
        "Model",
        options=MODEL_OPTIONS,
        format_func=lambda m: MODEL_LABELS.get(m, m),
        index=MODEL_OPTIONS.index(st.session_state.model) if st.session_state.model in MODEL_OPTIONS else 0,
    )
    st.session_state.model = model_choice

    st.divider()

    # Pricing table
    st.subheader("Model Pricing (Batch API — 50% discount applied)")
    pricing_data = {
        "Model": ["Haiku", "Sonnet", "Opus"],
        "Input / 1M tokens": ["$0.40", "$1.50", "$7.50"],
        "Output / 1M tokens": ["$2.00", "$7.50", "$37.50"],
        "Best for": ["Quick summaries, descriptions", "Balanced quality/cost", "Complex analysis"],
    }
    st.table(pricing_data)
    st.caption("Standard (non-batch) prices are 2× higher. Batch API saves 50% on input tokens.")

# ─────────────────────────────────────────────
# Tab: Job Templates
# ─────────────────────────────────────────────

def tab_templates():
    st.header("Job Templates")
    st.write("Save and reuse prompt configurations for different task types.")

    templates = load_templates()
    template_names = [t["name"] for t in templates]

    st.subheader("Load a Template")
    if templates:
        selected_name = st.selectbox(
            "Select template",
            options=["— choose —"] + template_names,
            key="template_selector",
        )

        col1, col2 = st.columns([1, 1])
        with col1:
            if st.button("Load Template", disabled=(selected_name == "— choose —")):
                tmpl = next((t for t in templates if t["name"] == selected_name), None)
                if tmpl:
                    st.session_state.prompt = tmpl.get("prompt", "")
                    if tmpl.get("model") in MODEL_OPTIONS:
                        st.session_state.model = tmpl["model"]
                    st.session_state.include_text = tmpl.get("include_text", True)
                    st.session_state.include_images = tmpl.get("include_images", False)
                    st.session_state.active_template = tmpl["name"]
                    st.success(f"Loaded: {tmpl['name']}")
                    st.rerun()

        with col2:
            if st.button("Delete Template", disabled=(selected_name == "— choose —")):
                templates = [t for t in templates if t["name"] != selected_name]
                save_templates(templates)
                if st.session_state.active_template == selected_name:
                    st.session_state.active_template = None
                st.success(f"Deleted: {selected_name}")
                st.rerun()
    else:
        st.info("No templates saved yet. Add one below.")

    # Show active template
    if st.session_state.active_template:
        st.info(f"Active template: **{st.session_state.active_template}**")

    st.divider()

    # Preview all templates
    if templates:
        st.subheader("All Templates")
        for tmpl in templates:
            with st.expander(tmpl["name"]):
                st.markdown(f"**Model:** {MODEL_LABELS.get(tmpl.get('model',''), tmpl.get('model',''))}")
                st.markdown(
                    f"**Files:** {'Text' if tmpl.get('include_text') else ''}"
                    f"{'  +  ' if tmpl.get('include_text') and tmpl.get('include_images') else ''}"
                    f"{'Images' if tmpl.get('include_images') else ''}"
                )
                st.markdown(f"**Prompt:**\n> {tmpl.get('prompt','')}")

    st.divider()

    # Save new template
    st.subheader("Save Current Settings as Template")
    new_name = st.text_input("Template name", placeholder="e.g. Analyze Poem")
    if st.button("Save Template", type="primary"):
        if not new_name.strip():
            st.error("Please enter a template name.")
        elif new_name.strip() in template_names:
            st.error(f"A template named '{new_name.strip()}' already exists. Choose a different name.")
        elif not st.session_state.prompt.strip():
            st.error("No prompt set. Go to the Process tab and write a prompt first.")
        else:
            new_tmpl = {
                "name": new_name.strip(),
                "prompt": st.session_state.prompt,
                "model": st.session_state.model,
                "include_text": st.session_state.include_text,
                "include_images": st.session_state.include_images,
            }
            templates.append(new_tmpl)
            save_templates(templates)
            st.session_state.active_template = new_tmpl["name"]
            st.success(f"Saved template: {new_name.strip()}")
            st.rerun()

# ─────────────────────────────────────────────
# Tab: Process
# ─────────────────────────────────────────────

def tab_process():
    st.header("Process Files")

    if not st.session_state.api_key:
        st.warning("Please enter your API key in the **Setup** tab first.")
        return

    # Folder picker
    st.subheader("1. Select Folder")
    col1, col2 = st.columns([1, 3])
    with col1:
        if st.button("📁 Browse for Folder"):
            path = browse_for_folder()
            if path:
                st.session_state.folder_path = path
                st.session_state.scanned_files = []
                st.session_state.cost_estimate = None
                st.rerun()
            else:
                st.info("Folder picker unavailable — paste the path in the box.")
    with col2:
        folder_path = st.text_input(
            "Or paste folder path directly",
            value=st.session_state.get("folder_path", ""),
            placeholder="/Users/yourname/Documents/Writings",
            label_visibility="collapsed",
        )
        if folder_path != st.session_state.folder_path:
            st.session_state.folder_path = folder_path
            st.session_state.scanned_files = []
            st.session_state.cost_estimate = None

    # File type options
    st.subheader("2. File Types")
    col_a, col_b = st.columns(2)
    with col_a:
        include_text = st.checkbox(
            "Include text files (.txt, .md, .doc, .pdf, .rtf)",
            value=st.session_state.include_text,
        )
        st.session_state.include_text = include_text
    with col_b:
        include_images = st.checkbox(
            "Include images (.jpg, .png, .gif, .webp)",
            value=st.session_state.include_images,
        )
        st.session_state.include_images = include_images

    # Scan button
    st.subheader("3. Scan Folder")
    if st.button("Scan Folder", type="secondary"):
        if not st.session_state.folder_path:
            st.error("Please select or enter a folder path.")
        elif not os.path.isdir(st.session_state.folder_path):
            st.error("Folder not found. Please check the path.")
        elif not include_text and not include_images:
            st.error("Select at least one file type to include.")
        else:
            with st.spinner("Scanning..."):
                files, skipped = scan_folder(
                    st.session_state.folder_path, include_text, include_images
                )
                st.session_state.scanned_files = files
                st.session_state.cost_estimate = estimate_cost(files, st.session_state.model)
            if skipped:
                st.warning(f"{skipped} file(s) were skipped (unreadable or larger than 5 MB).")
            if not files:
                st.info("No matching files found in that folder.")

    # File metrics
    files = st.session_state.scanned_files
    if files:
        text_count = sum(1 for f in files if f["type"] == "text")
        image_count = sum(1 for f in files if f["type"] == "image")
        total_mb = sum(f["size_bytes"] for f in files) / (1024 * 1024)

        m1, m2, m3 = st.columns(3)
        m1.metric("Text Files", text_count)
        m2.metric("Image Files", image_count)
        m3.metric("Total Size", f"{total_mb:.1f} MB")

        # File preview
        with st.expander(f"Preview first 10 files ({len(files)} total)"):
            for f in files[:10]:
                icon = "📄" if f["type"] == "text" else "🖼️"
                size_kb = f["size_bytes"] / 1024
                st.write(f"{icon} `{f['rel_path']}` — {size_kb:.1f} KB")

    # Cost estimate
    est = st.session_state.cost_estimate
    if est:
        st.divider()
        st.subheader("💰 Estimated Cost")
        with st.container(border=True):
            c1, c2 = st.columns([3, 1])
            with c1:
                st.write(f"~{est['input_tokens']:,} input tokens")
            with c2:
                st.write(f"~${est['input_cost']:.2f}")
            c1b, c2b = st.columns([3, 1])
            with c1b:
                st.write(f"~{est['output_tokens']:,} output tokens")
            with c2b:
                st.write(f"~${est['output_cost']:.2f}")
            st.markdown("---")
            ct1, ct2 = st.columns([3, 1])
            with ct1:
                st.markdown("**Total estimate**")
            with ct2:
                st.markdown(f"**~${est['total_cost']:.2f}**")
            st.caption(
                "50% batch discount already applied to input. "
                "Images estimated at ~1,000 tokens each. Actual cost may vary."
            )

        if sum(f["size_bytes"] for f in files) > 200 * 1024 * 1024:
            st.warning("Warning: Total payload may exceed 200 MB. Consider processing in smaller batches.")

    st.divider()

    # Prompt
    st.subheader("4. Prompt")
    if st.session_state.active_template:
        st.caption(f"Using template: **{st.session_state.active_template}**")

    prompt = st.text_area(
        "Prompt to send with each file",
        value=st.session_state.prompt,
        height=120,
        placeholder="e.g. Please provide a brief summary of this document.",
        help="This prompt is sent along with each file. Load a template in the Job Templates tab for quick setup.",
    )
    st.session_state.prompt = prompt

    st.divider()

    # Submit
    st.subheader("5. Start Batch")
    can_submit = bool(files) and bool(prompt.strip()) and bool(st.session_state.api_key)

    if st.session_state.batch_id:
        st.info(f"A batch is already running (ID: `{st.session_state.batch_id}`). Check the **Progress** tab.")
        if st.button("Clear & Start New Batch"):
            clear_state()
            st.rerun()
    else:
        if st.button("🚀 Start Batch Processing", type="primary", disabled=not can_submit):
            if not can_submit:
                st.error("Make sure you have scanned files and entered a prompt.")
            else:
                with st.spinner("Submitting batch to Claude..."):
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
                        st.info("Switch to the **Progress** tab to monitor.")
                    except anthropic.AuthenticationError:
                        st.error("Invalid API key. Please check the Setup tab.")
                    except Exception as e:
                        st.error(f"Submission failed: {e}")

# ─────────────────────────────────────────────
# Tab: Progress
# ─────────────────────────────────────────────

def tab_progress():
    st.header("Batch Progress")

    if not st.session_state.batch_id:
        st.info("No active batch. Go to the **Process** tab to start one.")
        return

    if not st.session_state.api_key:
        st.warning("API key missing. Please enter it in the **Setup** tab.")
        return

    # Batch info
    st.markdown(f"**Batch ID:** `{st.session_state.batch_id}`")

    status = st.session_state.batch_status or "unknown"
    status_colors = {
        "in_progress": "🟡",
        "ended": "🟢",
        "canceling": "🔴",
        "canceled": "⚫",
        "expired": "🟠",
    }
    icon = status_colors.get(status, "⚪")
    st.markdown(f"**Status:** {icon} {status.replace('_', ' ').title()}")

    # Metrics
    counts = st.session_state.batch_counts
    if counts:
        total = sum(counts.values())
        done = counts.get("succeeded", 0) + counts.get("errored", 0) + counts.get("canceled", 0) + counts.get("expired", 0)
        progress = done / total if total else 0

        col1, col2, col3, col4, col5 = st.columns(5)
        col1.metric("Processing", counts.get("processing", "—"))
        col2.metric("Succeeded", counts.get("succeeded", "—"))
        col3.metric("Errored", counts.get("errored", "—"))
        col4.metric("Canceled", counts.get("canceled", "—"))
        col5.metric("Expired", counts.get("expired", "—"))

        st.progress(progress)
        st.caption(f"{done} / {total} requests completed")

    # Controls
    col_a, col_b = st.columns(2)
    with col_a:
        if st.button("🔄 Check Status Now"):
            with st.spinner("Polling..."):
                _do_poll()
            st.rerun()

    with col_b:
        if status not in ("ended", "canceled", "expired"):
            if st.button("⛔ Cancel Batch"):
                try:
                    cancel_batch(st.session_state.api_key, st.session_state.batch_id)
                    st.session_state.batch_status = "canceling"
                    st.session_state.auto_refresh = False
                    save_state()
                    st.success("Cancellation requested.")
                    st.rerun()
                except Exception as e:
                    st.error(f"Cancel failed: {e}")

    # Auto-refresh
    if status == "in_progress":
        auto = st.toggle("Auto-refresh every 30s", value=st.session_state.auto_refresh)
        st.session_state.auto_refresh = auto

        if auto:
            elapsed = time.time() - st.session_state.last_poll_time
            remaining = max(0, POLL_INTERVAL - elapsed)
            st.caption(f"Next poll in {int(remaining)}s")

            if elapsed >= POLL_INTERVAL:
                _do_poll()
                st.rerun()
            else:
                time.sleep(1)
                st.rerun()

    # Fetch results
    if status == "ended":
        st.divider()
        st.success("Batch complete! Fetch your results below.")
        if st.button("📥 Fetch All Results", type="primary"):
            with st.spinner("Downloading results..."):
                try:
                    results = fetch_results(
                        st.session_state.api_key,
                        st.session_state.batch_id,
                        st.session_state.scanned_files,
                    )
                    st.session_state.results = results
                    save_state()
                    st.success(f"Fetched {len(results)} results. Go to the **Results** tab.")
                except Exception as e:
                    st.error(f"Failed to fetch results: {e}")

# ─────────────────────────────────────────────
# Tab: Results
# ─────────────────────────────────────────────

def tab_results():
    st.header("Results")

    results = st.session_state.results
    if not results:
        st.info("No results yet. Complete a batch and fetch results from the **Progress** tab.")
        return

    # Summary
    succeeded = [r for r in results if r["status"] == "succeeded"]
    errored = [r for r in results if r["status"] != "succeeded"]

    col1, col2 = st.columns(2)
    col1.metric("Succeeded", len(succeeded))
    col2.metric("Failed", len(errored))

    # Filter + search
    st.divider()
    col_filter, col_search = st.columns([1, 2])
    with col_filter:
        filter_status = st.selectbox("Filter", ["All", "Succeeded", "Failed"])
    with col_search:
        search_query = st.text_input("Search by filename or content", placeholder="Type to filter...")

    filtered = results
    if filter_status == "Succeeded":
        filtered = [r for r in results if r["status"] == "succeeded"]
    elif filter_status == "Failed":
        filtered = [r for r in results if r["status"] != "succeeded"]

    if search_query:
        q = search_query.lower()
        filtered = [
            r for r in filtered
            if q in r.get("name", "").lower()
            or q in (r.get("output") or "").lower()
        ]

    st.caption(f"Showing {len(filtered)} of {len(results)} results")

    # Result cards
    for r in filtered:
        icon = "✅" if r["status"] == "succeeded" else "❌"
        with st.expander(f"{icon} {r['name']}  ({r['type']})"):
            if r["status"] == "succeeded":
                st.markdown(r["output"])
            else:
                st.error(f"Status: {r['status']}\n{r.get('error', '')}")

    st.divider()

    # Downloads
    st.subheader("Download Results")
    col_csv, col_json = st.columns(2)
    with col_csv:
        csv_data = export_csv(results)
        st.download_button(
            "⬇️ Download CSV",
            data=csv_data,
            file_name=f"results_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            mime="text/csv",
        )
    with col_json:
        json_data = export_json(results)
        st.download_button(
            "⬇️ Download JSON",
            data=json_data,
            file_name=f"results_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json",
            mime="application/json",
        )

    st.divider()

    # Context Map
    st.subheader("Context Map")
    st.write(
        "Generate a single organized overview of your entire collection — "
        "themes, patterns, and suggested groupings."
    )

    if not st.session_state.api_key:
        st.warning("API key required. Check the Setup tab.")
    elif len(succeeded) == 0:
        st.info("No successful results to build a context map from.")
    else:
        if st.button("🗺️ Create Context Map", type="primary"):
            with st.spinner("Generating context map (this may take a moment)..."):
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
                    st.error(f"Context map failed: {e}")

    if st.session_state.context_map:
        st.markdown(st.session_state.context_map)
        st.download_button(
            "⬇️ Download Context Map (.md)",
            data=st.session_state.context_map,
            file_name=f"context_map_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md",
            mime="text/markdown",
        )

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

    st.title("📚 Batch Document Processor")
    st.caption("Process documents and images through Claude AI — 50% cost savings with the Batch API.")

    # Bootstrap
    init_session_state()
    load_dotenv(ENV_FILE, override=False)
    if not st.session_state.api_key:
        env_key = os.getenv("ANTHROPIC_API_KEY", "")
        if env_key:
            st.session_state.api_key = env_key

    # Recover state from disk on first load
    if "state_loaded" not in st.session_state:
        load_state()
        st.session_state["state_loaded"] = True

    # Create results dir
    os.makedirs(RESULTS_DIR, exist_ok=True)

    # Navigation
    tab1, tab2, tab3, tab4, tab5 = st.tabs([
        "⚙️ Setup",
        "📋 Job Templates",
        "📂 Process",
        "📊 Progress",
        "📄 Results",
    ])

    with tab1:
        tab_setup()
    with tab2:
        tab_templates()
    with tab3:
        tab_process()
    with tab4:
        tab_progress()
    with tab5:
        tab_results()


if __name__ == "__main__":
    main()
