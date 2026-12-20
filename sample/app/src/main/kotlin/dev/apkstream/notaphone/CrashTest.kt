package dev.apkstream.notaphone

import android.content.Context
import android.os.SystemClock
import android.util.Log
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp

// 17 Crash: falls over on purpose, for whatever reads the log. Throw is an
// exception nobody catches (apksim exits 1); Freeze stops the main thread
// long enough for an ANR (apksim exits 3). Before it goes it writes a line at
// every level under the tag NotAPhone, and a note the next start reads: the
// test passes when the app comes back.

private const val TAG = "NotAPhone"

object Breakdown {
  private fun prefs(c: Context) = c.getSharedPreferences("crash", Context.MODE_PRIVATE)

  /** At start: if the last run fell over on purpose, the test passed. */
  fun cameBack(c: Context) {
    val how = prefs(c).getString("how", null) ?: return
    prefs(c).edit().remove("how").apply()
    Lab.set(Test.CRASH, Status.PASS, if (how == "freeze") "froze, and came back" else "crashed, and came back")
    Log.i(TAG, "Back after the Crash test ($how)")
  }

  /** Written before falling over, with commit(): the process won't be there for apply(). */
  fun leaveNote(c: Context, how: String) {
    prefs(c).edit().putString("how", how).commit()
    Log.v(TAG, "Crash test ($how): a V line")
    Log.d(TAG, "Crash test ($how): a D line")
    Log.i(TAG, "Crash test ($how): an I line")
    Log.w(TAG, "Crash test ($how): a W line")
    Log.e(TAG, "Crash test ($how): an E line, and the real thing next")
  }

  fun lived(c: Context) {
    prefs(c).edit().remove("how").apply()
    Lab.set(Test.CRASH, Status.PASS, "froze for 15 s, and lived")
  }
}

/** With a cause, so the trace has a "Caused by:" as most real ones do. */
private fun fallOver(): Nothing = throw IllegalStateException(
  "Not a Phone fell over on purpose (the Crash test)",
  runCatching { "seventeen".toInt() }.exceptionOrNull(),
)

@Composable
fun CrashTest() {
  val context = LocalContext.current
  Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
    Lede(
      "Two ways to fall over. Throw: an exception nobody catches. Freeze: the main thread " +
        "stops for 15 seconds, and Android calls it not responding. Either way every result " +
        "so far goes with it, and the app comes back only if something starts it again.",
    )
    Readout("Each writes a line at every level to the log first, tagged $TAG.")
    Column(
      Modifier.fillMaxWidth().weight(1f),
      verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
      horizontalAlignment = Alignment.CenterHorizontally,
    ) {
      Button(onClick = {
        Breakdown.leaveNote(context, "throw")
        fallOver()
      }) { Text("THROW", style = MaterialTheme.typography.displaySmall) }
      OutlinedButton(onClick = {
        Breakdown.leaveNote(context, "freeze")
        SystemClock.sleep(15_000)
        // Still here: a real phone shows its dialog and waits.
        Breakdown.lived(context)
      }) { Text("FREEZE", style = MaterialTheme.typography.displaySmall) }
    }
  }
}
