package dev.apkstream.notaphone

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.hardware.camera2.CameraManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.BatteryManager
import android.os.Build
import android.os.Looper
import android.os.SystemClock
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.view.Surface
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.keyframes
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameMillis
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.net.HttpURLConnection
import java.net.URL
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.random.Random

/** The latest reading of a sensor, or null before the first one (or with no such sensor). */
@Composable
fun rememberSensor(type: Int): State<FloatArray?> {
  val context = LocalContext.current
  val reading = remember { mutableStateOf<FloatArray?>(null) }
  DisposableEffect(type) {
    val sm = context.getSystemService(SensorManager::class.java)
    val sensor = sm?.getDefaultSensor(type)
    val listener = object : SensorEventListener {
      override fun onSensorChanged(e: SensorEvent) { reading.value = e.values.clone() }
      override fun onAccuracyChanged(s: Sensor?, a: Int) {}
    }
    if (sensor != null) sm.registerListener(listener, sensor, SensorManager.SENSOR_DELAY_GAME)
    onDispose { sm?.unregisterListener(listener) }
  }
  return reading
}

// The accelerometer's x and y in the screen's terms as it is now: the sensor
// reads in the phone's own frame, which stays put when the display turns.
fun onScreen(v: FloatArray, rotation: Int): Pair<Float, Float> = when (rotation) {
  Surface.ROTATION_90 -> -v[1] to v[0]
  Surface.ROTATION_180 -> -v[0] to -v[1]
  Surface.ROTATION_270 -> v[1] to -v[0]
  else -> v[0] to v[1]
}

// 09 Tilt: a spirit level on the accelerometer. A real one never reads the
// same twice; a made-up one does.
@Composable
fun TiltTest() {
  val context = LocalContext.current
  // The activity starts again when the phone turns, so once is enough.
  val rotation = LocalView.current.display?.rotation ?: Surface.ROTATION_0
  val has = remember { context.getSystemService(SensorManager::class.java)?.getDefaultSensor(Sensor.TYPE_ACCELEROMETER) != null }
  val a by rememberSensor(Sensor.TYPE_ACCELEROMETER)
  val gyro by rememberSensor(Sensor.TYPE_GYROSCOPE)
  val light by rememberSensor(Sensor.TYPE_LIGHT)
  var first by remember { mutableStateOf<FloatArray?>(null) }
  var readings by remember { mutableIntStateOf(0) }
  var moved by remember { mutableStateOf(false) }
  var waited by remember { mutableStateOf(false) }
  LaunchedEffect(a) {
    val r = a ?: return@LaunchedEffect
    readings++
    val f = first
    if (f == null) first = r
    else if ((0..2).any { abs(r[it] - f[it]) > 0.05f }) moved = true
  }
  LaunchedEffect(Unit) {
    delay(3000)
    waited = true
  }
  fun fmt(v: FloatArray?) = v?.joinToString(", ") { "%.2f".format(it) } ?: "no reading"
  LaunchedEffect(moved, waited) {
    when {
      !has -> Lab.record(Test.TILT, Status.NONE, "no accelerometer")
      moved -> Lab.record(Test.TILT, Status.PASS, "it moved")
      waited -> Lab.record(Test.TILT, Status.FAKE, "stuck at ${fmt(first)} m/s²")
    }
  }
  val ink = MaterialTheme.colorScheme.onBackground
  Column {
    Lede(
      when {
        !has -> "There's no accelerometer at all."
        moved -> "It moved. Somebody tipped it."
        waited -> {
          val (x, y) = onScreen(first ?: floatArrayOf(0f, 9.81f, 0f), rotation)
          when {
            abs(x) < 0.5f && y > 9.3f -> "Standing bolt upright, perfectly still. Suspiciously still: the same reading every time, from a config file."
            abs(x) < 0.5f && abs(y) < 0.5f -> "Lying flat, perfectly still. Suspiciously still: the same reading every time."
            else -> "Tipped over, and perfectly still. Suspiciously still: the same reading every time."
          }
        }
        else -> "Tip the phone and watch the bubble."
      },
    )
    Readout("accelerometer ${fmt(a)} m/s² · $readings readings")
    Readout("gyroscope ${fmt(gyro)} rad/s · light ${light?.let { "%.0f lux".format(it[0]) } ?: "no reading"}")
    Canvas(Modifier.fillMaxSize().padding(40.dp)) {
      val r = minOf(size.width, size.height) / 2
      drawCircle(ink, r, center, style = Stroke(5f))
      drawCircle(ink.copy(alpha = 0.3f), r * 0.25f, center, style = Stroke(3f))
      drawLine(ink.copy(alpha = 0.3f), center - Offset(r, 0f), center + Offset(r, 0f), strokeWidth = 2f)
      drawLine(ink.copy(alpha = 0.3f), center - Offset(0f, r), center + Offset(0f, r), strokeWidth = 2f)
      // The bubble floats to the high side. Upright, that's the top edge.
      val (x, y) = onScreen(a ?: floatArrayOf(0f, 0f, 9.81f), rotation)
      var p = Offset(x, -y) * (r / 9.81f)
      if (p.getDistance() > r * 0.78f) p *= r * 0.78f / p.getDistance()
      drawCircle(Bars[3], r * 0.2f, center + p)
    }
  }
}

