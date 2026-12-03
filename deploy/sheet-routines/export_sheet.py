"""Export a Google Sheet as an .xlsx workbook with the sheet-routines service account.

Usage: python export_sheet.py <drive_file_id> <out.xlsx>
The key path comes from GOOGLE_SHEETS_SA_KEY (default /etc/paperswithcode/google-sheets-sa.json);
the sheet must be shared with the key's client_email as Viewer.
"""

import os
import sys
from pathlib import Path

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

KEY = os.environ.get(
    "GOOGLE_SHEETS_SA_KEY", "/etc/paperswithcode/google-sheets-sa.json"
)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

file_id, out = sys.argv[1], Path(sys.argv[2])
credentials = service_account.Credentials.from_service_account_file(
    KEY, scopes=["https://www.googleapis.com/auth/drive.readonly"]
)
response = AuthorizedSession(credentials).get(
    f"https://www.googleapis.com/drive/v3/files/{file_id}/export",
    params={"mimeType": XLSX},
    timeout=300,
)
if not response.ok:
    sys.exit(
        f"export of {file_id} failed: HTTP {response.status_code} {response.text[:500]}"
    )
out.write_bytes(response.content)
print(f"{len(response.content)} bytes -> {out}")
