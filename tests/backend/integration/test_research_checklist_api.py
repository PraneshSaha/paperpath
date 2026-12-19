"""M10b over the API: the checklist on /api/today, writing a line from the card, the pref."""

from __future__ import annotations

HABIT = {
    "daily_goal_floor": 15,
    "daily_goal_ceiling": 60,
    "day_rollover_hour": 4,
    "require_quiz_pass": False,
    "reminder_enabled": False,
    "reminder_time": "21:00",
}


def _items(body) -> dict[str, bool]:
    return {i["id"]: i["ticked"] for i in body["research"]["items"]}


def test_today_has_the_checklist_and_a_line_ticks_only_its_item(app_client):
    t = app_client.get("/api/today").json()
    assert t["research"]["on"] and t["research"]["done"] == 0 and len(t["research"]["items"]) == 5

    r = app_client.post(
        "/api/today/research/learned", json={"text": "Alignment matters more than resolution"}
    )
    assert r.status_code == 200
    assert _items(r.json()) == {
        "built": False,
        "uncertainty": False,
        "experiment": False,
        "learned": True,
        "next": False,
    }
    notes = app_client.get("/api/journal").json()
    assert any("Alignment matters" in (e["body"] or "") for e in notes["entries"])

    r = app_client.post("/api/today/research/uncertainty", json={"text": "Is it the stride or the grid?"})
    assert _items(r.json())["uncertainty"] and not _items(r.json())["experiment"]

    t = app_client.get("/api/today").json()
    leg = {x["kind"]: x["points"] for x in t["legend"]}
    assert leg["research"] == 6 and t["research"]["points"] == 6


def test_run_items_and_empty_lines_are_refused(app_client):
    assert app_client.post("/api/today/research/built", json={"text": "it ran elsewhere"}).status_code == 422
    assert app_client.post("/api/today/research/learned", json={"text": "   "}).status_code == 422
    assert app_client.post("/api/today/research/nope", json={"text": "x"}).status_code == 422


def test_the_pref_is_optional_on_the_habit_form_and_off_refuses_writes(app_client):
    assert app_client.put("/api/settings/habit", json=HABIT).status_code == 200  # older body: still fine
    assert app_client.get("/api/settings/habit").json()["research_checklist"] is True
    r = app_client.put("/api/settings/habit", json={**HABIT, "research_checklist": False})
    assert r.status_code == 200 and r.json()["research_checklist"] is False
    assert app_client.get("/api/today").json()["research"]["on"] is False
    assert app_client.post("/api/today/research/next", json={"text": "3×3 grid"}).status_code == 409
