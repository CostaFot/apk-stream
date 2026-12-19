package dev.apkstream.notaphone

import android.content.res.Configuration
import android.opengl.GLES20
import android.opengl.GLSurfaceView
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.Surface
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.sin
import kotlin.random.Random

@Composable
fun Seen(label: String, seen: Boolean) {
  val c = if (seen) Pass else MaterialTheme.colorScheme.onSurfaceVariant
  Text(
    (if (seen) "✓ " else "· ") + label,
    style = MaterialTheme.typography.labelMedium,
    color = c,
    fontWeight = if (seen) FontWeight.Bold else FontWeight.Normal,
  )
}

// 04 Turn: the phone as it stands now. Lab notes each way up it's seen.
@Composable
fun TurnTest() {
  val conf = LocalConfiguration.current
  val portrait = conf.orientation == Configuration.ORIENTATION_PORTRAIT
  val ink = MaterialTheme.colorScheme.onBackground
  Column {
    Lede("Press Rotate under the phone. Android starts this screen again at the new size, and the results stay.")
    Readout("${conf.screenWidthDp} × ${conf.screenHeightDp} dp · ${if (portrait) "portrait" else "landscape"}")
    Row(Modifier.padding(horizontal = 16.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(16.dp)) {
      Seen("portrait", Lab.seenOrientation(Configuration.ORIENTATION_PORTRAIT))
      Seen("landscape", Lab.seenOrientation(Configuration.ORIENTATION_LANDSCAPE))
    }
    Canvas(Modifier.fillMaxSize().padding(32.dp)) {
      val ratio = conf.screenWidthDp.toFloat() / conf.screenHeightDp
      val h = minOf(size.height, size.width / ratio)
      val w = h * ratio
      val tl = Offset((size.width - w) / 2, (size.height - h) / 2)
      drawRoundRect(ink, tl, Size(w, h), CornerRadius(28f), style = Stroke(6f))
      val c = tl + Offset(w / 2, h / 2)
      val a = minOf(w, h) * 0.22f
      // An arrow pointing the way the screen thinks is up.
      drawLine(Bars[5], c + Offset(0f, a), c - Offset(0f, a), strokeWidth = 14f)
      drawLine(Bars[5], c - Offset(0f, a), c - Offset(a * 0.5f, a * 0.5f), strokeWidth = 14f)
      drawLine(Bars[5], c - Offset(0f, a), c + Offset(a * 0.5f, -a * 0.5f), strokeWidth = 14f)
      drawCircle(ink, 8f, if (h >= w) tl + Offset(w / 2, 24f) else tl + Offset(24f, h / 2))
    }
  }
}

// 05 Dark: a sun or a moon, by the system's night mode.
@Composable
fun DarkTest() {
  val dark = isSystemInDarkTheme()
  val bg = MaterialTheme.colorScheme.background
  Column {
    Lede("Press Dark mode under the phone. The whole app follows it, this screen included.")
    Readout(if (dark) "night mode on" else "night mode off")
    Row(Modifier.padding(horizontal = 16.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(16.dp)) {
      Seen("light", Lab.seenNight(false))
      Seen("dark", Lab.seenNight(true))
    }
    Canvas(Modifier.fillMaxSize().padding(48.dp)) {
      val c = center
      val r = minOf(size.width, size.height) * 0.22f
      if (dark) {
        drawCircle(Color(0xFFE9E6DF), r, c)
        drawCircle(bg, r * 0.9f, c + Offset(r * 0.45f, -r * 0.3f))
      } else {
        drawCircle(Bars[1], r, c)
        for (i in 0 until 12) {
          val a = i * Math.PI.toFloat() / 6
          val d = Offset(cos(a), sin(a))
          drawLine(Bars[1], c + d * (r * 1.3f), c + d * (r * 1.7f), strokeWidth = 12f)
        }
      }
    }
  }
}

private class Ball(var x: Float, var y: Float, var vx: Float, var vy: Float, val r: Float, val color: Color)

// 06 Motion: balls under the accelerometer's gravity. Throw them.
@Composable
fun MotionTest() {
  val accel by rememberSensor(android.hardware.Sensor.TYPE_ACCELEROMETER)
  val rotation = LocalView.current.display?.rotation ?: Surface.ROTATION_0
  val density = LocalDensity.current.density
  val balls = remember { mutableListOf<Ball>() }
  var area by remember { mutableStateOf(Size.Zero) }
  var tick by remember { mutableLongStateOf(0L) }
  var fps by remember { mutableIntStateOf(0) }
  var held by remember { mutableStateOf<Ball?>(null) }

  // Gravity in screen pixels per second², from the accelerometer if there is one.
  fun gravity(): Offset {
    val a = accel ?: floatArrayOf(0f, 9.81f, 0f)
    val g = when (rotation) {
      Surface.ROTATION_90 -> Offset(a[1], a[0])
      Surface.ROTATION_180 -> Offset(a[0], -a[1])
      Surface.ROTATION_270 -> Offset(-a[1], -a[0])
      else -> Offset(-a[0], a[1])
    }
    return g * (380f * density)
  }

  fun add(x: Float, y: Float) {
    if (balls.size >= 40) balls.removeAt(0)
    val r = (16 + Random.nextInt(18)) * density
    balls += Ball(x, y, Random.nextFloat() * 600 - 300, 0f, r, Bars[Random.nextInt(Bars.size)])
  }

  LaunchedEffect(area) {
    if (area == Size.Zero) return@LaunchedEffect
    if (balls.isEmpty()) repeat(14) { add(Random.nextFloat() * area.width, Random.nextFloat() * area.height / 2) }
    var last = 0L
    var frames = 0
    var since = 0L
    var seconds = 0
    while (true) {
      withFrameNanos { t ->
        if (last != 0L) step(balls, ((t - last) / 1e9f).coerceAtMost(0.05f), gravity(), area, held)
        last = t
        frames++
        if (since == 0L) since = t
        if (t - since >= 1_000_000_000L) {
          fps = frames
          frames = 0
          since = t
          if (++seconds >= 2 && fps >= 20) Lab.record(Test.MOTION, Status.PASS, "the app draws $fps fps")
        }
        tick = t
      }
    }
  }

  Column {
    Lede("Throw the balls. Tap an empty spot for another one. Gravity comes from the accelerometer.")
    Readout("${balls.size} balls · the app draws $fps fps")
    Canvas(
      Modifier
        .fillMaxSize()
        .onSizeChanged { area = Size(it.width.toFloat(), it.height.toFloat()) }
        .pointerInput(Unit) {
          awaitEachGesture {
            val down = awaitFirstDown()
            val p = down.position
            val ball = balls.lastOrNull { hypot(it.x - p.x, it.y - p.y) < it.r + 16 * density }
            held = ball
            var last = p
            var lastTime = down.uptimeMillis
            var moved = false
            while (true) {
              val e = awaitPointerEvent()
              val c = e.changes.firstOrNull { it.id == down.id } ?: break
              if (!c.pressed) break
              val dt = (c.uptimeMillis - lastTime).coerceAtLeast(1) / 1000f
              if ((c.position - p).getDistance() > 8 * density) moved = true
              ball?.let {
                it.x = c.position.x
                it.y = c.position.y
                it.vx = (c.position.x - last.x) / dt
                it.vy = (c.position.y - last.y) / dt
              }
              last = c.position
              lastTime = c.uptimeMillis
              c.consume()
            }
            held = null
            if (ball == null && !moved) add(p.x, p.y)
          }
        },
    ) {
      tick // redraw every frame
      for (b in balls) {
        drawCircle(b.color, b.r, Offset(b.x, b.y))
        if (b === held) drawCircle(Color.White, b.r + 4, Offset(b.x, b.y), style = Stroke(4f))
      }
    }
  }
}

private fun step(balls: List<Ball>, dt: Float, g: Offset, area: Size, held: Ball?) {
  for (b in balls) {
    if (b === held) continue
    b.vx += g.x * dt
    b.vy += g.y * dt
    b.vx *= 0.999f
    b.x += b.vx * dt
    b.y += b.vy * dt
    if (b.x < b.r) { b.x = b.r; b.vx = -b.vx * 0.8f }
    if (b.x > area.width - b.r) { b.x = area.width - b.r; b.vx = -b.vx * 0.8f }
    if (b.y < b.r) { b.y = b.r; b.vy = -b.vy * 0.8f }
    if (b.y > area.height - b.r) { b.y = area.height - b.r; b.vy = -b.vy * 0.8f }
  }
  for (i in balls.indices) for (j in i + 1 until balls.size) {
    val a = balls[i]
    val b = balls[j]
    val dx = b.x - a.x
    val dy = b.y - a.y
    val d = hypot(dx, dy)
    val min = a.r + b.r
    if (d <= 0f || d >= min) continue
    val nx = dx / d
    val ny = dy / d
    val push = (min - d) / 2
    if (a !== held) { a.x -= nx * push; a.y -= ny * push }
    if (b !== held) { b.x += nx * push; b.y += ny * push }
    val rel = (b.vx - a.vx) * nx + (b.vy - a.vy) * ny
    if (rel < 0) {
      val imp = -rel * 0.9f
      if (a !== held) { a.vx -= nx * imp; a.vy -= ny * imp }
      if (b !== held) { b.vx += nx * imp; b.vy += ny * imp }
    }
  }
}

// 07 GPU: OpenGL ES the way a game draws, and what is really drawing it.
@Composable
fun GpuTest() {
  var renderer by remember { mutableStateOf<String?>(null) }
  var version by remember { mutableStateOf("") }
  var fps by remember { mutableIntStateOf(0) }
  val software = renderer?.lowercase()?.let { r ->
    listOf("llvmpipe", "softpipe", "swiftshader", "software", "lavapipe").any { it in r }
  }
  LaunchedEffect(renderer) {
    val r = renderer ?: return@LaunchedEffect
    if (software == true) Lab.record(Test.GPU, Status.FAKE, "${r.substringBefore(" (")}: the CPU, drawing")
    else Lab.record(Test.GPU, Status.PASS, r)
  }
  Column {
    Lede(
      when (software) {
        true -> "A ${Triangles.COUNT}-triangle swirl in OpenGL ES. The renderer below is Mesa, drawing on the CPU: this machine has no GPU."
        false -> "A ${Triangles.COUNT}-triangle swirl in OpenGL ES, on a real GPU."
        null -> "A ${Triangles.COUNT}-triangle swirl in OpenGL ES."
      },
    )
    Readout("${renderer ?: "starting OpenGL…"} · $fps fps")
    if (version.isNotEmpty()) Readout(version)
    Box(Modifier.fillMaxSize().padding(top = 8.dp)) {
      AndroidView(
        modifier = Modifier.fillMaxSize(),
        factory = { ctx ->
          val main = Handler(Looper.getMainLooper())
          GLSurfaceView(ctx).apply {
            setEGLContextClientVersion(2)
            setRenderer(
              Triangles(
                onInfo = { r, v -> main.post { renderer = r; version = v } },
                onFps = { f -> main.post { fps = f } },
              ),
            )
            renderMode = GLSurfaceView.RENDERMODE_CONTINUOUSLY
          }
        },
      )
    }
  }
}

private class Triangles(
  val onInfo: (String, String) -> Unit,
  val onFps: (Int) -> Unit,
) : GLSurfaceView.Renderer {
  companion object {
    const val COUNT = 600
  }

  private lateinit var data: FloatBuffer
  private var program = 0
  private var aspect = floatArrayOf(1f, 1f)
  private val start = SystemClock.uptimeMillis()
  private var frames = 0
  private var since = SystemClock.uptimeMillis()

  override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
    onInfo(GLES20.glGetString(GLES20.GL_RENDERER) ?: "?", GLES20.glGetString(GLES20.GL_VERSION) ?: "")
    val vs = """
      attribute vec2 p; attribute vec3 c; attribute float s;
      uniform float t; uniform vec2 k; varying vec3 v;
      void main() {
        float a = t * s;
        mat2 r = mat2(cos(a), sin(a), -sin(a), cos(a));
        gl_Position = vec4((r * p) * k, 0.0, 1.0);
        v = c;
      }""".trimIndent()
    val fs = "precision mediump float; varying vec3 v; void main() { gl_FragColor = vec4(v, 1.0); }"
    program = GLES20.glCreateProgram().also { p ->
      GLES20.glAttachShader(p, shader(GLES20.GL_VERTEX_SHADER, vs))
      GLES20.glAttachShader(p, shader(GLES20.GL_FRAGMENT_SHADER, fs))
      GLES20.glBindAttribLocation(p, 0, "p")
      GLES20.glBindAttribLocation(p, 1, "c")
      GLES20.glBindAttribLocation(p, 2, "s")
      GLES20.glLinkProgram(p)
    }
    // Each vertex: x, y, r, g, b, speed. Triangles on a sunflower spiral; the
    // inner ones turn faster, and alternate rings turn the other way.
    val v = FloatArray(COUNT * 3 * 6)
    var o = 0
    val golden = 2.39996323f
    for (i in 0 until COUNT) {
      val f = (i + 1f) / COUNT
      val rad = 0.08f + 0.9f * kotlin.math.sqrt(f)
      val th = i * golden
      val cx = rad * cos(th)
      val cy = rad * sin(th)
      val size = 0.025f + 0.03f * f
      val col = Bars[i % Bars.size]
      val speed = (0.25f + (1 - f) * 1.2f) * (if ((i / 40) % 2 == 0) 1 else -1)
      for (k in 0 until 3) {
        val a = th + k * 2.0944f
        v[o++] = cx + size * cos(a); v[o++] = cy + size * sin(a)
        v[o++] = col.red; v[o++] = col.green; v[o++] = col.blue
        v[o++] = speed
      }
    }
    data = ByteBuffer.allocateDirect(v.size * 4).order(ByteOrder.nativeOrder()).asFloatBuffer().put(v)
  }

  override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) {
    GLES20.glViewport(0, 0, width, height)
    aspect = if (width < height) floatArrayOf(1f, width.toFloat() / height) else floatArrayOf(height.toFloat() / width, 1f)
  }

  override fun onDrawFrame(gl: GL10?) {
    val begun = SystemClock.uptimeMillis()
    GLES20.glClearColor(0.055f, 0.06f, 0.067f, 1f)
    GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
    GLES20.glUseProgram(program)
    GLES20.glUniform1f(GLES20.glGetUniformLocation(program, "t"), (begun - start) / 1000f)
    GLES20.glUniform2f(GLES20.glGetUniformLocation(program, "k"), aspect[0], aspect[1])
    val stride = 6 * 4
    data.position(0); GLES20.glVertexAttribPointer(0, 2, GLES20.GL_FLOAT, false, stride, data)
    data.position(2); GLES20.glVertexAttribPointer(1, 3, GLES20.GL_FLOAT, false, stride, data)
    data.position(5); GLES20.glVertexAttribPointer(2, 1, GLES20.GL_FLOAT, false, stride, data)
    for (i in 0..2) GLES20.glEnableVertexAttribArray(i)
    GLES20.glDrawArrays(GLES20.GL_TRIANGLES, 0, COUNT * 3)
    frames++
    val now = SystemClock.uptimeMillis()
    if (now - since >= 1000) {
      onFps(frames)
      frames = 0
      since = now
    }
    // At most 60 a second, so a phone without vsync doesn't spin a core.
    val spent = SystemClock.uptimeMillis() - begun
    if (spent < 16) SystemClock.sleep(16 - spent)
  }

  private fun shader(type: Int, src: String) = GLES20.glCreateShader(type).also {
    GLES20.glShaderSource(it, src)
    GLES20.glCompileShader(it)
  }
}
