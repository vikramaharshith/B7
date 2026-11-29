package com.b7.companion

import java.text.Normalizer
import java.time.Duration
import java.time.Instant
import java.util.Locale
import org.json.JSONArray
import org.json.JSONObject

internal object PhoneMemoryPolicy {
    const val BUDGET = 1_000_000_000L
    val categories = setOf("interest", "project", "preference", "goal", "fact", "other", "sensitive")
    val activities = setOf("active", "paused", "discontinued", "unknown")
    private val credential = Regex(
        """(?i)\b(?:api[ _-]?key|(?:access|refresh|auth|session)[ _-]?token|password|passwd|(?:secret|private)[ _-]?key|client[ _-]?secret|credential[s]?|username|pin|passcode|passphrase|otp|security answer|recovery code|seed phrase|one-time password)\b|\b(?:token|login)\s*(?:is\b|[:=])|\b(?:gsk_|sk-|ghp_|github_pat_|xox[baprs]-|AKIA)[A-Za-z0-9_-]{8,}|\bBearer\s+\S+|-----BEGIN .*PRIVATE KEY-----|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|[a-z]+://[^\s/]+:[^\s/]+@"""
    )
    private val privateData = Regex(
        """(?i)[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:\+?\d[\d ().-]{7,}\d)|\b(?:ssn|social security|passport|bank account|credit card|debit card|routing number|diagnos\w*|medical|medication|prescription|allerg\w*|diabet\w*|cancer|hiv|mental health|depress\w*|bipolar|adhd|pregnan\w*|sexual\w*|religio\w*|muslim|christian|hindu|jewish|atheist|political|democrat|republican|home address|my address|i live at|my salary|my income|my location|address|phone|birthday|born|my name|my friend|my partner|my child|vote|voted|church|therapy|therapist|treatment)\b"""
    )
    private val hypothetical = Regex(
        """["“”\x60?]|\b(?:if|would|might|maybe|perhaps|pretend|suppose|hypothetical|today|tonight|tomorrow|temporarily|just now|for now|said|says|told|quote|fictional|imagine|example|used to|no longer|not anymore)\b""", RegexOption.IGNORE_CASE
    )
    private val stopWords = setOf("about", "any", "are", "can", "could", "did", "does", "doing", "for", "have",
        "how", "into", "like", "love", "mine", "myself", "now", "please", "remember", "should", "that",
        "the", "their", "them", "there", "they", "this", "was", "were", "what", "when", "where", "which",
        "who", "will", "with", "would", "you", "your", "enjoy", "work", "working", "plan", "currently",
        "really", "very", "prefer", "favorite", "build", "building", "interested", "keen", "good")
    private val word = Regex("""[\p{L}\p{N}]{3,}""")
    val references = setOf("", "it", "this", "that", "that one", "what i said", "what i just said", "the thing i said")

    fun normalize(text: String) = Normalizer.normalize(text, Normalizer.Form.NFKC).lowercase(Locale.ROOT)
        .replace('’', '\'').replace(Regex("""\s+"""), " ").trim().trimEnd('.')

    fun safeText(text: String, confirmSensitive: Boolean = false): Boolean {
        val value = normalize(text)
        return value.isNotEmpty() && text.codePointCount(0, text.length) <= 8000 &&
            value.trimEnd('!', '?') !in references && !credential.containsMatchIn(value) &&
            (confirmSensitive || !privateData.containsMatchIn(value))
    }

    fun keys(text: String): Set<String> = word.findAll(normalize(text)).map { it.value }.filter { it !in stopWords }
        .flatMap { token ->
            val variant = when {
                token.length > 4 && token.endsWith("ies") -> token.dropLast(3) + "y"
                token.length > 4 && token.endsWith("s") && !token.endsWith("ss") -> token.dropLast(1)
                else -> token
            }
            sequenceOf(token, variant)
        }.take(256).toSet()

    fun queryKeys(text: String): Set<String> {
        val value = normalize(text)
        val terms = keys(text).take(32).toMutableSet()
        if (Regex("""\b(my|i|me|our)\b""").containsMatchIn(value)) {
            if (Regex("""\b(projects?|building)\b""").containsMatchIn(value)) terms += "#project"
            if (Regex("""\b(goals?|aims?)\b""").containsMatchIn(value)) terms += "#goal"
            if (Regex("""\b(interests?|hobb\w*|enjoy|prefer\w*|favou?rite\w*|colou?r\w*|palette\w*)\b""").containsMatchIn(value))
                terms += listOf("#interest", "#preference")
        }
        return terms
    }

