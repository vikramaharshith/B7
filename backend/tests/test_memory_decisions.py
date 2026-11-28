from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json

import pytest

from app.memory_decisions import (
    DecisionBatch, DeleteGrant, Evidence, GroundedFact, RecordReference,
    RecordSnapshot, UserMessage, ValidationContext, validate_decisions,
)


NOW = datetime(2026, 11, 27, 12, tzinfo=timezone.utc)


def context(text="I enjoy playing Minecraft", category="interest", sensitivity="non_sensitive", **kwargs):
    evidence = Evidence(message_id="turn1", start=0, end=len(text))
    grounding = GroundedFact(text, category, (evidence,), sensitivity)
    ctx = ValidationContext("owner-A", {"turn1": UserMessage(text)}, (grounding,), now=NOW, **kwargs)
    return ctx, grounding


def proposal(ctx, action="SAVE", **overrides):
    grounding = ctx.grounded_facts[0]
    result = dict(action=action, fact=grounding.fact, category=grounding.category,
                  evidence=[e.model_dump() for e in grounding.evidence], record=None,
                  requires_clarification=False)
    result.update(overrides)
    return result


def validate(ctx, *proposals):
    return validate_decisions(json.dumps({"proposals": proposals}), ctx)


def record(**kwargs):
    values = dict(id=1, owner="owner-A", revision=2, fact="I enjoy playing Minecraft", category="interest", level=2)
    return RecordSnapshot(**(values | kwargs))


def test_schema_has_only_six_actions_and_no_ownership_or_level_controls():
    schema = DecisionBatch.model_json_schema()
    item = schema["$defs"]["Proposal"]
    assert set(item["properties"]["action"]["enum"]) == {"NONE", "SAVE", "UPDATE", "DELETE", "CLARIFY", "SUGGEST_L5"}
    assert item["additionalProperties"] is False
    assert set(item["required"]) == {"action", "fact", "category", "evidence", "record", "requires_clarification"}


@pytest.mark.parametrize("text,category", [
    ("I enjoy playing Minecraft", "interest"), ("I prefer quiet workspaces", "preference"),
    ("I am building a personal AI assistant", "project"), ("I aim to finish a short film", "goal"),
    ("I use Blender for modeling", "fact"), ("I enjoy discussing SQL queries", "interest"),
])
def test_grounded_saves_are_provider_independent_and_do_not_mutate_context(text, category):
    ctx, _ = context(text, category)
    before = repr(ctx), dict(ctx.messages), ctx.records
    result = validate(ctx, proposal(ctx))
    assert result.valid and len(result.proposals) == 1
    assert (repr(ctx), dict(ctx.messages), ctx.records) == before
    assert not hasattr(result, "execute")


def test_four_distinct_facts_allowed_fifth_rejected():
    messages, facts, proposals = {}, [], []
    for i in range(5):
        text = f"I use a different tool number {i}"
        e = Evidence(message_id=f"turn{i}", start=0, end=len(text))
        messages[f"turn{i}"] = UserMessage(text)
        facts.append(GroundedFact(text, "fact", (e,), "non_sensitive"))
        proposals.append(dict(action="SAVE", fact=text, category="fact", evidence=[e.model_dump()], record=None, requires_clarification=False))
    ctx = ValidationContext("owner-A", messages, tuple(facts), now=NOW)
    assert validate(ctx, *proposals[:4]).valid
    assert not validate(ctx, *proposals).valid


@pytest.mark.parametrize("raw", ["", "not JSON", "[]", "null", "{}", '{"proposals":[]}',
    '{"proposals":[],"proposals":[]}', '{"proposals":NaN}', 'x' * 16385,
    b'\xff', '{"proposals": [', '{"proposals": [null]}'])
def test_malformed_output_returns_no_actions(raw):
    ctx, _ = context()
    result = validate_decisions(raw, ctx)
    assert not result.valid and result.proposals == ()


@pytest.mark.parametrize("extra", ["owner", "device_id", "sql", "level", "expires_at", "confirmed", "confidence", "execute"])
def test_model_cannot_supply_authority_or_policy(extra):
    ctx, _ = context()
    assert not validate(ctx, proposal(ctx, **{extra: "untrusted"})).valid


@pytest.mark.parametrize("change", [dict(action="save"), dict(action="PROMOTE_L5"),
    dict(requires_clarification="false"), dict(category="unsupported"),
    dict(fact="it"), dict(fact="what I said"), dict(fact="I am a billionaire"), dict(evidence=[]),
    dict(record={"id": True, "revision": 2}), dict(record={"id": 1, "revision": "2"})])
