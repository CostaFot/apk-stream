package dev.apkstream.notaphone

import android.os.Build
import android.os.StatFs
import android.os.Environment
import android.util.DisplayMetrics
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.input.nestedscroll.NestedScrollConnection
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.Velocity
import androidx.compose.ui.unit.dp
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.hypot

// 01 Touch: drag across every square. Moves that arrive far apart would skip
// squares, so the path between two moves is painted too.
@Composable
fun TouchTest() {
  val cols = 6
  val rows = 9
  val painted = remember { mutableStateListOf(*Array(cols * rows) { false }) }
  var events by remember { mutableIntStateOf(0) }
  val gaps = remember { mutableStateListOf<Long>() }
  val done by remember { derivedStateOf { painted.all { it } } }
  val gap = gaps.sorted().let { if (it.isEmpty()) null else it[it.size / 2] }
  LaunchedEffect(done) {
    if (done) Lab.record(Test.TOUCH, Status.PASS, "every square, a move every ${gap ?: "?"} ms")
  }
  Column {
    Lede("Drag across every square. Each one fills as your finger passes over it.")
    Readout("${painted.count { it }} of ${painted.size} squares · $events touch events" +
      (gap?.let { " · a move every $it ms" } ?: ""))
    Canvas(
      Modifier.fillMaxSize().padding(16.dp).pointerInput(Unit) {
        val cw = size.width / cols.toFloat()
        val ch = size.height / rows.toFloat()
        fun paint(p: Offset) {
          val c = (p.x / cw).toInt()
          val r = (p.y / ch).toInt()
          if (c in 0 until cols && r in 0 until rows) painted[r * cols + c] = true
        }
        fun line(a: Offset, b: Offset) {
          val steps = ceil(hypot(b.x - a.x, b.y - a.y) / (minOf(cw, ch) / 3)).toInt().coerceAtLeast(1)
          for (i in 0..steps) paint(a + (b - a) * (i / steps.toFloat()))
        }
        awaitEachGesture {
          val down = awaitFirstDown()
          events++
          paint(down.position)
          var last = down.position
          var lastTime = down.uptimeMillis
          while (true) {
            val e = awaitPointerEvent()
            val c = e.changes.firstOrNull { it.id == down.id } ?: break
            if (!c.pressed) break
            events++
            line(last, c.position)
            gaps += c.uptimeMillis - lastTime
            if (gaps.size > 200) gaps.removeAt(0)
            last = c.position
            lastTime = c.uptimeMillis
            c.consume()
          }
        }
      },
    ) {
      val cw = size.width / cols
      val ch = size.height / rows
      val line = Color.Gray.copy(alpha = 0.35f)
      for (r in 0 until rows) for (c in 0 until cols) {
        val tl = Offset(c * cw + 3, r * ch + 3)
        val s = Size(cw - 6, ch - 6)
        if (painted[r * cols + c]) drawRoundRect(Bars[(r + c) % Bars.size], tl, s, CornerRadius(8f))
        else drawRoundRect(line, tl, s, CornerRadius(8f), style = Stroke(2f))
      }
    }
  }
}

// 02 Scroll: a long parts list, partly true, partly live.
@Composable
fun ScrollTest() {
  val parts = rememberParts()
  val state = rememberLazyListState()
  var fastest by remember { mutableFloatStateOf(0f) }
  val fling = remember {
    object : NestedScrollConnection {
      override suspend fun onPreFling(available: Velocity): Velocity {
        fastest = maxOf(fastest, abs(available.y))
        return Velocity.Zero
      }
    }
  }
  val density = LocalDensity.current.density
  val bottom by remember { derivedStateOf { state.layoutInfo.visibleItemsInfo.lastOrNull()?.index == parts.lastIndex } }
  LaunchedEffect(bottom) {
    if (bottom) Lab.record(Test.SCROLL, Status.PASS, "all ${parts.size} parts" +
      if (fastest > 0) ", flung at ${(fastest / density).toInt()} dp/s" else "")
  }
  Column {
    Lede("The parts list. Fling it to the end.")
    Readout("part ${state.firstVisibleItemIndex + 1} of ${parts.size}" +
      if (fastest > 0) " · fastest fling ${(fastest / density).toInt()} dp/s" else "")
    LazyColumn(Modifier.fillMaxSize().nestedScroll(fling), state = state) {
      itemsIndexed(parts) { i, (part, says) ->
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp)) {
          Text(
            "%02d".format(i + 1),
            Modifier.width(34.dp).padding(top = 2.dp),
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
          )
          Column {
            Text(part, style = MaterialTheme.typography.titleSmall)
            Text(says, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
          }
        }
        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
      }
    }
  }
}

