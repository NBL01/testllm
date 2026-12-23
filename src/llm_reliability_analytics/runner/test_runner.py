import json
from collections.abc import Callable
from time import perf_counter
from uuid import uuid4

from llm_reliability_analytics.models.domain import TestCase, TestResult
from llm_reliability_analytics.runner.llm_client import FATAL_PROVIDER_ERRORS, BaseLLMClient, LLMGeneration
from llm_reliability_analytics.runner.mock_client import MockLLMClient

RAW_LIMIT = 65_536


def cut_raw(raw: str | None) -> str | None:
    if raw is None or len(raw) <= RAW_LIMIT:
        return raw
    return f"{raw[:RAW_LIMIT]}... [truncated, {len(raw)} characters in total]"


def _target_result_json(generation: LLMGeneration | None) -> str | None:
    if generation is None or (generation.raw is None and generation.contexts is None and generation.tool_calls is None):
        return None
    parts = {"raw": cut_raw(generation.raw), "contexts": generation.contexts, "tool_calls": generation.tool_calls, "metadata": generation.metadata}
    return json.dumps({name: value for name, value in parts.items() if value is not None}, ensure_ascii=False)


class RunAborted(RuntimeError):
    """A fatal provider error stopped the run; carries the attempts completed before it."""

    def __init__(self, cause: Exception, partial_results: list[TestResult]) -> None:
        super().__init__(str(cause))
        self.cause = cause
        self.partial_results = partial_results


class TestRunner:
    """Minimal runner that executes prompts and captures latency.

    Scoring is intentionally handled in the oracle layer, not here.
    """

    def __init__(self, llm_client: BaseLLMClient | None = None) -> None:
        self.llm_client = llm_client or MockLLMClient()

    def run(
        self,
        test_cases: list[TestCase],
        run_id: str | None = None,
        repeats_per_case: int = 1,
        seed: int | None = None,
        on_attempt: Callable[[int, int], bool] | None = None,
        on_result: Callable[[TestResult], None] | None = None,
    ) -> list[TestResult]:
        """Run every attempt; `on_result(result)` runs before `on_attempt(done, total)`.

        `on_attempt(done, total)` returning False stops early with partial results.
        """
        if repeats_per_case < 1:
            raise ValueError("repeats_per_case must be >= 1")

        active_run_id = run_id or str(uuid4())
        results: list[TestResult] = []
        total = len(test_cases) * repeats_per_case

        for test_case in test_cases:
            for attempt_index in range(1, repeats_per_case + 1):
                start = perf_counter()
                actual_answer: str | None = None
                error_type: str | None = None
                explanation: str | None = None
                generation: LLMGeneration | None = None
                latency_source = "measured"
                latency_ms = 0.0

                try:
                    generation = self.llm_client.generate_with_metadata(
                        test_case.prompt, seed=None if seed is None else seed + attempt_index - 1  # repeats must differ
                    )
                    actual_answer = generation.text
                    measured_latency_ms = (perf_counter() - start) * 1000 - generation.overhead_ms
                    if generation.latency_ms is not None:
                        latency_ms = float(generation.latency_ms)
                        latency_source = "provider_reported"
                    else:
                        latency_ms = measured_latency_ms
                except FATAL_PROVIDER_ERRORS as exc:
                    raise RunAborted(exc, results) from exc
                except Exception as exc:  # noqa: BLE001 - per-attempt failures are evidence
                    error_type = type(exc).__name__
                    generation = getattr(exc, "generation", None)
                    explanation = str(exc)[:1000] if generation is not None else None
                    latency_ms = (perf_counter() - start) * 1000

                result = TestResult(
                    run_id=active_run_id,
                    test_case_id=test_case.id,
                    attempt_index=attempt_index,
                    category=test_case.category,
                    test_source=test_case.test_source.value,
                    dataset_version=test_case.dataset_version,
                    raw_output=actual_answer,
                    actual_answer=actual_answer,
                    is_correct=False,
                    score=0.0,
                    latency_ms=latency_ms,
                    latency_source=latency_source,
                    error_type=error_type,
                    explanation=explanation,
                    target_result_json=_target_result_json(generation),
                )
                results.append(result)
                if on_result is not None:
                    on_result(result)
                if on_attempt is not None and on_attempt(len(results), total) is False:
                    return results

        return results
