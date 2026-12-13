"""Evidence-grounded LLM reasoning, orchestration, and traceability layer."""

from .deterministic_synthesizer import DeterministicOfflineProvider, synthesize_deterministic_decision
from .orchestrator import AgentDecisionResult, CampaignOrchestrator
from .prompts import AGENT_REASONING_JSON_SCHEMA, AGENT_SYSTEM_PROMPT, build_structured_evidence_packet
from .reasoning import EvidenceGroundedReasoner, ReasoningResult, validate_decision_grounding
from .trace_logger import AgentTraceRecord, TraceLogger, load_traces_by_case, summarize_trace_file

__all__ = [
    "AGENT_REASONING_JSON_SCHEMA",
    "AGENT_SYSTEM_PROMPT",
    "AgentDecisionResult",
    "AgentTraceRecord",
    "CampaignOrchestrator",
    "DeterministicOfflineProvider",
    "EvidenceGroundedReasoner",
    "ReasoningResult",
    "TraceLogger",
    "build_structured_evidence_packet",
    "load_traces_by_case",
    "summarize_trace_file",
    "synthesize_deterministic_decision",
    "validate_decision_grounding",
]
