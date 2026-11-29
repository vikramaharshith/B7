# Voice in B7 chat

Tap the microphone once to dictate and again to stop early. Dictation can also
finish automatically when Android detects the end of speech. Partial text is a
preview. Final text appends to the editable draft. Cancel discards the current
dictation while keeping the earlier draft. Use Send to submit the edited text.

B7 asks for microphone permission on the first dictation request. Recognition
uses Android's on-device service when available. If the local service or
language is unavailable, Android's standard speech provider may use the
internet. The B7 gateway and backend receive only the text you submit. Groq
receives the same chat request it would receive for a typed message.

The chat speaker and the Spoken replies setting control the same local
preference. Spoken replies start off. Settings → Privacy and permissions lets
you choose an installed offline Android voice, adjust its speed, or choose
the dictation language. Voice output uses Android text-to-speech and only
speaks new completed AI replies while chat is visible. Backgrounding B7 stops
dictation and playback. Text remains available when voice services fail.

## Update the existing Pixel app

1. Open this Android project in Android Studio and build the same variant
   as the installed app with its existing signing key. For the ordinary debug
   build, run Gradle 8.11.1 with `testDebugUnitTest lintDebug assembleDebug`,
   or select the `debug` app variant and build an APK from Android Studio.
2. Verify your Pixel appears in `adb devices`. From the Android project
   directory, install the freshly built APK over the current app:

   ```powershell
   & 'C:\Users\siri8\AppData\Local\Android\Sdk\platform-tools\adb.exe' install -r '.\app\build\outputs\apk\debug\app-debug.apk'
   ```

   If Android reports a signing mismatch, rebuild with the original signing
   configuration. Keep the installed app and its data. Keep your current
   gateway URL and device enrollment.

## Pixel smoke test

- Type and send with speech off. Verify the normal reply, chat history, and
  Memory screen.
- Deny the mic permission and verify typing still works. Grant it on a
  subsequent tap or through Android app settings. Dictate, watch the preview,
  let Android finish, and verify that the result stays in the composer. Edit
  it, then send it once.
- Tap again during a second recording to finish early. Try Cancel, silence,
  and leaving the app mid-recording. Verify the partial text is discarded
  when canceled and B7 releases the microphone.
- Turn spoken replies on, send both typed and dictated messages, and switch
  the speaker off during a longer reply. Rotate, revisit chat, or restart B7.
  Verify speech stops and old messages stay silent. Check that the preferred
  voice, speed, and dictation language persisted.
