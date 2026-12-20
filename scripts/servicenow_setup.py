"""One-time setup of a ServiceNow developer instance for Ops Agent Hub.

    python -m scripts.servicenow_setup https://dev123456.service-now.com

Asks for the admin password in the terminal (never stored, never logged) and then:
  1. adds three fields to the incident table: u_account_id, u_ai_category, u_ai_draft_reply
  2. creates the escalation groups Lumora L2 Support / Finance / Product
  3. creates an integration user "ops_agent_hub" with the itil role (plus snc_basic_auth_api_access,
     which new instances require for password-based API calls), web-service access only,
     and a random password; that user, not admin, is what the agents use
  4. loads the demo tickets as incidents (TCK-5001.. in correlation_id)
  5. writes OAH_TICKETING / OAH_SERVICENOW_* to .env

Safe to run again: existing fields, groups and the user are reused (the user gets a new password).
"""
import getpass
import secrets
import string
import sys

import httpx

from ops_hub.config import ROOT
from ops_hub.servicenow import GROUPS, ServiceNow
from ops_hub.tools import ToolError

USER = "ops_agent_hub"
FIELDS = [("u_account_id", "Account ID", "40"), ("u_ai_category", "AI category", "40"),
          ("u_ai_draft_reply", "AI draft reply", "4000")]


def strong_password() -> str:
    alphabet = string.ascii_letters + string.digits
    core = "".join(secrets.choice(alphabet) for _ in range(28))
    return core + secrets.choice(string.ascii_uppercase) + secrets.choice(string.digits) + "!"


def set_env(updates: dict[str, str], header: str = "ServiceNow (written by scripts/servicenow_setup.py)") -> None:
    path = ROOT / ".env"
    lines = path.read_text().splitlines() if path.exists() else []
    keep = [ln for ln in lines if ln.split("=", 1)[0].strip() not in updates]
    keep += ["", f"# {header}"] + [f"{k}={v}" for k, v in updates.items()]
    path.write_text("\n".join(keep) + "\n")


def main() -> None:
    if len(sys.argv) != 2 or not sys.argv[1].startswith("https://"):
        sys.exit("usage: python -m scripts.servicenow_setup https://devNNNNNN.service-now.com")
    instance = sys.argv[1].rstrip("/")
    admin_pw = getpass.getpass("ServiceNow admin password (not shown, not saved).\n"
                               "Copy it first, then just press Enter to read it from the clipboard: ")
    if not admin_pw and sys.platform == "win32":
        import subprocess

        admin_pw = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                                  capture_output=True, text=True).stdout
    admin_pw = admin_pw.strip()
    print(f"password received: {len(admin_pw)} characters")   # length only, never the value
    http = httpx.Client(base_url=instance, auth=("admin", admin_pw), timeout=30,
                        headers={"Accept": "application/json"})
    admin = ServiceNow(instance, "admin", "-", client=http)

    def get(table, query, fields="sys_id"):
        return admin._req("GET", f"/api/now/table/{table}",
                          params={"sysparm_query": query, "sysparm_fields": fields, "sysparm_limit": 1})

    def post(table, body, **params):
        return admin._req("POST", f"/api/now/table/{table}", json=body, params=params)

    try:
        get("sys_user", "user_name=admin")
    except ToolError as e:
        sys.exit(f"{e}. If the password is right, give admin the role snc_basic_auth_api_access "
                 "(new instances block password-based API calls without it) and run this again.")
    print("connected as admin")

    for element, label, length in FIELDS:
        if get("sys_dictionary", f"name=incident^element={element}"):
            print(f"field {element}: exists")
        else:
            post("sys_dictionary", {"name": "incident", "element": element, "column_label": label,
                                    "internal_type": "string", "max_length": length})
            print(f"field {element}: created")

    for name in GROUPS.values():
        if get("sys_user_group", f"name={name}"):
            print(f"group {name}: exists")
        else:
            post("sys_user_group", {"name": name, "description": "Escalation target for Ops Agent Hub"})
            print(f"group {name}: created")

    pw = strong_password()
    found = get("sys_user", f"user_name={USER}")
    body = {"user_name": USER, "first_name": "Ops Agent", "last_name": "Hub", "active": "true",
            "web_service_access_only": "true", "password_needs_reset": "false", "user_password": pw}
    if found:
        admin._req("PATCH", f"/api/now/table/sys_user/{found[0]['sys_id']}", json=body,
                   params={"sysparm_input_display_value": "true"})
        user_id = found[0]["sys_id"]
        print(f"user {USER}: exists, password rotated")
    else:
        user_id = post("sys_user", body, sysparm_input_display_value="true")["sys_id"]
        print(f"user {USER}: created")
    # itil = work on incidents. snc_basic_auth_api_access = allowed to call the API with a password
    # (new instances block password-based API calls for every account that lacks it).
    for role_name in ("itil", "snc_basic_auth_api_access"):
        found_role = get("sys_user_role", f"name={role_name}")
        if not found_role:
            print(f"role {role_name}: not on this instance, skipped")
            continue
        if not get("sys_user_has_role", f"user={user_id}^role={found_role[0]['sys_id']}"):
            post("sys_user_has_role", {"user": user_id, "role": found_role[0]["sys_id"]})
        print(f"user {USER}: role {role_name}")

    agent = ServiceNow(instance, USER, pw)
    print(f"demo tickets: {agent.reset_demo_tickets()} loaded as incidents (checked with the integration user)")

    set_env({"OAH_TICKETING": "servicenow", "OAH_SERVICENOW_INSTANCE": instance,
             "OAH_SERVICENOW_USER": USER, "OAH_SERVICENOW_PASSWORD": pw})
    print("wrote .env. Now change the admin password in the developer portal; the agents don't need it.")


if __name__ == "__main__":
    try:
        main()
    except httpx.HTTPError as e:
        sys.exit(f"could not reach ServiceNow: {e.__class__.__name__}")