    private val positive = Regex("""i (?:like|enjoy|love|am interested in) ([\p{L}\p{N}_ -]{1,100})""")
    private val negative = Regex("""i (?:dislike|hate|do not like|don't like|am no longer interested in) ([\p{L}\p{N}_ -]{1,100})""")
    private val scalar = Regex("""my ([\p{L}\p{N}_ -]{1,60}?) is (.+)""")
    fun slot(text: String) = scalar.matchEntire(normalize(text))?.groupValues?.get(1)

    fun identity(text: String, category: String): Pair<String, String>? {
        val value = normalize(text)
        if (category == "preference" && value in setOf("i prefer concise answers", "i prefer detailed explanations"))
            return "key:response-style" to value
        if (category in setOf("interest", "preference")) {
            val yes = positive.matchEntire(value)
            val subject = (yes ?: negative.matchEntire(value))?.groupValues?.get(1)
            if (subject != null && !Regex("""\b(and|or|but|not|because|if|never|sometimes)\b""").containsMatchIn(subject))
                return "interest:" + subject to if (yes != null) "positive" else "negative"
        }
        return slot(text)?.let { "my:" + it to value.substringAfter(" is ") }
    }

    fun expiry(level: Int, now: Instant): Instant? = when (level) {
        1 -> now.plus(Duration.ofDays(1))
        2 -> now.plus(Duration.ofDays(7))
        3 -> now.plus(Duration.ofDays(90))
        else -> null
    }

    fun promoted(level: Int, activity: String, evidence: JSONArray): Int {
        if (activity in setOf("paused", "discontinued") || level >= 4) return level
        val all = evidence.objects()
        val qualifying = all.filter { it.optBoolean("qualifies") }
            .distinctBy { it.getString("timestamp").take(10) }.distinctBy { it.getString("context_id") }
            .map { Instant.parse(it.getString("timestamp")) }.sorted()
        if (qualifying.isEmpty()) return level
        val span = Duration.between(qualifying.first(), qualifying.last())
        val feedback = all.lastOrNull { it.getString("kind") in setOf("feedback_positive", "feedback_negative") }
        val next = when {
            qualifying.size >= 15 && span >= Duration.ofDays(60) &&
                feedback?.getString("kind") == "feedback_positive" -> 4
            qualifying.size >= 7 && span >= Duration.ofDays(14) -> 3
            qualifying.size >= 2 && span >= Duration.ofHours(12) -> 2
            else -> 1
        }
        return maxOf(level, next)
    }

    /** The backend's proposal is untrusted input. Its exact evidence must be this user turn. */
    fun validProposal(proposal: JSONObject, message: String): Boolean = runCatching {
        val action = proposal.getString("action")
        if (action !in setOf("SAVE", "UPDATE") || proposal.optBoolean("requires_clarification")) return false
        val category = proposal.getString("category")
        val fact = proposal.getString("fact")
        if (category !in categories - setOf("other", "sensitive") || !safeText(fact) ||
            !safeText(message) || hypothetical.containsMatchIn(message) || fact.length > 500) return false
        val root = proposal.getJSONArray("evidence")
        if (root.length() != 1) return false
        val evidence = root.getJSONObject(0)
        if (evidence.getString("message_id") != "current") return false
        val start = message.offsetByCodePoints(0, evidence.getInt("start"))
        val end = message.offsetByCodePoints(0, evidence.getInt("end"))
        val clauses = Regex("""[^;\n]+?(?:[.!?]+(?=\s|$)|(?=[;\n]|$))""")
        val exact = clauses.findAll(message).any { clause ->
            clause.value.trim().replaceFirst(Regex("""(?i)^(actually|correction),\s*"""), "") == fact
        }
        exact && start < end && message.substring(start, end) == fact && keys(fact).isNotEmpty() &&
            !Regex("""(?i)^(please|ignore|forget|remember|save|you|they|he|she)\b|\b(it|that|this|them|these|those)[.!]*$""")
                .containsMatchIn(fact) && if (action == "SAVE") proposal.isNull("record") else
                    proposal.optJSONObject("record") != null && Regex("""(?i)^(actually|correction),\s*""").containsMatchIn(message)
    }.getOrDefault(false)
}

internal fun JSONArray.objects(): List<JSONObject> = (0 until length()).map { getJSONObject(it) }