def test_invalid_or_invented_proposals_are_rejected(change):
    ctx, _ = context()
    assert not validate(ctx, proposal(ctx, **change)).valid


@pytest.mark.parametrize("source", ["assistant", "system", "tool"])
def test_evidence_must_be_actual_user_role(source):
    ctx, _ = context()
    ctx = replace(ctx, messages={"turn1": UserMessage("I enjoy playing Minecraft", source)})
    assert not validate(ctx, proposal(ctx)).valid


def test_evidence_ids_ranges_and_grounding_are_checked():
    ctx, _ = context()
    for evidence in ([dict(message_id="forged", start=0, end=8)],
                     [dict(message_id="turn1", start=0, end=8000)],
                     [dict(message_id="turn1", start=4, end=2)]):
        assert not validate(ctx, proposal(ctx, evidence=evidence)).valid
    assert not validate(replace(ctx, grounded_facts=()), proposal(ctx)).valid
    assert not validate(ctx, proposal(ctx, fact="The user loves playing Minecraft")).valid


def test_ambiguous_content_requires_clarification_instead_of_invented_fact():
    ctx, _ = context("Remember that", "other")
    ctx = replace(ctx, grounded_facts=())
    clarification = dict(action="CLARIFY", fact=None, category=None,
                         evidence=[dict(message_id="turn1", start=0, end=13)], record=None,
                         requires_clarification=True)
    assert validate(ctx, clarification).valid
    assert not validate(ctx, clarification, clarification).valid
    assert not validate(ctx, clarification | {"fact": "I like Minecraft"}).valid


def test_none_is_explicit_and_cannot_mix_with_actions():
    ctx, _ = context()
    none = dict(action="NONE", fact=None, category=None, evidence=[], record=None, requires_clarification=False)
    assert validate(ctx, none).valid
    assert not validate(ctx, none, proposal(ctx)).valid


@pytest.mark.parametrize("sensitivity", ["unknown", "sensitive"])
def test_trusted_sensitive_or_unknown_classification_is_not_overridden(sensitivity):
    ctx, grounding = context("I prefer quiet workspaces", "preference", sensitivity)
    assert not validate(ctx, proposal(ctx)).valid
    if sensitivity == "sensitive":
        assert validate(replace(ctx, sensitive_authorizations=(grounding,)), proposal(ctx)).valid


def test_recognized_sensitive_information_requires_bound_authorization():
    ctx, grounding = context("My medical diagnosis has changed", "sensitive", "sensitive")
    assert not validate(ctx, proposal(ctx)).valid
    assert validate(replace(ctx, sensitive_authorizations=(grounding,)), proposal(ctx)).valid
    assert not validate(replace(ctx, sensitive_authorizations=(replace(grounding, category="fact"),)), proposal(ctx)).valid


def test_credentials_rejected_even_with_sensitive_authorization_and_not_echoed():
    ctx, grounding = context("My password is synthetic-private-sentinel", "sensitive", "sensitive")
    result = validate(replace(ctx, sensitive_authorizations=(grounding,)), proposal(ctx))
    assert not result.valid
    assert "synthetic-private-sentinel" not in repr(result)


def test_update_requires_valid_owned_current_record():
    ctx, _ = context("I enjoy playing Terraria")
    p = proposal(ctx, "UPDATE", record={"id": 1, "revision": 2})
    assert validate(replace(ctx, records=(record(),)), p).valid
    for records in ((), (record(owner="owner-B"),), (record(revision=3),),
                    (record(expires_at=NOW - timedelta(seconds=1)),)):
        assert not validate(replace(ctx, records=records), p).valid
    assert not validate(replace(ctx, records=(record(category="project"),)), p).valid


def test_duplicate_and_contradictory_batches_are_atomic():
    ctx, grounding = context("I like Minecraft")
    negative, neg = context("I dislike Minecraft")
    ev = Evidence(message_id="turn2", start=0, end=len(neg.fact))
    neg = replace(neg, evidence=(ev,))
    ctx = replace(ctx, messages={**ctx.messages, "turn2": UserMessage(neg.fact)}, grounded_facts=(grounding, neg))
    p = proposal(ctx)
    n = dict(p, fact=neg.fact, evidence=[ev.model_dump()])
    assert not validate(ctx, p, p).valid
    result = validate(ctx, p, n)
    assert not result.valid and not result.proposals


