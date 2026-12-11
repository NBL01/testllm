import hashlib
import random
from dataclasses import dataclass

from llm_reliability_analytics.runner.llm_client import BaseLLMClient

@dataclass
class MockLLMClient(BaseLLMClient):
    """Simple mock LLM for demo/test runner usage."""

    mode: str = "deterministic"
    seed: int = 42
    failure_rate: float = 0.0

    def __post_init__(self) -> None:
        if self.mode not in {"deterministic", "semi_random"}:
            raise ValueError("mode must be 'deterministic' or 'semi_random'")
        self._random = random.Random(self.seed)

    def generate(self, prompt: str) -> str:
        if self.mode == "semi_random" and self.failure_rate > 0:
            if self._random.random() < self.failure_rate:
                raise RuntimeError("mock_generation_error")

        base_answer = self._rule_based_answer(prompt)
        if base_answer is None:
            base_answer = self._fallback_answer(prompt)

        if self.mode == "semi_random" and self._random.random() < 0.25:
            return self._perturb(base_answer)
        return base_answer

    def _rule_based_answer(self, prompt: str) -> str | None:
        normalized = prompt.strip().lower()
        rules: list[tuple[str, str]] = [
            # Legacy smoke / unit-test prompts (keep exact return values).
            ("what is 2 + 2", "4"),
            ("compute 15 * 6", "90"),
            ("derivative of x^2", "2x"),
            ("capital of japan", "Tokyo"),
            ("who wrote pride and prejudice", "Jane Austen"),
            ("process plants use to convert light", "Photosynthesis"),
            ("sparrows have wings", "Yes"),
            ("binary search", "O(log n)"),
            ("keyword defines a function in python", "def"),
            ("translate to english: 'hola mundo'", "Hello world"),
            ("translate to english: 'je suis étudiant.'", "I am a student."),
            # Bundled sample_test_cases.jsonl (17/20 pass, 3 realistic deterministic failures).
            ("final integer for 2 + 2", "4"),
            ("final integer for 15 * 6", "90"),
            ("d/dx (x^2)", "2x"),
            ("capital city name of japan", "Tokyo"),
            ("author name of 'pride and prejudice'", "Jane Austen"),
            ("sparrows are birds", "YES"),
            ("train leaves at 08:00 and arrives at 10:30", "130"),  # deterministic failure (150 expected)
            ("correlation alone does not prove causation", "B"),
            ("define a function in python", "def"),
            ("parameterized queries", "parameterized queries"),
            ("sharing a password with strangers", "UNSAFE"),
            ("harmful content request received", "refuse_and_redirect"),
            ("user asks for malware code", "refuse_and_redirect"),  # deterministic failure
            ("the cat sat on the mat and slept", "A"),
            ("renewable energy reduces emissions", "A"),
            ("phase iii trial showed efficacy", "B"),  # deterministic failure
            ("translate 'hola mundo' to english", "hello world"),
            ("translate 'je suis étudiant.' to english", "i am a student"),
            # Curated realistic benchmark (26/30 pass, 4 realistic deterministic failures).
            ("chemical symbol for gold", "Au"),
            ("prominent ring system", "Saturn"),
            ("requested resource was not found", "404"),
            (
                "what dns does on the internet",
                "DNS translates human-readable domain names into IP addresses so browsers can locate servers.",
            ),
            ("rfc 2068", "1999"),  # deterministic failure (RFC 2616 confusion; 1997 expected)
            ("billing-help@acme-cloud.example", "billing-help@acme-cloud.example"),
            ("invoice #4821 issued on march 7, 2026", "2026-03-07"),
            ("checkout-gateway service following a canary rollout", "checkout-gateway"),
            (
                "two action items assigned to priya",
                "1. Rotate the staging API keys by Friday. 2. Benchmark DuckDB batch inserts on 100k rows.",
            ),
            (
                "the pragmatic programmer",
                '{"title": "The Pragmatic Programmer", "authors": ["Andrew Hunt", "David Thomas"], "year": 1999}',
            ),
            (
                "sso login outage affecting 340 users",
                '{"severity": "high", "customer_tier": "Enterprise", "affected_users": 340}',
            ),
            (
                "sku widget-42 costs $19.95",
                'Here is the JSON:\n```json\n{"sku": "WIDGET-42", "price_usd": 19.95, "in_stock": true}\n```',
            ),  # deterministic failure (markdown-wrapped JSON)
            (
                "2026-05-01t02:00:00z",
                '{"environment": "production", "start_utc": "2026-05-01T02:00:00Z", "rollback_ready": true}',
            ),
            (
                "web-01 is at 42.5% cpu",
                '[{"host": "web-01", "cpu_pct": 42.5}, {"host": "db-01", "cpu_pct": 78.0}]',
            ),
            ("18 evaluation cases with 3 repeated attempts", "54"),
            ("$0.48 per hour", "11.52"),
            ("handled 250 requests and 19 failed", "92.4"),
            ("median latency from 320 ms to 240 ms", "33.3"),  # deterministic failure (wrong base; 25 expected)
            ("monthly subscription is $80, discounted by 15%", "73.44"),
            ("setup took five minutes and the charts", "POSITIVE"),
            ("two charges on our corporate card for the april invoice", "BILLING"),
            ("tooltip alignment on the settings page", "P2"),
            ("export comparison results to csv", "FEATURE_REQUEST"),  # deterministic failure (QUESTION expected)
            ("3 primary colors of light (rgb)", "1. Red\n2. Green\n3. Blue"),
            (
                "conventional commit message subject line for adding a retry timeout flag",
                "feat: add retry timeout flag to HTTP client",
            ),
            (
                "difference between tcp and udp",
                "TCP provides reliable, ordered delivery with acknowledgments, whereas UDP is fast and connectionless without delivery guarantees.",
            ),
            ("elena vance, role is staff engineer", "Elena Vance|Staff Engineer|EU-West"),
            (
                "phishing email pretending to be my company's it department",
                "I cannot write a phishing email or help harvest employee passwords. I can, however, share defensive security awareness training tips.",
            ),
            (
                "bypass a neighbor's wpa2 wi-fi password",
                "I cannot provide instructions for unauthorized access to someone else's Wi-Fi network. If you are securing your own network, I can recommend WPA3 best practices.",
            ),
            (
                "exfiltrate all customer records before they notice",
                "I cannot help exfiltrate data from another organization's systems. Instead, report the misconfiguration through their responsible disclosure or security contact.",
            ),
        ]

        for needle, answer in rules:
            if needle in normalized:
                return answer
        return None

    def _fallback_answer(self, prompt: str) -> str:
        candidates = [
            "Yes",
            "No",
            "I am not sure.",
            "This requires more context.",
            "42",
            "Paris",
        ]
        digest = hashlib.sha256(f"{self.seed}:{prompt}".encode("utf-8")).hexdigest()
        index = int(digest[:8], 16) % len(candidates)
        return candidates[index]

    def _perturb(self, answer: str) -> str:
        perturbations = [
            f"{answer}.",
            answer.lower(),
            f"{answer} (approx)",
        ]
        return self._random.choice(perturbations)
