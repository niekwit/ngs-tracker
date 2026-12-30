"""
Checks for blocking requests from other websites, and for access from other
computers. Run directly: python tests/security_test.py

Uses a temporary home directory, database and storage directory — never touches
ngs_tracker.db or ~/.ngs-tracker.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).parent.parent

failed = []


def check(label: str, condition: bool, detail="") -> None:
    ok = bool(condition)
    print(
        f"  {'OK  ' if ok else 'FAIL'}  {label}"
        + (f"  ({detail})" if detail != "" and not ok else "")
    )
    if not ok:
        failed.append(label)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ngs-tracker-security-test-"))
    os.environ["HOME"] = os.environ["USERPROFILE"] = str(tmp)
    for var in ("NGS_DB_PATH", "NGS_STORAGE_PATH", "NGS_SNAPSHOT_DIR", "NGS_PASSWORD"):
        os.environ.pop(var, None)
    settings_file = tmp / ".ngs-tracker" / "settings.json"
    settings_file.parent.mkdir()
    settings_file.write_text(
        json.dumps(
            {
                "db_path": str(tmp / "test.db"),
                "storage_path": str(tmp / "store"),
                "api_key": "SECRET-KEY",
                "slack_token": "xoxb-SECRET",
            }
        )
    )

    sys.path.insert(0, str(REPO))
    import security
    from app import app
    from models import ResearchGroup

    client = app.test_client()
    app.logger.disabled = True

    def settings() -> dict:
        return json.loads(settings_file.read_text())

    def add_group(name: str, **headers) -> bool:
        """Submit a form with these headers; True if the group was added."""
        headers = {k.replace("_", "-"): v for k, v in headers.items()}
        client.post("/groups/new", data={"name": name}, headers=headers)
        with app.app_context():
            return ResearchGroup.query.filter_by(name=name).count() == 1

    print("\nRequests from other websites...\n")
    evil = "https://evil.example"
    check("other origin", not add_group("g1", Origin=evil))
    check("sandboxed page", not add_group("g2", Origin="null"))
    check("other port", not add_group("g3", Origin="http://localhost:8888"))
    check("cross-site", not add_group("g4", Sec_Fetch_Site="cross-site", Origin=evil))
    check("same-site", not add_group("g5", Sec_Fetch_Site="same-site"))
    for url, data in {
        "/trash/empty": {},
        "/stop": {},
        "/restart": {},
        "/setup": {"action": "rotate_api_key"},
    }.items():
        code = client.post(url, data=data, headers={"Origin": evil}).status_code
        check(f"{url} is blocked", code == 403, code)
    check("API key is unchanged", settings()["api_key"] == "SECRET-KEY")

    print("\nThe app's own requests...\n")
    check("same origin", add_group("g6", Origin="http://localhost"))
    check("same origin (fetch metadata)", add_group("g7", Sec_Fetch_Site="same-origin"))
    check("no browser headers", add_group("g8"))
    code = client.get("/", headers={"Sec-Fetch-Site": "cross-site"}).status_code
    check("links from other websites work", code == 200, code)
    key = {"X-Api-Key": "SECRET-KEY"}
    code = client.post(
        "/api/runs", json={}, headers={**key, "Origin": evil}
    ).status_code
    check("the API relies on its key", code == 400, code)

    print("\nSecrets on the Settings page...\n")

    def setup_page(address: str, **kwargs) -> str:
        return client.get(
            "/setup", environ_base={"REMOTE_ADDR": address}, **kwargs
        ).get_data(as_text=True)

    for address in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
        check(f"API key is shown to {address}", "SECRET-KEY" in setup_page(address))
    check("but not to other computers", "SECRET-KEY" not in setup_page("192.0.2.5"))
    page = setup_page("127.0.0.1")
    check("Slack token is never shown", "xoxb-SECRET" not in page)
    check("but known to be saved", "A token is saved" in page)
    client.post("/setup", data={"action": "set_slack_settings", "slack_token": ""})
    check("and kept by an empty field", settings()["slack_token"] == "xoxb-SECRET")

    print("\nPassword...\n")
    check("warning without a password", security.exposure_warning("0.0.0.0"))
    check("no warning on this computer", not security.exposure_warning("127.0.0.1"))
    os.environ["NGS_PASSWORD"] = "pässword"
    check("no warning with a password", not security.exposure_warning("0.0.0.0"))
    for url in ("/", "/setup", "/static/logo.png", "/files/1/download"):
        code = client.get(url).status_code
        check(f"{url} needs the password", code == 401, code)
    check("wrong password", client.get("/", auth=("user", "x")).status_code == 401)
    check("empty password", client.get("/", auth=("user", "")).status_code == 401)
    signed_in = {"auth": ("user", "pässword")}
    check("right password", client.get("/", **signed_in).status_code == 200)
    check("API key is shown", "SECRET-KEY" in setup_page("192.0.2.5", **signed_in))
    code = client.post(
        "/trash/empty", headers={"Origin": evil}, **signed_in
    ).status_code
    check("other websites stay blocked", code == 403, code)
    check(
        "API works with its key",
        client.get("/api/runs", headers=key).status_code == 200,
    )
    check("and not without it", client.get("/api/runs").status_code == 401)

    print()
    if failed:
        print(f"FAILED: {len(failed)} check(s):")
        for label in failed:
            print(f"  {label}")
        return 1
    print("All security checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
