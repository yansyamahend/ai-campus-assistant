"""Provision the three explicit synthetic accounts after manual approval."""

from getpass import GetPassWarning, getpass
import os
from uuid import UUID
import warnings

from dotenv import load_dotenv
from supabase import create_client
from supabase.lib.client_options import SyncClientOptions

from app.auth_service import supabase_transport
from app.config import supabase_url


ACCOUNTS = {
    "admin@campus.example": ("Synthetic Administrator", "admin"),
    "student01@campus.example": ("Synthetic Student 01", "student"),
    "student02@campus.example": ("Synthetic Student 02", "student"),
}
MARKER = "campus_ai_synthetic_m13"


class ProvisioningError(Exception):
    """Account needs operator review before it can be provisioned."""


def existing_accounts(admin):
    matches = {}
    page = 1
    while users := admin.list_users(page=page, per_page=100):
        for user in users:
            email = (user.email or "").lower()
            if email in ACCOUNTS:
                if email in matches:
                    raise ProvisioningError("Duplicate synthetic email returned by Auth.")
                matches[email] = user
        page += 1
    return matches


def hidden_password(prompt):
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        return getpass(prompt)


def provision_account(client, email, existing=None, password_prompt=hidden_password):
    if email not in ACCOUNTS:
        raise ProvisioningError("Email is outside the synthetic allowlist.")
    name, role = ACCOUNTS[email]
    if existing is None:
        password = password_prompt(f"New password for {email}: ")
        if (not 16 <= len(password.encode()) <= 72
                or password != password_prompt(f"Repeat password for {email}: ")):
            raise ProvisioningError("Use 16 to 72 password bytes and confirm the same password.")
        existing = client.auth.admin.create_user({
            "email": email, "password": password, "email_confirm": True,
            "app_metadata": {MARKER: email},
        }).user

    if ((existing.email or "").lower() != email
            or (existing.app_metadata or {}).get(MARKER) != email):
        raise ProvisioningError("Existing Auth account lacks the expected provisioning marker.")
    user_id = str(UUID(str(existing.id)))
    rows = (client.table("profiles").select("id,role,is_active")
            .eq("id", user_id).limit(1).execute().data)
    if rows:
        row = rows[0]
        if row.get("id") != user_id or row.get("role") != role or row.get("is_active") is not True:
            raise ProvisioningError("Existing profile differs from the requested role or active state.")
        return user_id

    # An Auth account can outlive a failed profile insert. Keep it in place:
    # the app rejects missing profiles and a rerun can finish the marked account.
    client.table("profiles").insert({
        "id": user_id, "full_name": name, "role": role, "is_active": True,
    }).execute()
    return user_id


def main():
    import sys

    if not sys.stdin.isatty():
        print("Provisioning requires an interactive terminal for hidden password input.")
        return 1

    for email, (_, role) in ACCOUNTS.items():
        print(f"{email} ({role})")
    if input("Type PROVISION SYNTHETIC to confirm these addresses: ") != "PROVISION SYNTHETIC":
        print("Provisioning cancelled.")
        return 1

    load_dotenv(".env")
    try:
        url = supabase_url(os.environ.get("SUPABASE_URL", ""))
        key = os.environ.get("SUPABASE_SECRET_KEY", "")
        if not key.startswith("sb_secret_"):
            raise ProvisioningError("A Supabase secret key is required.")
        with supabase_transport(timeout=10) as transport:
            client = create_client(url, key, options=SyncClientOptions(
                auto_refresh_token=False, persist_session=False,
                postgrest_client_retry=False, httpx_client=transport,
            ))
            existing = existing_accounts(client.auth.admin)
            errors = False
            for email in ACCOUNTS:
                try:
                    user_id = provision_account(client, email, existing.get(email))
                except ProvisioningError as e:
                    errors = True
                    print(f"[FAIL] {email}: {e}")
                except GetPassWarning:
                    errors = True
                    print(f"[FAIL] {email}: Hidden password input unavailable.")
                except Exception as e:
                    errors = True
                    print(f"[FAIL] {email}: {type(e).__name__}")
                else:
                    print(f"{email}: {user_id}")
            return int(errors)
    except Exception:
        print("Provisioning unavailable. Check local configuration and project access.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
