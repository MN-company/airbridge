package com.example.geminibridge

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import java.util.UUID
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

/** A computer that proved to know the code once, and the key that came out of it. */
@Serializable
data class PairedComputer(val name: String, val key: String)

class SettingsRepository(context: Context) {
    private val prefs: SharedPreferences = createPreferences(context.applicationContext)

    fun getApiKey(): String = prefs.getString(KEY_API_KEY, "") ?: ""

    fun setApiKey(value: String) {
        prefs.edit().putString(KEY_API_KEY, value.trim()).apply()
    }

    fun getModel(): String = prefs.getString(KEY_MODEL, DEFAULT_MODEL) ?: DEFAULT_MODEL

    fun setModel(value: String) {
        val model = value.trim().ifEmpty { DEFAULT_MODEL }
        prefs.edit().putString(KEY_MODEL, model).apply()
    }

    /** Random, made once: computers recognise this phone by it. */
    @Synchronized
    fun getDeviceId(): String = prefs.getString(KEY_DEVICE_ID, null) ?: "android-${UUID.randomUUID()}".also {
        prefs.edit().putString(KEY_DEVICE_ID, it).apply()
    }

    fun getPairedComputers(): Map<String, PairedComputer> =
        runCatching { Json.decodeFromString<Map<String, PairedComputer>>(prefs.getString(KEY_PAIRED, null) ?: "{}") }
            .getOrDefault(emptyMap())

    @Synchronized
    fun savePairedComputer(id: String, computer: PairedComputer) = storePaired(getPairedComputers() + (id to computer))

    @Synchronized
    fun forgetPairedComputer(id: String) = storePaired(getPairedComputers() - id)

    private fun storePaired(computers: Map<String, PairedComputer>) {
        prefs.edit().putString(KEY_PAIRED, Json.encodeToString(computers)).apply()
    }

    private fun createPreferences(context: Context): SharedPreferences {
        return try {
            val masterKey = MasterKey.Builder(context)
                .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
                .build()

            EncryptedSharedPreferences.create(
                context,
                "gemini_bridge_secure_prefs",
                masterKey,
                EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
                EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
            )
        } catch (_: Throwable) {
            context.getSharedPreferences("gemini_bridge_fallback_prefs", Context.MODE_PRIVATE)
        }
    }

    companion object {
        private const val KEY_API_KEY = "api_key"
        private const val KEY_MODEL = "model"
        private const val KEY_DEVICE_ID = "device_id"
        private const val KEY_PAIRED = "paired_computers"
        const val DEFAULT_MODEL = "gemini-2.0-flash"
    }
}