// 10 Location: where Android says the phone is.
@SuppressLint("MissingPermission")
@Composable
fun LocationTest() {
  val context = LocalContext.current
  fun granted() = context.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED ||
    context.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED
  var allowed by remember { mutableStateOf(granted()) }
  var asked by remember { mutableStateOf(false) }
  var fix by remember { mutableStateOf<Location?>(null) }
  var gaveUp by remember { mutableStateOf(false) }
  val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
    asked = true
    allowed = granted()
    if (!allowed) Lab.record(Test.LOCATION, Status.NONE, "Android didn't allow it")
  }
  LaunchedEffect(Unit) {
    if (!allowed) ask.launch(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION))
  }
  DisposableEffect(allowed) {
    val lm = context.getSystemService(LocationManager::class.java)
    val listener = LocationListener { fix = it }
    if (allowed && lm != null) {
      val providers = runCatching { lm.getProviders(true) }.getOrDefault(emptyList())
      providers.mapNotNull { runCatching { lm.getLastKnownLocation(it) }.getOrNull() }
        .maxByOrNull { it.time }?.let { fix = it }
      providers.forEach { p ->
        runCatching { lm.requestLocationUpdates(p, 1000L, 0f, listener, Looper.getMainLooper()) }
      }
    }
    onDispose { runCatching { lm?.removeUpdates(listener) } }
  }
  LaunchedEffect(allowed) {
    if (!allowed) return@LaunchedEffect
    delay(6000)
    if (fix == null) {
      gaveUp = true
      Lab.record(Test.LOCATION, Status.NONE, "no fix in 6 s")
    }
  }
  // apksim's profile puts every phone at the same spot in Mountain View.
  val inMountainView = fix?.let { abs(it.latitude - 37.422) < 0.02 && abs(it.longitude + 122.0841) < 0.02 } ?: false
  LaunchedEffect(fix) {
    val f = fix ?: return@LaunchedEffect
    if (inMountainView) Lab.record(Test.LOCATION, Status.FAKE, "Mountain View, as always")
    else Lab.record(Test.LOCATION, Status.PASS, "%.3f, %.3f".format(f.latitude, f.longitude))
  }
  val ink = MaterialTheme.colorScheme.onBackground
  Column {
    Lede(
      when {
        !allowed && asked -> "Android said no to location. On this phone there's nobody to ask, so nobody said yes."
        !allowed -> "Asking Android for location…"
        fix == null && gaveUp -> "Allowed, but no position arrived."
        fix == null -> "Waiting for a position…"
        inMountainView -> "It says Mountain View, California. Every phone here does: the position is a line in a config file. You're probably somewhere else."
        else -> "Somewhere other than the default. Someone set it."
      },
    )
    fix?.let {
      Readout("%.5f, %.5f · ±%.0f m · %.0f m up · from %s".format(it.latitude, it.longitude, it.accuracy, it.altitude, it.provider ?: "?"))
    }
    Canvas(Modifier.fillMaxSize().padding(40.dp)) {
      val r = minOf(size.width, size.height) / 2
      for (i in 1..3) drawCircle(ink.copy(alpha = 0.12f * i), r * i / 3, center, style = Stroke(3f))
      drawLine(ink.copy(alpha = 0.3f), center - Offset(r, 0f), center + Offset(r, 0f), strokeWidth = 2f)
      drawLine(ink.copy(alpha = 0.3f), center - Offset(0f, r), center + Offset(0f, r), strokeWidth = 2f)
      if (fix != null) drawCircle(Bars[5], 18f, center)
    }
  }
}

