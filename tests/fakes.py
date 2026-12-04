"""测试替身：按顺序消费的 FakeLLM。"""

from __future__ import annotations


class FakeLLM:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        return next(self.responses)
