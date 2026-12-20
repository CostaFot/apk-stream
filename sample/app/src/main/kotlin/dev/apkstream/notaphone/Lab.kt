package dev.apkstream.notaphone

import android.content.res.Configuration
import android.os.Build
import android.os.SystemClock
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import java.io.File

/** What a test found. FAKE: Android answers, but the answer is made up. */
enum class Status(val label: String) { UNTESTED("—"), PASS("PASS"), FAKE("FAKE"), NONE("NONE") }

data class Verdict(val status: Status, val note: String = "")

enum class Test(val title: String, val ask: String) {
  TOUCH("Touch", "Paint every square"),
  SCROLL("Scroll", "Fling to the bottom"),
  TYPE("Type", "Use your own keyboard"),
  TURN("Turn", "Press Rotate"),
  DARK("Dark", "Press Dark mode"),
  MOTION("Motion", "Throw things around"),
  GPU("GPU", "Draw a lot of triangles"),
  LATENCY("Latency", "Touch and hold"),
  TILT("Tilt", "Tip the phone over"),
  LOCATION("Location", "Find out where it is"),
  SOUND("Sound", "Play a tone"),
  PINCH("Pinch", "Use two fingers"),
  CAMERA("Camera", "Say cheese"),
  VIBRATE("Vibrate", "Make it buzz"),
  NETWORK("Network", "Phone home"),
  BATTERY("Battery", "Check the charge"),
  CRASH("Crash", "Break it on purpose"),
}

/**
 * The results, kept for the life of the process: Android relaunches the
 * activity when the phone turns or goes dark, and the results stay.
 */
object Lab {
  val born: Long = SystemClock.elapsedRealtime()
  val verdicts = mutableStateMapOf<Test, Verdict>()
  private val orientations = mutableStateListOf<Int>()
  private val nights = mutableStateListOf<Boolean>()

  fun verdict(t: Test) = verdicts[t] ?: Verdict(Status.UNTESTED)

  fun set(t: Test, status: Status, note: String) {
    verdicts[t] = Verdict(status, note)
  }

  /** Only upgrades: a test that passed once stays passed. */
  fun record(t: Test, status: Status, note: String) {
    if (verdict(t).status != Status.PASS || status == Status.PASS) set(t, status, note)
  }

  fun sawOrientation(o: Int) {
    if (o !in orientations) orientations += o
    if (Configuration.ORIENTATION_PORTRAIT in orientations &&
      Configuration.ORIENTATION_LANDSCAPE in orientations
    ) set(Test.TURN, Status.PASS, "both ways up")
  }

  fun seenOrientation(o: Int) = o in orientations

  fun sawNight(dark: Boolean) {
    if (dark !in nights) nights += dark
    if (true in nights && false in nights) set(Test.DARK, Status.PASS, "light and dark")
  }

  fun seenNight(dark: Boolean) = dark in nights
}

/** What the phone says it is, and what it's running on. */
object Specimen {
  val claims: String = listOf(Build.MANUFACTURER, Build.MODEL)
    .filter { it.isNotBlank() && it != "unknown" }
    .distinct()
    .joinToString(" ") { it.replaceFirstChar(Char::uppercase) }
    .ifBlank { "nothing in particular" }

  val android = "Android ${Build.VERSION.RELEASE}, API ${Build.VERSION.SDK_INT}"

  val cpu: String by lazy {
    val info = read("/proc/cpuinfo").lines()
    fun field(name: String) = info.firstOrNull { it.startsWith(name) }
      ?.substringAfter(':')?.trim()?.takeIf { it.isNotEmpty() }
    field("model name") ?: field("Hardware")
    ?: (if (Build.VERSION.SDK_INT >= 31) Build.SOC_MODEL.takeIf { it != Build.UNKNOWN } else null)
    ?: Build.HARDWARE
  }

  val cores: Int = Runtime.getRuntime().availableProcessors()

  val memory: String by lazy {
    val kb = read("/proc/meminfo").lines().firstOrNull { it.startsWith("MemTotal") }
      ?.filter(Char::isDigit)?.toLongOrNull()
    if (kb == null) "?" else "%.1f GB".format(kb / 1024.0 / 1024.0)
  }

  val kernel: String = System.getProperty("os.version") ?: "?"

  val host: String? by lazy { read("/proc/sys/kernel/hostname").trim().ifEmpty { null } }

  val abi: String = Build.SUPPORTED_ABIS.firstOrNull() ?: "?"

  private fun read(path: String) = runCatching { File(path).readText() }.getOrDefault("")
}

fun alive(ms: Long): String {
  val s = ms / 1000
  return if (s < 60) "$s s" else "%d:%02d".format(s / 60, s % 60)
}
