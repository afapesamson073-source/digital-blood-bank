"""Put the Digital Blood Bank online on a free Hugging Face Space (and update it later).

One-time login (paste a *write* token from https://huggingface.co/settings/tokens):
    hf auth login

Then, from this folder:
    python deploy_hf.py                 # creates/updates <your-username>/digital-blood-bank
    python deploy_hf.py my-space-name   # use a different Space name
"""
import os
import shutil
import sys
import tempfile

from huggingface_hub import HfApi

HERE = os.path.dirname(os.path.abspath(__file__))
SKIP_DIRS = {"instance", "__pycache__", ".pytest_cache", ".venv", "venv", ".git"}
SKIP_FILES = {".env"}
SKIP_EXT = {".pyc", ".db", ".zip"}

FRONT_MATTER = """---
title: Digital Blood Bank
emoji: 🩸
colorFrom: red
colorTo: pink
sdk: docker
app_port: 7860
pinned: false
short_description: Connects blood donors, hospitals and blood banks
---

> **Demo site.** All people and hospitals are fictional. Data you add is wiped when the Space restarts.
> Demo logins (password `password123`): `admin@bloodbank.local`, `hospital1@bloodbank.local`, `donor1@bloodbank.local`.

"""


def stage(dest):
    for root, dirs, files in os.walk(HERE):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            if name in SKIP_FILES or os.path.splitext(name)[1] in SKIP_EXT:
                continue
            src = os.path.join(root, name)
            rel = os.path.relpath(src, HERE)
            os.makedirs(os.path.dirname(os.path.join(dest, rel)), exist_ok=True)
            shutil.copy2(src, os.path.join(dest, rel))
    with open(os.path.join(HERE, "README.md"), encoding="utf-8") as f:
        readme = f.read()
    with open(os.path.join(dest, "README.md"), "w", encoding="utf-8") as f:
        f.write(FRONT_MATTER + readme)


def main():
    api = HfApi()
    try:
        user = api.whoami()["name"]
    except Exception:
        sys.exit("Not logged in to Hugging Face. Run:  hf auth login   (use a token with WRITE access)")
    name = sys.argv[1] if len(sys.argv) > 1 else "digital-blood-bank"
    repo_id = f"{user}/{name}"
    api.create_repo(repo_id, repo_type="space", space_sdk="docker", exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        stage(tmp)
        api.upload_folder(repo_id=repo_id, repo_type="space", folder_path=tmp,
                          commit_message="Update Digital Blood Bank")
    sub = f"{user}-{name}".lower().replace("_", "-").replace(".", "-")
    print("\nUploaded. Hugging Face is now building the site (about 3-5 minutes).")
    print(f"  Space page:   https://huggingface.co/spaces/{repo_id}")
    print(f"  Direct link:  https://{sub}.hf.space")


if __name__ == "__main__":
    main()
