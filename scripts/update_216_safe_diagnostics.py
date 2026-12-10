"""Final Android patch after the 2.15 workflow: passive reporting, explicit diagnostics."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'app/src/main/java/com/oukitel/monitor'
MAIN = SRC / 'MainActivity.kt'
SERVICE = SRC / 'MonitorService.kt'
AUTH = SRC / 'AutoLogin.kt'
GRADLE = ROOT / 'app/build.gradle.kts'

def once(s, old, new, label):
    if s.count(old) != 1:
        raise RuntimeError(f'{label}: expected exactly one anchor, got {s.count(old)}')
    return s.replace(old, new, 1)

def remove_between(s, start, end, label):
    if s.count(start) != 1 or s.count(end) != 1:
        raise RuntimeError(f'{label}: missing or ambiguous boundaries')
    a, b = s.index(start), s.index(end)
    if b <= a: raise RuntimeError(label)
    return s[:a] + s[b:]

main, service, auth, gradle = [p.read_text(encoding='utf-8') for p in (MAIN,SERVICE,AUTH,GRADLE)]
main = remove_between(main, '    private fun wakeCloud(s: Session) {', '    private fun showStatistics() {', 'remove UI control endpoint')
main = once(main, '        wakeCloud(s.copy(token = liveToken))\n', '', 'remove foreground wake')
service = remove_between(service, '    private fun wakeCloud(session: JSONObject) {', '    private fun poll() {', 'remove background control endpoint')
service = once(service, '                wakeCloud(session)\n', '', 'remove background wake')
# Do not re-login behind Wonderfree's back: the same account can have competing sessions.
# Keep existing manual sign-in and cached-token access, but remove background authentication POST.
auth = remove_between(auth, '    fun currentToken(context: Context, presented: String, force: Boolean = false): String = synchronized(this) {', '    private fun login(email: String, password: String, region: String): String {', 'remove automatic relogin')
anchor = '    private fun login(email: String, password: String, region: String): String {'
# login() is the final method in AutoLogin.kt. Remove it, not just its caller.
assert auth.rstrip().endswith('}'), 'AutoLogin class boundary missing'
auth = auth[:auth.index(anchor)] + '''    fun currentToken(context: Context, presented: String, force: Boolean = false): String = synchronized(this) {
        currentSavedToken(context)?.takeIf { it.isNotBlank() } ?: presented
    }
}
'''
auth = auth.replace('Returns the latest token. Refreshes 5 min before known expiry or once\n     * after an auth rejection. Temporary connection errors don\'t discard the\n     * stored password or session. The caller performs its request/retry.', 'Returns the existing local token only. Never renews the cloud session automatically.')
# Avoid duplicate auth retries with the same token in the existing polling path.
main = once(main, '''        var liveToken = if (allowRenew) AutoLogin.currentToken(this, s.token) else s.token
        val query = "?pk=" + URLEncoder.encode(s.pk, "UTF-8") + "&dk=" + URLEncoder.encode(s.dk, "UTF-8")
        val url = s.base + "/v2/binding/enduserapi/getDeviceBusinessAttributes" + query
        fun fetchWithToken(token: String): JSONObject = request(url, "GET", null, token)
        var response = try {
            fetchWithToken(liveToken)
        } catch (ex: Exception) {
            if (!allowRenew || !AutoLogin.isAuthError(ex.message.orEmpty())) throw ex
            liveToken = AutoLogin.currentToken(this, liveToken, force = true)
            fetchWithToken(liveToken)
        }
        if (allowRenew && AutoLogin.isAuthResponse(response)) {
            liveToken = AutoLogin.currentToken(this, liveToken, force = true)
            response = fetchWithToken(liveToken)
        }
''', '''        val liveToken = if (allowRenew) AutoLogin.currentToken(this, s.token) else s.token
        val query = "?pk=" + URLEncoder.encode(s.pk, "UTF-8") + "&dk=" + URLEncoder.encode(s.dk, "UTF-8")
        val url = s.base + "/v2/binding/enduserapi/getDeviceBusinessAttributes" + query
        val response = request(url, "GET", null, liveToken)
''', 'one passive foreground GET')
# A rejected token must not be retried on every background interval.
service = once(service, """                var response = try {
                    getAttributes(activeToken)
                } catch (ex: Exception) {
                    if (!AutoLogin.isAuthError(ex.message.orEmpty())) throw ex
                    activeToken = AutoLogin.currentToken(this, activeToken, force = true)
                    getAttributes(activeToken)
                }
                if (AutoLogin.isAuthResponse(response)) {
                    activeToken = AutoLogin.currentToken(this, activeToken, force = true)
                    response = getAttributes(activeToken)
                }
                if (AutoLogin.isAuthResponse(response)) return@Thread
