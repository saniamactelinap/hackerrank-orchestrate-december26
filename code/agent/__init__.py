"""Evidence-grounded LLM reasoning, orchestration, and traceability layer."""

from .orchestrator import AgentDecisionResult, CampaignOrchestrator
from .prompts import AGENT_REASONING_JSON_SCHEMA, AGENT_SYSTEM_PROMPT, build_structured_evidence_packet
from .reasoning import EvidenceGroundedReasoner, ReasoningResult, validate_decision_grounding
from .trace_logger import AgentTraceRecord, TraceLogger, summarize_trace_file

__all__ = [
    "AGENT_REASONING_JSON_SCHEMA",
    "AGENT_SYSTEM_PROMPT",
    "AgentDecisionResult",
    "AgentTraceRecord",
    "CampaignOrchestrator",
    "EvidenceGroundedReasoner",
    "ReasoningResult",
    "TraceLogger",
    "build_structured_evidence_packet",
    "summarize_trace_file",
    "validate_decision_grounding",
]
