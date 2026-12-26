#!/usr/bin/env python3
"""Upload a verified Android App Bundle through the Google Play API."""
import argparse
import base64
import json
from pathlib import Path
import subprocess
import tempfile
import time
import urllib.parse
import urllib.error
import urllib.request

TRACKS = ("internal", "alpha", "beta", "production")
# Watches have their own tracks. Closed watch tracks have custom names.
WATCH_TRACKS = {"internal": "wear:internal", "beta": "wear:beta", "production": "wear:production"}
SCOPE = "https://www.googleapis.com/auth/androidpublisher"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API_ROOT = "https://androidpublisher.googleapis.com/androidpublisher/v3"


def encoded(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def request(url, token, method="GET", body=None, content_type=None):
    headers = {"Authorization": "Bearer " + token}
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as response:
            return json.loads(response.read()) if response.readable() else {}
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")
        raise RuntimeError(f"Google Play API {error.code}: {detail}") from error


def access_token(service_account):
    account = json.loads(Path(service_account).read_text())
    required = {"client_email", "private_key", "token_uri"}
    if not required <= account.keys():
        raise RuntimeError("Play service-account JSON is missing required fields")
    now = int(time.time())
    header = encoded(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claims = encoded(json.dumps({
        "iss": account["client_email"],
        "scope": SCOPE,
        "aud": account.get("token_uri", TOKEN_URL),
        "iat": now,
        "exp": now + 300,
    }, separators=(",", ":")).encode())
    unsigned = f"{header}.{claims}"
    with tempfile.NamedTemporaryFile(mode="w", suffix=".pem") as key:
        key.write(account["private_key"])
        key.flush()
        signature = subprocess.check_output(
            ["openssl", "dgst", "-sha256", "-sign", key.name], input=unsigned.encode()
        )
    assertion = unsigned + "." + encoded(signature)
    form = urllib.parse.urlencode({
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": assertion,
    }).encode()
    req = urllib.request.Request(
        account.get("token_uri", TOKEN_URL), data=form,
        headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST"
    )
    with urllib.request.urlopen(req) as response:
        return json.loads(response.read())["access_token"]


def publish(root, edit_id, track_url, token, track, code):
    """Commit the edit. Play accepts only draft releases until an app's first review."""
    for status in ("completed", "draft"):
        try:
            request(track_url, token, "PUT", json.dumps({
                "track": track,
                "releases": [{"versionCodes": [code], "status": status}],
            }).encode(), "application/json")
            request(f"{root}/{edit_id}:commit", token, "POST", b"{}", "application/json")
            return status
        except RuntimeError as error:
            if status == "draft" or "draft app" not in str(error):
                raise


def upload(package, bundle, version_code, track, service_account, dry_run=False, watch=False):
    if track not in (WATCH_TRACKS if watch else TRACKS):
        raise RuntimeError(f"Unsupported Play track: {track}")
    if watch:
        track = WATCH_TRACKS[track]
    if not Path(bundle).is_file():
        raise RuntimeError(f"Bundle does not exist: {bundle}")
    if dry_run:
        print(f"Play upload dry-run: {package} versionCode {version_code} track {track}")
        return
    token = access_token(service_account)
    root = f"{API_ROOT}/applications/{urllib.parse.quote(package, safe='')}/edits"
    edit = request(root, token, "POST", b"{}", "application/json")
    edit_id = edit["id"]
    existing = request(f"{root}/{edit_id}/tracks", token)
    names = [entry["track"] for entry in existing.get("tracks", [])]
    # Google calls internal testing "internal" or "qa", so use the name it lists for this app.
    if track not in names and track.replace("internal", "qa") in names:
        track = track.replace("internal", "qa")
    if watch and track not in names:
        raise RuntimeError(f"Google Play has no {track} track. It lists: {', '.join(names)}")
    codes = {
        entry["track"]: {int(code) for release in entry.get("releases", []) for code in release.get("versionCodes", [])}
        for entry in existing.get("tracks", [])
    }
    # The phone and the watch are sent one after the other. A second run must not stop at the one that worked.
    if version_code in codes.get(track, ()):
        print(f"Play versionCode {version_code} is already on {track}")
        return
    existing_codes = set().union(*codes.values())
    if existing_codes and version_code <= max(existing_codes):
        raise RuntimeError(
            f"Play versionCode {version_code} is not newer than existing code {max(existing_codes)}"
        )
    upload_root = f"https://androidpublisher.googleapis.com/upload/androidpublisher/v3/applications/{urllib.parse.quote(package, safe='')}/edits"
    upload_url = f"{upload_root}/{edit_id}/bundles?uploadType=media"
    with open(bundle, "rb") as stream:
        uploaded = request(upload_url, token, "POST", stream.read(), "application/octet-stream")
    uploaded_code = str(uploaded["versionCode"])
    if uploaded_code != str(version_code):
        raise RuntimeError(f"Uploaded versionCode {uploaded_code} differs from expected {version_code}")
    track_url = f"{root}/{edit_id}/tracks/{urllib.parse.quote(track, safe='')}"
    status = publish(root, edit_id, track_url, token, track, uploaded_code)
    print(f"Uploaded Play versionCode {uploaded_code} to {track} ({status})")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", required=True)
    parser.add_argument("--bundle", required=True, type=Path)
    parser.add_argument("--version-code", required=True, type=int)
    parser.add_argument("--track", default="internal", choices=TRACKS)
    parser.add_argument("--service-account", required=True, type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--watch", action="store_true", help="Send the Wear OS bundle to the watch track")
    args = parser.parse_args()
    upload(args.package, args.bundle, args.version_code, args.track, args.service_account, args.dry_run, args.watch)


if __name__ == "__main__":
    main()
