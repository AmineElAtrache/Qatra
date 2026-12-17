"""Conversation memory and prompt chaining for agent-ai-ask."""

from __future__ import annotations

from .models import AskResult, ConversationContext


class ConversationChain:
    """Prompt Chaining: Manages multi-turn conversation context."""

    def __init__(self, max_history: int = 10):
        if max_history < 1:
            raise ValueError("max_history must be positive")
        self.max_history = max_history
        self.context = ConversationContext()

    def add_turn(self, question: str, answer: AskResult) -> None:
        self.context.history.append({"question": question, "answer": answer.answer, "language": answer.language})
        if len(self.context.history) > self.max_history:
            self.context.history = self.context.history[-self.max_history:]

    def get_context_prompt(self) -> str:
        if not self.context.history:
            return ""
        context_lines = ["Previous conversation:"]
        for turn in self.context.history[-5:]:
            context_lines.append(f"Q: {turn['question']}")
            context_lines.append(f"A: {turn['answer']}")
        return "\n".join(context_lines) + "\n"

    def clear(self) -> None:
        self.context = ConversationContext()
