package com.oukitel.monitor

import org.json.JSONObject
import org.json.JSONArray
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID

/** Manual, read-only cloud diagnostic. No commands, subscriptions, retries or reauthentication. */
internal object StationDiagnostics {
    private const val TARGET = "high_frequency_reporting"
    private val allowedBases = setOf("https://iot-api.quecteleu.com", "https://iot-api.quectelus.com", "https://iot-gateway.quectel.com")
    private val codeFields = listOf("code", "resourceCode", "attributeCode", "propertyCode", "identifier", "abCode", "resourceIdentifier", "abilityCode")
    private val timeFields = listOf("createTime", "updateTime", "reportTime", "timestamp", "time", "lastReportTime")
    private val valueFields = listOf("resourceValce", "resourceValue", "propertyValue", "attributeValue", "value")
    private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")
    private fun str(o: JSONObject, k: String): String? = if (!o.has(k) || o.isNull(k)) null else o.optString(k).takeIf { it.isNotBlank() }
    private fun first(o: JSONObject, keys: List<String>): String? = keys.firstNotNullOfOrNull { str(o, it) }
    private fun short(s: String?, n: Int = 350): String = (s ?: "—").replace('\n', ' ').replace('\r', ' ').take(n)
    private fun suspicious(s: String) = listOf("password", "passwd", "token", "secret", "credential", "ssid", "email", "phone", "devicekey", "productkey", "privatekey", "wifi_key", "wifi_pwd", "pwd", "authorization", "imei", "macaddress", "serialnumber").any { s.lowercase(Locale.ROOT).contains(it) }
    private fun label(v: String?): String = when(v?.trim()) { "0" -> "0 — часта телеметрія вимкнена"; "1" -> "1 — LAN"; "2" -> "2 — Wi-Fi"; "3" -> "3 — LAN + Wi-Fi"; else -> "невідомо (${short(v)})" }
    private fun get(base: String, path: String, token: String): JSONObject {
        require(base in allowedBases && path.startsWith("/v2/"))
        val c = URL(base + path).openConnection() as HttpURLConnection
        try {
            c.requestMethod = "GET"; c.instanceFollowRedirects = false
            c.connectTimeout = 8000; c.readTimeout = 10000
            c.setRequestProperty("Authorization", token)
            c.setRequestProperty("X-Q-Language", "en")
            c.setRequestProperty("quec-random-url", UUID.randomUUID().toString())
            c.setRequestProperty("app-info", "[Pixel][Google][raven][33]")
            val status = c.responseCode
            if (status == 401 || status == 403) throw IllegalStateException("Потрібен ручний вхід (HTTP $status)")
            if (status !in 200..299) throw IllegalStateException("HTTP $status")
            val body = c.inputStream.bufferedReader().use { reader ->
                val out = StringBuilder(); val buf = CharArray(4096)
                while (true) { val n = reader.read(buf); if (n < 0) break; if (out.length + n > 2_000_000) throw IllegalStateException("Завелика відповідь"); out.append(buf, 0, n) }
                out.toString()
            }
            val json = JSONObject(body)
            val code = json.optString("code", "")
            if (code !in listOf("0", "200")) throw IllegalStateException("Код API: ${short(code, 20)}")
            return json
        } finally { c.disconnect() }
    }
    private fun findTarget(node: Any?, depth: Int = 0): JSONObject? {
        if (depth > 14) return null
        if (node is JSONObject) {
            if (codeFields.any { str(node, it) == TARGET }) return node
            val keys = node.keys()
            while (keys.hasNext()) {
                val k = keys.next()
                if (k == TARGET) { val v = node.opt(k); if (v is JSONObject) return v }
                findTarget(node.opt(k), depth + 1)?.let { return it }
            }
        } else if (node is JSONArray) {
            for (i in 0 until node.length()) findTarget(node.opt(i), depth + 1)?.let { return it }
        }
        return null
    }
    fun read(base: String, pk: String, dk: String, token: String): String {
        val now = System.currentTimeMillis()
        val stamp = SimpleDateFormat("dd.MM.yyyy HH:mm:ss z", Locale.getDefault()).format(Date(now))
        val out = StringBuilder("Oukitel Monitor 2.16 · діагностика\nЗапит виконано: $stamp\nЦе час отримання відповіді, не час вимірювання станцією.\n\n")
        val query = "?pk=${enc(pk)}&dk=${enc(dk)}"
        var verifiedId: String? = null
        var schemaFound = false
        fun fail(e: Exception) = if (e is IllegalStateException) short(e.message, 100) else "Помилка мережі або формату відповіді"
        out.append("1. СХЕМА ПАРАМЕТРА (productTSL)\n")
        try {
            val schema = get(base, "/v2/binding/enduserapi/productTSL?pk=${enc(pk)}", token)
            val target = findTarget(schema.opt("data"))
            if (target == null) out.append("Код $TARGET у схемі не знайдено.\n") else {
                schemaFound = true
                verifiedId = first(target, listOf("abId", "id", "abilityId", "resourceId"))?.takeIf { it.toIntOrNull() != null }
                out.append("Код: $TARGET; ID: ${short(verifiedId)}\n")
                val info = listOf("name", "resourceName", "dataType", "type", "accessMode", "defaultValue", "default")
                for (k in info) str(target, k)?.let { out.append("$k: ${short(it)}\n") }
                out.append("Значення зі схеми не є підтвердженим заводським значенням прошивки.\n")
            }
        } catch (e: Exception) { out.append("Недоступно: ${fail(e)}\n") }
        out.append("\n2. ОСТАННІ ХМАРНІ ПОКАЗНИКИ (getDeviceBusinessAttributes)\n")
        try {
            val snap = get(base, "/v2/binding/enduserapi/getDeviceBusinessAttributes$query", token)
            val items = snap.optJSONObject("data")?.optJSONArray("customizeTslInfo") ?: throw IllegalStateException("Список параметрів не повернуто")
            var matches = 0
            val rows = StringBuilder()
            for (i in 0 until items.length()) {
                val item = items.optJSONObject(i) ?: continue
                val code = first(item, codeFields)
                val id = str(item, "abId")
                val name = first(item, listOf("resourceName", "name", "attributeName"))
                val v = first(item, valueFields)
                val ts = first(item, timeFields)
                val confirmed = code == TARGET || (schemaFound && verifiedId != null && id == verifiedId && (code == null || code == TARGET))
                if (confirmed) {
                    matches++
                    out.append("$TARGET: ${label(v)}\nЧас звіту: ${short(ts)}\n")
                } else if (id == "100" && code == null && verifiedId == null) {
                    out.append("ID 100 (можливий $TARGET, не підтверджено для моделі): ${short(v)}\n")
                }
                if (i < 200 && !suspicious("${code.orEmpty()} ${name.orEmpty()}") && (v == null || !suspicious(v))) {
                    // Structured values can include credentials; omit them rather than exposing raw JSON.
                    val displayed = if (v?.trimStart()?.let { it.startsWith("{") || it.startsWith("[") } == true) "[структуроване значення приховано]" else short(v)
                    rows.append("ID ${short(id, 20)} · ${short(code ?: name, 90)}: $displayed")
                    if (ts != null) rows.append(" · ${short(ts, 70)}")
                    rows.append('\n')
                }
            }
            if (matches == 0) out.append("Підтверджене значення цільового параметра не отримано. Це не означає 0.\n")
            if (matches > 1) out.append("Знайдено кілька записів — актуальність неоднозначна.\n")
            out.append("Всього записів: ${items.length()}. Перші до 200 (чутливі та структуровані дані приховано):\n$rows")
        } catch (e: Exception) { out.append("Недоступно: ${fail(e)}\n") }
        out.append("\n3. ІСТОРІЯ ТЕЛЕМЕТРІЇ $TARGET (14 днів, перша сторінка до 50 записів)\n")
        try {
            val from = now - 14L * 24 * 60 * 60 * 1000
            val path = "/v2/quecdatastorage/enduserapi/getPropertyDataList$query&attributeCode=${enc(TARGET)}&startTimestamp=$from&endTimestamp=$now&page=1&pageSize=50"
            val history = get(base, path, token)
            val data = history.opt("data")
            val list = when (data) { is JSONArray -> data; is JSONObject -> data.optJSONArray("list") ?: data.optJSONArray("records"); else -> null }
            if (list == null) out.append("API не повернув підтримуваний формат історії.\n") else if (list.length() == 0) out.append("Записів на цій сторінці немає.\n") else {
                out.append("Отримано ${list.length()} записів. Час наведено як повернув сервер.\n")
                for (i in 0 until minOf(list.length(), 50)) {
                    val item = list.optJSONObject(i) ?: continue
                    val code = first(item, codeFields)
                    if (code != null && code != TARGET) continue
                    out.append("${short(first(item, timeFields), 90)} · ${label(first(item, valueFields))}\n")
                }
            }
        } catch (e: Exception) { out.append("Недоступно: ${fail(e)}\n") }
        out.append("\nВИСНОВОК: ці значення можуть бути кешованими. Вони не вказують, хто надіслав команду, чи вона досі діє, або чи є команди в черзі. Заводські значення та скидання не підтверджено. Команд керування не надіслано.")
        return out.toString()
    }
}
