package app.execassist.app

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import app.execassist.data.TokenStore
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Session tokens encrypted with an AES-256-GCM key that lives in the Android Keystore (non-exportable,
 * hardware-backed where available). Ciphertext is kept in private SharedPreferences, excluded from backups.
 */
class KeystoreTokenStore(context: Context) : TokenStore {
    private val prefs = context.getSharedPreferences("session", Context.MODE_PRIVATE)
    private val alias = "execassist_session_key"

    @Volatile private var cachedAccess: String? = null
    @Volatile private var cachedRefresh: String? = null

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getKey(alias, null) as? SecretKey)?.let { return it }
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        gen.init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .build())
        return gen.generateKey()
    }

    private fun encrypt(plain: String): String {
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE, key())
        val out = c.iv + c.doFinal(plain.toByteArray(Charsets.UTF_8))
        return Base64.encodeToString(out, Base64.NO_WRAP)
    }

    private fun decrypt(enc: String): String? = runCatching {
        val raw = Base64.decode(enc, Base64.NO_WRAP)
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, raw, 0, 12))
        String(c.doFinal(raw, 12, raw.size - 12), Charsets.UTF_8)
    }.getOrNull()

    override val accessToken: String?
        get() = cachedAccess ?: prefs.getString("a", null)?.let(::decrypt)?.also { cachedAccess = it }

    override val refreshToken: String?
        get() = cachedRefresh ?: prefs.getString("r", null)?.let(::decrypt)?.also { cachedRefresh = it }

    @Synchronized
    override fun save(access: String, refresh: String) {
        cachedAccess = access
        cachedRefresh = refresh
        prefs.edit().putString("a", encrypt(access)).putString("r", encrypt(refresh)).apply()
    }

    @Synchronized
    override fun clear() {
        cachedAccess = null
        cachedRefresh = null
        prefs.edit().clear().apply()
    }
}