@Composable
private fun rememberParts(): List<Pair<String, String>> {
  val conf = LocalConfiguration.current
  val metrics: DisplayMetrics = LocalContext.current.resources.displayMetrics
  return remember(conf) {
    val free = runCatching {
      StatFs(Environment.getDataDirectory().path).let { "%.1f GB free".format(it.availableBytes / 1e9) }
    }.getOrDefault("unknown")
    listOf(
      "Screen" to "${metrics.widthPixels} × ${metrics.heightPixels} px at ${metrics.densityDpi} dpi. Real pixels, on someone else's monitor.",
      "Processor" to "${Specimen.cpu}, ${Specimen.cores} cores. Rather a lot of processor for a phone.",
      "Memory" to "${Specimen.memory}.",
      "Storage" to "$free. Gone when the phone is.",
      "Operating system" to "${Specimen.android}. The real thing, minus the phone.",
      "Kernel" to "Linux ${Specimen.kernel}. Not the one Android shipped with.",
      "Battery" to "None. It runs on a data centre's electricity.",
      "Charger" to "Not included. Not needed.",
      "SIM card" to "None. Nobody can call it, which is restful.",
      "Ringtone" to "Silent, and nobody to ring it.",
      "Emergency calls" to "Not from this one. Use a real phone.",
      "Antenna" to "Impossible to hold wrong.",
      "Wi-Fi" to "A data centre's network, in a Wi-Fi costume.",
      "Bluetooth" to "Nothing to pair with.",
      "NFC" to "Can't tap to pay. Probably for the best.",
      "GPS" to "Thinks it's in Mountain View. Test 10 has more.",
      "Accelerometer" to "Reads 9.8 m/s² straight down, forever. Test 09.",
      "Gyroscope" to "Has never been turned. Not really.",
      "Compass" to "Points wherever the config file says.",
      "Light sensor" to "300 lux, an office on an overcast day, always.",
      "Camera" to "None. Test 13.",
      "Microphone" to "Can't hear you. Nobody can.",
      "Speaker" to "Plays to an empty room. Test 11.",
      "Headphone jack" to "None, which at least is very modern.",
      "Vibration motor" to "None. Shakes the screen instead. Test 14.",
      "Fingerprint reader" to "Your fingers never touch it.",
      "Face unlock" to "It has never seen your face, and won't.",
      "Home screen" to "None. This app is all there is.",
      "Recent apps" to "There's nothing else to switch to.",
      "Notification shade" to "Nowhere to pull it down from.",
      "Lock screen" to "Never locked. Nobody's tried to steal it.",
      "Case" to "Unnecessary. It can't be dropped.",
      "Screen protector" to "Already scratch-proof.",
      "Water resistance" to "Total. Please don't test it on your laptop.",
      "Weight" to "0 g.",
      "Thickness" to "0 mm, thinner than any phone ever announced.",
      "Colour" to "Whatever your monitor says.",
      "Box" to "Nothing to unbox.",
      "Warranty" to "Lasts as long as the phone does, which isn't long.",
      "Manual" to "You're reading it.",
      "Model" to "${Specimen.claims}, it says. ${if (Build.SUPPORTED_ABIS.firstOrNull() == "x86_64") "On an x86_64 chip, which phones rarely have." else ""}".trim(),
      "End of list" to "That's every part. You can stop scrolling.",
    )
  }
}

