"""Write the optional Azure application ID into the next packaged build."""
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "cxw_build_config.py"
client_id = os.environ.get("CXW_AZURE_CLIENT_ID", "").strip()

if client_id:
    TARGET.write_text(f"AZURE_CLIENT_ID = {client_id!r}\n", encoding="utf-8")
    print("Embedded Azure Client ID in the CxW Launcher build configuration.")
else:
    TARGET.unlink(missing_ok=True)
    print("No Azure Client ID embedded; Microsoft sign-in will be unavailable in this build.")
