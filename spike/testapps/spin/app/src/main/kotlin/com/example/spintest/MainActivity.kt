package com.example.spintest

import android.opengl.GLES20
import android.opengl.GLSurfaceView
import android.os.Bundle
import android.os.SystemClock
import android.util.Log
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.rotate
import java.nio.ByteBuffer
import java.nio.ByteOrder
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10
import kotlin.math.cos
import kotlin.math.sin

/**
 * Load generator for apk-stream: renders every frame, forever, and logs its own
 * frame rate as "SPIN fps=..." once a second.
 *   default        OpenGL ES 2 through GLSurfaceView (the path games take)
 *   --es mode compose   a Compose Canvas animation (the path ordinary apps take)
 */
class MainActivity : ComponentActivity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    super.onCreate(savedInstanceState)
    val mode = intent.getStringExtra("mode")
    if (mode == "compose") {
      setContent { Spinner() }
    } else if (mode == "probe") {
      setContentView(ProbeView(this))
    } else {
      val cap = intent.getIntExtra("fps", 0)
      setContentView(
        GLSurfaceView(this).apply {
          setEGLContextClientVersion(2)
          setRenderer(SpinRenderer(cap))
          renderMode = GLSurfaceView.RENDERMODE_CONTINUOUSLY
        }
      )
    }
  }
}

/**
 * Latency probe: black, white while a finger is down. A browser can time a
 * touch to the first white frame it decodes.
 */
private class ProbeView(context: android.content.Context) : android.view.View(context) {
  private var down = false

  override fun onDraw(canvas: android.graphics.Canvas) {
    canvas.drawColor(if (down) android.graphics.Color.WHITE else android.graphics.Color.BLACK)
  }

  override fun onTouchEvent(event: android.view.MotionEvent): Boolean {
    val now = when (event.actionMasked) {
      android.view.MotionEvent.ACTION_DOWN -> true
      android.view.MotionEvent.ACTION_UP, android.view.MotionEvent.ACTION_CANCEL -> false
      else -> return true
    }
    if (now != down) {
      down = now
      Log.i("SPIN", "probe ${if (down) "down" else "up"}")
      invalidate()
    }
    return true
  }
}

private class FpsLog(private val tag: String) {
  private var frames = 0
  private var since = SystemClock.elapsedRealtime()

  fun frame() {
    frames++
    val now = SystemClock.elapsedRealtime()
    if (now - since >= 1000) {
      Log.i("SPIN", "$tag fps=${frames * 1000 / (now - since)}")
      frames = 0
      since = now
    }
  }
}

@Composable
private fun Spinner() {
  val fps = FpsLog("compose")
  LaunchedEffect(Unit) { while (true) withFrameNanos { fps.frame() } }
  val angle by rememberInfiniteTransition(label = "spin")
    .animateFloat(0f, 360f, infiniteRepeatable(tween(2000, easing = LinearEasing), RepeatMode.Restart), label = "angle")
  Canvas(Modifier.fillMaxSize()) {
    drawRect(Color(0xFF101820))
    for (i in 0 until 60) {
      val a = Math.toRadians((angle + i * 6).toDouble())
      val r = size.minDimension * (0.1f + i / 140f)
      rotate(angle * (if (i % 2 == 0) 1 else -1)) {
        drawCircle(
          Color.hsv((i * 6f + angle) % 360f, 0.7f, 0.95f),
          radius = 18f + i % 7 * 4f,
          center = center + Offset((cos(a) * r).toFloat(), (sin(a) * r).toFloat()),
        )
      }
    }
  }
}

/** [cap] > 0 paces frames like a game capped at that rate; 0 draws flat out. */
private class SpinRenderer(private val cap: Int) : GLSurfaceView.Renderer {
  private val fps = FpsLog("gl")
  private var nextFrameAt = 0L
  private var program = 0
  private val triangles = 400
  private val vertices =
    ByteBuffer.allocateDirect(triangles * 3 * 2 * 4).order(ByteOrder.nativeOrder()).asFloatBuffer()

  override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
    val vs = """
      attribute vec2 pos; uniform float t;
      varying vec3 col;
      void main() {
        float s = sin(t), c = cos(t);
        gl_Position = vec4(mat2(c, -s, s, c) * pos, 0.0, 1.0);
        col = 0.5 + 0.5 * cos(t + pos.xyx * 3.0 + vec3(0, 2, 4));
      }"""
    val fs = """
      precision mediump float; varying vec3 col;
      void main() { gl_FragColor = vec4(col, 1.0); }"""
    program = GLES20.glCreateProgram().also {
      GLES20.glAttachShader(it, shader(GLES20.GL_VERTEX_SHADER, vs))
      GLES20.glAttachShader(it, shader(GLES20.GL_FRAGMENT_SHADER, fs))
      GLES20.glLinkProgram(it)
    }
    val rnd = java.util.Random(7)
    repeat(triangles) {
      val cx = rnd.nextFloat() * 2 - 1
      val cy = rnd.nextFloat() * 2 - 1
      val r = 0.05f + rnd.nextFloat() * 0.15f
      for (k in 0 until 3) {
        val a = k * 2.094f + rnd.nextFloat()
        vertices.put(cx + cos(a) * r).put(cy + sin(a) * r)
      }
    }
    vertices.position(0)
    Log.i("SPIN", "gl renderer=${GLES20.glGetString(GLES20.GL_RENDERER)} version=${GLES20.glGetString(GLES20.GL_VERSION)}")
  }

  override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) = GLES20.glViewport(0, 0, width, height)

  override fun onDrawFrame(gl: GL10?) {
    if (cap > 0) {
      val now = SystemClock.uptimeMillis()
      if (nextFrameAt > now) Thread.sleep(nextFrameAt - now)
      nextFrameAt = maxOf(nextFrameAt, now) + 1000L / cap
    }
    val t = SystemClock.uptimeMillis() / 1000f
    GLES20.glClearColor(0.06f, 0.09f, 0.12f, 1f)
    GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
    GLES20.glUseProgram(program)
    GLES20.glUniform1f(GLES20.glGetUniformLocation(program, "t"), t)
    val pos = GLES20.glGetAttribLocation(program, "pos")
    GLES20.glEnableVertexAttribArray(pos)
    GLES20.glVertexAttribPointer(pos, 2, GLES20.GL_FLOAT, false, 0, vertices)
    GLES20.glDrawArrays(GLES20.GL_TRIANGLES, 0, triangles * 3)
    fps.frame()
  }

  private fun shader(type: Int, src: String) =
    GLES20.glCreateShader(type).also {
      GLES20.glShaderSource(it, src)
      GLES20.glCompileShader(it)
    }
}
