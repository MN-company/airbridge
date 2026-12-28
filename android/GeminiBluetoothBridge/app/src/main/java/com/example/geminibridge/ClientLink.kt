package com.example.geminibridge

import java.security.SecureRandom
import java.util.Base64
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

/** Who this phone is and which computers it already knows. */
data class BridgeIdentity(
    val deviceId: String,
    val deviceName: String,
    val defaultModel: String,
    val keys: Map<String, String>,
)

/**
 * Hands out the 6-digit codes. Each code can be guessed three times, so new
 * ones come at most every [everyMs], however often someone reconnects.
 */
class PairingCodes(
    private val everyMs: Long = 30_000,
    private val nowMs: () -> Long = { System.nanoTime() / 1_000_000 },
) {
    private val random = SecureRandom()
    private var next = Long.MIN_VALUE

    /** How long to wait before showing the code of the caller. */
    @Synchronized
    fun reserve(): Long {
        val now = nowMs()
        val at = maxOf(now, next)
        next = at + everyMs
        return at - now
    }

    /** Somebody proved to know the code: no need to slow the next one down. */
    @Synchronized
    fun reset() {
        next = Long.MIN_VALUE
    }

    fun create(): String = "%06d".format(java.util.Locale.ROOT, random.nextInt(1_000_000))
}

/** The link with one computer: pairing, encryption, sending queue. */
class ClientLink(
    identity: BridgeIdentity,
    maxPacket: Int,
    private val scope: CoroutineScope,
    private val codes: PairingCodes,
    private val write: suspend (ByteArray) -> Boolean,
    private val events: Events,
) : AutoCloseable {
    interface Events {
        fun onMessage(json: String)
        fun onReady(computer: String)
        fun onPaired(computerId: String, computer: String, key: String)

        /** The code to show, or null when it is not needed any more. */
        fun onCode(computer: String, code: String?)
        fun onRefused(reason: String)
        fun onNote(text: String)
    }

    private val session = CoreSession(
        buildJsonObject {
            put("gattRole", "peripheral")
            put("role", "bridge")
            put("app", "android")
            put("appVersion", APP_VERSION_NAME)
            put("caps", JsonArray(CAPS.map(::JsonPrimitive)))
            put("deviceId", identity.deviceId)
            put("deviceName", identity.deviceName)
            put("maxPacket", maxPacket)
            put("handshakePacket", BleConstants.defaultMaxPacketSize)
            put("keys", JsonObject(identity.keys.mapValues { JsonPrimitive(it.value) }))
            put("extra", buildJsonObject { put("defaultModel", identity.defaultModel) })
        }
    )
    private val wake = Channel<Unit>(Channel.CONFLATED)
    private val jobs = mutableListOf<Job>()
    private var codeJob: Job? = null

    @Volatile
    var ready: Boolean = false
        private set

    init {
        session.linkUp(ByteArray(64).also(SecureRandom()::nextBytes))
        jobs += scope.launch { pump() }
        jobs += scope.launch {
            while (true) {
                delay(TICK_MS)
                session.tick()
                drain()
            }
        }
        jobs += scope.launch {
            delay(PAIRING_LIMIT_MS)
            if (!ready) events.onRefused("timeout")
        }
    }

    fun receive(packet: ByteArray) {
        session.receive(packet)
        drain()
    }

    /** [droppable]: skip it when the link is behind; a newer one follows. */
    fun sendJson(text: String, droppable: Boolean = false) {
        if (droppable && session.pendingPackets() > MAX_BACKLOG) return
        session.sendJson(text)
        wake.trySend(Unit)
    }

    override fun close() {
        jobs.forEach(Job::cancel)
        synchronized(this) { codeJob?.cancel() }
        session.close()
    }

    private suspend fun pump() {
        while (true) {
            val packet = session.pollPacket()
            if (packet == null) {
                wake.receive()
            } else if (!write(packet)) {
                delay(WRITE_RETRY_MS) // the protocol sends again what got lost
            }
        }
    }

    /** Synchronized: messages must reach the app in the order they came. */
    @Synchronized
    private fun drain() {
        while (true) {
            when (val event = session.pollEvent() ?: break) {
                is CoreEvent.Message -> events.onMessage(withImage(event.json, event.image))
                is CoreEvent.Info -> onInfo(event.data)
            }
        }
        wake.trySend(Unit)
    }

    private fun onInfo(data: JsonObject) {
        fun text(source: JsonObject?, key: String) = source?.get(key)?.jsonPrimitive?.contentOrNull.orEmpty()
        val peer = data["peer"] as? JsonObject
        val computer = text(peer, "deviceName").ifBlank { "Computer" }
        when (text(data, "event")) {
            "pairing_started" -> showCode(computer)
            "pairing_attempt_failed" -> events.onNote("Codice sbagliato: ${text(data, "attemptsLeft")} tentativi rimasti")
            "paired" -> {
                codes.reset()
                events.onPaired(text(data, "peerId"), computer, text(data, "key"))
            }
            "ready" -> {
                ready = true
                hideCode(computer)
                events.onReady(computer)
            }
            "link_reset" -> {
                ready = false
                hideCode(computer)
            }
            "auth_failed" -> {
                ready = false
                hideCode(computer)
                events.onRefused(text(data, "reason"))
            }
            "message_lost", "send_failed" -> events.onNote("Messaggio Bluetooth perso")
        }
    }

    private fun showCode(computer: String) {
        if (codeJob != null) return
        codeJob = scope.launch {
            delay(codes.reserve())
            synchronized(this@ClientLink) {
                ensureActive() // no longer needed: connected or gone meanwhile
                val code = codes.create()
                session.setPairingCode(code)
                events.onCode(computer, code)
            }
        }
    }

    private fun hideCode(computer: String) {
        codeJob?.cancel()
        codeJob = null
        session.setPairingCode("")
        events.onCode(computer, null)
    }

    companion object {
        val CAPS = listOf("containers", "web_search", "thinking", "images", "cancel")
        private const val TICK_MS = 100L
        private const val WRITE_RETRY_MS = 20L
        private const val PAIRING_LIMIT_MS = 180_000L
        private const val MAX_BACKLOG = 60

        /** The request handling reads the picture from the JSON itself. */
        internal fun withImage(json: String, image: ByteArray?): String {
            if (image == null) return json
            val root = Json.parseToJsonElement(json).jsonObject
            return JsonObject(root + ("imageBase64" to JsonPrimitive(Base64.getEncoder().encodeToString(image)))).toString()
        }
    }
}
