"""Les agents du projet (.claude/agents) : forme valide, et surtout les agents « lecture seule » le restent."""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
AGENTS = ROOT / ".claude" / "agents"
ORDER = ["testeur", "relecteur", "securite", "developpeur"]       # la chaîne de revue, dans l'ordre
ALL = ORDER + ["frontend"]                                         # + l'agent de conception, hors de la chaîne
READ_ONLY = {"relecteur", "securite"}
WRITE_TOOLS = {"Edit", "Write", "NotebookEdit"}


def _front(path):
    text = path.read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n(.+)", text, re.S)
    assert m, f"{path.name} : en-tête introuvable"
    fields = dict(line.split(":", 1) for line in m.group(1).splitlines() if ":" in line)
    return {k.strip(): v.strip() for k, v in fields.items()}, m.group(2)


def test_every_agent_exists_with_a_valid_header():
    assert sorted(p.stem for p in AGENTS.glob("*.md")) == sorted(ALL)
    for name in ALL:
        head, body = _front(AGENTS / f"{name}.md")
        assert head["name"] == name
        assert len(head["description"]) > 40
        assert head["tools"]
        assert len(body.strip()) > 400            # de vraies consignes, pas une coquille vide


def test_read_only_agents_never_get_a_tool_that_can_modify_files():
    for name in READ_ONLY:
        tools = {t.strip() for t in _front(AGENTS / f"{name}.md")[0]["tools"].split(",")}
        assert not tools & WRITE_TOOLS, (name, tools)
        assert "Read" in tools


def test_tester_and_developer_can_write_but_the_developer_never_pushes():
    for name in ("testeur", "developpeur"):
        tools = {t.strip() for t in _front(AGENTS / f"{name}.md")[0]["tools"].split(",")}
        assert {"Edit", "Write"} <= tools
    body = _front(AGENTS / "developpeur.md")[1]
    assert re.search(r"jamais[^.]*git push", body)       # la consigne est écrite noir sur blanc
    assert "Co-Authored-By" in body                      # et la règle sur les signatures aussi


def test_the_frontend_agent_is_confined_to_the_interface_and_never_integrates_alone():
    head, body = _front(AGENTS / "frontend.md")
    assert {"Edit", "Write"} <= {t.strip() for t in head["tools"].split(",")}
    assert "app/static/" in body and "docs/interface.md" in body       # son périmètre
    assert "Frontend Design" in body                                    # la méthode dont il vient
    assert re.search(r"jamais `app/\*\.py`", body)                      # il ne touche pas au serveur
    assert re.search(r"aucun\*\* `git push`", body)                     # il ne pousse pas
    assert "worktree" in body and "captures" in body                    # copie séparée et captures à montrer
    for rule in ("textContent", "4,5", "44 px", "200 %"):               # les règles du système de design
        assert rule in body, rule


def test_the_review_command_runs_the_four_agents_in_order():
    text = (ROOT / ".claude" / "commands" / "revue.md").read_text(encoding="utf-8")
    positions = [text.index(f"`{name}`") for name in ORDER]
    assert positions == sorted(positions)
    assert "`frontend`" not in text                      # l'agent de conception ne fait pas partie de la revue
    assert "git push" in text                            # elle dit comment et quand pousser


def test_project_rules_file_is_there_for_every_agent():
    text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    for key in ("Invariants", "python -m pytest", "Co-Authored-By", "MIGRATIONS", "`frontend`"):
        assert key in text
