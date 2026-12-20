"""Static cross-service consistency checks (no network, no heavy deps).

Each test reads the Rasa domain/NLU/story/action files, the image-service,
mcp-server and rag schemas, and the scheduler templates, then asserts that
what one side *sends* matches what the other side *accepts*. These catch
drift between independently developed services before it reaches runtime.
"""

import ast
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
RASA_DIR = REPO_ROOT / "rasa"
ACTIONS_FILE = RASA_DIR / "actions" / "actions.py"
DOMAIN_FILE = RASA_DIR / "domain.yml"
NLU_FILE = RASA_DIR / "data" / "nlu.yml"
STORIES_FILE = RASA_DIR / "data" / "stories.yml"
RULES_FILE = RASA_DIR / "data" / "rules.yml"
IMAGE_SCHEMAS_FILE = REPO_ROOT / "image-service" / "app" / "schemas.py"
MCP_APP_FILE = REPO_ROOT / "mcp-server" / "mcp_server" / "app.py"
MCP_TOOLS_FILE = REPO_ROOT / "mcp-server" / "mcp_server" / "tools.py"
RAG_APP_FILE = REPO_ROOT / "rag" / "app.py"
SCHEDULER_TASKS_FILE = REPO_ROOT / "scheduler" / "tasks.py"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _parse(path: Path) -> ast.Module:
    return ast.parse(_read(path))


def _yaml(path: Path):
    return yaml.safe_load(_read(path))


def _implemented_action_names() -> set:
    """Action names returned by ``name()`` on classes in rasa actions.py."""
    names = set()
    for node in ast.walk(_parse(ACTIONS_FILE)):
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "name":
                    for sub in ast.walk(item):
                        if (
                            isinstance(sub, ast.Return)
                            and isinstance(sub.value, ast.Constant)
                            and isinstance(sub.value.value, str)
                        ):
                            names.add(sub.value.value)
    return names


def _nlu_example_counts() -> dict:
    data = _yaml(NLU_FILE)
    counts = {}
    for entry in data["nlu"]:
        examples = entry["examples"]
        if isinstance(examples, str):
            counts[entry["intent"]] = sum(
                1 for line in examples.splitlines() if line.strip().startswith("- ")
            )
        else:
            counts[entry["intent"]] = len(examples)
    return counts


def _intents_covered_by_stories_or_rules() -> set:
    covered = set()
    for path in (STORIES_FILE, RULES_FILE):
        data = _yaml(path)
        blocks = (data.get("stories") or []) + (data.get("rules") or [])
        for block in blocks:
            for step in block.get("steps") or []:
                if isinstance(step, dict) and "intent" in step:
                    covered.add(step["intent"])
    return covered


