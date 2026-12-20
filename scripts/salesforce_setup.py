"""One-time setup of a Salesforce Developer Edition org for Ops Agent Hub.

    python -m scripts.salesforce_setup https://<your-domain>.my.salesforce.com

Asks for the External Client App's consumer key and secret in the terminal (or reads each from
the clipboard if you just press Enter), never prints them, and then:
  1. signs in with OAuth client credentials (proves the app and its Run As user work)
  2. adds the custom Account fields the CRM tools use (Tooling API)
  3. creates a permission set "Ops Agent Hub CRM" with access to exactly those fields and
     assigns it to the Run As user (fields made through the API are invisible until granted)
  4. loads the three demo accounts (upsert by Lumora_Account_Id__c, safe to repeat)
  5. writes OAH_CRM / OAH_SALESFORCE_* to .env
Safe to run again.
"""
import getpass
import subprocess
import sys
import time

import httpx

from ops_hub.config import ROOT
from ops_hub.salesforce import API, CUSTOM_FIELDS, Salesforce
from ops_hub.tools import ToolError
from scripts.servicenow_setup import set_env


def ask(label: str) -> str:
    value = getpass.getpass(f"{label} (not shown). Copy it, then just press Enter to read the clipboard: ")
    if not value and sys.platform == "win32":
        value = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                               capture_output=True, text=True).stdout
    value = value.strip()
    print(f"  received {len(value)} characters")
    return value


def main() -> None:
    if len(sys.argv) != 2 or not sys.argv[1].startswith("https://"):
        sys.exit("usage: python -m scripts.salesforce_setup https://<your-domain>.my.salesforce.com")
    domain = sys.argv[1].rstrip("/")
    domain = domain.replace(".lightning.force.com", ".my.salesforce.com")   # people paste the Lightning URL
    key, secret = ask("Consumer Key"), ask("Consumer Secret")
    sf = Salesforce(domain, key, secret)
    try:
        sf._sign_in()
    except ToolError as e:
        sys.exit(f"{e}. Check that Client Credentials Flow is ticked in BOTH the app's OAuth settings and its "
                 "Policies tab, that Run As is set, and wait 2-10 minutes after saving the app.")
    print("signed in with client credentials")

    user_id = sf._req("GET", "/services/oauth2/userinfo")["user_id"]
    have = {f["name"] for f in sf._req("GET", f"{API}/sobjects/Account/describe")["fields"]}
    for name, label, meta in CUSTOM_FIELDS:
        if name in have:
            print(f"field Account.{name}: exists")
            continue
        sf._req("POST", f"{API}/tooling/sobjects/CustomField",
                json={"FullName": f"Account.{name}", "Metadata": {"label": label, **meta}})
        print(f"field Account.{name}: created")

    ps = sf.query("SELECT Id FROM PermissionSet WHERE Name = 'Ops_Agent_Hub_CRM'")
    ps_id = ps[0]["Id"] if ps else sf._req("POST", f"{API}/sobjects/PermissionSet", json={
        "Name": "Ops_Agent_Hub_CRM", "Label": "Ops Agent Hub CRM",
        "Description": "Access to the custom Account fields used by the Ops Agent Hub CRM tools"})["id"]
    granted = {r["Field"] for r in sf.query(f"SELECT Field FROM FieldPermissions WHERE ParentId = '{ps_id}'")}
    for name, _, _ in CUSTOM_FIELDS:
        if f"Account.{name}" not in granted:
            sf._req("POST", f"{API}/sobjects/FieldPermissions", json={
                "ParentId": ps_id, "SobjectType": "Account", "Field": f"Account.{name}",
                "PermissionsRead": True, "PermissionsEdit": True})
    if not sf.query(f"SELECT Id FROM PermissionSetAssignment WHERE PermissionSetId = '{ps_id}' "
                    f"AND AssigneeId = '{user_id}'"):
        sf._req("POST", f"{API}/sobjects/PermissionSetAssignment",
                json={"PermissionSetId": ps_id, "AssigneeId": user_id})
    print("permission set 'Ops Agent Hub CRM': fields granted to the Run As user")

    for attempt in range(6):   # new fields can take a few seconds to become usable
        try:
            print(f"demo accounts: {sf.upsert_demo_accounts()} loaded")
            break
        except ToolError as e:
            if attempt == 5:
                sys.exit(f"could not load the demo accounts: {e}")
            time.sleep(5)
    print("check:", sf.crm_get_subscription("ACC-1002"))

    set_env({"OAH_CRM": "salesforce", "OAH_SALESFORCE_DOMAIN": domain,
             "OAH_SALESFORCE_CLIENT_ID": key, "OAH_SALESFORCE_CLIENT_SECRET": secret},
            header="Salesforce (written by scripts/salesforce_setup.py)")
    print("wrote .env")


if __name__ == "__main__":
    try:
        main()
    except httpx.HTTPError as e:
        sys.exit(f"could not reach Salesforce: {e.__class__.__name__}")
