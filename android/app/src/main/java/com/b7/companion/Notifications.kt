package com.b7.companion

import android.Manifest
import android.app.Activity
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build

private const val CHANNEL_ID = "b7_awake"
private const val NOTIFICATION_ID = 7
private const val PREFS = "b7_prefs"

fun isAwake(context: Context): Boolean =
    context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean("awake", false)

fun setAwake(context: Context, awake: Boolean) {
    context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean("awake", awake).apply()
    val manager = context.getSystemService(NotificationManager::class.java)
    if (!awake) { manager.cancel(NOTIFICATION_ID); return }
    manager.createNotificationChannel(
        NotificationChannel(CHANNEL_ID, "B7 status", NotificationManager.IMPORTANCE_LOW)
    )
    if (Build.VERSION.SDK_INT >= 33 &&
        context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
    ) return

    val openIntent = PendingIntent.getActivity(
        context, 0, Intent(context, MainActivity::class.java),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
    )
    val sleepIntent = PendingIntent.getBroadcast(
        context, 1, Intent(context, SleepReceiver::class.java),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
    )
    val notification = android.app.Notification.Builder(context, CHANNEL_ID)
        .setContentTitle("B7 · Awake")
        .setContentText("Tap to open your assistant")
        .setSmallIcon(android.R.drawable.ic_dialog_info)
        .setContentIntent(openIntent)
        .addAction(android.app.Notification.Action.Builder(null, "Sleep", sleepIntent).build())
        .setOngoing(true)
        .build()
    manager.notify(NOTIFICATION_ID, notification)
}

class SleepReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        setAwake(context, false)
    }
}

fun requestNotificationPermission(activity: Activity) {
    if (Build.VERSION.SDK_INT >= 33 &&
        activity.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
    ) activity.requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 7)
}