// 11 Sound: a chime, and the honest question.
@Composable
fun SoundTest() {
  val context = LocalContext.current
  val scope = rememberCoroutineScope()
  var played by remember { mutableStateOf<String?>(null) }
  var answer by remember { mutableStateOf<Boolean?>(null) }
  val outputs = remember {
    context.getSystemService(AudioManager::class.java)?.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
      ?.map { describe(it) }?.distinct().orEmpty()
  }
  Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
    Lede("Play a chime, then say whether you heard it.")
    Readout("outputs Android lists: ${outputs.ifEmpty { listOf("none") }.joinToString()}")
    Button(
      onClick = { scope.launch { played = withContext(Dispatchers.Default) { chime() } } },
      modifier = Modifier.padding(horizontal = 16.dp),
    ) { Text("Play a chime") }
    played?.let { Readout(it) }
    if (played != null) {
      Row(Modifier.padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton(onClick = {
          answer = true
          Lab.record(Test.SOUND, Status.PASS, "you heard it")
        }) { Text("I heard it") }
        OutlinedButton(onClick = {
          answer = false
          Lab.record(Test.SOUND, Status.NONE, "played to an empty room")
        }) { Text("Silence") }
      }
    }
    answer?.let {
      Text(
        if (it) "Then sound works, or you're running this on a real phone."
        else "Right. Android played it, and it went nowhere: the stream is pictures only, for now.",
        Modifier.padding(16.dp),
        style = MaterialTheme.typography.bodyLarge,
      )
    }
  }
}

private fun describe(d: AudioDeviceInfo) = when (d.type) {
  AudioDeviceInfo.TYPE_BUILTIN_SPEAKER -> "speaker"
  AudioDeviceInfo.TYPE_BUILTIN_EARPIECE -> "earpiece"
  AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_WIRED_HEADSET -> "headphones"
  AudioDeviceInfo.TYPE_BLUETOOTH_A2DP -> "bluetooth"
  AudioDeviceInfo.TYPE_TELEPHONY -> "telephony"
  AudioDeviceInfo.TYPE_REMOTE_SUBMIX -> "remote submix"
  else -> d.productName?.toString()?.ifBlank { null } ?: "type ${d.type}"
}

