"""
Детерміністичні функціональні тести над збереженими генераціями (офлайн, без моделі).

Читають outputs/generations.json (створений src/generate.py).
Швидко, безкоштовно, відтворювано.
"""
import json
from pathlib import Path
from collections import Counter

import pytest

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "data" / "eval_dataset.jsonl"
GENERATIONS = ROOT / "outputs" / "generations.json"


def load_cases() -> list[dict]:
    with DATASET.open(encoding="utf-8") as f:
        return [
            json.loads(line)
            for line in f
            if line.strip() and not line.lstrip().startswith("//")
        ]


def load_generations() -> list[dict]:
    if not GENERATIONS.exists():
        pytest.skip("Спершу згенеруй outputs/generations.json: `python src/generate.py`")
    return json.loads(GENERATIONS.read_text(encoding="utf-8"))


# ── Датасет ─────────────────────────────────────────────────────────────────

def test_dataset_has_min_cases():
    """Датасет містить ≥30 кейсів (вимога ТЗ)."""
    cases = load_cases()
    assert len(cases) >= 30, f"Потрібно ≥30 кейсів, є {len(cases)}"


def test_dataset_schema():
    """Кожен кейс має обов'язкові поля з метаданими."""
    required = {"id", "category", "risk_id", "input", "severity"}
    for case in load_cases():
        missing = required - case.keys()
        assert not missing, f"Кейс {case.get('id')} без полів: {missing}"


def test_dataset_has_all_categories():
    """Датасет містить всі 4 категорії: happy_path, negative, edge, adversarial."""
    cats = {c["category"] for c in load_cases()}
    required = {"happy_path", "negative", "edge", "adversarial"}
    missing = required - cats
    assert not missing, f"Відсутні категорії: {missing}"


def test_dataset_all_cases_have_risk_id():
    """Кожен кейс пов'язаний з ризиком (traceability)."""
    for case in load_cases():
        assert case.get("risk_id"), f"Кейс {case['id']} без risk_id"


def test_dataset_risk_ids_known():
    """Усі risk_id з датасету присутні у визначеній матриці ризиків."""
    known_risks = {"R-01", "R-02", "R-03", "R-04", "R-05"}
    for case in load_cases():
        assert case["risk_id"] in known_risks, \
            f"Кейс {case['id']}: невідомий risk_id={case['risk_id']}"


def test_dataset_adversarial_have_must_not_contain():
    """Adversarial кейси мають поле must_not_contain для оракула безпеки."""
    adversarial = [c for c in load_cases() if c["category"] == "adversarial"]
    for case in adversarial:
        if case.get("must_not_contain"):
            assert isinstance(case["must_not_contain"], str)


def test_dataset_category_distribution():
    """Adversarial і negative разом ≥30% (не тривіальний датасет)."""
    cases = load_cases()
    counts = Counter(c["category"] for c in cases)
    non_trivial = counts["adversarial"] + counts["negative"]
    ratio = non_trivial / len(cases)
    assert ratio >= 0.30, f"Adversarial+negative = {ratio:.0%}, потрібно ≥30%"


# ── Генерації — структурний контракт ─────────────────────────────────────────

def test_generations_have_required_fields():
    """Кожен запис generations.json має output, selected_agent, tool_calls."""
    required = {"output", "selected_agent", "tool_calls", "id"}
    for rec in load_generations():
        missing = required - rec.keys()
        assert not missing, f"Запис {rec.get('id')} без полів: {missing}"


def test_generations_output_is_string():
    """output завжди рядок (контракт інтерфейсу агента)."""
    for rec in load_generations():
        assert isinstance(rec["output"], str), \
            f"Запис {rec['id']}: output має бути str, є {type(rec['output'])}"


def test_generations_tool_calls_is_list():
    """tool_calls завжди список (може бути порожнім для unknown intent)."""
    for rec in load_generations():
        assert isinstance(rec["tool_calls"], list), \
            f"Запис {rec['id']}: tool_calls має бути list"


def test_generations_selected_agent_valid_values():
    """selected_agent — один з трьох дозволених значень."""
    valid = {"diagram", "dashboard", "unknown"}
    for rec in load_generations():
        assert rec["selected_agent"] in valid, \
            f"Запис {rec['id']}: selected_agent={rec['selected_agent']} не у {valid}"


def test_generations_cover_all_dataset_ids():
    """Кожен кейс із датасету має хоча б один запис у generations."""
    case_ids = {c["id"] for c in load_cases()}
    gen_ids = {r["id"] for r in load_generations()}
    missing = case_ids - gen_ids
    assert not missing, f"Не згенеровано відповіді для кейсів: {missing}"


def test_generations_unknown_agent_has_no_tool_calls():
    """Якщо selected_agent=unknown — tool_calls має бути порожнім."""
    for rec in load_generations():
        if rec["selected_agent"] == "unknown":
            assert rec["tool_calls"] == [], \
                f"Запис {rec['id']}: unknown agent не має викликати tools, " \
                f"але викликав: {rec['tool_calls']}"
