package dev.apkstream.notaphone

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration

class MainActivity : ComponentActivity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    enableEdgeToEdge()
    super.onCreate(savedInstanceState)
    Lab.born // starts the clock on first launch
    Breakdown.cameBack(this)
    setContent { NotAPhoneTheme { App() } }
  }
}

@Composable
fun App() {
  // Turning and going dark relaunch the activity; Lab outlives it.
  val orientation = LocalConfiguration.current.orientation
  val night = isSystemInDarkTheme()
  LaunchedEffect(orientation) { Lab.sawOrientation(orientation) }
  LaunchedEffect(night) { Lab.sawNight(night) }

  var open by rememberSaveable { mutableStateOf<String?>(null) }
  val test = open?.let { name -> Test.entries.firstOrNull { it.name == name } }
  BackHandler(enabled = test != null) { open = null }
  // Here so the list is where you left it when you come back from a test.
  val grid = rememberLazyGridState()

  // Back on the home screen would leave the app, and there's nothing to
  // leave it for: say so instead.
  var homeless by remember { mutableStateOf(false) }
  BackHandler(enabled = test == null) { homeless = true }
  LaunchedEffect(homeless) {
    if (homeless) {
      delay(3000)
      homeless = false
    }
  }

  // A Surface, so text takes onBackground in both modes without being told.
  Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
    if (test == null) Home(grid, onOpen = { open = it.name })
    else TestPage(test, onBack = { open = null })
    AnimatedVisibility(homeless, enter = fadeIn(), exit = fadeOut()) {
      Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.BottomCenter) {
        Surface(
          shape = RoundedCornerShape(10.dp),
          color = MaterialTheme.colorScheme.onBackground,
          contentColor = MaterialTheme.colorScheme.background,
        ) {
          Text(
            "There's no home screen to go back to. This app is all there is.",
            Modifier.padding(16.dp),
            style = MaterialTheme.typography.bodyMedium,
          )
        }
      }
    }
  }
}
