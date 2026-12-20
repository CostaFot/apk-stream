package dev.apkstream.notaphone

import android.os.SystemClock
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyGridScope
import androidx.compose.foundation.lazy.grid.LazyGridState
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.itemsIndexed
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay

@Composable
fun Home(grid: LazyGridState, onOpen: (Test) -> Unit) {
  LazyVerticalGrid(
    state = grid,
    columns = GridCells.Adaptive(160.dp),
    modifier = Modifier.windowInsetsPadding(WindowInsets.safeDrawing),
    contentPadding = PaddingValues(16.dp),
    horizontalArrangement = Arrangement.spacedBy(10.dp),
    verticalArrangement = Arrangement.spacedBy(10.dp),
  ) {
    wide { ColorBars(Modifier.fillMaxWidth().height(34.dp)) }
    wide {
      Column(Modifier.padding(top = 6.dp)) {
        Text(stringResource(R.string.app_name).uppercase(), style = MaterialTheme.typography.displaySmall)
        Text(
          stringResource(R.string.tagline),
          style = MaterialTheme.typography.bodyMedium,
          color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
      }
    }
    wide { SpecimenCard() }
    wide { Score() }
    itemsIndexed(Test.entries) { i, t -> Tile(i + 1, t, onClick = { onOpen(t) }) }
    wide { VerdictLine() }
  }
}

private fun LazyGridScope.wide(content: @Composable () -> Unit) =
  item(span = { GridItemSpan(maxLineSpan) }) { content() }

@Composable
fun ColorBars(modifier: Modifier = Modifier) {
  val under = listOf(Bars[6], Color.Black, Bars[4], Color.Black, Bars[2], Color.Black, Bars[0])
  Canvas(modifier) {
    val w = size.width / Bars.size
    val top = size.height * 0.72f
    Bars.forEachIndexed { i, c -> drawRect(c, Offset(i * w, 0f), Size(w + 1, top)) }
    under.forEachIndexed { i, c -> drawRect(c, Offset(i * w, top), Size(w + 1, size.height - top)) }
  }
}

@Composable
private fun SpecimenCard() {
  var now by remember { mutableLongStateOf(SystemClock.elapsedRealtime()) }
  LaunchedEffect(Unit) {
    while (true) {
      delay(1000)
      now = SystemClock.elapsedRealtime()
    }
  }
  Surface(
    shape = RoundedCornerShape(10.dp),
    color = MaterialTheme.colorScheme.surface,
    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
  ) {
    Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
      Fact("CLAIMS TO BE", "${Specimen.claims} · ${Specimen.android}")
      Fact("RUNS ON", "${Specimen.cpu} · ${Specimen.cores} cores · ${Specimen.memory}")
      Fact("KERNEL", "${Specimen.kernel} · ${Specimen.abi}")
      Specimen.host?.let { Fact("HOST", it) }
      Fact("ALIVE FOR", alive(now - Lab.born))
    }
  }
}

