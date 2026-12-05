#!/usr/bin/env python3

import json
import os
import time
import urllib.error
import urllib.request

PREFIX = "[seerr-init]"
SEERR_URL = os.environ.get("SEERR_URL", "http://seerr:5055").rstrip("/")
REQUEST_PERMISSION = 32
AUTO_APPROVE_PERMISSION = 128
JELLYFIN_SETTINGS_RETRIES = 3
JELLYFIN_SETTINGS_RETRY_DELAY = 5


class HttpRequestError(RuntimeError):
    def __init__(self, method, path, status, error_body):
        super().__init__(f"{method} {path} failed: {status} {error_body}")
        self.status = status
        self.error_body = error_body


def log(msg):
    print(f"{PREFIX} {msg}", flush=True)


def request(method, path, payload=None, headers=None, expected=(200,)):
    url = f"{SEERR_URL}{path}"
    body = None if payload is None else json.dumps(payload).encode()
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, method=method, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            data = response.read().decode() if response.length != 0 else ""
            if response.status not in expected:
                raise RuntimeError(f"Unexpected status {response.status} for {method} {path}")
            if not data:
                return {}
            return json.loads(data)
    except urllib.error.HTTPError as exc:
        error_body = exc.read().decode(errors="ignore")
        raise HttpRequestError(method, path, exc.code, error_body) from exc


def api_key_headers():
    key = os.environ.get("SEERR_API_KEY", "")
    if not key:
        raise RuntimeError("SEERR_API_KEY must be set.")
    return {"X-Api-Key": key}


def wait_for_seerr():
    log("Waiting for Seerr API...")
    while True:
        try:
            status = request("GET", "/api/v1/status")
            version = status.get("version", "unknown")
            log(f"Seerr is up (version: {version}).")
            return
        except Exception:
            time.sleep(5)


def wait_for_public_settings():
    while True:
        try:
            return request("GET", "/api/v1/settings/public")
        except Exception:
            time.sleep(2)


def get_cookie_headers(set_cookie_headers):
    cookie_values = []
    for header in set_cookie_headers:
        if header:
            cookie_values.append(header.split(";", 1)[0])
    if not cookie_values:
        raise RuntimeError("No session cookie returned by Seerr auth endpoint.")
    return {"Cookie": "; ".join(cookie_values)}