def test_trusted_semantic_slots_reject_conflicts_without_keyword_catalog():
    ctx, g = context("I prefer distributed scheduling", "preference")
    g = replace(g, slot="scheduling-style", value="distributed")
    old = record(fact="My preferred scheduler is centralized", category="preference", slot=g.slot, value="centralized")
    ctx = replace(ctx, grounded_facts=(g,), records=(old,))
    assert not validate(ctx, proposal(ctx)).valid
    assert validate(ctx, proposal(ctx, "UPDATE", record={"id": 1, "revision": 2})).valid


def test_existing_duplicate_rejected_and_other_owner_never_matches():
    ctx, _ = context()
    assert not validate(replace(ctx, records=(record(),)), proposal(ctx)).valid
    assert validate(replace(ctx, records=(record(owner="owner-B"),)), proposal(ctx)).valid


def test_delete_requires_server_grant_bound_to_record_revision_and_evidence():
    ctx, _ = context("Forget my game preference", "interest")
    p = proposal(ctx, "DELETE", fact=record().fact, record={"id": 1, "revision": 2})
    ctx = replace(ctx, records=(record(),))
    assert not validate(ctx, p).valid
    grant = DeleteGrant(RecordReference(id=1, revision=2), ctx.grounded_facts[0].evidence)
    assert validate(replace(ctx, delete_authorizations=(grant,)), p).valid
    assert not validate(replace(ctx, delete_authorizations=(replace(grant, record=RecordReference(id=1, revision=1)),)), p).valid
    assert not validate(replace(ctx, records=(record(owner="owner-B"),), delete_authorizations=(grant,)), p).valid


def test_l5_suggestions_are_not_promotions_and_protected_edits_require_authorization():
    ctx, _ = context()
    ctx = replace(ctx, records=(record(),))
    p = proposal(ctx, "SUGGEST_L5", record={"id": 1, "revision": 2})
    result = validate(ctx, p)
    assert result.valid and result.proposals[0].action == "SUGGEST_L5"
    assert ctx.records[0].level == 2
    assert not validate(replace(ctx, records=(record(level=5),)), p).valid
    updated, _ = context("I enjoy playing Terraria", records=(record(level=5),))
    p = proposal(updated, "UPDATE", record={"id": 1, "revision": 2})
    assert not validate(updated, p).valid
    grant = DeleteGrant(RecordReference(id=1, revision=2), updated.grounded_facts[0].evidence)
    assert validate(replace(updated, protected_update_authorizations=(grant,)), p).valid


def test_fail_closed_for_missing_identity_and_mixed_valid_invalid_batch():
    ctx, _ = context()
    assert not validate(replace(ctx, authenticated_owner=""), proposal(ctx)).valid
    result = validate(ctx, proposal(ctx), proposal(ctx, fact="Invented personal information"))
    assert not result.valid and not result.proposals


def test_semantic_duplicates_and_missing_slot_values_are_rejected():
    ctx, first = context("I like Minecraft")
    text = "I enjoy Minecraft"
    evidence = Evidence(message_id="turn2", start=0, end=len(text))
    second = GroundedFact(text, "interest", (evidence,), "non_sensitive")
    ctx = replace(ctx, messages={**ctx.messages, "turn2": UserMessage(text)}, grounded_facts=(first, second))
    assert not validate(ctx, proposal(ctx), proposal(ctx, fact=text, evidence=[evidence.model_dump()])).valid
    assert not validate(replace(ctx, grounded_facts=(replace(first, slot="game", value=None),)), proposal(ctx)).valid


def test_paraphrase_cannot_launder_credentials_in_source_evidence():
    ctx, grounding = context("My password is synthetic-secret-sentinel", "fact")
    grounding = replace(grounding, fact="I use an account")
    ctx = replace(ctx, grounded_facts=(grounding,), sensitive_authorizations=(grounding,))
    assert not validate(ctx, proposal(ctx)).valid


@pytest.mark.parametrize("snapshot", [record(id=True), record(revision=True), record(level=True)])
def test_invalid_trusted_snapshot_types_fail_closed(snapshot):
    ctx, _ = context("I enjoy Terraria", records=(snapshot,))
    assert not validate(ctx, proposal(ctx, "UPDATE", record={"id": 1, "revision": 2})).valid


@pytest.mark.parametrize("fact", ["I like it", "I prefer that", "The user wants this"])
def test_unresolved_objects_are_not_standalone_facts_even_if_attested(fact):
    ctx, _ = context(fact)
    assert not validate(ctx, proposal(ctx)).valid
