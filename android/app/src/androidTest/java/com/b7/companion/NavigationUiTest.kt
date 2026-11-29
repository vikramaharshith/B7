package com.b7.companion

import android.Manifest
import androidx.activity.compose.setContent
import org.json.JSONObject
import android.content.SharedPreferences
import android.content.pm.PackageManager
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.filters.SdkSuppress
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Rule
import org.junit.Test
import org.junit.Assume.assumeTrue
import org.junit.rules.ExternalResource
import org.junit.rules.RuleChain
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
@SdkSuppress(minSdkVersion = 33)
class NavigationUiTest {
    @Test fun emeraldGreenL1ResponseIsVisibleInMemoryScreen() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val page = JSONObject(instrumentation.context.assets.open("emerald_l1_page.json").bufferedReader().use { it.readText() })
        val state = ManagementState()
        val prefs = instrumentation.targetContext.getSharedPreferences("b7_prefs", 0)
        compose.runOnUiThread {
            state.applyPage(JSONObject().put("page", page).put("storage", JSONObject()))
            compose.activity.setContent { MemoryPanel(state, "http://127.0.0.1:1", prefs) {} }
        }
        compose.onNodeWithText("L1 (1)").assertExists()
        compose.onNodeWithText("I like emerald green").assertIsDisplayed()
        compose.onNodeWithText("L4 (0)").assertExists()
    }
    private val compose = createAndroidComposeRule<MainActivity>()
    private val isolatedPreferences = object : ExternalResource() {
        lateinit var prefs: SharedPreferences
        var backup: Map<String, *> = emptyMap<String, Any>()
        override fun before() {
            val context = InstrumentationRegistry.getInstrumentation().targetContext
            assumeTrue("Grant notification permission on the disposable test device before running UI tests.",
                context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED)
            prefs = context.getSharedPreferences("b7_prefs", 0)
            backup = prefs.all.toMap()
            // Do not contact a real backend or clear private device credentials.
            prefs.edit().putString("backend_url", "http://127.0.0.1:1")
                .putString("app_settings", AppSettings().toJson().toString())
                .putBoolean("voice_spoken_replies", false).commit()
        }
        override fun after() {
            val edit = prefs.edit().clear()
            backup.forEach { (key, value) -> when (value) {
                is String -> edit.putString(key, value)
                is Boolean -> edit.putBoolean(key, value)
                is Int -> edit.putInt(key, value)
                is Long -> edit.putLong(key, value)
                is Float -> edit.putFloat(key, value)
                is Set<*> -> edit.putStringSet(key, value.filterIsInstance<String>().toSet())
            } }
            edit.commit()
        }
    }
    @get:Rule val rules: RuleChain = RuleChain.outerRule(isolatedPreferences).around(compose)

    private fun openTab(label: String) {
        compose.onAllNodes(hasText(label) and hasClickAction())[0].performClick()
    }

    @Test fun primaryTabsSettingsPagesAndUnavailableFeaturesAreVisible() {
        compose.onNodeWithText("Send").assertExists()
        compose.onNodeWithText("Personality").assertDoesNotExist()
        compose.onNodeWithText("Voice session — unavailable").assertDoesNotExist()
        openTab("Settings")
        compose.onNodeWithText("Appearance").assertExists()
        compose.onNodeWithText("Personality").performScrollTo().performClick()
        compose.onNodeWithText("Humor: 2").assertExists()
        openTab("Settings")
        compose.onNodeWithText("Chat behavior").performScrollTo().performClick()
        compose.onNodeWithText("Follow-up questions").assertExists()
        openTab("Settings")
        compose.onNodeWithText("Privacy and permissions").performScrollTo().performClick()
        compose.onNodeWithContentDescription("Spoken replies").assertIsOff()
        compose.onNodeWithText("Share screen — unavailable").assertDoesNotExist()
        openTab("Memory")
        compose.onNodeWithText("Search saved memories").assertExists()
        openTab("Chat")
        compose.onNodeWithText("Send").assertExists()
    }

    @Test fun speakerToggleIsIndependentOfDraftAndSurvivesRecreation() {
        compose.onNodeWithContentDescription("Start dictation").assertExists()
        compose.onNodeWithContentDescription("Spoken replies").assertIsOff().performClick()
        compose.onNodeWithContentDescription("Spoken replies").assertIsOn()
        compose.activityRule.scenario.recreate()
        compose.onNodeWithContentDescription("Spoken replies").assertIsOn().performClick()
        compose.onNodeWithContentDescription("Spoken replies").assertIsOff()
    }

    @Test fun composerDraftSurvivesNavigationAndSleep() {
        compose.onNodeWithText("Asleep").assertExists()
        compose.onNodeWithText("Send").assertIsNotEnabled()
        compose.onNodeWithContentDescription("Allow foreground chat", substring = true).performClick()
        compose.onNodeWithText("Awake").assertExists()
        compose.onNodeWithTag("chat_composer").performTextInput("Draft across navigation")
        compose.onNodeWithText("Send").assertIsEnabled()
        openTab("Memory")
        compose.onNodeWithText("Search saved memories").assertExists()
        openTab("Settings")
        compose.onNodeWithText("Appearance").assertExists()
        openTab("Chat")
        compose.onNodeWithText("Draft across navigation").assertExists()
        compose.onNodeWithText("Send").assertIsEnabled()
        compose.onNodeWithContentDescription("Allow foreground chat", substring = true).performClick()
        compose.onNodeWithText("Asleep").assertExists()
        compose.onNodeWithText("Send").assertIsNotEnabled()
        compose.onNodeWithText("Draft across navigation").assertExists()
    }

    @Test fun clearAllRequiresPermanentMemoryConfirmationAndCanBeCancelled() {
        openTab("Memory")
        compose.onNodeWithText("Storage & actions").performScrollTo().performClick()
        compose.waitUntil(10000) {
            compose.onNodeWithText("Clear all").fetchSemanticsNode().config.getOrNull(SemanticsProperties.Disabled) == null
        }
        compose.onNodeWithText("Clear all").performScrollTo().performClick()
        compose.onNodeWithText("Confirm including L5").assertExists()
        compose.onNodeWithText("Cancel").performClick()
        compose.onNodeWithText("Confirm including L5").assertDoesNotExist()
    }
}
