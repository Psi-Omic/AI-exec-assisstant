package app.execassist.data

import app.execassist.data.json.Json
import app.execassist.domain.AppError
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URI
import java.net.URLEncoder
import java.util.UUID

/** Where session tokens live. The Android app implements this with an Android Keystore-backed store. */
interface TokenStore {
    val accessToken: String?
    val refreshToken: String?
    fun save(access: String, refresh: String)
    fun clear()
}

class InMemoryTokenStore : TokenStore {
    @Volatile override var accessToken: String? = null
    @Volatile override var refreshToken: String? = null
    override fun save(access: String, refresh: String) { accessToken = access; refreshToken = refresh }
    override fun clear() { accessToken = null; refreshToken = null }
}

data class HttpResponse(val status: Int, val body: String)

interface HttpTransport {
    fun execute(method: String, url: String, headers: Map<String, String>, body: String?): HttpResponse
}

class UrlConnectionTransport(private val connectTimeoutMs: Int = 15000, private val readTimeoutMs: Int = 75000) : HttpTransport {
    override fun execute(method: String, url: String, headers: Map<String, String>, body: String?): HttpResponse {
        val conn = URI.create(url).toURL().openConnection() as HttpURLConnection
        try {
            // HttpURLConnection has no PATCH, and Android rejects DELETE with a body: tunnel both through POST.
            val tunnel = method == "PATCH" || (method == "DELETE" && body != null)
            conn.requestMethod = if (tunnel) "POST" else method
            if (tunnel) conn.setRequestProperty("X-HTTP-Method-Override", method)
            conn.connectTimeout = connectTimeoutMs
            conn.readTimeout = readTimeoutMs
            conn.useCaches = false
            headers.forEach { (k, v) -> conn.setRequestProperty(k, v) }
            if (body != null) {
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
            }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            return HttpResponse(code, stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: "")
        } catch (e: IOException) {
            throw AppError("offline", "Can't reach the server. Check your connection and try again.")
        } finally {
            conn.disconnect()
        }
    }
}

/**
 * JSON API client: bearer auth, one transparent token refresh on 401 invalid_token, idempotency
 * keys for mutations, and server error codes mapped to [AppError].
 */
class ApiClient(
    baseUrl: String,
    private val tokens: TokenStore,
    private val transport: HttpTransport = UrlConnectionTransport(),
    private val deviceName: String? = null,
    private val onSignedOut: () -> Unit = {},
) {
    private val base = baseUrl.trimEnd('/')
    private val refreshLock = Any()

    fun get(path: String, query: Map<String, Any?> = emptyMap()): Any? = send("GET", path + qs(query), null)
    fun post(path: String, body: Any? = emptyMap<String, Any?>(), idempotencyKey: String? = null, auth: Boolean = true): Any? =
        send("POST", path, body, idempotencyKey, auth)
    fun patch(path: String, body: Any?): Any? = send("PATCH", path, body)
    fun delete(path: String, body: Any? = null): Any? = send("DELETE", path, body)

    fun newIdempotencyKey(): String = UUID.randomUUID().toString()

    private fun qs(q: Map<String, Any?>): String {
        val parts = q.filterValues { it != null }.flatMap { (k, v) ->
            (if (v is Iterable<*>) v.toList() else listOf(v)).map { "${enc(k)}=${enc(it.toString())}" }
        }
        return if (parts.isEmpty()) "" else "?" + parts.joinToString("&")
    }

    private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")

    private fun send(method: String, path: String, body: Any?, idempotencyKey: String? = null, auth: Boolean = true,
                     retried: Boolean = false): Any? {
        val headers = LinkedHashMap<String, String>()
        headers["Accept"] = "application/json"
        if (auth) tokens.accessToken?.let { headers["Authorization"] = "Bearer $it" }
        idempotencyKey?.let { headers["Idempotency-Key"] = it }
        val resp = transport.execute(method, base + path, headers, body?.let { Json.stringify(it) })
        if (resp.status == 401 && auth && !retried && errorCode(resp) == "invalid_token" && refresh()) {
            return send(method, path, body, idempotencyKey, auth, retried = true)
        }
        if (resp.status in 200..299) return if (resp.body.isBlank()) null else Json.parse(resp.body)
        throw toError(resp)
    }

    private fun errorCode(resp: HttpResponse): String? = runCatching {
        @Suppress("UNCHECKED_CAST") ((Json.parseObject(resp.body)["detail"] as Map<String, Any?>)["code"] as String)
    }.getOrNull()

    /** Rotates the refresh token. Concurrent 401s share one refresh. */
    private fun refresh(): Boolean = synchronized(refreshLock) {
        val rt = tokens.refreshToken ?: return false
        val resp = transport.execute("POST", "$base/auth/refresh", mapOf("Accept" to "application/json"),
            Json.stringify(mapOf("refresh_token" to rt, "device" to deviceName)))
        if (resp.status == 200) {
            val m = Json.parseObject(resp.body)
            tokens.save(m["access_token"].toString(), m["refresh_token"].toString())
            return true
        }
        if (resp.status == 401) { tokens.clear(); onSignedOut() }
        return false
    }

    @Suppress("UNCHECKED_CAST")
    private fun toError(resp: HttpResponse): AppError {
        val detail = runCatching { Json.parseObject(resp.body)["detail"] }.getOrNull()
        if (detail is Map<*, *>) {
            val d = detail as Map<String, Any?>
            return AppError(d["code"]?.toString() ?: "http_${resp.status}", d["message"]?.toString() ?: "Request failed",
                resp.status, d)
        }
        return when (resp.status) {
            401 -> AppError("unauthenticated", "Please sign in again.", 401)
            in 500..599 -> AppError("server_error", "Something went wrong on our side. Please try again.", resp.status)
            else -> AppError("http_${resp.status}", "Request failed (${resp.status}).", resp.status)
        }
    }
}
