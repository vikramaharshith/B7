package com.b7.companion

import java.time.Instant
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class PhoneMemoryPolicyTest {
    private fun proposal(fact: String, start: Int, end: Int) =
        JSONObject().put("action", "SAVE").put("fact", fact).put("category", "fact")
            .put("requires_clarification", false).put("record", JSONObject.NULL)
            .put("evidence", JSONArray().put(JSONObject().put("message_id", "current").put("start", start).put("end", end)))

    @Test fun exactEvidenceUsesUnicodeOffsetsAndRejectsForgedMutations() {
        val fact = "I make miniature book nooks."
        val input = "🛠. $fact"
        val valid = proposal(fact, 3, 3 + fact.length)
        assertTrue(PhoneMemoryPolicy.validProposal(valid, input))
        assertFalse(PhoneMemoryPolicy.validProposal(proposal(fact, 4, 4 + fact.length), input))
        assertFalse(PhoneMemoryPolicy.validProposal(valid.put("action", "DELETE"), input))
        assertFalse(PhoneMemoryPolicy.validProposal(valid.put("action", "SUGGEST_L5"), input))
    }

    @Test fun refusesSecretsSensitiveFactsAndUnsupportedContent() {
        for (text in listOf("My passport is available", "My password is fake", "I might make chairs.", "I prefer that.")) {
            assertFalse(PhoneMemoryPolicy.validProposal(proposal(text, 0, text.length), text))
        }
        assertFalse(PhoneMemoryPolicy.safeText("this"))
        assertFalse(PhoneMemoryPolicy.safeText("my API key is fake", confirmSensitive = true))
    }

    @Test fun fiveRetentionLevelsAndRecurrence() {
        val now = Instant.parse("2025-01-01T12:00:00Z")
        assertEquals(now.plusSeconds(86400), PhoneMemoryPolicy.expiry(1, now))
        assertEquals(now.plusSeconds(604800), PhoneMemoryPolicy.expiry(2, now))
        assertEquals(now.plusSeconds(7776000), PhoneMemoryPolicy.expiry(3, now))
        assertNull(PhoneMemoryPolicy.expiry(4, now))
        assertNull(PhoneMemoryPolicy.expiry(5, now))
        fun events(separate: Boolean) = JSONArray((0..14).map {
            JSONObject().put("timestamp", now.plusSeconds(it * 5L * 86400).toString())
                .put("context_id", if (separate) "turn-$it" else "one")
                .put("kind", "mention").put("qualifies", true)
        })
        assertEquals(1, PhoneMemoryPolicy.promoted(1, "active", events(false)))
        assertEquals(3, PhoneMemoryPolicy.promoted(1, "active", events(true)))
        val withFeedback = events(true).put(JSONObject().put("kind", "feedback_positive"))
        assertEquals(4, PhoneMemoryPolicy.promoted(1, "active", withFeedback))
        assertEquals(5, PhoneMemoryPolicy.promoted(5, "active", withFeedback))
    }
}