def _static_url_text(node) -> str:
    """Literal portion of a URL expression (f-strings contribute their parts)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant):
                parts.append(value.value)
            else:
                parts.append("{}")
        return "".join(parts)
    return ""


def _settings_attr_hint(node) -> str:
    """Attribute name inside an f-string settings reference (e.g. the
    ``image_service_url`` in ``f"{get_settings().image_service_url}/..."``)."""
    if isinstance(node, ast.JoinedStr):
        for value in node.values:
            if isinstance(value, ast.FormattedValue):
                for sub in ast.walk(value):
                    if isinstance(sub, ast.Attribute):
                        return sub.attr
    return ""


def _post_json_targets():
    """(settings_attr, url_text, payload_keys) per http_client.post_json call."""
    results = []
    for node in ast.walk(_parse(ACTIONS_FILE)):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "post_json"
        ):
            continue
        url_node = node.args[0] if node.args else None
        payload_node = node.args[1] if len(node.args) > 1 else None
        hint = _settings_attr_hint(url_node)
        url_text = _static_url_text(url_node)
        keys = None
        if isinstance(payload_node, ast.Dict):
            keys = {
                k.value
                for k in payload_node.keys
                if isinstance(k, ast.Constant) and isinstance(k.value, str)
            }
        results.append((hint, url_text, keys))
    return results


def _pydantic_model_fields(path: Path, class_name: str) -> set:
    for node in _parse(path).body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            fields = set()
            for stmt in node.body:
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    fields.add(stmt.target.id)
            return fields
    raise AssertionError(f"class {class_name} not found in {path}")


def _mcp_server_tool_names() -> set:
    for node in _parse(MCP_APP_FILE).body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "TOOL_NAMES":
                    return {
                        elt.value
                        for elt in node.value.elts
                        if isinstance(elt, ast.Constant)
                    }
    raise AssertionError("TOOL_NAMES not found in mcp_server/app.py")


def _mcp_tool_refs_in_rasa_actions() -> set:
    refs = set()
    for node in ast.walk(_parse(ACTIONS_FILE)):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and "/tools/" in node.value
        ):
            tail = node.value.split("/tools/", 1)[1].strip("/")
            if tail and not tail.startswith("{"):
                refs.add(tail)
    return refs


def _scheduled_followup_templates() -> set:
    templates = set()
    for node in ast.walk(_parse(ACTIONS_FILE)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_schedule_followup"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
        ):
            templates.add(node.args[1].value)
    return templates


def _scheduler_template_keys() -> set:
    for node in _parse(SCHEDULER_TASKS_FILE).body:
        if isinstance(node, ast.Assign):
            targets = node.targets
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value = node.value
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and target.id == "TEMPLATES":
                return {
                    k.value
                    for k in value.keys
                    if isinstance(k, ast.Constant)
                }
    raise AssertionError("TEMPLATES not found in scheduler/tasks.py")


def test_domain_actions_implemented_in_actions_py():
    domain = _yaml(DOMAIN_FILE)
    implemented = _implemented_action_names()
    missing = set(domain["actions"]) - implemented
    assert not missing, f"domain actions missing implementations: {sorted(missing)}"


def test_every_intent_has_examples_and_dialogue_coverage():
    domain = _yaml(DOMAIN_FILE)
    counts = _nlu_example_counts()
    covered = _intents_covered_by_stories_or_rules()
    for intent in domain["intents"]:
        assert counts.get(intent, 0) >= 20, (
            f"intent {intent!r} has only {counts.get(intent, 0)} NLU examples"
        )
        assert intent in covered, f"intent {intent!r} appears in no story or rule"


def test_rasa_mcp_tool_refs_match_mcp_server():
    refs = _mcp_tool_refs_in_rasa_actions()
    tool_names = _mcp_server_tool_names()
    assert refs, "no /tools/ references found in rasa actions"
    assert refs <= tool_names, f"rasa references unknown MCP tools: {sorted(refs - tool_names)}"
    tool_funcs = {
        node.name
        for node in _parse(MCP_TOOLS_FILE).body
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")
    }
    assert refs <= tool_funcs, f"MCP tools without implementations: {sorted(refs - tool_funcs)}"
    assert '@app.post("/tools/{tool_name}")' in _read(MCP_APP_FILE)


def test_rasa_select_image_fields_accepted_by_image_service():
    calls = [call for call in _post_json_targets() if "/select_image" in call[1]]
    assert calls, "no /select_image call found in rasa actions"
    sent = set()
    for _, _, keys in calls:
        assert keys is not None, "select_image payload is not a literal dict"
        sent |= keys
    schema_fields = _pydantic_model_fields(IMAGE_SCHEMAS_FILE, "SelectImageRequest")
    assert sent <= schema_fields, (
        f"rasa sends fields image-service does not accept: {sorted(sent - schema_fields)}"
    )


def test_rasa_rag_ask_fields_match_rag_schema():
    calls = [call for call in _post_json_targets() if "/ask" in call[1]]
    assert calls, "no /ask call found in rasa actions"
    sent = set()
    for _, _, keys in calls:
        assert keys is not None, "ask payload is not a literal dict"
        sent |= keys
    schema_fields = _pydantic_model_fields(RAG_APP_FILE, "AskRequest")
    assert sent <= schema_fields, (
        f"rasa sends fields rag-service does not accept: {sorted(sent - schema_fields)}"
    )


def test_rasa_followup_templates_resolve_via_scheduler():
    rasa_templates = _scheduled_followup_templates()
    assert "photo_request_24h" in rasa_templates
    scheduler_templates = _scheduler_template_keys()
    assert "photo_request_24h" in scheduler_templates
    # Templates without a dedicated key must still resolve to sendable text
    # through the general_72h fallback documented in scheduler.tasks.
    assert "general_72h" in scheduler_templates
    import scheduler.tasks as scheduler_tasks

    for template in sorted(rasa_templates):
        text = scheduler_tasks.resolve_template(template)
        assert text and text.strip(), f"template {template!r} resolves to empty text"
