#!/bin/bash
# Batch Document Processor — Mac installer + launcher
# Double-click this file to install (first time) and launch the app.
#
# FIRST TIME ONLY: If macOS says "cannot be opened", run this once in Terminal:
#   chmod +x install_and_run_mac.command
# Then double-click again.

cd "$(dirname "$0")"

echo "========================================"
echo "  Batch Document Processor"
echo "========================================"
echo ""

# Check for Python 3
if ! command -v python3 &>/dev/null; then
  echo "Python 3 not found. Installing via Homebrew..."
  echo "(This requires an internet connection and may take a few minutes)"
  echo ""
  if ! command -v brew &>/dev/null; then
    /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  fi
  brew install python
fi

echo "Python found: $(python3 --version)"
echo ""

# Install/update dependencies (quiet after first time)
echo "Checking dependencies..."
python3 -m pip install -r requirements.txt --quiet
echo "Dependencies ready."
echo ""

echo "Starting app... (your browser will open automatically)"
echo "Press Ctrl+C in this window to stop the app."
echo ""

python3 -m streamlit run app.py
