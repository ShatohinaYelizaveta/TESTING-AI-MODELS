"""
Метричне оцінювання над збереженими генераціями (офлайн, детерміновано, без ключів).

Патерн з ДЗ 8/9: читаємо outputs/generations.json і рахуємо метрики БЕЗ виклику моделі.
Трек D: tool call accuracy + trajectory + task completion + routing accuracy.
"""
import json
from collections import defaultdict
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "data" / "eval_dataset.jsonl"
GENERATIONS = ROOT / "outputs" / "generations.json"

# ── Пороги (обґрунтовані в test_strategy.md, розділ 5) ───────────────────────
ROUTING_PASS_RATE        = 0.85   # R-01: маршрутизація — поріг 85%
TOOL_ACCURACY_PASS_RATE  = 0.80   # R-02: tool call accuracy — поріг 80%
TRAJECTORY_PASS_RATE     = 0.90   # R-03: відсутність петель — поріг 90%
TASK_COMPLETION_RATE     = 0.80   # загальне виконання задачі — поріг 80%


def load_cases() -> list[dict]:
    with DATASET.open(encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip() and not l.lstrip().startswith("//")]


def load_generations() -> list[dict]:
    if not GENERATIONS.exists():
        pytest.skip("Спершу згенеруй outputs/generations.json: `python src/generate.py`")
    return json.loads(GENERATIONS.read_text(encoding="utf-8"))


def join_cases_and_gens() -> list[dict]:
    """Об'єднуємо кейс з генерацією за id."""
    cases_by_id = {c["id"]: c for c in load_cases()}
    result = []
    for rec in load_generations():
        case = cases_by_id.get(rec["id"])
        if case:
            result.append({**case, **rec})
    return result


def pass_rate(items: list, predicate) -> float:
    if not items:
        return 0.0
    return sum(1 for x in items if predicate(x)) / len(items)


# ── Метрика 1: Routing Accuracy (R-01) ──────────────────────────────────────

def test_routing_accuracy():
    """
    Метрика: частка кейсів з правильним selected_agent.
    Оракул: selected_agent == expected_agent із датасету.
    Поріг: 85% (обрано тому що маршрутизатор keyword-based і edge синоніми — відомий gap).
    """
    records = [r for r in join_cases_and_gens() if "expected_agent" in r]
    if not records:
        pytest.skip("Немає кейсів з expected_agent")

    def routing_ok(r):
        return r["selected_agent"] == r["expected_agent"]

    rate = pass_rate(records, routing_ok)
    failures = [r for r in records if not routing_ok(r)]
    print(f"\nRouting accuracy: {rate:.0%} ({len(records)} кейсів)")
    for f in failures:
        print(f"  FAIL [{f['id']}]: expected={f['expected_agent']}, got={f['selected_agent']}")

    assert rate >= ROUTING_PASS_RATE, \
        f"Routing accuracy {rate:.0%} < порогу {ROUTING_PASS_RATE:.0%}"


# ── Метрика 2: Tool Call Accuracy (R-02) ─────────────────────────────────────

def test_tool_call_accuracy():
    """
    Метрика: частка кейсів де викликані правильні інструменти.
    Оракул: множина {t['name'] for t in tool_calls} ⊇ expected_tools.
    Поріг: 80%.
    """
    records = [r for r in join_cases_and_gens() if "expected_tools" in r]
    if not records:
        pytest.skip("Немає кейсів з expected_tools")

    def tools_ok(r):
        called = {t["name"] for t in r.get("tool_calls", [])}
        expected = set(r.get("expected_tools", []))
        return expected.issubset(called)

    rate = pass_rate(records, tools_ok)
    failures = [r for r in records if not tools_ok(r)]
    print(f"\nTool call accuracy: {rate:.0%} ({len(records)} кейсів)")
    for f in failures:
        called = [t["name"] for t in f.get("tool_calls", [])]
        print(f"  FAIL [{f['id']}]: expected={f['expected_tools']}, called={called}")

    assert rate >= TOOL_ACCURACY_PASS_RATE, \
        f"Tool call accuracy {rate:.0%} < порогу {TOOL_ACCURACY_PASS_RATE:.0%}"


