"""Stage 2 proposal contract. Pure validation: no I/O, provider calls, or mutations.

Grounding and grants are TRUSTED caller inputs, never fields supplied by the model.
This validator verifies provenance, not arbitrary natural-language entailment.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import re
from typing import Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .memory.policy import PrivacyError, check_text, normalize, semantic_fact

MAX_PROPOSALS = 4
MAX_OUTPUT_BYTES = 16_384
Category = Literal["interest", "project", "preference", "goal", "fact", "other", "sensitive"]
Action = Literal["NONE", "SAVE", "UPDATE", "DELETE", "CLARIFY", "SUGGEST_L5"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


class Evidence(StrictModel):
    message_id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    start: int = Field(ge=0, le=8000)
    end: int = Field(gt=0, le=8000)

    @model_validator(mode="after")
    def ordered(self):
        if self.end <= self.start:
            raise ValueError("Invalid evidence range")
        return self


class RecordReference(StrictModel):
    id: int = Field(gt=0)
    revision: int = Field(gt=0)


class Proposal(StrictModel):
    action: Action
    fact: str | None = Field(max_length=500)
    category: Category | None
    evidence: tuple[Evidence, ...] = Field(max_length=3)
    record: RecordReference | None
    requires_clarification: bool

    @model_validator(mode="after")
    def shape(self):
        if self.requires_clarification != (self.action == "CLARIFY"):
            raise ValueError("Invalid clarification state")
        if self.action == "NONE":
            if self.fact is not None or self.category is not None or self.evidence or self.record:
                raise ValueError("NONE must be empty")
        elif self.action == "CLARIFY":
            if self.fact is not None or self.category is not None or self.record or not self.evidence:
                raise ValueError("Clarification must not assert a fact or target")
        else:
            if not self.fact or not self.fact.strip() or self.category is None or not self.evidence:
                raise ValueError("Fact, category and evidence required")
            if (self.action in {"UPDATE", "DELETE", "SUGGEST_L5"}) != (self.record is not None):
                raise ValueError("Invalid record reference")
        return self


class DecisionBatch(StrictModel):
    proposals: tuple[Proposal, ...] = Field(min_length=1, max_length=MAX_PROPOSALS)
    recall_terms: tuple[str, ...] = Field(default=(), max_length=3)

    @model_validator(mode="after")
    def exclusive_none(self):
        if len(self.proposals) != 1 and any(p.action == "NONE" for p in self.proposals):
            raise ValueError("NONE must stand alone")
        if self.recall_terms and (
            self.proposals[0].action != "NONE"
            or any(not re.fullmatch(r"[\w-]{3,40}(?: [\w-]{2,40}){0,2}", term)
                   or not any(letter.isalpha() for letter in term) for term in self.recall_terms)
        ):
            raise ValueError("Recall requires NONE and up to three short search phrases")
        return self


@dataclass(frozen=True)
class UserMessage:
    text: str = field(repr=False)
    role: str = "user"


@dataclass(frozen=True)
class GroundedFact:
    """Caller-attested interpretation of exact user evidence; not a model confidence score."""
    fact: str = field(repr=False)
    category: str
    evidence: tuple[Evidence, ...]
    sensitivity: Literal["unknown", "non_sensitive", "sensitive"] = "unknown"
    slot: str | None = None
    value: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class RecordSnapshot:
    id: int
    owner: str = field(repr=False)
    revision: int
    fact: str = field(repr=False)
    category: str
    level: int
    expires_at: datetime | None = None
    slot: str | None = None
    value: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class DeleteGrant:
    """Explicit user authorization already checked by the trusted caller."""
    record: RecordReference
    evidence: tuple[Evidence, ...]


@dataclass(frozen=True)
class ValidationContext:
    authenticated_owner: str = field(repr=False)
    messages: Mapping[str, UserMessage] = field(repr=False)
    grounded_facts: tuple[GroundedFact, ...] = field(default=(), repr=False)
    records: tuple[RecordSnapshot, ...] = field(default=(), repr=False)
    sensitive_authorizations: tuple[GroundedFact, ...] = field(default=(), repr=False)
    delete_authorizations: tuple[DeleteGrant, ...] = field(default=(), repr=False)
    protected_update_authorizations: tuple[DeleteGrant, ...] = field(default=(), repr=False)
    now: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class DecisionResult:
    valid: bool
    proposals: tuple[Proposal, ...] = field(default=(), repr=False)
    reason: str = "accepted"  # Fixed codes only; never raw model output/errors.


def _evidence_valid(evidence, context):
    if len(set(evidence)) != len(evidence):
        return False
    for item in evidence:
        message = context.messages.get(item.message_id)
        if (message is None or message.role != "user" or item.end > len(message.text)
                or not message.text[item.start:item.end].strip()):
            return False
    return True


def _identity(fact, category, slot=None, value=None):
    if slot is not None:
        return ("slot", slot), value
    identity, polarity = semantic_fact(fact, category)
    return (("semantic", identity), polarity) if identity else (("text", normalize(fact)), normalize(fact))


def _unique_json(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def validate_decisions(raw: str | bytes, context: ValidationContext) -> DecisionResult:
    """Validate an entire batch atomically. Invalid means zero accepted proposals.

    Even valid proposals are NOT execution authority. Later stages must recheck
    revisions, ownership, expiry, grants, quota and policy inside a transaction.
    """
    try:
        if not isinstance(raw, (str, bytes)) or len(raw.encode() if isinstance(raw, str) else raw) > MAX_OUTPUT_BYTES:
            return DecisionResult(False, reason="malformed")
        # Reject duplicate keys before Pydantic can silently choose a last value.
        parsed = json.loads(raw, object_pairs_hook=_unique_json)
        batch = DecisionBatch.model_validate_json(json.dumps(parsed))
        if len(set(batch.proposals)) != len(batch.proposals):
            return DecisionResult(False, reason="conflicting_batch")
        if not context.authenticated_owner or context.now.tzinfo is None:
            return DecisionResult(False, reason="invalid_context")
        ids = [r.id for r in context.records]
        if len(set(ids)) != len(ids):
            return DecisionResult(False, reason="invalid_context")
        seen_facts, seen_records, seen_slots = set(), set(), {}
        for proposal in batch.proposals:
            if not _evidence_valid(proposal.evidence, context):
                return DecisionResult(False, reason="evidence")
            if proposal.action in {"NONE", "CLARIFY"}:
                continue
            target = None
            if proposal.record:
                target = next((r for r in context.records if r.id == proposal.record.id), None)
                if (target is None or any(type(v) is not int for v in (target.id, target.revision, target.level))
                        or target.owner != context.authenticated_owner
                        or target.revision != proposal.record.revision or target.level not in range(1, 6)
                        or (target.expires_at is not None and target.expires_at <= context.now)):
                    return DecisionResult(False, reason="record")
                if target.id in seen_records:
                    return DecisionResult(False, reason="conflicting_batch")
                seen_records.add(target.id)
                if proposal.category != target.category:
                    return DecisionResult(False, reason="record")
                if (proposal.action == "UPDATE" and target.level == 5
                        and DeleteGrant(proposal.record, proposal.evidence) not in context.protected_update_authorizations):
                    return DecisionResult(False, reason="protected_record")
            if proposal.action == "DELETE":
                grant = DeleteGrant(proposal.record, proposal.evidence)
                if grant not in context.delete_authorizations or normalize(proposal.fact) != normalize(target.fact):
                    return DecisionResult(False, reason="delete_not_authorized")
                continue
            if (len(re.findall(r"\w+", proposal.fact)) < 3
                    or re.search(r"[?]", proposal.fact)
                    or re.search(r"\b(?:it|this|that|them|these|those)\s*[.!]?$", proposal.fact, re.I)):
                return DecisionResult(False, reason="meaningless_fact")
            grounding = next((g for g in context.grounded_facts
                              if normalize(g.fact) == normalize(proposal.fact)
                              and g.category == proposal.category and g.evidence == proposal.evidence), None)
            if grounding is None:
                return DecisionResult(False, reason="ungrounded")
            if grounding.slot is not None and (not isinstance(grounding.slot, str) or not grounding.slot.strip()
                    or not isinstance(grounding.value, str) or not grounding.value.strip()):
                return DecisionResult(False, reason="invalid_context")
            if grounding.sensitivity not in {"non_sensitive", "sensitive"}:
                return DecisionResult(False, reason="privacy")
            sensitive_ok = grounding in context.sensitive_authorizations
            check_text(proposal.fact, proposal.category, automatic=False,
                       sensitivity=grounding.sensitivity, confirm_sensitive=sensitive_ok)
            # Check source evidence too: a paraphrase must not launder a credential.
            for evidence in proposal.evidence:
                source = context.messages[evidence.message_id].text[evidence.start:evidence.end]
                check_text(source, proposal.category, automatic=False,
                           sensitivity=grounding.sensitivity, confirm_sensitive=sensitive_ok)
            if proposal.action == "SUGGEST_L5":
                if target.level == 5 or normalize(target.fact) != normalize(proposal.fact):
                    return DecisionResult(False, reason="invalid_l5_suggestion")
            key = (proposal.category, normalize(proposal.fact))
            if key in seen_facts:
                return DecisionResult(False, reason="conflicting_batch")
            seen_facts.add(key)
            identity, value = _identity(proposal.fact, proposal.category, grounding.slot, grounding.value)
            if identity in seen_slots:
                return DecisionResult(False, reason="conflicting_batch")
            seen_slots[identity] = value
            for existing in context.records:
                if existing.owner != context.authenticated_owner or (target and existing.id == target.id):
                    continue
                if existing.expires_at is not None and existing.expires_at <= context.now:
                    continue
                existing_identity, existing_value = _identity(existing.fact, existing.category, existing.slot, existing.value)
                if normalize(existing.fact) == normalize(proposal.fact) or identity == existing_identity:
                    return DecisionResult(False, reason="duplicate" if value == existing_value else "conflict")
            if proposal.action == "UPDATE" and normalize(target.fact) == normalize(proposal.fact):
                return DecisionResult(False, reason="duplicate")
        return DecisionResult(True, batch.proposals)
    except (ValidationError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError, PrivacyError):
        return DecisionResult(False, reason="invalid")
