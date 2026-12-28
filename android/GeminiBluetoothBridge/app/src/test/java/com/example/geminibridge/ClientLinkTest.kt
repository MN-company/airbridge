package com.example.geminibridge

import java.security.SecureRandom
import java.util.Collections
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

/** The phone side as shipped, against a computer made with the same native core. */
class ClientLinkTest {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val air = Collections.synchronizedList(mutableListOf<ByteArray>())
    private val got = Collections.synchronizedList(mutableListOf<String>())
    private val computerEvents = Collections.synchronizedList(mutableListOf<CoreEvent>())
    private val shown = Collections.synchronizedList(mutableListOf<String?>())
    private val refused = Collections.synchronizedList(mutableListOf<String>())
    private var pairedKey: String? = null
    private val running = AtomicBoolean(true)

    @After
    fun tearDown() {
        running.set(false)
        scope.cancel()
    }

    private inner class Setup(phoneKeys: Map<String, String> = emptyMap(), computerKeys: Map<String, String> = emptyMap(), codes: PairingCodes = PairingCodes()) {
        val computer = CoreSession(buildJsonObject {
            put("gattRole", "central"); put("role", "client"); put("app", "desktop")
            put("deviceId", "mac-1"); put("deviceName", "Mac"); put("maxPacket", 180)
            put("keys", JsonObject(computerKeys.mapValues { JsonPrimitive(it.value) }))
        })
        val phone = ClientLink(
            BridgeIdentity("droid-1", "Pixel", "modello", phoneKeys), 100, scope, codes,
            write = { air += it; computer.receive(it); true },
            events = object : ClientLink.Events {
                override fun onMessage(json: String) { got += json }
                override fun onReady(computer: String) = Unit
                override fun onPaired(computerId: String, computer: String, key: String) { pairedKey = key }
                override fun onCode(computer: String, code: String?) { shown += code }
                override fun onRefused(reason: String) { refused += reason }
                override fun onNote(text: String) = Unit
            },
        )

        init {
            computer.linkUp(ByteArray(64).also(SecureRandom()::nextBytes))
            scope.launch {
                while (running.get()) {
                    computer.tick()
                    while (true) phone.receive(computer.pollPacket()?.also { air += it } ?: break)
                    while (true) computerEvents += computer.pollEvent() ?: break
                    delay(5)
                }
            }
        }
    }

    private fun seen(name: String) = computerEvents.toList().filterIsInstance<CoreEvent.Info>()
        .filter { it.data["event"]?.jsonPrimitive?.content == name }

    private fun until(what: String, condition: () -> Boolean) = runBlocking {
        try {
            withTimeout(10_000) { while (!condition()) delay(5) }
        } catch (_: Exception) {
            throw AssertionError("never happened: $what; computer saw $computerEvents")
        }
    }

    @Test
    fun pairsWithTheCodeThenTalksEncrypted() {
        val s = Setup()
        until("code") { shown.lastOrNull() != null && seen("need_code").isNotEmpty() }
        assertThrows(IllegalStateException::class.java) { s.phone.sendJson("{}") }
        s.computer.submitCode(shown.last()!!)
        until("ready") { s.phone.ready && seen("ready").isNotEmpty() }
        assertEquals("true", seen("ready")[0].data["encrypted"]!!.jsonPrimitive.content)
        assertEquals(null, shown.last())

        s.computer.sendJson("""{"type":"prompt","messageId":"1","prompt":"segreto uno"}""")
        until("prompt") { got.isNotEmpty() }
        assertTrue(got[0].contains("segreto uno"))
        s.phone.sendJson("""{"type":"result","messageId":"1","text":"segreto due"}""")
        until("answer") { computerEvents.toList().any { it is CoreEvent.Message && it.json.contains("segreto due") } }
        assertFalse("readable text in the air", air.toList().any { String(it, Charsets.ISO_8859_1).contains("segreto") })
    }

    @Test
    fun aKnownComputerNeedsNoCode() {
        val first = Setup()
        until("code") { shown.lastOrNull() != null && seen("need_code").isNotEmpty() }
        first.computer.submitCode(shown.last()!!)
        until("paired") { pairedKey != null && seen("paired").isNotEmpty() }
        first.phone.close()
        shown.clear()
        val again = Setup(mapOf("mac-1" to pairedKey!!), mapOf("droid-1" to pairedKey!!))
        until("ready again") { again.phone.ready }
        assertTrue(shown.none { it != null })
    }

    @Test
    fun threeWrongCodesCloseTheLink() {
        val s = Setup()
        until("code") { shown.lastOrNull() != null && seen("need_code").isNotEmpty() }
        val wrong = if (shown.last() == "000000") "111111" else "000000"
        for (i in 1..3) {
            until("asked $i") { seen("need_code").size == i }
            s.computer.submitCode(wrong)
        }
        until("locked") { "locked" in refused }
        assertFalse(s.phone.ready)
        assertTrue(got.isEmpty())
    }

    @Test
    fun newCodesAreSlowUnlessSomeonePairs() {
        var now = 0L
        val codes = PairingCodes(30_000) { now }
        assertEquals(0, codes.reserve())
        now = 1_000
        assertEquals(29_000, codes.reserve())
        assertEquals(59_000, codes.reserve())
        codes.reset()
        assertEquals(0, codes.reserve())
        assertTrue(Regex("\\d{6}").matches(codes.create()))
    }

    @Test
    fun thePictureJoinsTheRequest() {
        val json = ClientLink.withImage("""{"type":"prompt"}""", byteArrayOf(1, 2, 3))
        assertTrue(json.contains("\"imageBase64\":\"AQID\"") && json.contains("\"type\":\"prompt\""))
    }
}