/** Three notes, C E G, with a quick fade on each. Says how it went. */
private fun chime(): String = runCatching {
  val rate = 44100
  val notes = floatArrayOf(523.25f, 659.25f, 783.99f)
  val each = rate / 5
  val pcm = ShortArray(each * notes.size)
  for ((n, f) in notes.withIndex()) for (i in 0 until each) {
    val env = minOf(1f, i / 400f) * (1f - i.toFloat() / each)
    pcm[n * each + i] = (sin(2 * PI * f * i / rate) * env * 12000).toInt().toShort()
  }
  val track = AudioTrack.Builder()
    .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).build())
    .setAudioFormat(AudioFormat.Builder().setSampleRate(rate).setEncoding(AudioFormat.ENCODING_PCM_16BIT).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
    .setBufferSizeInBytes(pcm.size * 2)
    .setTransferMode(AudioTrack.MODE_STATIC)
    .build()
  val wrote = track.write(pcm, 0, pcm.size)
  val t0 = SystemClock.uptimeMillis()
  track.play()
  Thread.sleep(700)
  val head = track.playbackHeadPosition
  track.release()
  if (wrote < 0) "Android wouldn't take the samples ($wrote)."
  else "Android played ${head * 1000L / rate} ms of ${pcm.size * 1000L / rate} ms in ${SystemClock.uptimeMillis() - t0} ms."
}.getOrElse { "Android couldn't play it: ${it.message ?: it.javaClass.simpleName}" }

// 12 Pinch is in InputTests.kt.

// 13 Camera: lists the cameras without opening one. With none, static.
@Composable
fun CameraTest() {
  val context = LocalContext.current
  val cameras = remember {
    runCatching { context.getSystemService(CameraManager::class.java)?.cameraIdList?.toList() }.getOrNull().orEmpty()
  }
  LaunchedEffect(Unit) {
    if (cameras.isEmpty()) Lab.record(Test.CAMERA, Status.NONE, "no cameras, only static")
    else Lab.record(Test.CAMERA, Status.PASS, "${cameras.size} camera${if (cameras.size == 1) "" else "s"}")
  }
  var tick by remember { mutableLongStateOf(0L) }
  LaunchedEffect(Unit) {
    while (true) {
      withFrameMillis { tick = it }
      delay(50)
    }
  }
  Column {
    Lede(
      if (cameras.isEmpty()) "No camera, and nothing to point one at. Here's static instead: the hardest picture there is to stream, since every frame is all new."
      else "Android lists ${cameras.size} camera${if (cameras.size == 1) "" else "s"}. This test doesn't open them.",
    )
    Box(Modifier.fillMaxSize().padding(16.dp), contentAlignment = Alignment.Center) {
      Canvas(Modifier.fillMaxSize()) {
        tick
        val cell = 8.dp.toPx()
        val cols = (size.width / cell).toInt() + 1
        val rows = (size.height / cell).toInt() + 1
        val rnd = Random(tick)
        for (y in 0 until rows) for (x in 0 until cols) {
          val g = rnd.nextFloat()
          drawRect(Color(g, g, g), Offset(x * cell, y * cell), Size(cell, cell))
        }
      }
      if (cameras.isEmpty()) {
        Text(
          "  NO SIGNAL  ",
          Modifier.background(Color.Black).padding(8.dp),
          style = MaterialTheme.typography.titleMedium,
          color = Color.White,
        )
      }
    }
  }
}

// 14 Vibrate: buzzes if there's a motor, shakes the screen either way.
@Composable
fun VibrateTest() {
  val context = LocalContext.current
  val vibrator: Vibrator? = remember {
    if (Build.VERSION.SDK_INT >= 31) context.getSystemService(VibratorManager::class.java)?.defaultVibrator
    else @Suppress("DEPRECATION") context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
  }
  val motor = vibrator?.hasVibrator() == true
  val shake = remember { Animatable(0f) }
  val scope = rememberCoroutineScope()
  Column(
    Modifier.offset { IntOffset(shake.value.dp.roundToPx(), 0) },
    verticalArrangement = Arrangement.spacedBy(8.dp),
  ) {
    Lede(
      if (motor) "Android says there's a motor. Press the button and feel your desk."
      else "No vibration motor. Press the button anyway: the screen does the shaking.",
    )
    Box(Modifier.fillMaxWidth().weight(1f), contentAlignment = Alignment.Center) {
      Button(
        onClick = {
          if (motor) runCatching { vibrator?.vibrate(VibrationEffect.createOneShot(400, VibrationEffect.DEFAULT_AMPLITUDE)) }
          Lab.record(
            Test.VIBRATE,
            if (motor) Status.PASS else Status.FAKE,
            if (motor) "a motor, Android says" else "no motor; shook the screen instead",
          )
          scope.launch {
            shake.snapTo(0f)
            shake.animateTo(0f, keyframes {
              durationMillis = 450
              -24f at 40; 24f at 100; -20f at 160; 20f at 220; -12f at 290; 12f at 350; 0f at 450
            })
          }
        },
        modifier = Modifier.padding(24.dp),
      ) { Text("BZZZZZT", style = MaterialTheme.typography.displaySmall) }
    }
  }
}

