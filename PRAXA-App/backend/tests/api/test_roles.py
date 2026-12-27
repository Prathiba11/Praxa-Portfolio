"""Target roles in the user's own words, and the tracks they add up to."""

from __future__ import annotations

from career_copilot.storage import roles as roles_repo
from career_copilot.storage.owner import acting_as


def _add(client, title: str, profile: str | None = None):
    body = {"title": title} if profile is None else {"title": title, "profile": profile}
    return client.post("/api/roles", json=body)


def test_with_nothing_chosen_the_local_machine_offers_the_original_three(client):
    body = client.get("/api/roles").json()
    assert body["roles"] == []
    assert body["tracks"] == ["automotive_cyber", "devops", "ai_eng"]
    assert len(body["packs"]) == 8
    assert [pack["specialist"] for pack in body["packs"]].count(False) == 1


def test_a_role_title_picks_its_pack_and_becomes_the_track(client):
    made = _add(client, "Senior Backend Engineer")
    assert made.status_code == 201
    assert made.json()["profile"] == "software_eng"
    assert made.json()["packLabel"] == "Software engineering"

    assert client.get("/api/roles").json()["tracks"] == ["software_eng"]


def test_a_role_no_pack_fits_uses_general(client):
    assert _add(client, "Product Manager").json()["profile"] == "general"


def test_the_user_can_choose_the_pack_themselves(client):
    assert _add(client, "Werkstudent", "data_eng").json()["profile"] == "data_eng"


def test_the_same_title_twice_updates_rather_than_duplicates(client):
    _add(client, "QA Engineer")
    _add(client, "QA Engineer", "software_eng")
    roles = client.get("/api/roles").json()["roles"]
    assert [(role["title"], role["profile"]) for role in roles] == [("QA Engineer", "software_eng")]


def test_there_is_a_limit_on_roles(client):
    for number in range(roles_repo.MAX_ROLES):
        assert _add(client, f"Role number {number}").status_code == 201
    refused = _add(client, "One too many")
    assert refused.status_code == 400
    assert "up to" in refused.json()["message"]


def test_a_role_can_be_removed(client):
    role_id = _add(client, "Data Analyst").json()["id"]
    assert client.delete(f"/api/roles/{role_id}").status_code == 204
    assert client.delete(f"/api/roles/{role_id}").status_code == 404


def test_the_form_can_ask_which_pack_a_title_points_to(client):
    body = client.get("/api/roles/suggest", params={"title": "Embedded Software Engineer"}).json()
    assert body == {"profile": "embedded", "packLabel": "Embedded software"}


def test_cv_slots_follow_the_tracks(client):
    _add(client, "Data Engineer")
    _add(client, "Embedded Software Engineer")
    slots = [row["profile"] for row in client.get("/api/resumes").json()]
    assert slots == ["data_eng", "embedded"]


def _paste(client, title: str, description: str) -> str:
    response = client.post(
        "/api/jobs/paste", json={"title": title, "company": "Acme", "description": description}
    )
    assert response.status_code == 201, response.text
    return response.json()["profile"]


def test_the_job_list_shows_the_users_tracks_by_default(client):
    assert _paste(client, "DevOps Engineer", "Kubernetes, Terraform and GitLab CI.") == "devops"
    assert _paste(client, "Data Engineer", "dbt, Airflow and Snowflake pipelines.") == "data_eng"
    _add(client, "Data Engineer")

    default = [job["title"] for job in client.get("/api/jobs").json()]
    asked = [job["title"] for job in client.get("/api/jobs", params={"profile": "devops"}).json()]

    assert default == ["Data Engineer"]
    assert asked == ["DevOps Engineer"]


def test_roles_belong_to_one_account(api_settings):
    from career_copilot.core.types import Profile
    from career_copilot.storage.db import init_db

    init_db()
    with acting_as("account-a"):
        roles_repo.add("Data Engineer", Profile.DATA_ENG)
        assert roles_repo.tracks() == [Profile.DATA_ENG]
    with acting_as("account-b"):
        assert roles_repo.list_roles() == []
        assert roles_repo.tracks() == []
