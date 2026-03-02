# Batch Document Processor

Process hundreds of documents and images through Claude AI — at 50% cost savings using the Batch API.

---

## What does this do?

You point it at a folder of files (documents, photos, scans), write a prompt ("summarise this", "describe what's in this image", etc.), and it sends everything to Claude AI in one go. Results come back as a searchable list you can export to a spreadsheet.

Perfect for things like:
- Summarising a folder full of old letters or documents
- Describing or tagging a large photo collection
- Extracting key information from a set of PDFs

---

## Before you start

You need two things:

1. **Python** (free — instructions below)
2. **An Anthropic API key** (you pay per use, no subscription)

---

## Step 1 — Install Python

### Mac

1. Open **Terminal** (search "Terminal" in Spotlight with `⌘ Space`)
2. Paste this and press Enter — it installs Homebrew (a package manager) then Python:
   ```
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
   ```
3. Once that finishes, paste this and press Enter:
   ```
   brew install python
   ```
4. Close Terminal — you're done with it

> **Already have Python?** Skip to Step 2. If you're not sure, open Terminal and type `python3 --version`. If you see a version number, you have it.

---

### Windows

1. Go to **https://www.python.org/downloads/** and click the big yellow "Download Python" button
2. Run the installer
3. **Important:** on the first screen, tick the box that says **"Add Python to PATH"** before clicking Install

   ![Add Python to PATH checkbox — tick this!]

4. Click **Install Now** and wait for it to finish
5. Close the installer

> **Already have Python?** Skip to Step 2. Open Command Prompt (search "cmd") and type `python --version`. If you see a version number, you have it.

---

## Step 2 — Get an API key

1. Go to **https://console.anthropic.com** and create a free account
2. Once logged in, go to **API Keys** in the left sidebar
3. Click **Create Key**, give it a name (e.g. "Batch Processor"), and copy the key
4. Keep this key somewhere safe — you'll paste it into the app in a moment

> **About costs:** You pay for what you use, charged to a credit card. There's no monthly subscription. Processing 1,000 short documents with the cheapest model (Haiku) typically costs under $1. The app shows you a cost estimate before you commit to anything.

---

## Step 3 — Launch the app

### Mac

1. Open the folder containing these files in Finder
2. Double-click **`install_and_run_mac.command`**

   > **If Mac says it "can't be opened":** Right-click the file → Open → Open anyway. You only need to do this once.

3. A black Terminal window will appear — leave it open. Your browser will open the app automatically.

---

### Windows

1. Open the folder containing these files
2. Double-click **`install_and_run_windows.bat`**

   > **If Windows Defender shows a warning:** Click "More info" → "Run anyway". This is a standard script, not a virus.

3. A black Command Prompt window will appear — leave it open. Your browser will open the app automatically.

   > **If nothing happens / you see an error:** Python may not be on PATH. Uninstall Python and reinstall it, making sure to tick "Add Python to PATH" this time.

---

## Step 4 — Set up the app (first time only)

1. At the top of the page, paste your API key into the "Anthropic API Key" box and click **Save**
2. Choose a model from the dropdown next to it:
   - **Haiku** — fastest and cheapest. Good for simple tasks like summaries
   - **Sonnet** — smarter, better for nuanced work. Costs a bit more
   - **Opus** — most capable. Use for complex analysis

Your key is saved locally on your computer. You won't need to enter it again.

---

## Step 5 — Process your files

Everything is on one page — scroll down to work through each step:

1. Click **Browse** to select your folder
2. Tick what file types to include, set a max file size if needed
3. Click **Scan Folder** — it shows you how many files were found and an estimated cost
4. In the **Prompt** box, type what you want Claude to do with each file

   For example:
   - `Please write a short summary of this document.`
   - `Describe what is happening in this image in 2–3 sentences.`
   - `Extract any names, dates, and places mentioned in this text.`

5. Review the cost estimate, then click **Start Batch**

---

## Step 6 — Wait for results

1. The **Progress** section (below the prompt) shows live status — it refreshes every 30 seconds automatically
2. When it says "Complete", click **Fetch Results**
3. The **Results** section appears below — browse, filter, and search your results
4. Use **Download CSV** to open everything in Excel or Numbers

---

## Tips

- **Start small** — try a folder with 5–10 files first to check the results are what you expect before running thousands
- **Haiku is fine for most things** — it's 5× cheaper than Sonnet and usually good enough for summaries and descriptions
- **The app remembers your batch** — if you close the browser or restart your computer mid-batch, open the app again and click the Progress tab. It picks up where it left off
- **Context Map** (in the Results tab) — generates a single organised summary of your entire collection, useful for getting an overview

---

## Supported file types

| Type | Extensions |
|------|-----------|
| Documents | `.txt` `.md` `.rtf` `.doc` `.docx` `.pdf` |
| Images | `.jpg` `.jpeg` `.png` `.gif` `.webp` |

---

## Pricing (batch rates, 50% off standard)

| Model | Per 1M input tokens | Per 1M output tokens |
|-------|--------------------|--------------------|
| Haiku | $0.40 | $2.00 |
| Sonnet | $1.50 | $7.50 |
| Opus | $7.50 | $37.50 |

A "token" is roughly 4 characters of text. A typical page of text is about 500 tokens. For images, cost depends on image dimensions, not file size.

---

## Troubleshooting

**The app won't open / browser doesn't appear**
- Make sure the black Terminal/Command Prompt window is still open — closing it stops the app
- Try opening your browser and going to **http://localhost:8501** manually

**"Python not found" error on Windows**
- Reinstall Python from python.org, making sure to tick "Add Python to PATH"

**Files aren't being found**
- Check the file type is supported (see table above)
- Check the file size — very large files are skipped by default (adjustable in the Process tab)

**"Invalid API key" error**
- Go back to https://console.anthropic.com, create a new key, and paste it into the API Key box at the top of the page

**The batch failed / results look wrong**
- Try with a smaller folder first and check your prompt is clear
- Very large text files (over ~1 MB) can fail — Claude has a limit on how much text it can read at once

---

## Stopping the app

Close the black Terminal or Command Prompt window. The browser tab will stop working, but your results are saved and will reappear next time you launch.