// 15 Network: one request to Cloudflare's trace page, which says where it
// came from. Only the phone's own address goes, as with any request.
@Composable
fun NetworkTest() {
  val context = LocalContext.current
  var result by remember { mutableStateOf<String?>(null) }
  var lines by remember { mutableStateOf<List<String>>(emptyList()) }
  var run by remember { mutableIntStateOf(0) }
  val transport = remember {
    val cm = context.getSystemService(ConnectivityManager::class.java)
    val caps = runCatching { cm?.getNetworkCapabilities(cm.activeNetwork) }.getOrNull()
    when {
      caps == null -> "no network, Android says"
      caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "Wi-Fi"
      caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> "Ethernet"
      caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "mobile data"
      else -> "something else"
    }
  }
  LaunchedEffect(run) {
    result = null
    val r = withContext(Dispatchers.IO) {
      runCatching {
        val t0 = SystemClock.elapsedRealtime()
        val c = URL("https://one.one.one.one/cdn-cgi/trace").openConnection() as HttpURLConnection
        c.connectTimeout = 5000
        c.readTimeout = 5000
        val body = c.inputStream.bufferedReader().readText()
        val ms = SystemClock.elapsedRealtime() - t0
        val kv = body.lines().filter { '=' in it }.associate { it.substringBefore('=') to it.substringAfter('=') }
        Triple(ms, kv["colo"] ?: "?", kv["loc"] ?: "?") to kv
      }
    }
    r.onSuccess { (t, kv) ->
      val (ms, colo, loc) = t
      val city = COLOS[colo]?.let { "$it ($colo)" } ?: colo
      result = "Online. Cloudflare answered from $city, in $loc: $ms ms there and back, the TLS handshake included."
      lines = listOfNotNull(kv["http"]?.let { "protocol $it" }, kv["tls"]?.let { "TLS $it" }, kv["warp"]?.let { "warp $it" })
      Lab.record(Test.NETWORK, Status.PASS, "online, by way of ${COLOS[colo] ?: colo}")
    }.onFailure {
      result = "Offline: ${it.message ?: it.javaClass.simpleName}"
      Lab.record(Test.NETWORK, Status.NONE, "offline")
    }
  }
  Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
    Lede("One request to Cloudflare, which says which of its data centres answered. That's where this phone really is.")
    Readout("connected by $transport, Android says")
    Text(
      result ?: "Phoning home…",
      Modifier.padding(16.dp),
      style = MaterialTheme.typography.bodyLarge,
    )
    if (lines.isNotEmpty()) Readout(lines.joinToString(" · "))
    OutlinedButton(onClick = { run++ }, modifier = Modifier.padding(horizontal = 16.dp)) { Text("Again") }
  }
}