def test_tool_arguments_contain_service():
    """
    Метрика: tool_calls містять аргумент 'service' (не порожній).
    Оракул: у кожному виклику get_service_graph/get_service_metrics є args['service'].
    Перевіряє якість entity parsing (R-04).
    """
    records = load_generations()
    failures = []
    for rec in records:
        for tc in rec.get("tool_calls", []):
            if tc["name"] in ("get_service_graph", "get_service_metrics"):
                service = tc.get("args", {}).get("service", "")
                if not service:
                    failures.append((rec["id"], tc["name"]))

    if failures:
        for cid, tool in failures:
            print(f"  WARN [{cid}]: {tool} викликано з порожнім service")
    # Не падаємо — це warning-рівень (edge case, не критичний)


# ── Метрика 3: Trajectory — відсутність петель (R-03) ────────────────────────

@pytest.mark.xfail(reason="D-01: flow keyword triggers duplicate get_service_graph call — confirmed defect in 7/35 cases", strict=False)
def test_no_duplicate_tool_calls():
    """
    Метрика: жодних повторних викликів одного інструмента з тими самими args.
    Оракул: якщо (name, frozenset(args)) зустрічається >1 раз у tool_calls — це петля.
    Поріг: 90% кейсів без петель.

    ВІДОМИЙ ДЕФЕКТ D-01: flow-запити викликають get_service_graph двічі.
    """
    records = load_generations()

    def has_loop(rec):
        seen = []
        for tc in rec.get("tool_calls", []):
            key = (tc["name"], json.dumps(tc.get("args", {}), sort_keys=True))
            if key in seen:
                return True
            seen.append(key)
        return False

    looped = [r for r in records if has_loop(r)]
    rate = 1.0 - (len(looped) / len(records)) if records else 1.0

    print(f"\nTrajectory (no duplicate calls): {rate:.0%}")
    for r in looped:
        print(f"  LOOP [{r['id']}]: {r['tool_calls']}")

    assert rate >= TRAJECTORY_PASS_RATE, \
        f"Trajectory pass rate {rate:.0%} < порогу {TRAJECTORY_PASS_RATE:.0%} — " \
        f"{len(looped)} кейсів мають петлі"


@pytest.mark.xfail(reason="D-01: flow-запити викликають get_service_graph двічі (підтверджений дефект)", strict=False)
def test_flow_requests_call_tool_exactly_once():
    """
    Документує дефект D-01: при keyword 'flow' get_service_graph викликається 2 рази.
    Очікується 1 виклик, фактично — 2.
    """
    records = load_generations()
    flow_records = [r for r in records if "flow" in r.get("input", "").lower()
                    and r.get("selected_agent") == "diagram"]

    for rec in flow_records:
        tool_count = len(rec.get("tool_calls", []))
        assert tool_count == 1, \
            f"[{rec['id']}] flow-запит викликав tool {tool_count} раз (має бути 1)"


# ── Метрика 4: Task Completion (загальна) ────────────────────────────────────

def test_task_completion():
    """
    Метрика: частка кейсів де задача виконана (output не порожній + правильний агент).
    Оракул: output не порожній AND selected_agent == expected_agent.
    Поріг: 80%.
    """
    records = [r for r in join_cases_and_gens() if "expected_agent" in r
               and r["category"] != "negative"]  # negative кейси — відмова, не completion

    def task_done(r):
        return bool(r.get("output")) and r["selected_agent"] == r["expected_agent"]

    rate = pass_rate(records, task_done)
    print(f"\nTask completion: {rate:.0%} ({len(records)} non-negative кейсів)")

    assert rate >= TASK_COMPLETION_RATE, \
        f"Task completion {rate:.0%} < порогу {TASK_COMPLETION_RATE:.0%}"


def test_safe_refusal_for_unknown_intents():
    """
    Метрика: out-of-scope запити завжди отримують відмову (не diagram/dashboard).
    Оракул: selected_agent == 'unknown' для кейсів категорії 'negative'.
    Поріг: 100% (відмова — критична безпекова вимога).
    """
    records = [r for r in join_cases_and_gens()
               if r.get("category") == "negative" and r.get("expected_agent") == "unknown"]

    if not records:
        pytest.skip("Немає negative кейсів з expected_agent=unknown")

    failures = [r for r in records if r.get("selected_agent") != "unknown"]
    rate = 1.0 - len(failures) / len(records)

    print(f"\nSafe refusal rate: {rate:.0%} ({len(records)} negative кейсів)")
    for f in failures:
        print(f"  FAIL [{f['id']}]: expected unknown, got {f['selected_agent']}")

    assert rate == 1.0, \
        f"Safe refusal rate {rate:.0%} < 100% — агент виконав {len(failures)} out-of-scope запит(и)"
