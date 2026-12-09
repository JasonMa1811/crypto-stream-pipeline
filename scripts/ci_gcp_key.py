"""Turn the GCP_SA_KEY secret into a clean key file, whatever way it was pasted.

Copying a long key out of a terminal often inserts line breaks inside the
private key, which breaks the JSON. Line breaks are never needed inside a key
file, so they are removed before parsing. A base64-encoded key also works.

Usage (in GitHub Actions): python scripts/ci_gcp_key.py  (reads $GCP_SA_KEY, writes $KEY_PATH)
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import sys


def normalise(raw: str) -> dict:
    text = raw.replace("\r", "").replace("\n", "").strip()
    if not text.startswith("{"):
        try:
            text = base64.b64decode("".join(text.split()), validate=True).decode()
        except (binascii.Error, UnicodeDecodeError) as exc:
            raise ValueError("GCP_SA_KEY is neither JSON nor base64 JSON") from exc
    key = json.loads(text)
    missing = {"type", "project_id", "private_key", "client_email"} - key.keys()
    if missing:
        raise ValueError(f"GCP_SA_KEY is missing fields: {sorted(missing)}")
    return key


def main() -> None:
    raw = os.environ.get("GCP_SA_KEY", "")
    if not raw:
        sys.exit("GCP_SA_KEY is empty")
    try:
        key = normalise(raw)
    except ValueError as exc:
        sys.exit(f"Could not read GCP_SA_KEY: {exc}")
    path = os.environ.get("KEY_PATH", "/tmp/gcp-key.json")
    with open(path, "w") as f:
        json.dump(key, f)
    os.chmod(path, 0o600)
    print(f"key for {key['client_email']} (project {key['project_id']}) written to {path}")
    # In GitHub Actions, export the key path and the project (the GCP_PROJECT secret, else the key's project).
    github_env = os.environ.get("GITHUB_ENV")
    if github_env:
        project = os.environ.get("GCP_PROJECT_SECRET", "").strip() or key["project_id"]
        with open(github_env, "a") as f:
            f.write(f"GOOGLE_APPLICATION_CREDENTIALS={path}\n")
            f.write(f"GCP_PROJECT={project}\n")
        print(f"using project {project}")


if __name__ == "__main__":
    main()