@Composable
fun Fact(label: String, value: String) {
  Row {
    Text(
      label,
      Modifier.width(104.dp).padding(top = 2.dp),
      style = MaterialTheme.typography.labelSmall,
      color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    Text(value, style = MaterialTheme.typography.bodySmall)
  }
}

@Composable
private fun Score() {
  val counts = Test.entries.groupingBy { Lab.verdict(it).status }.eachCount()
  Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
    for (s in listOf(Status.PASS, Status.FAKE, Status.NONE)) {
      Chip(s, "${counts[s] ?: 0} ${s.label}")
    }
    Text(
      "${counts[Status.UNTESTED] ?: 0} to go",
      style = MaterialTheme.typography.labelMedium,
      color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
  }
}

@Composable
fun Chip(status: Status, text: String = status.label) {
  val c = status.color(MaterialTheme.colorScheme.onSurfaceVariant)
  Box(
    Modifier
      .border(1.dp, c, RoundedCornerShape(4.dp))
      .background(c.copy(alpha = 0.12f), RoundedCornerShape(4.dp))
      .padding(horizontal = 6.dp, vertical = 2.dp),
  ) {
    Text(text, style = MaterialTheme.typography.labelSmall, color = c, fontWeight = FontWeight.Bold)
  }
}

@Composable
private fun Tile(n: Int, test: Test, onClick: () -> Unit) {
  val v = Lab.verdict(test)
  Surface(
    onClick = onClick,
    shape = RoundedCornerShape(10.dp),
    color = MaterialTheme.colorScheme.surface,
    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
  ) {
    Column(Modifier.fillMaxWidth().heightIn(min = 104.dp).padding(14.dp)) {
      Row(verticalAlignment = Alignment.CenterVertically) {
        Text(
          "%02d".format(n),
          style = MaterialTheme.typography.labelSmall,
          color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Spacer(Modifier.weight(1f))
        Chip(v.status)
      }
      Spacer(Modifier.height(10.dp))
      Text(test.title, style = MaterialTheme.typography.titleMedium)
      Text(
        v.note.ifEmpty { test.ask },
        style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        maxLines = 2,
        overflow = TextOverflow.Ellipsis,
      )
    }
  }
}

@Composable
private fun VerdictLine() {
  val all = Test.entries.map { Lab.verdict(it).status }
  val text = when {
    all.all { it == Status.UNTESTED } -> "Pick a test. It won't mind."
    all.all { it == Status.PASS } -> "Every test passed. Either all of this got fixed, or you're holding a real phone."
    all.any { it == Status.FAKE || it == Status.NONE } -> "Verdict so far: not a phone. It does a decent impression of one."
    else -> "So far, so phone."
  }
  Text(
    text,
    Modifier.padding(vertical = 12.dp),
    style = MaterialTheme.typography.bodyMedium,
    color = MaterialTheme.colorScheme.onSurfaceVariant,
  )
}

/** The page a test opens on: a bar with the way back, then the test. */
@Composable
fun TestPage(test: Test, onBack: () -> Unit) {
  val v = Lab.verdict(test)
  Column(Modifier.windowInsetsPadding(WindowInsets.safeDrawing)) {
    ColorBars(Modifier.fillMaxWidth().height(6.dp))
    Row(
      Modifier.fillMaxWidth().clickable(onClick = onBack).padding(horizontal = 16.dp, vertical = 14.dp),
      verticalAlignment = Alignment.CenterVertically,
    ) {
      Text("←  ", style = MaterialTheme.typography.titleMedium)
      Text(
        "%02d  %s".format(test.ordinal + 1, test.title.uppercase()),
        style = MaterialTheme.typography.titleMedium,
      )
      Spacer(Modifier.weight(1f))
      Chip(v.status)
    }
    Box(Modifier.weight(1f).fillMaxWidth()) {
      when (test) {
        Test.TOUCH -> TouchTest()
        Test.SCROLL -> ScrollTest()
        Test.TYPE -> TypeTest()
        Test.TURN -> TurnTest()
        Test.DARK -> DarkTest()
        Test.MOTION -> MotionTest()
        Test.GPU -> GpuTest()
        Test.LATENCY -> LatencyTest()
        Test.TILT -> TiltTest()
        Test.LOCATION -> LocationTest()
        Test.SOUND -> SoundTest()
        Test.PINCH -> PinchTest()
        Test.CAMERA -> CameraTest()
        Test.VIBRATE -> VibrateTest()
        Test.NETWORK -> NetworkTest()
        Test.BATTERY -> BatteryTest()
        Test.CRASH -> CrashTest()
      }
    }
  }
}

/** A line of explanation at the top of a test. */
@Composable
fun Lede(text: String, modifier: Modifier = Modifier) {
  Text(text, modifier.padding(horizontal = 16.dp, vertical = 4.dp), style = MaterialTheme.typography.bodyMedium)
}

@Composable
fun Readout(text: String, modifier: Modifier = Modifier) {
  Text(
    text,
    modifier.padding(horizontal = 16.dp, vertical = 4.dp),
    style = MaterialTheme.typography.labelMedium,
    color = MaterialTheme.colorScheme.onSurfaceVariant,
  )
}