""", """                val response = try {
                    getAttributes(activeToken)
                } catch (ex: Exception) {
                    if (AutoLogin.isAuthError(ex.message.orEmpty())) {
                        prefs.edit().putBoolean("background_refresh_enabled", false).apply()
                        stopSelf()
                    }
                    throw ex
                }
                if (AutoLogin.isAuthResponse(response)) {
                    prefs.edit().putBoolean("background_refresh_enabled", false).apply()
                    stopSelf()
                    return@Thread
                }
""", 'stop background reads on expired session')
service = service.replace('var activeToken = AutoLogin.currentToken', 'val activeToken = AutoLogin.currentToken')
# Stop old automatic polling preferences once on migration; user can enable passive polling later.
main = once(main, 'super.onCreate(savedInstanceState); window.setBackgroundDrawable', 'super.onCreate(savedInstanceState); initPassive216(); window.setBackgroundDrawable', 'initialize passive defaults')
main = main.replace('getBoolean("foreground_refresh_enabled", true)', 'getBoolean("foreground_refresh_enabled", false)').replace('getBoolean("background_refresh_enabled", true)', 'getBoolean("background_refresh_enabled", false)')
service = service.replace('getBoolean("background_refresh_enabled", true)', 'getBoolean("background_refresh_enabled", false)')
service = once(service, '    private fun poll() {\n', '    private fun poll() {\n        if (!prefs.getBoolean("passive_216_initialized", false) || !prefs.getBoolean("background_refresh_enabled", false)) return\n', 'prevent polling before migration')
main = once(main, '            "outage_settings", "battery_styles", "background_styles" -> showSettings()', '            "outage_settings", "battery_styles", "background_styles", "station_diagnostics" -> showSettings()', 'diagnostics back navigation')
main = once(main, '        settingsItem(root, "Перевірити оновлення",', '''        settingsItem(root, "Діагностика та команди станції", "Ручна перевірка хмарних параметрів · тільки читання") {
            showStationDiagnostics()
        }
        gap(root, 14)
        settingsItem(root, "Перевірити оновлення",''', 'settings menu')
main = once(main, '        add(root, button)\n        gap(root, 16)\n        val message', '''        add(root, button)
        gap(root, 12)
        add(root, text("Вхід у той самий акаунт може завершити сесію офіційного Wonderfree. Автоматичний повторний вхід вимкнено.", 13f, muted))
        gap(root, 16)
        val message''', 'login session warning')
main = once(main, '''                        if (!AutoLogin.rememberCredentials(this, e, p, selected)) {
                            Toast.makeText(this, "Автовхід не вдалося увімкнути. Перевір налаштування безпеки телефона.", Toast.LENGTH_LONG).show()
                        }
''', '''                        AutoLogin.clearCredentials(this)
''', 'do not save password for automatic sign-in')
# The cloud login is still a POST, but it is explicitly initiated by user only.
# Safe GET-only API: no control endpoint and no reset until a model-specific default is confirmed.
methods = r'''    private fun initPassive216() {
        val p = prefs()
        if (!p.getBoolean("passive_216_initialized", false)) {
            p.edit().putBoolean("foreground_refresh_enabled", false)
                .putBoolean("background_refresh_enabled", false)
                .remove("active_data_reporting_enabled").putBoolean("passive_216_initialized", true).commit()
            AutoLogin.clearCredentials(this)
            stopService(Intent(this, MonitorService::class.java))
        }
    }

    private var diagnosisRunning = false
    private var diagnosisReport = ""

    private fun showStationDiagnostics() {
        currentScreen = "station_diagnostics"
        active = false
        handler.removeCallbacks(tick)
        handler.removeCallbacks(freshnessTick)
        prefs().edit().putBoolean("ui_dashboard_visible", false).apply()
        val root = column().apply { background = forestBackground(); setPadding(dp(20), dp(24), dp(20), dp(24)) }
        val back = text("‹   Налаштування", 18f, green, true).apply { setPadding(0, dp(8), 0, dp(8)); setOnClickListener { showSettings() } }
        add(root, back); gap(root, 16)
        add(root, text("Діагностика станції", 27f, white, true)); gap(root, 10)
        add(root, text("Режим безпеки: тільки читання. Команди пробудження вилучено. Діагностика не змінює параметрів і не поновлює авторизацію.", 14f, green, true)); gap(root, 12)
        add(root, text("Хмарні показники можуть бути старими. Історія телеметрії не є журналом отриманих команд. Відсутність значення не означає, що режим вимкнений.", 13f, muted)); gap(root, 14)
        val button = text("Перевірити параметри", 17f, white, true).apply {
            background = shape(panel, 18, green); setPadding(dp(16), dp(16), dp(16), dp(16)); gravity = Gravity.CENTER
            isEnabled = !diagnosisRunning
        }
        add(root, button); gap(root, 12)
        val result = text(if (diagnosisRunning) "Отримання даних…" else diagnosisReport.ifBlank { "Ще не перевірено." }, 13f, white).apply {
            setTextIsSelectable(true); background = shape(panel, 16, green); setPadding(dp(14), dp(14), dp(14), dp(14))
        }
        add(root, result); gap(root, 12)
        val copy = text("Копіювати звіт", 16f, green, true).apply {
            background = shape(panel, 16, green); setPadding(dp(14), dp(14), dp(14), dp(14)); gravity = Gravity.CENTER
            isEnabled = diagnosisReport.isNotBlank() && !diagnosisRunning
            setOnClickListener {
                val clipboard = getSystemService(Context.CLIPBOARD_SERVICE) as android.content.ClipboardManager
                clipboard.setPrimaryClip(android.content.ClipData.newPlainText("Oukitel diagnostics", diagnosisReport))
                Toast.makeText(this@MainActivity, "Звіт скопійовано", Toast.LENGTH_SHORT).show()
            }
        }
        add(root, copy); gap(root, 18)
        add(root, text("Відновлення режиму телеметрії", 18f, white, true)); gap(root, 8)
        add(root, text("Заблоковано у 2.16: заводське значення для цієї прошивки та джерело останньої команди не підтверджені. Нічого не скидаємо автоматично. BMS, AC/DC, UPS, заряджання, прив’язку й прошивку не змінюємо.", 14f, muted))
        gap(root, 14)
        add(root, text("Журнал керування: ця версія не містить команд зміни параметрів станції. Історію команд сторонніх додатків та чергу сервера цей API не підтверджує.", 13f, muted))
        button.setOnClickListener {
            val s = session
            if (s == null) { result.text = "Немає локальної сесії. Потрібен ручний вхід."; return@setOnClickListener }
            if (diagnosisRunning) return@setOnClickListener
            diagnosisRunning = true; diagnosisReport = ""; button.isEnabled = false; copy.isEnabled = false
            result.text = "Отримання знімка, схеми та історії з сервера…"
            Thread {
                val report = try {
                    val token = AutoLogin.currentToken(this, s.token)
                    val last = prefs().getLong("last_cloud_wake", 0L)
                    val local = if (last > 0L) SimpleDateFormat("dd.MM.yyyy HH:mm:ss", Locale.getDefault()).format(Date(last)) else "немає локального запису"
                    "Останнє підтвердження старої команди в цьому встановленні: $local. Це не підтвердження виконання станцією.\n\n" +
                        StationDiagnostics.read(s.base, s.pk, s.dk, token)
                } catch (_: Exception) { "Не вдалося виконати діагностику. Налаштування станції не змінено." }
                runOnUiThread {
                    diagnosisRunning = false; diagnosisReport = report
                    if (!isFinishing && !isDestroyed && currentScreen == "station_diagnostics") showStationDiagnostics()
                }
            }.start()
        }
        setContentView(ScrollView(this).apply { background = forestBackground(); isFillViewport = true; addView(root) })
    }

'''
main = once(main, '    private fun showSettings() {', methods + '    private fun showSettings() {', 'diagnostics screen')
gradle = once(gradle, 'versionName = "2.15"', 'versionName = "2.16"', 'bump version')
for p,s in ((MAIN,main),(SERVICE,service),(AUTH,auth),(GRADLE,gradle)):
    p.write_text(s,encoding='utf-8')
# Source is stored under scripts to avoid legacy patch scripts affecting it.
new = SRC / 'StationDiagnostics.kt'
if new.exists(): raise RuntimeError('diagnostics already exists')
new.write_text((ROOT/'scripts/StationDiagnostics216.kt').read_text(encoding='utf-8'),encoding='utf-8')
for p in SRC.glob('*.kt'):
    source = p.read_text(encoding='utf-8')
    if 'batchControlDevice' in source or 'fun wakeCloud(' in source or 'wakeCloud(' in source:
        raise RuntimeError(f'Unexpected station-control code in {p.name}')
print('2.16: no station writes, no automatic re-login, manual diagnostics and passive defaults')