def authenticate_with_raw_response(email):
    admin_user = os.environ.get("JELLYFIN_ADMIN_USER", "")
    admin_password = os.environ.get("JELLYFIN_ADMIN_PASSWORD", "")
    if not admin_user or not admin_password:
        raise RuntimeError("JELLYFIN_ADMIN_USER and JELLYFIN_ADMIN_PASSWORD must be set.")

    payload = {
        "username": admin_user,
        "password": admin_password,
        "hostname": "jellyfin",
        "port": 8096,
        "useSsl": False,
        "urlBase": "",
        "email": email,
        "serverType": 2,
    }

    def do_auth(body):
        req = urllib.request.Request(
            f"{SEERR_URL}/api/v1/auth/jellyfin",
            data=json.dumps(body).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as response:
            if response.status != 200:
                raise RuntimeError(f"Unexpected status {response.status} for auth")
            response.read()
            set_cookie = response.headers.get_all("Set-Cookie", [])
            return get_cookie_headers(set_cookie)

    max_attempts = int(os.environ.get("SEERR_AUTH_RETRIES", "12"))
    retry_delay = float(os.environ.get("SEERR_AUTH_RETRY_DELAY", "5"))
    log("Authenticating Seerr with Jellyfin admin account...")
    auth_payload = payload
    for attempt in range(1, max_attempts + 1):
        try:
            return do_auth(auth_payload)
        except urllib.error.HTTPError as exc:
            error_body = exc.read().decode(errors="ignore")
            # Seerr may reject authentication briefly while Jellyfin finishes startup.
            if exc.code == 401 and attempt < max_attempts:
                delay = min(retry_delay * (2 ** (attempt - 1)), 30)
                log(f"Jellyfin authentication is not ready (401); retrying in {delay:g}s ({attempt}/{max_attempts}).")
                time.sleep(delay)
                continue
            # Seerr rejects providing a hostname when Jellyfin has already been configured.
            # Retry without explicit host fields so it can authenticate against existing settings.
            if exc.code == 500 and auth_payload is payload:
                log("Authenticating Seerr with Jellyfin admin account returned 500 error; retrying auth with existing server settings.")
                auth_payload = dict(payload)
                for field in ("hostname", "port", "useSsl", "urlBase"):
                    auth_payload.pop(field, None)
                continue
            raise RuntimeError(f"POST /api/v1/auth/jellyfin failed: {exc.code} {error_body}") from exc
    raise RuntimeError("Seerr authentication retries exhausted.")


def configure_jellyfin(api_headers):
    jellyfin_api_key = os.environ.get("JELLYFIN_API_KEY", "")
    if not jellyfin_api_key:
        raise RuntimeError("JELLYFIN_API_KEY must be set.")

    log("Configuring Jellyfin in Seerr settings...")
    payload = {
        "ip": "jellyfin",
        "port": 8096,
        "useSsl": False,
        "urlBase": "",
        "externalHostname": "",
        "externalUrl": os.environ.get(
            "SEERR_JELLYFIN_EXTERNAL_URL", "http://192.168.1.25:8096"
        ),
        "jellyfinForgotPasswordUrl": "",
        "apiKey": jellyfin_api_key,
    }
    for attempt in range(1, JELLYFIN_SETTINGS_RETRIES + 1):
        try:
            request(
                "POST",
                "/api/v1/settings/jellyfin",
                payload=payload,
                headers=api_headers,
                expected=(200,),
            )
            break
        except HttpRequestError as exc:
            try:
                error_message = json.loads(exc.error_body).get("message")
            except (TypeError, ValueError):
                error_message = None
            if (
                exc.status not in (401, 502)
                or error_message != "INVALID_URL"
                or attempt == JELLYFIN_SETTINGS_RETRIES
            ):
                raise
            delay = JELLYFIN_SETTINGS_RETRY_DELAY * attempt
            log(
                "Seerr could not validate the Jellyfin settings "
                f"({exc.status} INVALID_URL); retrying in {delay}s "
                f"({attempt}/{JELLYFIN_SETTINGS_RETRIES})."
            )
            time.sleep(delay)

    log("Syncing and enabling Jellyfin libraries...")
    request(
        "POST",
        "/api/v1/settings/jellyfin/library/sync",
        headers=api_headers,
        expected=(200,),
    )
    libraries = request(
        "GET",
        "/api/v1/settings/jellyfin/library",
        headers=api_headers,
        expected=(200,),
    )
    library_ids = [lib.get("id") for lib in libraries if lib.get("id")]
    for library_id in library_ids:
        request(
            "PUT",
            f"/api/v1/settings/jellyfin/library/{library_id}",
            payload={"enabled": True},
            headers=api_headers,
            expected=(200,),
        )


def test_radarr(api_headers):
    radarr_api_key = os.environ.get("RADARR_API_KEY", "")
    if not radarr_api_key:
        raise RuntimeError("RADARR_API_KEY must be set.")
    return request(
        "POST",
        "/api/v1/settings/radarr/test",
        payload={
            "hostname": "radarr",
            "port": 7878,
            "apiKey": radarr_api_key,
            "useSsl": False,
            "baseUrl": "",
        },
        headers=api_headers,
        expected=(200,),
    )


def test_sonarr(api_headers):
    sonarr_api_key = os.environ.get("SONARR_API_KEY", "")
    if not sonarr_api_key:
        raise RuntimeError("SONARR_API_KEY must be set.")
    return request(
        "POST",
        "/api/v1/settings/sonarr/test",
        payload={
            "hostname": "sonarr",
            "port": 8989,
            "apiKey": sonarr_api_key,
            "useSsl": False,
            "baseUrl": "",
        },
        headers=api_headers,
        expected=(200,),
    )


def select_profile(profiles, preferred_name):
    if preferred_name:
        for profile in profiles:
            if str(profile.get("name", "")).strip().lower() == preferred_name.strip().lower():
                return profile
    return (profiles or [{}])[0]


def select_root_folder(root_folders, default_path):
    if root_folders:
        return root_folders[0]
    return {"path": default_path}


def desired_radarr_payload(test_data):
    profiles = test_data.get("profiles") or []
    root_folders = test_data.get("rootFolders") or []
    preferred_profile = os.environ.get("SEERR_RADARR_QUALITY_PROFILE", "HD-1080p")
    profile = select_profile(profiles, preferred_profile)
    root = select_root_folder(
        root_folders,
        os.environ.get("SEERR_RADARR_ROOT_FOLDER", "/media/movies"),
    )
    if not profile.get("id"):
        raise RuntimeError("Unable to determine Radarr quality profile from test endpoint.")

    return {
        "name": "Radarr",
        "hostname": "radarr",
        "port": 7878,
        "apiKey": os.environ["RADARR_API_KEY"],
        "useSsl": False,
        "baseUrl": "",
        "activeProfileId": int(profile["id"]),
        "activeProfileName": profile.get("name"),
        "activeDirectory": root.get("path"),
        "is4k": False,
        "minimumAvailability": "released",
        "isDefault": True,
        "externalUrl": os.environ.get("SEERR_RADARR_EXTERNAL_URL", "http://radarr:7878"),
        "syncEnabled": True,
        "preventSearch": False,
        "tagRequests": True,
        "tags": [],
    }


def desired_sonarr_payload(test_data):
    profiles = test_data.get("profiles") or []
    root_folders = test_data.get("rootFolders") or []
    language_profiles = test_data.get("languageProfiles") or []
    preferred_profile = os.environ.get("SEERR_SONARR_QUALITY_PROFILE", "HD-1080p")
    profile = select_profile(profiles, preferred_profile)
    root = select_root_folder(
        root_folders,
        os.environ.get("SEERR_SONARR_ROOT_FOLDER", "/media/series"),
    )
    language_id = language_profiles[0]["id"] if language_profiles else None
    if not profile.get("id"):
        raise RuntimeError("Unable to determine Sonarr quality profile from test endpoint.")

    payload = {
        "name": "Sonarr",
        "hostname": "sonarr",
        "port": 8989,
        "apiKey": os.environ["SONARR_API_KEY"],
        "useSsl": False,
        "baseUrl": "",
        "activeProfileId": int(profile["id"]),
        "activeProfileName": profile.get("name"),
        "activeDirectory": root.get("path"),
        "seriesType": "standard",
        "animeSeriesType": "anime",
        "tags": [],
        "animeTags": [],
        "is4k": False,
        "isDefault": True,
        "enableSeasonFolders": True,
        "externalUrl": os.environ.get("SEERR_SONARR_EXTERNAL_URL", "http://sonarr:8989"),
        "syncEnabled": True,
        "preventSearch": False,
        "tagRequests": True,
        "monitorNewItems": "all",
    }
    if language_id is not None:
        payload["activeLanguageProfileId"] = int(language_id)
    return payload


def configure_radarr(api_headers):
    existing = request("GET", "/api/v1/settings/radarr", headers=api_headers, expected=(200,))
    test_data = test_radarr(api_headers)
    payload = desired_radarr_payload(test_data)

    if existing:
        current = existing[0]
        log("Updating Radarr integration in Seerr...")
        request(
            "PUT",
            f"/api/v1/settings/radarr/{current['id']}",
            payload=payload,
            headers=api_headers,
            expected=(200,),
        )
        return

    log("Creating Radarr integration in Seerr...")
    request("POST", "/api/v1/settings/radarr", payload=payload, headers=api_headers, expected=(201,))


def configure_sonarr(api_headers):
    existing = request("GET", "/api/v1/settings/sonarr", headers=api_headers, expected=(200,))
    test_data = test_sonarr(api_headers)
    payload = desired_sonarr_payload(test_data)

    if existing:
        current = existing[0]
        log("Updating Sonarr integration in Seerr...")
        request(
            "PUT",
            f"/api/v1/settings/sonarr/{current['id']}",
            payload=payload,
            headers=api_headers,
            expected=(200,),
        )
        return

    log("Creating Sonarr integration in Seerr...")
    request("POST", "/api/v1/settings/sonarr", payload=payload, headers=api_headers, expected=(201,))


def configure_default_permissions(api_headers):
    settings = request("GET", "/api/v1/settings/main", headers=api_headers, expected=(200,))
    default_permissions = settings.get("defaultPermissions", 0)
    desired_permissions = default_permissions | REQUEST_PERMISSION | AUTO_APPROVE_PERMISSION
    if desired_permissions == default_permissions:
        return

    log("Enabling non-4K auto-approval for new Seerr users...")
    request(
        "POST",
        "/api/v1/settings/main",
        payload={"defaultPermissions": desired_permissions},
        headers=api_headers,
        expected=(200,),
    )


def initialize_setup(api_headers):
    public = request("GET", "/api/v1/settings/public", headers=api_headers, expected=(200,))
    if public.get("initialized"):
        log("Seerr is already initialized, skipping final initialize step.")
        return
    log("Finalizing Seerr setup...")
    request("POST", "/api/v1/settings/initialize", headers=api_headers, expected=(200,))


def main():
    wait_for_seerr()
    public = wait_for_public_settings()
    settings_headers = api_key_headers()
    if public.get("initialized"):
        log("Seerr already initialized; ensuring integrations are present via API key.")
    else:
        log("Seerr is not initialized yet; setup wizard automation will run.")
        email = os.environ.get("SEERR_EMAIL", "info@edwinotten.com")
        settings_headers = authenticate_with_raw_response(email)

    configure_jellyfin(settings_headers)
    configure_radarr(settings_headers)
    configure_sonarr(settings_headers)
    configure_default_permissions(settings_headers)
    initialize_setup(settings_headers)
    log("Seerr setup automation completed successfully.")
    time.sleep(3)


if __name__ == "__main__":
    main()
