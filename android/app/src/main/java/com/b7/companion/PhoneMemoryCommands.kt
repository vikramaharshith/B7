package com.b7.companion

import org.json.JSONObject
import java.time.Instant

/** Only chat controls recognized here can request a write without a model proposal. */
internal class PhoneMemoryCommands {
    companion object {
        fun isControl(message: String) = Regex(
            """(?i)^(?:always remember|remember|save|don't forget|do not forget|forget|don't remember|do not remember|stop remembering|correct)\b"""
        ).containsMatchIn(message.trim().replace('’', '\''))
    }
    private data class Pending(val conversation: String, val epoch: Long, val until: Instant,
                               val accept: () -> ChatReply)
    private var pending: Pending? = null
    private var previous: Pair<String, String>? = null
    private var previousWrite: Pair<String, Int>? = null

    fun noteTurn(conversation: String, message: String) {
        previous = conversation to message
        previousWrite = null
    }

    private fun category(text: String): String = when {
        Regex("""(?i)^i (like|love|enjoy|am interested in|dislike|hate|do not like|don't like)\b""").containsMatchIn(text) -> "interest"
        Regex("""(?i)^i prefer\b|^my (favorite|preferred)\b""").containsMatchIn(text) -> "preference"
        Regex("""(?i)^i(?: am|'m) (working on|building|developing|creating)\b|^my project\b""").containsMatchIn(text) -> "project"
        Regex("""(?i)^i (aim|plan|intend|hope) to\b|^my goal\b""").containsMatchIn(text) -> "goal"
        else -> "fact"
    }

    private fun contextFact(conversation: String): String? = previous?.takeIf { it.first == conversation }?.second?.takeIf {
        PhoneMemoryPolicy.safeText(it) && it.length <= 500 && it.none { ch -> ch in "?!;\"\n" } &&
            it.removeSuffix(".").count { ch -> ch == '.' } == 0 &&
            !Regex("""(?i)\b(?:and|or|but|because|also)\b|\b(?:it|that|this|them|these|those)[.!]*$""").containsMatchIn(it) &&
            Regex("""(?i)\b(i|my|we|our)\b""").containsMatchIn(it)
    }

    private fun result(message: String, reset: Boolean = false) = ChatReply(message, "local", resetHistory = reset)

    fun handle(store: PhoneMemoryStore, conversation: String, input: String): ChatReply? {
        val message = input.replace('’', '\'').trim().trimEnd('.', '?', '!')
        val normalized = PhoneMemoryPolicy.normalize(message)
        val waiting = pending?.takeIf {
            it.conversation == conversation && it.epoch == store.epoch() && Instant.now() < it.until
        }
        pending = null
        if (normalized in setOf("yes", "confirm", "yes always remember this", "yes remember it permanently", "confirm permanent memory")) {
            return waiting?.accept?.invoke()
        }
        if (waiting != null && (normalized in setOf("cancel", "never mind", "nevermind") ||
            Regex("""(?:don't|do not) remember (?:that|this|it)""").matches(normalized))) {
            return result("Memory operation canceled.")
        }
        if (normalized in setOf("what do you remember about me", "what do you remember", "show my memories")) {
            val items = store.page(null, "", 0).getJSONObject("page").getJSONArray("items").objects()
            val sample = items.filter { PhoneMemoryPolicy.safeText(it.getString("text")) }.take(5)
            return result(if (sample.isEmpty()) "Open Memory to review any saved facts on this phone."
                else "Here are some saved memories on this phone:\n" + sample.joinToString("\n") { "- " + it.getString("text") })
        }
        if (normalized in setOf("aren't you gonna remember that", "aren't you going to remember that",
                "are you going to remember that", "will you remember that", "do you have persistent memory",
                "can you remember between conversations")) {
            return result("B7 keeps saved memories on this phone. Say “Remember that” to save a specific fact, or open Memory to review it.")
        }
        val remember = Regex("""(?is)^(always remember|remember|save|don't forget|do not forget)\b[\s:,\-]*(.*)$""").matchEntire(message)
        if (remember != null) {
            val permanent = remember.groupValues[1].equals("always remember", ignoreCase = true)
            val supplied = remember.groupValues[2].trim()
                .replaceFirst(Regex("(?i)^(?:this\\s*:\\s*|that\\s+)"), "")
            val fact = if (PhoneMemoryPolicy.normalize(supplied) in PhoneMemoryPolicy.references)
                contextFact(conversation) ?: return result("What exactly should I remember?") else supplied
            if (!PhoneMemoryPolicy.safeText(fact)) return result("I can't save that from chat. State a specific, non-sensitive fact.")
            val commit = {
                val saved = store.rememberExplicit(fact, category(fact), conversation, permanent)
                val persisted = store.detail(saved.getInt("id"))
                previousWrite = conversation to persisted.getInt("id")
                ChatReply(if (permanent) "Permanent memory saved." else "Memory saved.", "local",
                    memoryId = persisted.getInt("id"), memoryLevel = persisted.getInt("level"))
            }
            if (!permanent) return commit()
            pending = Pending(conversation, store.epoch(), Instant.now().plusSeconds(300), commit)
            return result("Save this as a permanent L5 memory? Say “confirm” or “cancel”.")
        }
        val forget = Regex("""(?is)^(?:forget|stop remembering|don't remember|do not remember)\s+(.+)$""").matchEntire(message)
        val correction = Regex("""(?is)^correct\s+(.+?)\s*:\s*(.+)$""").matchEntire(message)
        val activity = Regex("""(?is)^(i (?:gave up|stopped working on)|pause|resume)\s+(.+)$""").matchEntire(message)
        val topic = forget?.groupValues?.get(1) ?: correction?.groupValues?.get(1) ?: activity?.groupValues?.get(2) ?: return null
        val target = if (PhoneMemoryPolicy.normalize(topic) in PhoneMemoryPolicy.references) {
            previousWrite?.takeIf { it.first == conversation }?.let { store.detail(it.second) }
                ?: contextFact(conversation)?.let { store.match(it).singleOrNull() }
        } else store.match(topic).singleOrNull()
        if (target == null) return result("Which saved memory do you mean? Give a more specific topic or open Memory.")
        val path = "/memory/" + target.getInt("id")
        val revision = target.getInt("revision")
        if (forget != null) {
            val remove = {
                store.manage(path, "DELETE", MemoryActions.delete(revision, target.getInt("level") == 5))
                previous = null
                previousWrite = null
                result("Memory forgotten.", reset = true)
            }
            if (target.getInt("level") != 5) return remove()
            pending = Pending(conversation, store.epoch(), Instant.now().plusSeconds(300), remove)
            return result("Delete that permanent L5 memory? Say “confirm” or “cancel”.")
        }
        if (activity != null) {
            val state = when (activity.groupValues[1].lowercase()) {
                "pause" -> "paused"
                "resume" -> "active"
                else -> "discontinued"
            }
            store.manage(path, "PUT", JSONObject().put("revision", revision).put("activity", state))
            return result("Memory activity updated.", reset = true)
        }
        val updated = store.manage(path, "PUT", JSONObject().put("revision", revision).put("text", correction!!.groupValues[2]))
        previous = null
        return ChatReply("Memory corrected.", "local", true, memoryId = updated.getInt("id"), memoryLevel = updated.getInt("level"))
    }
}
