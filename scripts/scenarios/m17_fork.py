"""m17.sh's API fork: m17_fork.py BASE TOKEN TITLE PARENT... → prints the new experiment's id.
Everything from each parent; on a clash the first parent's copy; on a pin conflict the first line."""
import json
import sys
import urllib.request

base, token, title, *parents = sys.argv[1:]


def call(path: str, body: dict) -> dict:
    req = urllib.request.Request(base + "/api" + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"x-paperpath-token": token, "content-type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read())


picks = [{"experiment_id": p, "include": [""], "exclude": []} for p in parents]
plan = call("/experiments/fork-plan", {"parents": picks, "clear_outputs": False})
fork = {
    "parents": picks, "clear_outputs": False, "digest": plan["digest"],
    "clashes": [{"path": c["path"], "take": c["options"][0]["experiment_id"]} for c in plan["clashes"] if not c["folder_from"]],
    "requirements": {c["name"]: c["options"][0]["line"] for c in plan["requirements"]["conflicts"]},
    "volumes": None,
}
print(call("/experiments", {"title": title, "hypothesis": plan["prefill"]["hypothesis"], "fork": fork})["id"])
