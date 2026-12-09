import base64
import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("ci_gcp_key", Path(__file__).parents[1] / "scripts" / "ci_gcp_key.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

KEY = {
    "type": "service_account",
    "project_id": "p",
    "private_key": "-----BEGIN PRIVATE KEY-----\nABCDEFGHIJKLMNOP\nQRSTUV==\n-----END PRIVATE KEY-----\n",
    "client_email": "a@p.iam.gserviceaccount.com",
}


def test_clean_json():
    assert mod.normalise(json.dumps(KEY, indent=2)) == KEY


def test_line_breaks_inserted_by_terminal_copy_are_repaired():
    text = json.dumps(KEY)
    broken = text[:60] + "\n" + text[60:75] + "\r\n" + text[75:]  # breaks inside the private key string
    assert mod.normalise(broken) == KEY


def test_base64_key_with_wrapping():
    b64 = base64.encodebytes(json.dumps(KEY).encode()).decode()  # wrapped at 76 chars
    assert mod.normalise(b64) == KEY


def test_missing_fields_rejected():
    with pytest.raises(ValueError):
        mod.normalise(json.dumps({"type": "service_account"}))