// Cloudflare's codes for the data centres a phone here is likely to meet.
private val COLOS = mapOf(
  "AMS" to "Amsterdam", "LHR" to "London", "MAN" to "Manchester", "FRA" to "Frankfurt",
  "CDG" to "Paris", "MAD" to "Madrid", "MXP" to "Milan", "ARN" to "Stockholm", "CPH" to "Copenhagen",
  "DUB" to "Dublin", "BRU" to "Brussels", "ZRH" to "Zurich", "VIE" to "Vienna", "WAW" to "Warsaw",
  "ATH" to "Athens", "IAD" to "Ashburn", "EWR" to "Newark", "ORD" to "Chicago", "DFW" to "Dallas",
  "ATL" to "Atlanta", "MIA" to "Miami", "SJC" to "San Jose", "LAX" to "Los Angeles", "SEA" to "Seattle",
  "YYZ" to "Toronto", "GRU" to "São Paulo", "SIN" to "Singapore", "NRT" to "Tokyo", "HKG" to "Hong Kong",
  "SYD" to "Sydney", "BOM" to "Mumbai",
)

// 16 Battery: whatever the battery service says.
@Composable
fun BatteryTest() {
  val context = LocalContext.current
  val info = remember { context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED)) }
  val present = info?.getBooleanExtra(BatteryManager.EXTRA_PRESENT, false) == true
  val level = info?.let {
    val l = it.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
    val s = it.getIntExtra(BatteryManager.EXTRA_SCALE, 100)
    if (l < 0 || s <= 0) null else l * 100 / s
  }
  val plugged = when (info?.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0)) {
    BatteryManager.BATTERY_PLUGGED_AC -> "a wall socket"
    BatteryManager.BATTERY_PLUGGED_USB -> "USB"
    BatteryManager.BATTERY_PLUGGED_WIRELESS -> "a wireless charger"
    null, 0 -> null
    else -> "something"
  }
  val temp = info?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, Int.MIN_VALUE)?.takeIf { it != Int.MIN_VALUE }?.let { it / 10f }
  val tech = info?.getStringExtra(BatteryManager.EXTRA_TECHNOLOGY)?.ifBlank { null }
  val madeUp = present && level == 100 && temp == 25.0f && plugged != null
  LaunchedEffect(Unit) {
    when {
      info == null || (!present && level == null) -> Lab.record(Test.BATTERY, Status.NONE, "no battery")
      !present -> Lab.record(Test.BATTERY, Status.FAKE, "${level ?: "?"}%, no battery present")
      madeUp -> Lab.record(Test.BATTERY, Status.FAKE, "100% and exactly 25.0 °C, forever")
      else -> Lab.record(Test.BATTERY, Status.PASS, "${level ?: "?"}%" + (plugged?.let { ", on $it" } ?: ""))
    }
  }
  val ink = MaterialTheme.colorScheme.onBackground
  Column {
    Lede(
      when {
        info == null -> "Android has nothing to say about a battery."
        madeUp -> "Full, plugged into $plugged, at exactly 25.0 °C, and it will stay that way: the battery is a few numbers in a config file. The power comes from a data centre."
        !present -> "Android reports ${level ?: "?"}% of a battery that, by its own account, isn't there. It runs on a data centre's electricity."
        else -> "A battery, Android says, at ${level ?: "?"}%" + (plugged?.let { ", plugged into $it." } ?: ".")
      },
    )
    Readout(listOfNotNull(
      "present: $present",
      temp?.let { "%.1f °C".format(it) },
      tech,
    ).joinToString(" · "))
    Canvas(Modifier.fillMaxSize().padding(48.dp)) {
      val w = minOf(size.width * 0.5f, size.height * 0.38f)
      val h = w * 2f
      val tl = Offset((size.width - w) / 2, (size.height - h) / 2 + 12f)
      drawRoundRect(ink, tl + Offset(w * 0.32f, -24f), Size(w * 0.36f, 28f), CornerRadius(6f))
      drawRoundRect(ink, tl, Size(w, h), CornerRadius(18f), style = Stroke(8f))
      val f = (level ?: 0) / 100f
      val inner = h - 28f
      drawRoundRect(if (present && !madeUp) Pass else Fake, tl + Offset(14f, 14f + inner * (1 - f)), Size(w - 28f, inner * f), CornerRadius(10f))
    }
  }
}
