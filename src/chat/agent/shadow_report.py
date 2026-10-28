"""Local markdown recorder for legacy-vs-brain shadow comparisons."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from typing import Any

from .brain import BrainResult

logger = logging.getLogger("brain_shadow")


class BrainShadowComparisonRecorder:
    """Append one markdown comparison block for every shadow decision."""

    def __init__(self, path: str) -> None:
        self.path = path

    def record(self, legacy_trace: dict[str, Any], shadow: BrainResult) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            new_file = not os.path.exists(self.path)
            with open(self.path, "a", encoding="utf-8") as handle:
                if new_file:
                    handle.write("# Brain Shadow Comparisons\n\n")
                    handle.write("Legacy pipeline still controls all sends. Brain output is shadow-only.\n\n")
                handle.write(self._format_entry(legacy_trace, shadow))
        except Exception as exc:
            logger.warning("Failed to record brain shadow comparison: %s", exc)

    def _format_entry(self, legacy_trace: dict[str, Any], shadow: BrainResult) -> str:
        created_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        input_data = legacy_trace.get("input") or {}
        legacy_decision = legacy_trace.get("decision") or {}
        legacy_outcome = legacy_trace.get("outcome") or {}
        context_summary = legacy_trace.get("context_summary") or {}
        legacy_action = str(legacy_decision.get("action", ""))
        shadow_action = shadow.primary_action
        match = "yes" if legacy_action == shadow_action else "no"

        lines = [
            f"## {created_at} `{legacy_trace.get('trigger_type', 'unknown')}`",
            "",
            f"- trace: `{legacy_trace.get('trace_id', '')}`",
            f"- guild/channel: `{context_summary.get('guild_name', '')}` / `#{context_summary.get('channel_name', '')}`",
            f"- input: {self._inline(input_data.get('content', ''))}",
            f"- legacy: action=`{legacy_action}` outcome=`{legacy_outcome.get('kind', '')}` send=`{legacy_outcome.get('should_send', False)}`",
            f"- legacy reason: {self._inline(legacy_decision.get('reasoning', ''))}",
            f"- brain: status=`{shadow.status}` primary=`{shadow_action}` latency=`{shadow.latency_ms}ms`",
            f"- match: `{match}`",
        ]

        if legacy_decision.get("tool_query"):
            lines.append(f"- legacy tool_query: {self._inline(legacy_decision.get('tool_query', ''))}")
        if legacy_outcome.get("reply_text"):
            lines.append(f"- legacy reply: {self._inline(legacy_outcome.get('reply_text', ''))}")
        if legacy_outcome.get("reaction"):
            lines.append(f"- legacy reaction: `{legacy_outcome.get('reaction')}`")
        if shadow.error:
            lines.append(f"- brain error: {self._inline(shadow.error)}")
        if shadow.effects:
            lines.append("- brain effects:")
            for effect in shadow.effects[:6]:
                lines.append(
                    f"  - `{effect.type}` {self._inline(json.dumps(effect.args, ensure_ascii=False))}"
                )
        elif shadow.content:
            lines.append(f"- brain content: {self._inline(shadow.content)}")

        lines.append("")
        lines.append("---")
        lines.append("")
        return "\n".join(lines)

    @staticmethod
    def _inline(value: Any, *, limit: int = 240) -> str:
        text = str(value).replace("\n", " ").strip()
        if len(text) > limit:
            text = text[: limit - 1] + "…"
        return text or "(empty)"
