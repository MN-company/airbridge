package com.example.geminibridge

import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject

/** The Rust protocol core, the same the computer and the iPhone page use. See /protocol/jni. */
internal object NativeCore {
    const val LINK_UP = 1
    const val RECEIVE = 2
    const val SEND_JSON = 3
    const val TICK = 5
    const val SET_PAIRING_CODE = 7
    const val SUBMIT_CODE = 8

    init {
        System.loadLibrary("airbridge")
    }

    external fun create(config: ByteArray): Long
    external fun drop(handle: Long)
    external fun call(handle: Long, op: Int, nowMs: Long, data: ByteArray)
    external fun pollPacket(handle: Long, nowMs: Long): ByteArray?
    external fun pollEvent(handle: Long): ByteArray?
    external fun pendingPackets(handle: Long): Int
}

sealed interface CoreEvent {
    /** Something about the link; what it is stands in "event". */
    data class Info(val data: JsonObject) : CoreEvent

    /** A message from the peer, decrypted and verified. */
    class Message(val json: String, val image: ByteArray?) : CoreEvent
}

/** One encrypted link. It does no Bluetooth: packets go in and out as bytes. */
class CoreSession(
    config: JsonObject,
    private val nowMs: () -> Long = { System.nanoTime() / 1_000_000 },
) : AutoCloseable {
    private var handle: Long = NativeCore.create(config.toString().toByteArray())

    /** [entropy]: 64 fresh random bytes, the keys come from them. */
    fun linkUp(entropy: ByteArray) = call(NativeCore.LINK_UP, entropy)
    fun receive(packet: ByteArray) = call(NativeCore.RECEIVE, packet)
    fun tick() = call(NativeCore.TICK)
    fun setPairingCode(code: String) = call(NativeCore.SET_PAIRING_CODE, code.toByteArray())
    fun submitCode(code: String) = call(NativeCore.SUBMIT_CODE, code.toByteArray())

    /** @throws IllegalStateException while the peer is not verified, or after [close]. */
    fun sendJson(text: String) {
        synchronized(this) {
            check(handle != 0L) { "link closed" }
            call(NativeCore.SEND_JSON, text.toByteArray())
        }
    }

    @Synchronized
    fun pollPacket(): ByteArray? = if (handle == 0L) null else NativeCore.pollPacket(handle, nowMs())

    @Synchronized
    fun pendingPackets(): Int = if (handle == 0L) 0 else NativeCore.pendingPackets(handle)

    @Synchronized
    fun pollEvent(): CoreEvent? {
        val raw = (if (handle == 0L) null else NativeCore.pollEvent(handle)) ?: return null
        val length = ByteBuffer.wrap(raw, 1, 4).order(ByteOrder.LITTLE_ENDIAN).int
        val text = String(raw, 5, length, Charsets.UTF_8)
        if (raw[0].toInt() == 0) return CoreEvent.Info(Json.parseToJsonElement(text).jsonObject)
        return CoreEvent.Message(text, raw.copyOfRange(5 + length, raw.size).takeIf { it.isNotEmpty() })
    }

    @Synchronized
    override fun close() {
        if (handle != 0L) NativeCore.drop(handle)
        handle = 0L
    }

    @Synchronized
    private fun call(op: Int, data: ByteArray = ByteArray(0)) {
        if (handle != 0L) NativeCore.call(handle, op, nowMs(), data)
    }
}
