from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts.provision_synthetic_accounts import MARKER, ProvisioningError, provision_account


EMAIL = "student01@campus.example"
UID = "11111111-1111-4111-8111-111111111111"


def client_fixture():
    client = Mock()
    user = SimpleNamespace(id=UID, email=EMAIL, app_metadata={MARKER: EMAIL})
    client.auth.admin.create_user.return_value.user = user
    table = client.table.return_value
    table.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = []
    return client, table, user


def test_profile_failure_can_resume_without_password_or_auth_changes():
    client, table, user = client_fixture()
    insert = table.insert.return_value.execute
    insert.side_effect = [OSError("fixture outage"), None]
    with pytest.raises(OSError):
        provision_account(client, EMAIL, password_prompt=lambda _: "synthetic fixture password")
    client.auth.admin.delete_user.assert_not_called()
    assert provision_account(client, EMAIL, user, password_prompt=Mock(side_effect=AssertionError)) == UID
    client.auth.admin.create_user.assert_called_once()
    client.auth.admin.update_user_by_id.assert_not_called()
    assert table.insert.call_count == 2
    assert table.insert.call_args.args[0] == {
        "id": UID, "full_name": "Synthetic Student 01", "role": "student", "is_active": True,
    }


@pytest.mark.parametrize("row", [
    {"id": UID, "role": "admin", "is_active": True},
    {"id": UID, "role": "student", "is_active": False},
])
def test_refuses_to_change_existing_role_or_status(row):
    client, table, user = client_fixture()
    table.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [row]
    with pytest.raises(ProvisioningError):
        provision_account(client, EMAIL, user)
    table.insert.assert_not_called()
    table.update.assert_not_called()


def test_refuses_unmarked_existing_account():
    client, table, user = client_fixture()
    user.app_metadata = {}
    with pytest.raises(ProvisioningError):
        provision_account(client, EMAIL, user)
    table.insert.assert_not_called()


def test_matching_account_rerun_leaves_existing_profile_untouched():
    client, table, user = client_fixture()
    table.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [
        {"id": UID, "role": "student", "is_active": True},
    ]
    assert provision_account(client, EMAIL, user) == UID
    table.insert.assert_not_called()
    client.auth.admin.create_user.assert_not_called()
