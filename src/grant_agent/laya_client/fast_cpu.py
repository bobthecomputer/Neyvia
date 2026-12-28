"""The small LAYA model inside this process, for tools that do not go through the service."""
from __future__ import annotations

import threading

from .contracts import QuestionSets, labels, probabilities

MAX_QUESTIONS, MAX_CHARACTERS = 12, 200_000


class FastCPU:
    def __init__(self, project, candidate=None):
        from ..laya_models import TOOLS, system1
        self.runtime = system1("small").SmallModel(project, candidate)
        self.identity = self.runtime.identity
        self.sets = QuestionSets(TOOLS / "question_sets")
        self.lock = threading.Lock()

    def decide(self, request):
        """An uncalibrated estimate for each question; the policy is always to ask someone better."""
        if "state" not in request:
            raise ValueError("state is required")
        questions, set_hash = self.sets.resolve(request)
        if len(questions) > MAX_QUESTIONS or len(str(request["state"])) > MAX_CHARACTERS:
            raise ValueError("Decision exceeds the bounded CPU request budget")
        with self.lock:
            response = self.runtime.predict(request["state"], questions)
        for qid, question in questions.items():
            values = probabilities(response["answers"][qid], question)
            if set(values) != set(labels(question)):
                raise ValueError("Model returned mismatched option identities")
            best = max(values, key=values.get)
            response["answers"][qid].update(p=values, p_base=values, answer=best, top_probability=values[best],
                                            source="laya", policy="escalate", policy_reason="uncalibrated_estimate")
        return {**response, "identity": self.identity, "memory_enabled": False, "durable": False, "set_hash": set_hash}