// 03 Type: the player turns your keystrokes into Android's.
@Composable
fun TypeTest() {
  var text by rememberSaveable { mutableStateOf("") }
  var answer by rememberSaveable { mutableStateOf<String?>(null) }
  val gaps = remember { mutableStateListOf<Long>() }
  var last by remember { mutableStateOf(0L) }
  val focus = remember { FocusRequester() }
  LaunchedEffect(Unit) { runCatching { focus.requestFocus() } }
  fun submit() {
    if (text.isNotBlank()) {
      answer = text.trim()
      Lab.record(Test.TYPE, Status.PASS, "“${answer!!.take(24)}”")
    }
  }
  Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
    Lede("What was your first phone? Type it on your own keyboard, then press Enter.")
    OutlinedTextField(
      value = text,
      onValueChange = {
        val now = System.currentTimeMillis()
        if (last != 0L && it.length > text.length) gaps += now - last
        last = now
        text = it
        if (it.trim().length >= 3) Lab.record(Test.TYPE, Status.PASS, "“${it.trim().take(24)}”")
      },
      singleLine = true,
      label = { Text("First phone") },
      keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
      keyboardActions = KeyboardActions(onDone = { submit() }),
      modifier = Modifier
        .fillMaxWidth()
        .padding(horizontal = 16.dp)
        .focusRequester(focus)
        .onPreviewKeyEvent {
          if (it.key == Key.Enter && it.type == KeyEventType.KeyUp) { submit(); true } else false
        },
    )
    val avg = if (gaps.isEmpty()) null else gaps.takeLast(20).average().toInt()
    Readout("${text.length} characters" + (avg?.let { " · $it ms between keys" } ?: ""))
    answer?.let {
      Text(
        "$it. Good phone. Better than this one.",
        Modifier.padding(16.dp),
        style = MaterialTheme.typography.headlineSmall,
      )
    }
  }
}

// 08 Latency: black, and white while touched. The player's latency probe
// taps the middle of the screen and times the change.
@Composable
fun LatencyTest() {
  var lit by remember { mutableStateOf(false) }
  var touches by remember { mutableIntStateOf(0) }
  Box(
    Modifier
      .fillMaxSize()
      .background(if (lit) Color.White else Color.Black)
      .pointerInput(Unit) {
        awaitEachGesture {
          awaitFirstDown()
          lit = true
          touches++
          Lab.record(Test.LATENCY, Status.PASS, "lit up $touches time${if (touches == 1) "" else "s"}")
          do {
            val e = awaitPointerEvent()
          } while (e.changes.any { it.pressed })
          lit = false
        }
      },
  ) {
    Text(
      "Touch and hold. It's black, and white while you touch it: the time between your touch and the white is the whole round trip, browser to phone and back.",
      Modifier.padding(16.dp),
      style = MaterialTheme.typography.bodySmall,
      color = if (lit) Color.Black else Color(0xFF8B9098),
    )
  }
}

// 12 Pinch: counts the fingers that arrive at once.
@Composable
fun PinchTest() {
  var scale by remember { mutableFloatStateOf(1f) }
  var angle by remember { mutableFloatStateOf(0f) }
  var pan by remember { mutableStateOf(Offset.Zero) }
  var most by remember { mutableIntStateOf(0) }
  var touched by remember { mutableStateOf(false) }
  Column {
    Lede("Pinch the square to resize it, or twist it with two fingers.")
    Readout(if (!touched) "no fingers yet" else "most fingers at once: $most")
    Box(
      Modifier
        .fillMaxSize()
        .pointerInput(Unit) {
          awaitEachGesture {
            awaitFirstDown(requireUnconsumed = false)
            touched = true
            var n = 1
            do {
              val e = awaitPointerEvent(PointerEventPass.Initial)
              n = maxOf(n, e.changes.count { it.pressed })
            } while (e.changes.any { it.pressed })
            most = maxOf(most, n)
            if (most >= 2) Lab.record(Test.PINCH, Status.PASS, "$most fingers at once")
            else Lab.record(Test.PINCH, Status.NONE, "one finger at a time")
          }
        }
        .pointerInput(Unit) {
          detectTransformGestures { _, move, zoom, rotation ->
            pan += move
            scale = (scale * zoom).coerceIn(0.4f, 3f)
            angle += rotation
          }
        },
      contentAlignment = Alignment.Center,
    ) {
      Box(
        Modifier
          .size(140.dp)
          .graphicsLayer { translationX = pan.x; translationY = pan.y; scaleX = scale; scaleY = scale; rotationZ = angle }
          .background(Bars[2], RoundedCornerShape(12.dp))
          .border(2.dp, MaterialTheme.colorScheme.onBackground, RoundedCornerShape(12.dp)),
      )
      if (touched && most < 2) {
        Text(
          "The player passes on one finger at a time, so one finger can only move it. Pinching needs two.",
          Modifier.align(Alignment.BottomCenter).padding(24.dp),
          style = MaterialTheme.typography.bodySmall,
          color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
      }
    }
  }
}
